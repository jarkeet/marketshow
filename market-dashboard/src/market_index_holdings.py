"""指数成分股/持仓股权重与实时行情估值聚合（中证/国证官方权重 + ETF季报兜底 + 腾讯财经实时行情估值）。"""
from __future__ import annotations

from datetime import datetime
from io import BytesIO
import json
import logging
import math
from pathlib import Path
import re
from threading import Lock
import time
from typing import Any

import pandas as pd
import requests

from market_index_valuation import CNI_CODES, GOLD_ETF_CODE, INDICES, WEIGHT_URL
from market_valuation import ROOT, USER_AGENT, _atomic_json


_LOG = logging.getLogger(__name__)
_LOCK = Lock()

HOLDINGS_CACHE_PATH = ROOT / "data" / "market_index_holdings_cache.json"
WEIGHT_TTL_SECONDS = 12 * 3600
QUOTE_TTL_SECONDS = 60
MAX_HOLDINGS = 100

CNI_WEIGHT_URL = "https://www.cnindex.com.cn/sample-detail/download-history"
ETF_HOLDINGS_URL = "https://fundf10.eastmoney.com/FundArchivesDatas.aspx"
TENCENT_QT_URL = "https://qt.gtimg.cn/q="

# 恒生系列无中证/国证权重文件，使用对应高流动性跟踪 ETF 定期持仓作为成分权重参考
ETF_FALLBACK_CODES: dict[str, tuple[str, str]] = {
    "hsi": ("159920", "恒生ETF华夏"),
    "hstech": ("513180", "恒生科技指数ETF"),
    "h30533": ("513050", "中概互联ETF"),
    "931787": ("513120", "港股创新药ETF"),
    "931637": ("520910", "港股通互联网ETF"),
    "chinext": ("159915", "创业板ETF易方达"),
    "cyb50": ("159949", "创业板50ETF"),
    "szcomp": ("159943", "深证成指ETF"),
    "980017": ("159995", "芯片ETF华夏"),
    "shcomp": ("510210", "上证综指ETF"),
}

_WEIGHT_MEM: dict[str, tuple[float, dict[str, Any]]] = {}
_QUOTE_MEM: dict[str, tuple[float, dict[str, Any]]] = {}


def _num(value: Any) -> float | None:
    if value is None:
        return None
    s = str(value).strip().replace(",", "").replace("%", "")
    if s in ("", "-", "--", "N/A", "nan", "None"):
        return None
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def _round2(value: float | None) -> float | None:
    return round(value, 2) if value is not None and math.isfinite(value) else None


def _load_disk_cache() -> dict[str, Any]:
    if not HOLDINGS_CACHE_PATH.exists():
        return {}
    try:
        return json.loads(HOLDINGS_CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_disk_cache(data: dict[str, Any]) -> None:
    try:
        _atomic_json(data, HOLDINGS_CACHE_PATH)
    except OSError as exc:
        _LOG.warning("Save holdings cache failed: %s", exc)


def _normalize_constituent(raw_code: str, name: str, exchange_text: str, weight: float) -> dict[str, Any] | None:
    """将中证/国证/ETF 成分代码标准化为统一结构（含市场标签、展示代码、腾讯行情键与财报查询键）。"""
    code = str(raw_code or "").strip()
    exch = str(exchange_text or "").strip()
    if not code or weight <= 0:
        return None

    low_ex = exch.lower()
    upper_code = code.upper()

    # 1. 港股（如 0700.HK / 00700 / 9988.HK）
    if upper_code.endswith(".HK") or "香港" in exch or "hong kong" in low_ex or (re.fullmatch(r"\d{4,5}", code)):
        digits = re.sub(r"\D", "", upper_code.split(".")[0]).zfill(5)
        disp = "HK" + (digits[1:] if digits.startswith("0") and len(digits) == 5 else digits)
        return {
            "name": name.strip() or disp,
            "code": disp,
            "market": "HK",
            "qt_key": f"hk{digits}",
            "tracker_q": f"{digits}.HK",
            "weight": round(weight, 3),
        }

    # 2. 美股（如 PDD.O / YMM.N / BABA.N 或纯字母代码）
    if (
        re.search(r"\.(O|N|OQ|A|US)$", upper_code)
        or any(k in low_ex for k in ("nasdaq", "new york", "nyse", "纳斯达克", "纽约", "美国"))
        or re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,6}", upper_code)
    ):
        sym = upper_code.split(".")[0].replace("-", "")
        return {
            "name": name.strip() or sym,
            "code": sym,
            "market": "US",
            "qt_key": f"us{sym}",
            "tracker_q": sym,
            "weight": round(weight, 3),
        }

    # 3. A 股（沪 / 深 / 北）
    digits = re.sub(r"\D", "", upper_code)
    if not digits:
        return None
    digits = digits.zfill(6)
    if "上海" in exch or "shanghai" in low_ex or digits.startswith(("6", "90")):
        mkt, prefix, sfx = "SH", "sh", "SH"
    elif "北京" in exch or "beijing" in low_ex or digits.startswith(("4", "8", "92")):
        mkt, prefix, sfx = "BJ", "bj", "BJ"
    else:
        mkt, prefix, sfx = "SZ", "sz", "SZ"

    return {
        "name": name.strip() or digits,
        "code": digits,
        "market": mkt,
        "qt_key": f"{prefix}{digits}",
        "tracker_q": f"{digits}.{sfx}",
        "weight": round(weight, 3),
    }


def _fetch_csi_weights(code: str) -> dict[str, Any]:
    """拉取中证指数官网 closeweight.xls（覆盖全部 A 股及海外/港股中证指数）。"""
    url = f"{WEIGHT_URL}{code}closeweight.xls"
    resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=15)
    resp.raise_for_status()
    frame = pd.read_excel(BytesIO(resp.content), dtype=str)
    frame.columns = [re.sub(r"\s+", "", str(c)) for c in frame.columns]

    date_col = next((c for c in frame.columns if "日期" in c or "Date" in c), None)
    code_col = next((c for c in frame.columns if "成份券代码" in c or "ConstituentCode" in c), None)
    name_col = next((c for c in frame.columns if "成份券名称" in c or "ConstituentName" in c), None)
    exch_col = next((c for c in frame.columns if "交易所" in c and "Eng" not in c), None)
    wt_col = next((c for c in frame.columns if "权重" in c or "weight" in c.lower()), None)
    if not (date_col and code_col and wt_col):
        raise ValueError(f"中证权重文件列结构异常: {list(frame.columns)}")

    raw_dt = str(frame[date_col].iloc[0]).strip()
    dt = datetime.strptime(raw_dt, "%Y%m%d").date().isoformat() if re.fullmatch(r"\d{8}", raw_dt) else raw_dt[:10]

    items: list[dict[str, Any]] = []
    for rec in frame.to_dict("records"):
        w = _num(rec.get(wt_col))
        if w is None or w <= 0:
            continue
        item = _normalize_constituent(
            str(rec.get(code_col) or ""),
            str(rec.get(name_col) or "") if name_col else "",
            str(rec.get(exch_col) or "") if exch_col else "",
            w,
        )
        if item:
            items.append(item)

    items.sort(key=lambda x: x["weight"], reverse=True)
    return {
        "date": dt,
        "source": "中证指数官方权重",
        "source_url": f"https://www.csindex.com.cn/#/indices/family/detail?indexCode={code}",
        "total_count": len(items),
        "items": items[:MAX_HOLDINGS],
    }


def _fetch_cni_weights(code: str) -> dict[str, Any]:
    """拉取国证指数官网样本权重（深证成指 / 创业板指 / 芯片ETF华夏）。"""
    resp = requests.get(
        CNI_WEIGHT_URL,
        params={"indexcode": code},
        headers={"User-Agent": USER_AGENT, "Referer": "https://www.cnindex.com.cn/"},
        timeout=20,
    )
    resp.raise_for_status()
    frame = pd.read_excel(BytesIO(resp.content), dtype=str)
    frame.columns = [re.sub(r"\s+", "", str(c)) for c in frame.columns]

    date_col = next((c for c in frame.columns if "日期" in c), None)
    code_col = next((c for c in frame.columns if "样本代码" in c or "代码" in c), None)
    name_col = next((c for c in frame.columns if "样本简称" in c or "简称" in c or "名称" in c), None)
    wt_col = next((c for c in frame.columns if "权重" in c), None)
    if not (date_col and code_col and wt_col):
        raise ValueError(f"国证权重文件列结构异常: {list(frame.columns)}")

    raw_dt = str(frame[date_col].iloc[0]).strip()
    dt = datetime.strptime(raw_dt, "%Y%m%d").date().isoformat() if re.fullmatch(r"\d{8}", raw_dt) else raw_dt[:10]

    items: list[dict[str, Any]] = []
    for rec in frame.to_dict("records"):
        w = _num(rec.get(wt_col))
        if w is None or w <= 0:
            continue
        item = _normalize_constituent(
            str(rec.get(code_col) or ""),
            str(rec.get(name_col) or "") if name_col else "",
            "",
            w,
        )
        if item:
            items.append(item)

    items.sort(key=lambda x: x["weight"], reverse=True)
    return {
        "date": dt,
        "source": "国证指数官方权重",
        "source_url": f"https://www.cnindex.com.cn/module/index-detail.html?act_menu=1&indexCode={code}",
        "total_count": len(items),
        "items": items[:MAX_HOLDINGS],
    }


def _fetch_etf_holdings(etf_code: str, etf_name: str) -> dict[str, Any]:
    """拉取跟踪 ETF 最新定期报告持仓（用于恒生指数 / 恒生科技指数等无官方权重直连的标的）。"""
    resp = requests.get(
        ETF_HOLDINGS_URL,
        params={"type": "jjcc", "code": etf_code, "topline": "30"},
        headers={"User-Agent": USER_AGENT, "Referer": "https://fundf10.eastmoney.com/"},
        timeout=15,
    )
    resp.raise_for_status()
    text = resp.text
    m_dt = re.search(r"截止至：<font[^>]*>([^<]+)</font>", text)
    dt = m_dt.group(1).strip() if m_dt else ""
    first_table = text.split("</table>")[0]
    trs = re.findall(r"<tr[^>]*>(.*?)</tr>", first_table, re.S)

    items: list[dict[str, Any]] = []
    for tr in trs[1:]:
        tds = [re.sub(r"<[^>]+>", "", td).strip() for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(tds) < 7:
            continue
        raw_code, name = tds[1], tds[2]
        # 持仓占比列（带 % 号）
        wt = None
        for cell in tds[4:]:
            if "%" in cell:
                wt = _num(cell)
                if wt is not None:
                    break
        if wt is None or wt <= 0:
            continue
        item = _normalize_constituent(raw_code, name, "", wt)
        if item:
            items.append(item)

    items.sort(key=lambda x: x["weight"], reverse=True)
    return {
        "date": dt,
        "source": f"{etf_name}({etf_code})定期持仓",
        "source_url": f"https://fundf10.eastmoney.com/ccmx_{etf_code}.html",
        "total_count": len(items),
        "items": items[:MAX_HOLDINGS],
    }


def _get_weights_snapshot(slug: str) -> dict[str, Any]:
    if slug not in INDICES:
        raise ValueError(f"Unknown index slug: {slug}")
    code = INDICES[slug][0]
    if code == GOLD_ETF_CODE:
        return {"date": "", "source": "", "source_url": "", "total_count": 0, "items": []}

    now_ts = time.time()
    with _LOCK:
        mem = _WEIGHT_MEM.get(slug)
        if mem and (now_ts - mem[0]) < WEIGHT_TTL_SECONDS:
            return mem[1]
        disk = _load_disk_cache()
        rec = disk.get(slug)
        if rec and (now_ts - float(rec.get("fetched_at", 0))) < WEIGHT_TTL_SECONDS and rec.get("items"):
            _WEIGHT_MEM[slug] = (float(rec["fetched_at"]), rec)
            return rec

    snapshot: dict[str, Any] | None = None
    try:
        if slug in ("hsi", "hstech"):
            etf_code, etf_name = ETF_FALLBACK_CODES[slug]
            snapshot = _fetch_etf_holdings(etf_code, etf_name)
        elif code in CNI_CODES:
            snapshot = _fetch_cni_weights(code)
        else:
            snapshot = _fetch_csi_weights(code)
    except Exception as exc:
        _LOG.warning("Primary holdings fetch failed for %s (%s): %s", slug, code, exc)
        if slug in ETF_FALLBACK_CODES:
            try:
                etf_code, etf_name = ETF_FALLBACK_CODES[slug]
                snapshot = _fetch_etf_holdings(etf_code, etf_name)
            except Exception as exc2:
                _LOG.warning("Fallback ETF holdings failed for %s: %s", slug, exc2)

    if not snapshot or not snapshot.get("items"):
        # 若网络异常但本地磁盘有旧快照，降级使用旧快照
        disk = _load_disk_cache()
        if disk.get(slug, {}).get("items"):
            return disk[slug]
        return {"date": "", "source": "", "source_url": "", "total_count": 0, "items": []}

    snapshot["fetched_at"] = now_ts
    with _LOCK:
        _WEIGHT_MEM[slug] = (now_ts, snapshot)
        disk = _load_disk_cache()
        disk[slug] = snapshot
        _save_disk_cache(disk)
    return snapshot


def _fetch_tencent_quotes(qt_keys: list[str]) -> dict[str, dict[str, Any]]:
    """通过腾讯财经 qt.gtimg.cn 批量获取 A 股/港股/美股实时价、涨跌幅、PE-TTM、动态 PE 与 PB（零封 IP）。"""
    now_ts = time.time()
    out: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    with _LOCK:
        for k in qt_keys:
            cached = _QUOTE_MEM.get(k)
            if cached and (now_ts - cached[0]) < QUOTE_TTL_SECONDS:
                out[k] = cached[1]
            else:
                missing.append(k)

    # 分批拉取（每批最多 50 只）
    for i in range(0, len(missing), 50):
        batch = missing[i : i + 50]
        try:
            resp = requests.get(
                TENCENT_QT_URL + ",".join(batch),
                headers={"User-Agent": USER_AGENT},
                timeout=10,
            )
            resp.raise_for_status()
            text = resp.content.decode("gbk", errors="ignore")
        except Exception as exc:
            _LOG.warning("Tencent batch quote failed: %s", exc)
            continue

        parsed_batch: dict[str, dict[str, Any]] = {}
        for line in text.strip().split(";"):
            if "=" not in line or '"' not in line:
                continue
            key = line.split("=")[0].split("_")[-1].strip()
            vals = line.split('"')[1].split("~")
            if len(vals) < 40:
                continue
            name = vals[1].strip() if len(vals) > 1 else ""
            price = _num(vals[3]) if len(vals) > 3 else None
            change_pct = _num(vals[32]) if len(vals) > 32 else None
            mcap = _num(vals[45]) if len(vals) > 45 else None

            if key.startswith("hk"):
                pe_ttm = _num(vals[57]) if len(vals) > 57 else None
                pe_stat = _num(vals[39]) if len(vals) > 39 else None
                pe_dyn = _num(vals[71]) if len(vals) > 71 else None
                pb = _num(vals[58]) if len(vals) > 58 else None
                pe = pe_ttm if pe_ttm is not None else pe_stat
                if pe_dyn is None:
                    pe_dyn = pe_stat
                currency = "HKD"
            elif key.startswith("us"):
                pe = _num(vals[39]) if len(vals) > 39 else None
                pe_dyn = _num(vals[41]) if len(vals) > 41 else None
                if pe_dyn is None and len(vals) > 65:
                    pe_dyn = _num(vals[65])
                pb = _num(vals[51]) if len(vals) > 51 else None
                currency = "USD"
            else:
                # A 股（sh / sz / bj）：[39]=PE(TTM)，[53]=PE(动)，[52]=PE(静)，[46]=PB
                pe = _num(vals[39]) if len(vals) > 39 else None
                pe_dyn = _num(vals[53]) if len(vals) > 53 else None
                if pe_dyn is None and len(vals) > 52:
                    pe_dyn = _num(vals[52])
                pb = _num(vals[46]) if len(vals) > 46 else None
                currency = "CNY"

            parsed_batch[key] = {
                "name": name,
                "price": price,
                "changePct": _round2(change_pct),
                "pe": _round2(pe),
                "peDyn": _round2(pe_dyn),
                "pb": _round2(pb),
                "mcap": _round2(mcap),
                "currency": currency,
            }

        with _LOCK:
            for k, q in parsed_batch.items():
                _QUOTE_MEM[k] = (now_ts, q)
                out[k] = q
    return out


def load_index_holdings(slug: str) -> dict[str, Any]:
    """返回指定指数按权重降序排列的成分股列表（含实时最新价、涨跌幅、市盈率、市盈率(动)、市净率）。"""
    snapshot = _get_weights_snapshot(slug)
    raw_items = snapshot.get("items") or []
    if not raw_items:
        return {
            "slug": slug,
            "date": snapshot.get("date") or "",
            "source": snapshot.get("source") or "",
            "sourceUrl": snapshot.get("source_url") or "",
            "totalCount": 0,
            "items": [],
        }

    qt_keys = [it["qt_key"] for it in raw_items]
    quotes = _fetch_tencent_quotes(qt_keys)

    enriched: list[dict[str, Any]] = []
    for it in raw_items:
        q = quotes.get(it["qt_key"]) or {}
        enriched.append(
            {
                "name": it["name"] or q.get("name") or it["code"],
                "code": it["code"],
                "market": it["market"],
                "trackerQ": it["tracker_q"],
                "weight": round(float(it["weight"]), 2),
                "price": q.get("price"),
                "changePct": q.get("changePct"),
                "pe": q.get("pe"),
                "peDyn": q.get("peDyn"),
                "pb": q.get("pb"),
                "mcap": q.get("mcap"),
                "currency": q.get("currency") or ("HKD" if it["market"] == "HK" else ("USD" if it["market"] == "US" else "CNY")),
            }
        )

    return {
        "slug": slug,
        "date": snapshot.get("date") or "",
        "source": snapshot.get("source") or "",
        "sourceUrl": snapshot.get("source_url") or "",
        "totalCount": int(snapshot.get("total_count") or len(enriched)),
        "shownMax": len(enriched),
        "updatedAt": datetime.now().strftime("%H:%M:%S"),
        "items": enriched,
    }
