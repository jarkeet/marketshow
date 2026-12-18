#!/usr/bin/env python3
"""SEC EDGAR 官方 8-K / 6-K 业绩新闻稿解析器（基于 global-stock-data Layer 7 S 级官方源）：
自动提取美股（含中概股）近 3 年单季 Non-GAAP 经调整经营利润（Non-GAAP EBIT / Adjusted EBITA）
与 Non-GAAP 经调整净利润（Adjusted Net Income），并本地持久化缓存。
"""

from __future__ import annotations

import html
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

SEC_HEADERS = {
    "User-Agent": "MarketShowResearch research@marketshow.local",
    "Accept-Encoding": "gzip, deflate",
}
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
SEC_ARCHIVES_BASE = "https://www.sec.gov/Archives/edgar/data"

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SEC_CACHE_PATH = DATA_DIR / "market_sec_financials_cache.json"
SEC_CIK_CACHE_PATH = DATA_DIR / "market_sec_cik_cache.json"
SEC_SCHEMA_VERSION = 4

US_SEG_ALIAS: tuple[tuple[str, str], ...] = (
    (r"^(?:cmbu|cloud memory business unit)$", "云内存 (CMBU)"),
    (r"^(?:cdbu|core data center business unit)$", "核心数据中心 (CDBU)"),
    (r"^(?:mcbu|mobile and client business unit)$", "移动与客户端 (MCBU)"),
    (r"^(?:aebu|automotive and embedded business unit)$", "汽车与嵌入式 (AEBU)"),
    (r"^all other$", "其他收入 (Other)"),
    (r"^compute\s*&\s*networking$", "计算与网络 (Compute & Networking)"),
    (r"^graphics$", "图形业务 (Graphics)"),
    (r"^data\s+center$", "数据中心 (Data Center)"),
    (r"^gaming$", "游戏 (Gaming)"),
    (r"^automotive(?:\s+segment)?$", "汽车业务 (Automotive)"),
    (r"^energy\s+generation\s+and\s+storage(?:\s+segment)?$", "储能与能源 (Energy Storage)"),
    (r"^services\s+and\s+other$", "服务及其他 (Services & Other)"),
    (r"^iphone$", "iPhone"),
    (r"^mac$", "Mac"),
    (r"^ipad$", "iPad"),
    (r"^wearables,\s*home\s+and\s+accessories$", "可穿戴/家居与配件"),
    (r"^services$", "服务业务 (Services)"),
    (r"^reserve\s+income$", "储备利息收入 (Reserve Income)"),
    (r"^subscription\s+and\s+services?$", "订阅与服务 (Subscription & Services)"),
    (r"^transaction\s+revenues?$", "交易收入 (Transaction Revenue)"),
    (r"^other\s+revenues?$", "其他收入 (Other Revenue)"),
    (r"^other$", "其他收入 (Other)"),
    (r"^united\s+states$", "美国 (United States)"),
    (r"^china$", "中国 (China)"),
    (r"^greater\s+china$", "大中华区 (Greater China)"),
    (r"^other\s+international$", "其他海外地区"),
    (r"^americas$", "美洲 (Americas)"),
    (r"^europe$", "欧洲 (Europe)"),
    (r"^japan$", "日本 (Japan)"),
    (r"^rest\s+of\s+asia\s+pacific$", "亚太其他地区"),
    (r"^online\s+marketing\s+services(?:\s+and\s+others)?$", "在线营销服务及其他"),
    (r"^transaction\s+services?$", "交易服务"),
    (r"^vehicle\s+sales?$", "汽车销售"),
    (r"^other\s+sales\s+and\s+services?$", "其他销售与服务"),
)


def _norm_us_seg_name(raw: str) -> str:
    s = re.sub(r"\s*\|\s*(?:operating|reportable) segments?$", "", raw, flags=re.I).split("|")[-1].strip()
    s = re.sub(r"\s*\[Member\]\s*$", "", s, flags=re.I).strip()
    low = s.lower()
    for pat, cn in US_SEG_ALIAS:
        if re.match(pat, low, re.I):
            return cn
    return s


def _parse_sec_short_date(txt: str) -> str | None:
    """解析 SEC R*.htm 表头日期，如 'Jul. 26, 2026' / 'Sep. 30, 2026' -> '2026-07-26'。"""
    m = re.search(
        r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})",
        txt,
        re.I,
    )
    if not m:
        return None
    mmap = {
        "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    }
    return f"{int(m.group(3)):04d}-{mmap[m.group(1).lower()[:3]]:02d}-{int(m.group(2)):02d}"


def _parse_sec_r_table(raw_html: str, *, allow_annual: bool = False) -> tuple[bool, dict[str, list[dict[str, Any]]]]:
    """解析 SEC EDGAR XBRL 渲染的 R*.htm 分业务或分地区 HTML 报表。
    返回 (is_geographic, {report_date: [{item, revenue, pct_of_revenue, gross_profit, gross_margin}, ...]})。
    默认仅提取单季列（3 Months Ended）；allow_annual=True 时提取 10-K 年度列（12 Months Ended）。
    """
    # 只解析主报表 <table class="report">，跳过末尾的 Definition 脚注区
    m_tbl = re.search(r'(?is)<table[^>]*class=["\']report["\'][^>]*>(.*?)</table>', raw_html)
    tbl_html = m_tbl.group(1) if m_tbl else raw_html

    rows_cells: list[list[str]] = []
    for m in re.finditer(r"(?is)<tr\b[^>]*>(.*?)</tr>", tbl_html):
        cells = [
            re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
            for c in re.findall(r"(?is)<t[dh]\b[^>]*>(.*?)</t[dh]>", m.group(1))
        ]
        if cells:
            rows_cells.append(cells)
    if len(rows_cells) < 4:
        return False, {}

    header0 = " ".join(rows_cells[0])
    div = _detect_sec_unit_divisor(header0)
    is_quarterly_first = bool(re.search(r"3\s+Months\s+Ended", header0, re.I))
    is_annual_first = bool(re.search(r"12\s+Months\s+Ended", header0, re.I))
    if allow_annual:
        if not is_annual_first:
            return False, {}
    else:
        if not is_quarterly_first:
            return False, {}

    # 提取列日期（通常在 rows_cells[1]）
    col_dates: list[str] = []
    for c in rows_cells[1]:
        dt = _parse_sec_short_date(c)
        if dt:
            col_dates.append(dt)
    # 10-Q 保留最左侧 2 列（当季 + 去年同季）；10-K 保留近 3 个完整财年列
    q_cols = min(3 if allow_annual else 2, len(col_dates))
    if q_cols == 0:
        return False, {}

    # 逐行解析顶层营收项及 Member 分组及其 Revenue / Gross Profit
    totals: dict[str, float] = {}
    top_items: dict[str, dict[str, float]] = {}  # date -> {raw_lbl -> rev_float}
    members: dict[str, dict[str, dict[str, Any]]] = {}  # date -> {member_name -> {rev, gp, line_lbl}}
    cur_member: str | None = None

    abstract_hdr_re = re.compile(
        r"^(?:Disaggregation\s+of\s+(?:Net\s+Sales|Revenues?)(?:\s+and\s+[\w\s]+)?|"
        r"Revenue\s+and\s+reserve\s+income|Segment\s+(?:reporting\s+)?Information|Reportable segments|"
        r"(?:Segment )?Operating income(?: \(loss\))?|Revenues?:?|Net\s+sales:?)$",
        re.I,
    )
    total_rev_re = re.compile(
        r"^(?:Total\s+(?:revenues?(?:\s+and\s+reserve\s+income)?|net\s+sales)(?:\s+from\s+continuing\s+operations)?|"
        r"Revenues?|Net\s+sales)$",
        re.I,
    )
    member_rev_re = re.compile(
        r"^(?:Total\s+)?(?:Revenues?|Net\s+sales|Other\s+revenues?|Reserve\s+income|"
        r"Subscription(?:\s+and\s+services?)?\s+revenues?|Transaction\s+revenues?|"
        r"Service\s+revenues?|Product\s+revenues?)$",
        re.I,
    )
    top_item_include_re = re.compile(
        r"(?:revenue|reserve\s+income|interest\s+income|net\s+sales|subscription|transaction|service|product|fee)",
        re.I,
    )
    top_item_exclude_re = re.compile(
        r"(?:^total\b|gross\s+profit|cost\b|expense|operating\s+income|net\s+income|before\s+income\s+tax|"
        r"income\s+tax|margin|deferred|contract|receivable|depreciation|amortization|loss|gain)",
        re.I,
    )

    for cells in rows_cells[2:]:
        lbl = cells[0].strip()
        if not lbl or "[Line Items]" in lbl or "[Abstract]" in lbl or re.match(r"^Number of .*segments", lbl, re.I):
            continue
        # 收集本行右侧数字（保留全精度，避免千美元级小额分部在汇总前提前截断）
        nums: list[float | None] = []
        for c in cells[1 : 1 + q_cols]:
            amount = re.fullmatch(r"[$\s]*\(?(-?\d[\d,]*(?:\.\d+)?)\)?", c)
            ns = ([float(amount[1].replace(",", "")) * (-1 if "(" in c else 1)]
                  if amount else _extract_row_numbers(c))
            nums.append((ns[0] / div) if ns else None)

        nums.extend([None] * (q_cols - len(nums)))
        has_num = any(v is not None for v in nums)
        if not has_num:
            # 跳过纯分组小标题（如 "Disaggregation of Revenue"），避免覆盖上一行的 Member 名称
            if abstract_hdr_re.match(lbl) or lbl.lower() == "goodwill":
                continue
            # Member 分组标题行
            if re.match(r"^(?:Operating\s+Segments$|All\s+Other\s+Segments|Corporate|Eliminations?|Total\b)", lbl, re.I):
                cur_member = None
            else:
                cur_member = lbl
            continue

        is_total_rev = bool(total_rev_re.match(lbl))
        is_gp = bool(re.fullmatch(r"Gross (?:profit|margin)", lbl, re.I))
        is_op = bool(re.fullmatch(r"(?:Segment )?Operating (?:income|profit)(?: \(loss\))?", lbl, re.I))
        is_member_rev = bool(member_rev_re.match(lbl))

        if cur_member is None:
            if is_total_rev:
                for ci in range(q_cols):
                    val = nums[ci]
                    if val is not None and val > 0 and col_dates[ci] not in totals:
                        totals[col_dates[ci]] = val
            elif not is_gp and top_item_include_re.search(lbl) and not top_item_exclude_re.search(lbl):
                for ci in range(q_cols):
                    val = nums[ci]
                    if val is not None and val > 0:
                        top_items.setdefault(col_dates[ci], {}).setdefault(lbl, val)
            continue

        if not is_member_rev and not is_gp and not is_op:
            # 若该行名正好等于顶层某收入科目（混合拆解表），也允许纳入成员收入
            if not any(lbl in top_items.get(col_dates[ci], {}) for ci in range(q_cols)):
                continue

        for ci in range(q_cols):
            dt = col_dates[ci]
            val = nums[ci]
            if val is None or (val <= 0 and not (is_gp or is_op)):
                continue
            m_name = _norm_us_seg_name(cur_member)
            rec = members.setdefault(dt, {}).setdefault(m_name, {})
            if is_op:
                rec.setdefault("op", val)
            elif is_gp:
                if "gp" not in rec:
                    rec["gp"] = val
            elif "rev" not in rec:
                rec["rev"] = val
                rec["line_lbl"] = lbl

    out_by_date: dict[str, list[dict[str, Any]]] = {}
    geo_hits = 0
    total_members = 0
    geo_kw = re.compile(r"United States|China|Americas|Europe|Japan|Asia|International|美国|中国|大中华|美洲|欧洲|日本|亚太|海外", re.I)

    all_dates = sorted(set(members.keys()) | set(top_items.keys()))
    for dt in all_dates:
        mmap = members.get(dt) or {}
        tmap = top_items.get(dt) or {}
        tot = totals.get(dt)

        # 合并策略：
        # 1) 标准分部表（成员收入之和直接匹配总营收）-> 直接使用成员；
        # 2) 混合分部表（如 CRCL：顶层有 Reserve income + Other revenue，成员进一步拆解 Other revenue）
        #    -> 将被成员拆解的顶层科目替换为细项成员，保留其余顶层收入科目；
        # 3) 扁平分部表（无成员行，仅顶层多条收入科目相加等于总营收）-> 直接使用顶层科目。
        member_sum = sum(float(r.get("rev", 0.0)) for r in mmap.values())
        top_sum = sum(float(v) for v in tmap.values())
        final_rows: dict[str, dict[str, Any]] = {}

        if mmap and tot and (0.75 * tot <= member_sum <= 1.25 * tot):
            final_rows = {nm: dict(r) for nm, r in mmap.items() if r.get("rev") is not None and r["rev"] > 0}
        elif tmap and (not tot or 0.85 * tot <= top_sum <= 1.15 * tot):
            # 检查哪些顶层科目被 members 按同名 line_lbl 进一步拆解
            members_by_lbl: dict[str, list[tuple[str, dict[str, Any]]]] = {}
            for nm, r in mmap.items():
                ll = str(r.get("line_lbl") or "")
                if ll and r.get("rev") is not None and r["rev"] > 0:
                    members_by_lbl.setdefault(ll, []).append((nm, r))
            for top_lbl, top_val in tmap.items():
                sub_mems = members_by_lbl.get(top_lbl) or []
                sub_sum = sum(float(r["rev"]) for _, r in sub_mems)
                usable_subs = [(nm, r) for nm, r in sub_mems if float(r["rev"]) >= 0.005]
                if len(sub_mems) >= 2 and usable_subs and (0.85 * top_val <= sub_sum <= 1.15 * top_val):
                    for nm, r in usable_subs:
                        final_rows[nm] = {"rev": float(r["rev"]), "gp": r.get("gp")}
                elif top_val >= 0.005:
                    final_rows[_norm_us_seg_name(top_lbl)] = {"rev": float(top_val), "gp": None}
            if not tot:
                tot = top_sum
        elif len(mmap) >= 2:
            final_rows = {nm: dict(r) for nm, r in mmap.items() if r.get("rev") is not None and r["rev"] > 0}

        if len(final_rows) < 2:
            continue
        tot = tot or sum(float(r.get("rev", 0.0)) for r in final_rows.values())
        if not tot or tot <= 0:
            continue
        if abs(sum(r["rev"] for r in final_rows.values()) - tot) > 0.02 * tot:
            continue
        items_list: list[dict[str, Any]] = []
        for nm, r in final_rows.items():
            rv = float(r.get("rev") or 0.0)
            if rv < 0.005:
                continue
            total_members += 1
            if geo_kw.search(nm):
                geo_hits += 1
            gp = r.get("gp")
            gm = round(gp / rv * 100.0, 1) if (gp is not None and rv > 0) else None
            items_list.append(
                {
                    "item": nm,
                    "revenue": round(rv, 2),
                    "pct_of_revenue": round(rv / tot * 100.0, 1),
                    "gross_profit": round(gp, 2) if gp is not None else None,
                    "gross_margin": gm,
                    "operating_profit": round(r["op"], 2) if "op" in r else None,
                    "operating_margin": round(r["op"] / rv * 100, 1) if "op" in r else None,
                }
            )
        if len(items_list) >= 2:
            items_list.sort(key=lambda x: x["revenue"], reverse=True)
            out_by_date[dt] = items_list

    is_geo = bool(total_members > 0 and geo_hits / total_members >= 0.5)
    return is_geo, out_by_date

_LAST_SEC_TS = 0.0


def _sec_get(url: str, timeout: int = 20) -> requests.Response:
    """遵守 SEC EDGAR 10 req/s 限速规则的统一请求出口（内置瞬时 SSL/网络重试）。"""
    global _LAST_SEC_TS
    last_err: Exception | None = None
    for attempt in range(3):
        gap = time.time() - _LAST_SEC_TS
        if gap < 0.13:
            time.sleep(0.13 - gap)
        try:
            resp = requests.get(url, headers=SEC_HEADERS, timeout=timeout)
            _LAST_SEC_TS = time.time()
            resp.raise_for_status()
            return resp
        except Exception as err:
            _LAST_SEC_TS = time.time()
            last_err = err
            if attempt < 2:
                time.sleep(0.6 * (attempt + 1))
    assert last_err is not None
    raise last_err


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _resolve_sec_cik(ticker: str) -> str | None:
    sym = ticker.split(".")[0].upper().strip()
    cache = _load_json(SEC_CIK_CACHE_PATH)
    if sym in cache and cache[sym]:
        return str(cache[sym]).zfill(10)
    data = _sec_get(SEC_TICKERS_URL, timeout=20).json()
    mapping: dict[str, str] = {}
    for entry in data.values():
        t = str(entry.get("ticker") or "").upper().strip()
        c = str(entry.get("cik_str") or "").strip()
        if t and c:
            mapping[t] = c.zfill(10)
    if mapping:
        _save_json(SEC_CIK_CACHE_PATH, mapping)
    return mapping.get(sym)


def _html_to_lines(raw_html: str) -> list[str]:
    """将 SEC 8-K/6-K HTML 转为按表格行/段落切分的纯文本行，确保每个 <tr> 完整保留在同一行。"""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw_html)
    # 先把每个 <tr>...</tr> 内部所有标签（含 <td> 里的 <p>/<div>）折叠为同一行，防止单元格换行打断行名与数字
    def _collapse_tr(m: re.Match[str]) -> str:
        inner = re.sub(r"<[^>]+>", " ", m.group(1))
        inner = re.sub(r"\s+", " ", html.unescape(inner)).strip()
        return f"\n{inner}\n" if inner else "\n"

    s = re.sub(r"(?is)<tr\b[^>]*>(.*?)</tr>", _collapse_tr, s)
    s = re.sub(r"(?i)</p\s*>|</div\s*>|<br\s*/?>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    lines = []
    for ln in s.splitlines():
        cleaned = re.sub(r"\s+", " ", ln).strip()
        if cleaned:
            lines.append(cleaned)
    return lines


def _extract_row_numbers(text: str) -> list[float]:
    """提取表格行中的数值列表（过滤百分比、括号脚注 (1)，兼容括号内空格如 '(2,776.1 )'）。"""
    cleaned = re.sub(r"\(\d\)", " ", text)
    cleaned = re.sub(r"\(\s+", "(", cleaned)
    cleaned = re.sub(r"\s+\)", ")", cleaned)
    cleaned = cleaned.replace("$", " ").replace("RMB", " ").replace("US", " ")
    out: list[float] = []
    for m in re.finditer(r"(\(?-?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?|\(?-?\d+\.\d+\)?|\(?-?\d{2,3}\)?)\s*(%?)", cleaned):
        if m.group(2) == "%":
            continue
        tok = m.group(1)
        neg = tok.startswith("(") and tok.endswith(")")
        try:
            v = float(tok.strip("()").replace(",", ""))
            out.append(-abs(v) if neg else v)
        except ValueError:
            continue
    return out


def _detect_sec_unit_divisor(text: str) -> float:
    low = text.lower()
    if re.search(r"in\s+(?:rmb\s+|us\$\s+)?thousands|thousand[s]?\)|rmb['’]?000", low):
        return 100000.0
    if re.search(r"in\s+(?:rmb\s+|us\$\s+)?millions|million[s]?\)", low):
        return 100.0
    if re.search(r"in\s+(?:rmb\s+|us\$\s+)?billions|billion[s]?\)", low):
        return 0.1
    return 100.0


def _detect_sec_cur_col(lines: list[str], line_idx: int, year: int) -> int:
    """定位表格行中当期原币（美元或人民币）的列下标。"""
    # 1. 中概股升序表（如拼多多/阿里：RMB RMB US$ [可选 Nine Months: RMB RMB US$]），只统计第一个 US$ 之前的 RMB 列数
    for ln in reversed(lines[max(0, line_idx - 20) : line_idx]):
        if re.search(r"\d", ln):
            continue
        toks = re.findall(r"(?:RMB|US\$|USD)", ln)
        if len(toks) >= 2 and "RMB" in toks and any(t in ("US$", "USD") for t in toks):
            first_us = next(k for k, t in enumerate(toks) if t in ("US$", "USD"))
            rmb_before_us = sum(1 for t in toks[:first_us] if t == "RMB")
            if rmb_before_us >= 2:
                return rmb_before_us - 1
    # 2. 仅在紧邻的表头单行同时出现 year-1 与 year 且为升序时返回对应列（避免被正文段落误导）
    for ln in reversed(lines[max(0, line_idx - 12) : line_idx]):
        if len(ln) > 120:
            continue
        pos_prev = ln.find(str(year - 1))
        pos_cur = ln.find(str(year))
        if pos_prev != -1 and pos_cur != -1:
            if pos_prev < pos_cur:
                yrs = re.findall(r"\b20\d{2}\b", ln)
                return max(0, min(len(yrs) - 1, 2))
            return 0
    # 3. 默认最新季度在最左侧第 0 列（如 NVDA / TSLA / NIO 首页摘要表）
    return 0


def _business_unit_rows(lines: list[str], year: int) -> list[dict[str, Any]]:
    """按业务分组的季度表。利润率只读百分数，不把金额当成百分数。"""
    rows = []
    for i, line in enumerate(lines[:-1]):
        if not re.fullmatch(r".{1,90} (?:business unit|segment|division)", line, re.I):
            continue
        revenue = re.match(r"^(?:Total )?(?:Revenues?|Net sales)\s+(.+)", lines[i + 1], re.I)
        if not revenue:
            continue
        col = _detect_sec_cur_col(lines, i, year)
        values = _extract_row_numbers(revenue[1])
        if col >= len(values) or values[col] <= 0:
            continue
        divisor = _detect_sec_unit_divisor(" ".join(lines[max(0, i - 25):i]))
        row = {"item": _norm_us_seg_name(line), "revenue": round(values[col] / divisor, 2),
               "gross_profit": None, "gross_margin": None, "operating_margin": None}
        for metric in lines[i + 2:i + 6]:
            label = re.match(r"^(Gross|Operating) margin\b", metric, re.I)
            if not label:
                break
            rates = re.findall(r"\(?-?\d+(?:\.\d+)?\)?\s*%", metric)
            if col < len(rates):
                token = rates[col].rstrip("% ").replace("(", "-").replace(")", "")
                row[label[1].lower() + "_margin"] = float(token)
        if any(x["item"] == row["item"] for x in rows):
            break
        rows.append(row)
    total = sum(r["revenue"] for r in rows)
    if len(rows) < 2 or not total:
        return []
    for row in rows:
        row["pct_of_revenue"] = round(row["revenue"] / total * 100, 1)
    return rows


def _parse_sec_earnings_html(raw_html: str, filing_date: str) -> dict[str, Any] | None:
    """解析 SEC 8-K/6-K 业绩新闻稿 HTML，提取单季 Non-GAAP 经调整经营利润与经调整净利润（单位：亿原币）。"""
    lines = _html_to_lines(raw_html)
    full_head = " ".join(lines[:120])
    # 必须是包含财务业绩的公告
    if not re.search(r"Non-GAAP|Adjusted\s+(?:EBITA|operating|net)|Financial\s+Results|Quarter\s+Ended|Three\s+Months\s+Ended", full_head, re.I):
        return None

    year = int(filing_date[:4])
    # 尝试识别报告期结束日期（如 "September 30, 2026" / "October 25, 2026"）
    month_map = {
        "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
        "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    }
    period_end: str | None = None
    m_end = re.search(
        r"(?:three\s+months|quarter|(?:quarter|year) of fiscal \d{4},? which)\s+ended\s+(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(\d{4})",
        " ".join(lines[:80]),
        re.I,
    )
    if m_end:
        mm = month_map[m_end.group(1).lower()]
        dd = int(m_end.group(2))
        yy = int(m_end.group(3))
        period_end = f"{yy:04d}-{mm:02d}-{dd:02d}"
        year = yy

    adj_ebit: float | None = None
    adj_ni: float | None = None

    ebit_re = re.compile(
        r"^(?:Non-GAAP\s+(?:operating\s+(?:income|profit|loss)(?:/\(loss\))?|(?:income|profit|loss)(?:/\((?:loss|income|profit)\))?\s+from\s+operations)"
        r"|Adjusted\s+EBITA"
        r"|Adjusted\s+operating\s+(?:income|profit|loss)(?:/\(loss\))?"
        r"|Adjusted\s+(?:profit|income|loss)(?:/\((?:loss|profit|income)\))?\s+from\s+operations)\b",
        re.I,
    )
    ni_re = re.compile(
        r"^(?:Non-GAAP\s+net\s+(?:income|profit|loss)(?:/\((?:loss|income|profit)\))?(?:\s+attributable\s+to\s+ordinary\s+shareholders)?"
        r"|Adjusted\s+net\s+(?:income|profit|loss)(?:/\((?:loss|income|profit)\))?)\b",
        re.I,
    )

    for i, ln in enumerate(lines):
        if re.search(r"per\s+(?:ADS|share|diluted)|margin|billion|million|\bwas\b|\bwere\b", ln, re.I):
            continue
        if adj_ebit is None and ebit_re.match(ln):
            nums = _extract_row_numbers(ln)
            if nums:
                ctx_unit = "\n".join(lines[max(0, i - 35) : i + 1])
                div = _detect_sec_unit_divisor(ctx_unit)
                col = _detect_sec_cur_col(lines, i, year)
                idx = col if col < len(nums) else 0
                v = round(nums[idx] / div, 2)
                if re.search(r"\bloss\b", ln, re.I) and not re.search(r"income|profit", ln, re.I) and v > 0:
                    v = -v
                adj_ebit = v
        if adj_ni is None and ni_re.match(ln):
            nums = _extract_row_numbers(ln)
            if nums:
                ctx_unit = "\n".join(lines[max(0, i - 35) : i + 1])
                div = _detect_sec_unit_divisor(ctx_unit)
                col = _detect_sec_cur_col(lines, i, year)
                idx = col if col < len(nums) else 0
                v = round(nums[idx] / div, 2)
                if re.search(r"\bloss\b", ln, re.I) and not re.search(r"income|profit", ln, re.I) and v > 0:
                    v = -v
                adj_ni = v
        if adj_ebit is not None and adj_ni is not None:
            break

    # 顺带提取中概股 6-K 利润表顶部的 "Revenues:" 分业务营收子项（如拼多多 Online marketing / Transaction services）
    segments: list[dict[str, Any]] = []
    for i, ln in enumerate(lines):
        if re.fullmatch(r"(?:Segment revenues?|Revenues?(?: by (?:business unit|segment)s?)?|Net sales by segment):?", ln, re.I):
            sub_rows: list[tuple[str, float]] = []
            ctx_unit = "\n".join(lines[max(0, i - 25) : i + 1])
            div = _detect_sec_unit_divisor(ctx_unit)
            col = _detect_sec_cur_col(lines, i, year)
            for j in range(i + 1, min(i + 10, len(lines))):
                s_ln = lines[j].strip()
                if re.match(r"^(?:Total\b|Cost of |Gross (?:margin|profit)|Operating (?:income|margin|expenses))", s_ln, re.I):
                    break
                if re.search(r"billion|million|\bwas\b|\bwere\b|^For\s+the\s+|^Three\s+months|^Six\s+months|^Nine\s+months", s_ln, re.I):
                    continue
                m_sub = re.match(r"^[-–•\s]*([A-Za-z][A-Za-z0-9\s,&/\-()]*?)\s+\$?\s*([(\d].*)$", s_ln)
                if not m_sub:
                    continue
                lbl = m_sub.group(1).strip()
                nums = _extract_row_numbers(m_sub.group(2))
                if not nums:
                    continue
                idx = col if col < len(nums) else 0
                val = round(nums[idx] / div, 2)
                if val > 0:
                    sub_rows.append((_norm_us_seg_name(lbl), val))
            if len(sub_rows) >= 2:
                tot_s = sum(v for _, v in sub_rows)
                if tot_s > 0:
                    segments = [
                        {
                            "item": nm,
                            "revenue": v,
                            "pct_of_revenue": round(v / tot_s * 100.0, 1),
                            "gross_profit": None,
                            "gross_margin": None,
                        }
                        for nm, v in sub_rows
                    ]
                break

    segments = _business_unit_rows(lines, year) or segments
    if adj_ebit is None and adj_ni is None and not segments:
        return None
    return {
        "period_end": period_end,
        "filing_date": filing_date,
        "adjusted_ebit": adj_ebit,
        "adjusted_net_profit": adj_ni,
        "segments": segments,
    }


def fetch_sec_supplemental_metrics(secucode: str, years: int = 3, force: bool = False) -> dict[str, Any]:
    """从 SEC EDGAR 拉取美股近 3 年 8-K/6-K 业绩新闻稿并解析 Non-GAAP 经调整经营利润与经调整净利润（本地缓存）。"""
    sym = secucode.split(".")[0].upper().strip()
    all_cache = _load_json(SEC_CACHE_PATH)
    stock_cache = dict(all_cache.get(secucode) or {})
    if stock_cache.get("schema_version") != SEC_SCHEMA_VERSION:
        stock_cache = {"schema_version": SEC_SCHEMA_VERSION}
    parsed_by_acc: dict[str, dict[str, Any]] = dict(stock_cache.get("by_acc") or {})

    cik = stock_cache.get("cik") or _resolve_sec_cik(sym)
    if not cik:
        return {"by_filing": [], "announcements": []}

    cutoff = f"{datetime.now().year - years}-01-01"
    try:
        sub = _sec_get(SEC_SUBMISSIONS_URL.format(cik=cik), timeout=20).json()
        rec = sub.get("filings", {}).get("recent", {})
    except Exception:
        return load_sec_cached_metrics(secucode)

    forms = rec.get("form") or []
    fdates = rec.get("filingDate") or []
    accs = rec.get("accessionNumber") or []
    items_list = rec.get("items") or [[] for _ in forms]

    # 筛选业绩发布 8-K (Item 2.02) 或中概股 6-K（中概股含月度交付公告，放宽至 75 份，命中 12 份有效财报即提前结束）
    candidates: list[tuple[str, str, str]] = []
    for form, fdate, acc, items in zip(forms, fdates, accs, items_list):
        if fdate < cutoff:
            break
        if form == "8-K" and "2.02" in (items or []):
            candidates.append((form, fdate, acc))
        elif form == "6-K":
            candidates.append((form, fdate, acc))
        if len(candidates) >= 75:
            break

    changed = False
    valid_hits = 0
    for form, fdate, acc in candidates:
        if valid_hits >= 12:
            break
        if acc in parsed_by_acc and not force:
            if not parsed_by_acc[acc].get("skipped"):
                valid_hits += 1
            continue
        acc_nd = acc.replace("-", "")
        cik_int = int(cik)
        try:
            idx_json = _sec_get(f"{SEC_ARCHIVES_BASE}/{cik_int}/{acc_nd}/index.json", timeout=15).json()
            files = [it["name"] for it in idx_json.get("directory", {}).get("item", []) if it.get("name", "").lower().endswith((".htm", ".html"))]
            # 优先匹配业绩新闻稿 Exhibit（ex99-1 / pr / er）
            target_file = None
            for pat in (r"ex99[-_]?1", r"99[-_]?1", r"pr\.htm", r"er\.htm", r"press"):
                for fn in files:
                    if "index" in fn.lower():
                        continue
                    if re.search(pat, fn, re.I):
                        target_file = fn
                        break
                if target_file:
                    break
            if not target_file:
                parsed_by_acc[acc] = {"skipped": True, "filing_date": fdate, "form": form}
                changed = True
                continue
            doc_url = f"{SEC_ARCHIVES_BASE}/{cik_int}/{acc_nd}/{target_file}"
            raw_html = _sec_get(doc_url, timeout=20).text
            parsed = _parse_sec_earnings_html(raw_html, fdate)
            if parsed:
                parsed["form"] = form
                parsed["url"] = doc_url
                parsed_by_acc[acc] = parsed
                valid_hits += 1
            else:
                parsed_by_acc[acc] = {"skipped": True, "filing_date": fdate, "form": form}
            changed = True
        except Exception:
            continue

    # 优先采用最新 10-Q 的重列比较数，年度使用各期 10-K 原表，避免跨分类推算 Q4。
    seg_by_date: dict[str, list[dict[str, Any]]] = dict(stock_cache.get("seg_by_date") or {})
    reg_by_date: dict[str, list[dict[str, Any]]] = dict(stock_cache.get("reg_by_date") or {})
    annual_seg_by_date: dict[str, list[dict[str, Any]]] = dict(stock_cache.get("annual_seg_by_date") or {})
    annual_reg_by_date: dict[str, list[dict[str, Any]]] = dict(stock_cache.get("annual_reg_by_date") or {})
    parsed_10q: dict[str, bool] = dict(stock_cache.get("parsed_10q") or {})
    parsed_10k: dict[str, bool] = dict(stock_cache.get("parsed_10k") or {})

    # 将 6-K/8-K 中提取出的分业务营收子项写入 seg_by_date（覆盖中概股如拼多多）
    for rec in parsed_by_acc.values():
        pe = rec.get("period_end")
        segs = rec.get("segments")
        if pe and segs and (pe not in seg_by_date or force):
            seg_by_date[pe] = segs

    collected = set()

    def _collect_filing_tables(acc: str, *, allow_annual: bool) -> bool:
        acc_nd = acc.replace("-", "")
        cik_int = int(cik)
        xml_bytes = _sec_get(f"{SEC_ARCHIVES_BASE}/{cik_int}/{acc_nd}/FilingSummary.xml", timeout=15).content
        root = ET.fromstring(xml_bytes)
        r_targets: list[tuple[int, str, str]] = []
        for rep in root.findall(".//Report"):
            sn = (rep.findtext("ShortName") or "").strip()
            hf = (rep.findtext("HtmlFileName") or "").strip()
            if not hf or not hf.lower().endswith(".htm"):
                continue
            low_sn = sn.lower()
            if any(b in low_sn for b in ("narrative", "deferred revenue", "additional information", "tables", "warranty", "performance obligation")):
                continue
            if re.search(r"disaggregat.*(?:net\s+sales|revenue)", low_sn):
                r_targets.append((1, sn, hf))
            elif re.search(r"(?:results|revenues?|sales|information) by (?:reportable |operating )?segments?\b|"
                           r"^segment (?:and other )?information \(details\)|"
                           r"schedule\s+of\s+(?:reportable\s+segments|total\s+revenues.*reportable\s+segment)", low_sn):
                r_targets.append((2, sn, hf))
            elif re.search(r"revenues?\s+by\s+geographic|geographic\s+area.*details", low_sn):
                r_targets.append((3, sn, hf))
        r_targets.sort(key=lambda x: x[0])
        got_any = False
        for _, sn, hf in r_targets[:3]:
            raw_r = _sec_get(f"{SEC_ARCHIVES_BASE}/{cik_int}/{acc_nd}/{hf}", timeout=15).text
            is_geo, dt_map = _parse_sec_r_table(raw_r, allow_annual=allow_annual)
            if not dt_map:
                continue
            if allow_annual:
                target_dict = annual_reg_by_date if (is_geo or "geographic" in sn.lower()) else annual_seg_by_date
            else:
                target_dict = reg_by_date if (is_geo or "geographic" in sn.lower()) else seg_by_date
            for dt, items in dt_map.items():
                key = (id(target_dict), dt)
                if key not in collected or (allow_annual and dt == max(dt_map)):
                    target_dict[dt] = items
                    collected.add(key)
                got_any = True
        return got_any

    q10_candidates = [
        (fdate, acc)
        for form, fdate, acc in zip(forms, fdates, accs)
        if form == "10-Q" and fdate >= cutoff
    ][:years * 3]

    for fdate, acc in q10_candidates:
        if acc in parsed_10q and not force:
            continue
        try:
            if _collect_filing_tables(acc, allow_annual=False):
                parsed_10q[acc] = True
                changed = True
        except Exception:
            continue

    k10_candidates = [
        (fdate, acc)
        for form, fdate, acc in zip(forms, fdates, accs)
        if form == "10-K" and fdate >= cutoff
    ][:years]

    for fdate, acc in k10_candidates:
        if acc in parsed_10k and not force:
            continue
        try:
            if _collect_filing_tables(acc, allow_annual=True):
                parsed_10k[acc] = True
                changed = True
        except Exception:
            continue

    # 利用 10-K 年度分业务/分地区数据减去前 3 个单季（Q1+Q2+Q3），精确还原 Q4 单季 Segment/Region
    def _derive_q4_from_annual(q_dict: dict[str, list[dict[str, Any]]], fy_dict: dict[str, list[dict[str, Any]]]) -> bool:
        added = False
        for fy_dt_str, fy_items in fy_dict.items():
            try:
                fy_dt = datetime.strptime(fy_dt_str, "%Y-%m-%d")
            except ValueError:
                continue
            prior_qs: list[tuple[str, dict[str, dict[str, Any]]]] = []
            for q_dt_str, q_items in q_dict.items():
                try:
                    q_dt = datetime.strptime(q_dt_str, "%Y-%m-%d")
                except ValueError:
                    continue
                delta = (fy_dt - q_dt).days
                if 40 <= delta <= 320:
                    prior_qs.append((q_dt_str, {x["item"]: x for x in q_items}))
            if len(prior_qs) != 3:
                continue
            names = {r["item"] for r in fy_items}
            if any(set(qm) != names for _, qm in prior_qs):
                continue
            direct = {r["item"]: r for r in q_dict.get(fy_dt_str, [])}
            if direct and not set(direct) < names:
                continue
            q4_items: list[dict[str, Any]] = []
            for fy_rec in fy_items:
                nm = fy_rec["item"]
                q_vals = [qm[nm]["revenue"] for _, qm in prior_qs if nm in qm and qm[nm].get("revenue") is not None]
                if len(q_vals) != 3:
                    continue
                q4_rev = round(float(fy_rec["revenue"]) - sum(float(v) for v in q_vals), 2)
                if q4_rev <= 0:
                    continue
                q4_gp = None
                q4_gm = None
                if fy_rec.get("gross_profit") is not None:
                    q_gps = [qm[nm]["gross_profit"] for _, qm in prior_qs if nm in qm and qm[nm].get("gross_profit") is not None]
                    if len(q_gps) == 3:
                        q4_gp = round(float(fy_rec["gross_profit"]) - sum(float(v) for v in q_gps), 2)
                        q4_gm = round(q4_gp / q4_rev * 100.0, 1) if q4_rev > 0 else None
                ops = [qm[nm].get("operating_profit") for _, qm in prior_qs]
                op = fy_rec.get("operating_profit")
                q4_op = round(op - sum(ops), 2) if op is not None and None not in ops else None
                q4_items.append(
                    {
                        "item": nm,
                        "revenue": q4_rev,
                        "pct_of_revenue": None,
                        "gross_profit": q4_gp,
                        "gross_margin": q4_gm,
                        "operating_profit": q4_op,
                        "operating_margin": round(q4_op / q4_rev * 100, 1) if q4_op is not None else None,
                    }
                )
            if len(q4_items) == len(names) >= 2 and all(
                abs(x["revenue"] - direct[x["item"]]["revenue"]) <= 0.02
                for x in q4_items if x["item"] in direct
            ):
                tot = sum(x["revenue"] for x in q4_items)
                if tot > 0:
                    for x in q4_items:
                        x["pct_of_revenue"] = round(x["revenue"] / tot * 100.0, 1)
                    q4_items.sort(key=lambda x: x["revenue"], reverse=True)
                    q_dict[fy_dt_str] = q4_items
                    added = True
        return added

    if _derive_q4_from_annual(seg_by_date, annual_seg_by_date):
        changed = True
    if _derive_q4_from_annual(reg_by_date, annual_reg_by_date):
        changed = True

    if not parsed_by_acc and not seg_by_date and not annual_seg_by_date and not reg_by_date:
        return load_sec_cached_metrics(secucode)
    if changed or force:
        stock_cache["cik"] = cik
        stock_cache["by_acc"] = parsed_by_acc
        stock_cache["seg_by_date"] = seg_by_date
        stock_cache["reg_by_date"] = reg_by_date
        stock_cache["annual_seg_by_date"] = annual_seg_by_date
        stock_cache["annual_reg_by_date"] = annual_reg_by_date
        stock_cache["parsed_10q"] = parsed_10q
        stock_cache["parsed_10k"] = parsed_10k
        stock_cache["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        all_cache[secucode] = stock_cache
        _save_json(SEC_CACHE_PATH, all_cache)

    return _build_sec_output(parsed_by_acc, seg_by_date, reg_by_date, annual_seg_by_date, annual_reg_by_date)


def load_sec_cached_metrics(secucode: str) -> dict[str, Any]:
    """零网络读取本地 SEC 8-K/6-K/10-Q/10-K 解析缓存。"""
    all_cache = _load_json(SEC_CACHE_PATH)
    stock_cache = all_cache.get(secucode) or {}
    parsed_by_acc = stock_cache.get("by_acc") or {}
    seg_by_date = stock_cache.get("seg_by_date") or {}
    reg_by_date = stock_cache.get("reg_by_date") or {}
    annual_seg_by_date = stock_cache.get("annual_seg_by_date") or {}
    annual_reg_by_date = stock_cache.get("annual_reg_by_date") or {}
    if not parsed_by_acc and not seg_by_date and not reg_by_date and not annual_seg_by_date:
        return {
            "by_filing": [],
            "announcements": [],
            "seg_by_date": {},
            "reg_by_date": {},
            "annual_seg_by_date": {},
            "annual_reg_by_date": {},
        }
    return _build_sec_output(parsed_by_acc, seg_by_date, reg_by_date, annual_seg_by_date, annual_reg_by_date)


def _build_sec_output(
    parsed_by_acc: dict[str, dict[str, Any]],
    seg_by_date: dict[str, list[dict[str, Any]]] | None = None,
    reg_by_date: dict[str, list[dict[str, Any]]] | None = None,
    annual_seg_by_date: dict[str, list[dict[str, Any]]] | None = None,
    annual_reg_by_date: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    valid: list[dict[str, Any]] = []
    anns: list[dict[str, Any]] = []
    for acc, rec in sorted(parsed_by_acc.items(), key=lambda kv: str(kv[1].get("filing_date") or ""), reverse=True):
        if rec.get("skipped"):
            continue
        if rec.get("adjusted_ebit") is None and rec.get("adjusted_net_profit") is None:
            continue
        valid.append(rec)
        anns.append(
            {
                "period_id": rec.get("period_end") or rec.get("filing_date") or acc,
                "title": f"SEC {rec.get('form', '8-K')} Earnings Release ({rec.get('filing_date', '')})",
                "date_time": rec.get("filing_date") or "",
                "url": rec.get("url") or "",
            }
        )
    return {
        "by_filing": valid,
        "announcements": anns[:12],
        "seg_by_date": seg_by_date or {},
        "reg_by_date": reg_by_date or {},
        "annual_seg_by_date": annual_seg_by_date or {},
        "annual_reg_by_date": annual_reg_by_date or {},
    }
