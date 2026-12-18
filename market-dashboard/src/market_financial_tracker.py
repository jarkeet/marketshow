"""个股近 3 年财报跟踪（支持港股、美股与 A 股）：年报/中报/季报采集、单季拆分、同环比计算与业绩分析。"""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import re
import time
from typing import Any

import requests

from market_hkex_parser import (
    fetch_hkex_supplemental_metrics,
    load_financial_overrides,
    load_hkex_cached_metrics,
    save_financial_override,
)
from market_sec_parser import (
    fetch_sec_supplemental_metrics,
    load_sec_cached_metrics,
)


EM_SECURITIES_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
EM_SUGGEST_URL = "https://searchapi.eastmoney.com/api/suggest/get"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"
HEADERS = {"User-Agent": UA, "Referer": "https://emweb.securities.eastmoney.com/"}

# 常用热门标的快速映射（避免网络搜索偶发抖动）
BUILTIN_ALIASES: dict[str, tuple[str, str, str]] = {
    "小米": ("01810.HK", "小米集团-W", "HK"),
    "小米集团": ("01810.HK", "小米集团-W", "HK"),
    "小米集团-W": ("01810.HK", "小米集团-W", "HK"),
    "01810": ("01810.HK", "小米集团-W", "HK"),
    "1810": ("01810.HK", "小米集团-W", "HK"),
    "腾讯": ("00700.HK", "腾讯控股", "HK"),
    "腾讯控股": ("00700.HK", "腾讯控股", "HK"),
    "00700": ("00700.HK", "腾讯控股", "HK"),
    "美团": ("03690.HK", "美团-W", "HK"),
    "美团-W": ("03690.HK", "美团-W", "HK"),
    "03690": ("03690.HK", "美团-W", "HK"),
    "阿里巴巴": ("09988.HK", "阿里巴巴-W", "HK"),
    "09988": ("09988.HK", "阿里巴巴-W", "HK"),
    "理想": ("02015.HK", "理想汽车-W", "HK"),
    "理想汽车": ("02015.HK", "理想汽车-W", "HK"),
    "02015": ("02015.HK", "理想汽车-W", "HK"),
    "小鹏": ("09868.HK", "小鹏汽车-W", "HK"),
    "小鹏汽车": ("09868.HK", "小鹏汽车-W", "HK"),
    "小鹏集团": ("09868.HK", "小鹏汽车-W", "HK"),
    "09868": ("09868.HK", "小鹏汽车-W", "HK"),
    "蔚来": ("09866.HK", "蔚来-SW", "HK"),
    "蔚来汽车": ("09866.HK", "蔚来-SW", "HK"),
    "09866": ("09866.HK", "蔚来-SW", "HK"),
    "京东": ("09618.HK", "京东集团-SW", "HK"),
    "京东集团": ("09618.HK", "京东集团-SW", "HK"),
    "09618": ("09618.HK", "京东集团-SW", "HK"),
    "网易": ("09999.HK", "网易-S", "HK"),
    "09999": ("09999.HK", "网易-S", "HK"),
    "百度": ("09888.HK", "百度集团-SW", "HK"),
    "09888": ("09888.HK", "百度集团-SW", "HK"),
    # 美股常用标的（基于 global-stock-data Layer 4.1 东财美股三表）
    "AAPL": ("AAPL.O", "苹果 (AAPL)", "US"),
    "苹果": ("AAPL.O", "苹果 (AAPL)", "US"),
    "NVDA": ("NVDA.O", "英伟达 (NVDA)", "US"),
    "英伟达": ("NVDA.O", "英伟达 (NVDA)", "US"),
    "MU": ("MU.O", "美光科技 (MU)", "US"),
    "美光": ("MU.O", "美光科技 (MU)", "US"),
    "美光科技": ("MU.O", "美光科技 (MU)", "US"),
    "TSLA": ("TSLA.O", "特斯拉 (TSLA)", "US"),
    "特斯拉": ("TSLA.O", "特斯拉 (TSLA)", "US"),
    "MSFT": ("MSFT.O", "微软 (MSFT)", "US"),
    "微软": ("MSFT.O", "微软 (MSFT)", "US"),
    "AMZN": ("AMZN.O", "亚马逊 (AMZN)", "US"),
    "亚马逊": ("AMZN.O", "亚马逊 (AMZN)", "US"),
    "META": ("META.O", "Meta (META)", "US"),
    "GOOGL": ("GOOGL.O", "谷歌 (GOOGL)", "US"),
    "谷歌": ("GOOGL.O", "谷歌 (GOOGL)", "US"),
    "PDD": ("PDD.O", "拼多多 (PDD)", "US"),
    "拼多多": ("PDD.O", "拼多多 (PDD)", "US"),
    "TSM": ("TSM.N", "台积电 (TSM)", "US"),
    "台积电": ("TSM.N", "台积电 (TSM)", "US"),
    "BABA": ("BABA.N", "阿里巴巴 (BABA)", "US"),
    "LI": ("LI.O", "理想汽车 (LI)", "US"),
    "XPEV": ("XPEV.N", "小鹏汽车 (XPEV)", "US"),
    "NIO": ("NIO.N", "蔚来 (NIO)", "US"),
    "JD": ("JD.O", "京东 (JD)", "US"),
    "BIDU": ("BIDU.O", "百度 (BIDU)", "US"),
    "NTES": ("NTES.O", "网易 (NTES)", "US"),
    "贵州茅台": ("600519.SH", "贵州茅台", "A"),
    "茅台": ("600519.SH", "贵州茅台", "A"),
    "600519": ("600519.SH", "贵州茅台", "A"),
    "宁德时代": ("300750.SZ", "宁德时代", "A"),
    "300750": ("300750.SZ", "宁德时代", "A"),
    "比亚迪": ("002594.SZ", "比亚迪", "A"),
    "002594": ("002594.SZ", "比亚迪", "A"),
}

# 港美双重上市映射：港股缺失单季（如 Q3/Q4）时，优先用 global-stock-data 美股单季报 API 瞬时补齐
HK_TO_US_MAP: dict[str, str] = {
    "02015.HK": "LI.O",
    "09868.HK": "XPEV.N",
    "09866.HK": "NIO.N",
    "09988.HK": "BABA.N",
    "09618.HK": "JD.O",
    "09888.HK": "BIDU.O",
    "09999.HK": "NTES.O",
    "09626.HK": "BILI.O",
}

METRIC_SPECS: list[dict[str, Any]] = [
    {"key": "revenue", "label": "营业收入", "unit": "亿元", "is_ratio": False, "indent": 0, "bold": True},
    {"key": "gross_profit", "label": "毛利", "unit": "亿元", "is_ratio": False, "indent": 0, "bold": True},
    {"key": "gross_margin", "label": "毛利率", "unit": "%", "is_ratio": True, "indent": 0, "bold": False},
    {"key": "opex", "label": "期间费用（经营开支）", "unit": "亿元", "is_ratio": False, "indent": 0, "bold": True},
    {"key": "rd_expense", "label": "研发费用", "unit": "亿元", "is_ratio": False, "indent": 1, "bold": False},
    {"key": "sales_expense", "label": "销售费用", "unit": "亿元", "is_ratio": False, "indent": 1, "bold": False},
    {"key": "admin_expense", "label": "一般行政费用", "unit": "亿元", "is_ratio": False, "indent": 1, "bold": False},
    {"key": "fair_value_change", "label": "公允价值变动(Fair Value & Inv)", "unit": "亿元", "is_ratio": False, "indent": 0, "bold": False},
    {"key": "operating_profit", "label": "经营利润", "unit": "亿元", "is_ratio": False, "indent": 0, "bold": True},
    {"key": "ebit_margin", "label": "经营利润率", "unit": "%", "is_ratio": True, "indent": 0, "bold": False},
    {"key": "adjusted_ebit", "label": "经调整经营利润（Non-GAAP EBIT/EBITA）", "unit": "亿元", "is_ratio": False, "indent": 0, "bold": True},
    {"key": "core_profit", "label": "核心利润（毛利−期间费用）", "unit": "亿元", "is_ratio": False, "indent": 0, "bold": True},
    {"key": "core_profit_margin", "label": "核心利润率", "unit": "%", "is_ratio": True, "indent": 0, "bold": False},
    {"key": "adjusted_net_profit", "label": "经调整净利润", "unit": "亿元", "is_ratio": False, "indent": 0, "bold": False},
    {"key": "net_profit", "label": "净利润", "unit": "亿元", "is_ratio": False, "indent": 0, "bold": True},
    {"key": "operating_cash_flow", "label": "经营活动所得现金净额", "unit": "亿元", "is_ratio": False, "indent": 0, "bold": True},
    {"key": "capex", "label": "资本开支", "unit": "亿元", "is_ratio": False, "indent": 0, "bold": False},
    {"key": "free_cash_flow", "label": "自由现金流（经营现金流−资本开支）", "unit": "亿元", "is_ratio": False, "indent": 0, "bold": True},
]

_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SECONDS = 900


def _num(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _to_yi(val: Any) -> float | None:
    f = _num(val)
    return round(f / 1e8, 4) if f is not None else None


def _round2(val: float | None) -> float | None:
    return round(val, 2) if val is not None and math.isfinite(val) else None


def _em_get(report_name: str, filter_expr: str, columns: str = "ALL", page_size: int = 500,
            *, max_pages: int = 6, strict: bool = False) -> list[dict]:
    rows: list[dict] = []
    page = 1
    while page <= max_pages:
        params = {
            "reportName": report_name,
            "columns": columns,
            "filter": filter_expr,
            "pageSize": str(page_size),
            "pageNumber": str(page),
            "sortColumns": "REPORT_DATE",
            "sortTypes": "-1",
        }
        payload = None
        for attempt in range(3):
            try:
                resp = requests.get(EM_SECURITIES_URL, params=params, headers=HEADERS, timeout=18)
                resp.raise_for_status()
                payload = resp.json()
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(0.5 * (attempt + 1))
        if strict:
            if isinstance(payload, dict) and str(payload.get("code")) == "9201":
                break  # 东财明确返回空数据
            if (not isinstance(payload, dict) or payload.get("success") is False
                    or not isinstance(payload.get("result"), dict)
                    or not isinstance(payload["result"].get("data"), list)):
                raise ValueError("财报接口响应异常")
        result = (payload or {}).get("result") or {}
        batch = result.get("data") or []
        if not batch:
            break
        rows.extend(batch)
        pages = int(result.get("pages") or 1)
        if page >= pages:
            break
        page += 1
    return rows


def _resolve_us_symbol(symbol: str) -> tuple[str, str, str]:
    # 用最新财报的完整代码，避免依赖联想结果排序或猜测交易所。
    for suffix in ("O", "N", "A"):
        code = f"{symbol}.{suffix}"
        cached = _CACHE.get(code)
        if cached and time.time() - cached[0] < _CACHE_TTL_SECONDS:
            return code, cached[1]["name"], "US"
    try:
        rows = _em_get(
            "RPT_USF10_FN_INCOME", f'(SECURITY_CODE="{symbol}")',
            columns="SECUCODE,SECURITY_CODE,SECURITY_NAME_ABBR,REPORT_DATE",
            page_size=1, max_pages=1, strict=True,
        )
    except (requests.RequestException, ValueError) as exc:
        raise ValueError(f"美股财报接口暂不可用，无法查询 {symbol}，请稍后重试") from exc
    if not rows:
        raise ValueError(f"未查到美股 {symbol} 的财报，请核对代码或确认数据源是否覆盖该标的")
    row = rows[0]
    code = str(row.get("SECUCODE") or "").strip().upper()
    if code not in (f"{symbol}.O", f"{symbol}.N", f"{symbol}.A"):
        raise ValueError(f"财报接口返回的美股代码与 {symbol} 不匹配，请核对完整代码")
    name = str(row.get("SECURITY_NAME_ABBR") or "").strip()
    return code, f"{name} ({symbol})" if name else symbol, "US"


def resolve_stock(query: str) -> tuple[str, str, str]:
    """将用户输入的代码或名称解析为 (secucode, name, market['A'|'HK'|'US'])。"""
    raw = (query or "").strip()
    if not raw:
        raise ValueError("请输入股票代码或公司名称，例如：小米集团、01810、600519")

    upper = raw.upper()
    if raw in BUILTIN_ALIASES:
        return BUILTIN_ALIASES[raw]
    if upper in BUILTIN_ALIASES:
        return BUILTIN_ALIASES[upper]

    # 明确后缀直接识别
    m_hk = re.fullmatch(r"(\d{1,5})\.HK", upper)
    if m_hk:
        code = m_hk.group(1).zfill(5)
        secucode = f"{code}.HK"
        return secucode, _lookup_name_via_suggest(code, "HK") or secucode, "HK"

    m_a = re.fullmatch(r"(\d{6})\.(SH|SZ|BJ)", upper)
    if m_a:
        secucode = f"{m_a.group(1)}.{m_a.group(2)}"
        return secucode, _lookup_name_via_suggest(m_a.group(1), "A") or secucode, "A"

    m_us = re.fullmatch(r"([A-Z][A-Z0-9]{0,9})(?:\.(O|N|A|US))?", upper)
    if m_us:
        sym, sfx = m_us.group(1), m_us.group(2)
        known = BUILTIN_ALIASES.get(sym)
        if known and known[2] == "US" and (sfx in (None, "US") or known[0] == upper):
            return known
        if sfx and sfx != "US":
            secucode = f"{sym}.{sfx}"
            return secucode, _lookup_name_via_suggest(sym, "US") or secucode, "US"
        return _resolve_us_symbol(sym)

    # 纯 5 位数字 -> 港股；纯 6 位数字 -> A 股
    if re.fullmatch(r"\d{5}", raw):
        secucode = f"{raw}.HK"
        return secucode, _lookup_name_via_suggest(raw, "HK") or secucode, "HK"
    if re.fullmatch(r"\d{6}", raw):
        if raw.startswith(("6", "9")):
            suffix = "SH"
        elif raw.startswith(("0", "3", "2")):
            suffix = "SZ"
        else:
            suffix = "BJ"
        secucode = f"{raw}.{suffix}"
        return secucode, _lookup_name_via_suggest(raw, "A") or secucode, "A"

    # 名称联想搜索（东财 Suggest：支持 A 股 / 港股 / 美股）
    try:
        resp = requests.get(
            EM_SUGGEST_URL,
            params={
                "input": raw,
                "type": "14",
                "token": "D43BF722C8E33BDC906FB84D85E326E8",
                "count": "10",
            },
            headers=HEADERS,
            timeout=10,
        )
        resp.raise_for_status()
        items = (resp.json().get("QuotationCodeTable") or {}).get("Data") or []
        us_mkt_suffix = {"105": "O", "106": "N", "107": "A"}
        for item in items:
            code = str(item.get("Code") or "").strip()
            name = str(item.get("Name") or code).strip()
            mkt = str(item.get("MktNum") or "")
            sec_type = str(item.get("SecurityTypeName") or "")
            if mkt in us_mkt_suffix or "美股" in sec_type:
                sfx = us_mkt_suffix.get(mkt, "O")
                return f"{code.upper()}.{sfx}", f"{name} ({code.upper()})", "US"
            if mkt == "116" or "港" in sec_type:
                return f"{code.zfill(5)}.HK", name, "HK"
            if mkt in ("1", "0") or any(k in sec_type for k in ("沪A", "深A", "京A", "创业板", "科创板")):
                if mkt == "1" or code.startswith("6"):
                    return f"{code}.SH", name, "A"
                if mkt == "0" and code.startswith(("4", "8", "9")):
                    return f"{code}.BJ", name, "A"
                return f"{code}.SZ", name, "A"
    except Exception:
        pass

    raise ValueError(f"未能识别标的「{raw}」，请尝试输入完整代码（如 01810.HK、NVDA、600519.SH）")


def _lookup_name_via_suggest(code: str, market: str) -> str | None:
    try:
        resp = requests.get(
            EM_SUGGEST_URL,
            params={
                "input": code,
                "type": "14",
                "token": "D43BF722C8E33BDC906FB84D85E326E8",
                "count": "5",
            },
            headers=HEADERS,
            timeout=8,
        )
        resp.raise_for_status()
        items = (resp.json().get("QuotationCodeTable") or {}).get("Data") or []
        for item in items:
            if str(item.get("Code") or "").zfill(len(code)) == code:
                return str(item.get("Name") or "").strip() or None
    except Exception:
        return None
    return None


def _pick_first(item_map: dict[str, float], candidates: tuple[str, ...]) -> float | None:
    for name in candidates:
        if name in item_map and item_map[name] is not None:
            return item_map[name]
    return None


def _fetch_hk_cumulative_periods(secucode: str) -> tuple[list[dict[str, Any]], str]:
    """拉取港股近 5 年累计利润表与现金流量表（优先使用 global-stock-data Layer 4.1 接口，单位：亿元）。"""
    inc_rows = _em_get("RPT_HKF10_FN_INCOME", f'(SECUCODE="{secucode}")', columns="ALL")
    if not inc_rows:
        inc_rows = _em_get("RPT_HKF10_FN_INCOME_PC", f'(SECUCODE="{secucode}")', columns="ALL")
    cf_rows = _em_get("RPT_HKSK_FN_CASHFLOW", f'(SECUCODE="{secucode}")', columns="ALL")
    if not cf_rows:
        cf_rows = _em_get("RPT_HKF10_FN_CASHFLOW_PC", f'(SECUCODE="{secucode}")', columns="ALL")
    if not inc_rows:
        raise ValueError(f"未查询到 {secucode} 的港股财报数据")

    currency = str(inc_rows[0].get("CURRENCY") or "人民币")
    inc_by_date: dict[str, dict[str, float]] = {}
    meta_by_date: dict[str, str] = {}
    for r in inc_rows:
        d = str(r.get("REPORT_DATE") or "")[:10]
        item = str(r.get("ITEM_NAME") or r.get("STD_ITEM_NAME") or "").strip()
        amt = _to_yi(r.get("AMOUNT"))
        if not d or not item or amt is None:
            continue
        inc_by_date.setdefault(d, {})[item] = amt
        if r.get("DATE_TYPE_CODE"):
            meta_by_date[d] = str(r["DATE_TYPE_CODE"])

    cf_by_date: dict[str, dict[str, float]] = {}
    for r in cf_rows:
        d = str(r.get("REPORT_DATE") or "")[:10]
        item = str(r.get("ITEM_NAME") or r.get("STD_ITEM_NAME") or "").strip()
        amt = _to_yi(r.get("AMOUNT"))
        if not d or not item or amt is None:
            continue
        cf_by_date.setdefault(d, {})[item] = amt

    periods: list[dict[str, Any]] = []
    for d in sorted(inc_by_date.keys()):
        im = inc_by_date[d]
        cm = cf_by_date.get(d, {})
        revenue = _pick_first(im, ("营业额", "营运收入", "营业收入", "总营业收入"))
        gross_profit = _pick_first(im, ("毛利",))
        cost_raw = _pick_first(im, ("销售成本", "营业成本", "直接经营成本"))
        cost_of_revenue = abs(cost_raw) if cost_raw is not None else None
        # 部分港股（如腾讯）东财将主营收入拆为「营业额」+「其他营业收入」，若两者之和与「销售成本+毛利」吻合则合并为总营收
        other_rev = _pick_first(im, ("其他营业收入",))
        if (
            revenue is not None
            and other_rev is not None
            and other_rev > 0
            and cost_of_revenue is not None
            and gross_profit is not None
            and abs((revenue + other_rev) - (cost_of_revenue + gross_profit)) <= 0.5
            and abs(revenue - (cost_of_revenue + gross_profit)) > 0.5
        ):
            revenue = revenue + other_rev
        if gross_profit is None and revenue is not None and cost_of_revenue is not None:
            gross_profit = revenue - cost_of_revenue
        if cost_of_revenue is None and revenue is not None and gross_profit is not None:
            cost_of_revenue = revenue - gross_profit

        rd = _pick_first(im, ("研发费用", "研发开支", "研究及开发开支"))
        sales = _pick_first(im, ("销售及分销费用", "销售费用", "销售及市场推广开支", "分销及销售开支"))
        admin = _pick_first(im, ("行政开支", "一般及行政开支", "管理费用"))
        # 费用统一取正值（港股报表偶尔用负号列示费用）
        rd = abs(rd) if rd is not None else None
        sales = abs(sales) if sales is not None else None
        admin = abs(admin) if admin is not None else None

        fv_reval = _pick_first(
            im,
            (
                "重估盈余",
                "公允价值变动",
                "投资物业公允价值变动",
                "按公允价值计入损益之投资公允价值变动",
            ),
        )
        fv_int = _pick_first(im, ("利息收入", "利息及投资收益"))
        fv_inv = _pick_first(im, ("投资收益", "权益性投资损益"))
        fv_parts = [x for x in (fv_reval, fv_int, fv_inv) if x is not None]
        fv = sum(fv_parts) if fv_parts else None
        op_profit = _pick_first(im, ("经营溢利", "营运溢利", "营业利润"))
        ebt = _pick_first(im, ("除税前溢利", "持续经营业务税前利润", "税前利润"))
        interest_exp = _pick_first(im, ("融资成本", "利息支出", "财务费用"))
        interest_exp = abs(interest_exp) if interest_exp is not None else None
        da = _pick_first(cm, ("加:折旧及摊销", "折旧及摊销"))
        da = abs(da) if da is not None else None
        net_profit = _pick_first(im, ("除税后溢利", "持续经营业务税后利润", "期内溢利", "本年溢利", "净利润", "股东应占溢利"))
        parent_net_profit = _pick_first(
            im,
            ("股东应占溢利", "母公司拥有人应占溢利", "本公司权益持有人应占溢利", "归属于母公司股东净利润"),
        )
        minority_interest = _pick_first(im, ("少数股东损益", "非控股权益应占溢利", "其他股东利益"))
        income_tax = _pick_first(im, ("税项", "所得税", "所得税费用", "所得税开支"))
        if income_tax is not None and ebt is not None and net_profit is not None:
            if abs((ebt - income_tax) - net_profit) > abs((ebt + income_tax) - net_profit):
                income_tax = -income_tax
        adj_net_profit = _pick_first(im, ("经调整净利润", "非国际财务报告准则经调整净利润"))

        ocf = _pick_first(cm, ("经营业务现金净额", "经营活动产生的现金流量净额"))
        capex_raw = _pick_first(
            cm,
            ("购建固定资产", "添置物业、厂房及设备", "购买固定资产", "资本开支"),
        )
        capex = abs(capex_raw) if capex_raw is not None else None

        periods.append(
            {
                "report_date": d,
                "date_type_code": meta_by_date.get(d, ""),
                "revenue": revenue,
                "cost_of_revenue": cost_of_revenue,
                "gross_profit": gross_profit,
                "rd_expense": rd,
                "sales_expense": sales,
                "admin_expense": admin,
                "fair_value_change": fv,
                "operating_profit": op_profit,
                "ebt": ebt,
                "income_tax": income_tax,
                "interest_expense": interest_exp,
                "da": da,
                "adjusted_net_profit": adj_net_profit,
                "net_profit": net_profit,
                "parent_net_profit": parent_net_profit,
                "minority_interest": minority_interest,
                "operating_cash_flow": ocf,
                "capex": capex,
            }
        )
    return periods, currency


def _hk_fiscal_meta(report_date: str, dt_code: str) -> tuple[str, str, str] | None:
    """识别非自然年财年（如阿里巴巴 4/1–次年3/31），返回 (fiscal_q, fiscal_cum_short, fy_end_desc)。
    自然年财年（12-31 结账）返回 None。
    """
    code = str(dt_code or "").strip()
    if code not in ("001", "002", "003", "004"):
        return None
    mmdd = report_date[5:10]
    if (
        (code == "001" and mmdd == "12-31")
        or (code == "002" and mmdd == "06-30")
        or (code == "003" and mmdd == "03-31")
        or (code == "004" and mmdd == "09-30")
    ):
        return None
    year = int(report_date[:4])
    month = int(report_date[5:7])
    rem_map = {"003": 9, "002": 6, "004": 3, "001": 0}
    fq_map = {"003": 1, "002": 2, "004": 3, "001": 4}
    cum_name_map = {"003": "一季报·3M", "002": "中报·6M", "004": "三季报·9M", "001": "年报·12M"}
    rem = rem_map[code]
    end_total = (month - 1) + rem
    fy = year + end_total // 12
    fy_end_m = (end_total % 12) + 1
    fy_start_m = (fy_end_m % 12) + 1
    fy2 = str(fy)[-2:]
    fiscal_q = f"FY{fy2}Q{fq_map[code]}"
    fiscal_cum = f"FY{fy2}{cum_name_map[code]}"
    fy_desc = f"{fy_start_m}月–次年{fy_end_m}月末"
    return fiscal_q, fiscal_cum, fy_desc


def _us_fiscal_meta(report_date: str, rep_str: str, rep_type: str = "") -> tuple[str, str, str] | None:
    """对比美股报表财年季度（如 Apple 2026/Q4 对应 2026-09-26）与自然年季度，非自然年时返回财年标注。"""
    m_rep = re.match(r"^(\d{4})/Q([1-4])$", str(rep_str or "").strip())
    if not m_rep:
        return None
    fy, fq = int(m_rep.group(1)), int(m_rep.group(2))
    cy, cq, _, _ = _report_quarter_info(report_date)
    if (fy, fq) == (cy, cq):
        return None
    month = int(report_date[5:7])
    rem = (4 - fq) * 3
    fy_end_m = ((month - 1 + rem) % 12) + 1
    fy_start_m = (fy_end_m % 12) + 1
    fy2 = str(fy)[-2:]
    fiscal_q = f"FY{fy2}Q{fq}"
    cum_map = {1: "一季报·3M", 2: "中报·6M", 3: "三季报·9M", 4: "年报·12M"}
    fiscal_cum = f"FY{fy2}{cum_map[fq]}"
    fy_desc = f"{fy_start_m}月–次年{fy_end_m}月末"
    return fiscal_q, fiscal_cum, fy_desc


def _fetch_us_periods(secucode: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """基于 global-stock-data Layer 4.1 东财美股三表（RPT_USF10_FN_INCOME + RPT_USSK_FN_CASHFLOW）拉取美股单季与累计财报（单位：亿原币）。"""
    inc_rows = _em_get("RPT_USF10_FN_INCOME", f'(SECUCODE="{secucode}")', columns="ALL", page_size=500)
    cf_rows = _em_get("RPT_USSK_FN_CASHFLOW", f'(SECUCODE="{secucode}")', columns="ALL", page_size=500)
    if not inc_rows:
        raise ValueError(f"未查询到 {secucode} 的美股财报数据")

    currency = str(inc_rows[0].get("CURRENCY") or "美元")
    # 按 (report_date, is_single_quarter) 分组
    inc_groups: dict[tuple[str, bool], dict[str, Any]] = {}
    for r in inc_rows:
        d = str(r.get("REPORT_DATE") or "")[:10]
        item = str(r.get("ITEM_NAME") or r.get("STD_ITEM_NAME") or "").strip()
        amt = _to_yi(r.get("AMOUNT"))
        if not d or not item or amt is None:
            continue
        rep_type = str(r.get("REPORT_TYPE") or "")
        dt_code = str(r.get("DATE_TYPE_CODE") or "")
        is_sq = rep_type == "单季报" or dt_code in ("003", "006", "007", "008")
        key = (d, is_sq)
        grp = inc_groups.setdefault(
            key,
            {"items": {}, "report": str(r.get("REPORT") or ""), "report_type": rep_type, "date_type_code": dt_code},
        )
        grp["items"][item] = amt

    cf_groups: dict[tuple[str, bool], dict[str, float]] = {}
    for r in cf_rows:
        d = str(r.get("REPORT_DATE") or "")[:10]
        item = str(r.get("ITEM_NAME") or r.get("STD_ITEM_NAME") or "").strip()
        amt = _to_yi(r.get("AMOUNT"))
        if not d or not item or amt is None:
            continue
        rep_type = str(r.get("REPORT_TYPE") or "")
        dt_code = str(r.get("DATE_TYPE_CODE") or "")
        is_sq = rep_type == "单季报" or dt_code in ("003", "006", "007", "008")
        cf_groups.setdefault((d, is_sq), {})[item] = amt

    def _build_raw(im: dict[str, float], cm: dict[str, float]) -> dict[str, float | None]:
        revenue = _pick_first(im, ("营业收入", "主营收入", "营业额"))
        gross_profit = _pick_first(im, ("毛利",))
        cost_raw = _pick_first(im, ("营业成本", "主营成本", "销售成本"))
        cost_of_revenue = abs(cost_raw) if cost_raw is not None else None
        if gross_profit is None and revenue is not None and cost_of_revenue is not None:
            gross_profit = revenue - cost_of_revenue
        if cost_of_revenue is None and revenue is not None and gross_profit is not None:
            cost_of_revenue = revenue - gross_profit
        rd = _pick_first(im, ("研发费用", "研究及开发费用"))
        sales = _pick_first(im, ("营销费用", "销售费用", "销售及市场推广费用"))
        admin = _pick_first(im, ("管理费用", "一般及行政费用", "行政费用"))
        rd = abs(rd) if rd is not None else None
        sales = abs(sales) if sales is not None else None
        admin = abs(admin) if admin is not None else None
        fv_reval = _pick_first(im, ("公允价值变动", "公允价值变动损益"))
        fv_int = _pick_first(im, ("利息收入", "利息及投资收益"))
        fv_inv = _pick_first(im, ("投资收益", "权益性投资损益"))
        fv_parts = [x for x in (fv_reval, fv_int, fv_inv) if x is not None]
        if fv_parts:
            fv = sum(fv_parts)
        else:
            # 苹果、英伟达等将利息及投资收益合并列报在「其他收入(支出)」
            fv = _pick_first(im, ("其他收入(支出)",))
        op_profit = _pick_first(im, ("营业利润", "经营利润", "经营溢利"))
        ebt = _pick_first(im, ("持续经营税前利润", "税前利润", "除税前溢利"))
        interest_exp = _pick_first(im, ("利息支出", "融资成本"))
        interest_exp = abs(interest_exp) if interest_exp is not None else None
        da = _pick_first(cm, ("折旧及摊销", "加:折旧及摊销"))
        da = abs(da) if da is not None else None
        net_profit = _pick_first(im, ("净利润", "持续经营净利润", "归属于母公司股东净利润", "归属于普通股股东净利润"))
        parent_net_profit = _pick_first(im, ("归属于母公司股东净利润", "归属于普通股股东净利润", "净利润"))
        minority_interest = _pick_first(im, ("少数股东损益",))
        income_tax = _pick_first(im, ("所得税", "所得税费用", "税项"))
        if income_tax is not None and ebt is not None and net_profit is not None:
            if abs((ebt - income_tax) - net_profit) > abs((ebt + income_tax) - net_profit):
                income_tax = -income_tax
        ocf = _pick_first(cm, ("经营活动产生的现金流量净额", "经营业务现金净额"))
        capex_raw = _pick_first(cm, ("购买固定资产", "购建固定资产", "购买物业、厂房及设备", "资本开支"))
        capex = abs(capex_raw) if capex_raw is not None else None
        return {
            "revenue": revenue,
            "cost_of_revenue": cost_of_revenue,
            "gross_profit": gross_profit,
            "rd_expense": rd,
            "sales_expense": sales,
            "admin_expense": admin,
            "fair_value_change": fv,
            "operating_profit": op_profit,
            "ebt": ebt,
            "income_tax": income_tax,
            "interest_expense": interest_exp,
            "da": da,
            "adjusted_net_profit": None,
            "net_profit": net_profit,
            "parent_net_profit": parent_net_profit,
            "minority_interest": minority_interest,
            "operating_cash_flow": ocf,
            "capex": capex,
        }

    quarters: list[dict[str, Any]] = []
    cumulatives: list[dict[str, Any]] = []
    seen_q: set[str] = set()
    for (d, is_sq), grp in sorted(inc_groups.items()):
        raw = _build_raw(grp["items"], cf_groups.get((d, is_sq), {}))
        if raw.get("revenue") is None:
            continue
        rep = grp.get("report") or ""
        rep_type = grp.get("report_type") or "累计季报"
        # 统一以自然年季度（report_date）为基准，若为非自然年财年（如 Apple/Alibaba/NVDA）额外附注财年标签
        y, q, _, q_lbl = _report_quarter_info(d)
        fmeta = _us_fiscal_meta(d, rep, rep_type)
        fiscal_q = fmeta[0] if fmeta else ""
        fiscal_cum = fmeta[1] if fmeta else ""
        fy_desc = fmeta[2] if fmeta else ""
        if is_sq:
            pid = f"{y}Q{q}"
            if pid in seen_q:
                continue
            seen_q.add(pid)
            quarters.append(
                {
                    "id": pid,
                    "year": y,
                    "quarter": q,
                    "report_date": d,
                    "label": f"{pid}（{fiscal_q}）" if fiscal_q else pid,
                    "cal_label": pid,
                    "fiscal_label": fiscal_q,
                    "fy_desc": fy_desc,
                    "cum_label": f"{d}（单季报）",
                    "split_ok": True,
                    "metrics": _derive_metrics(raw),
                }
            )
        else:
            cum_lbl = f"{y}Q{q}止（{fiscal_cum}）" if fiscal_cum else f"{d}（{rep_type}）"
            cumulatives.append(
                {
                    "id": d,
                    "year": y,
                    "quarter": q,
                    "report_date": d,
                    "label": cum_lbl,
                    "cal_label": f"{y}Q{q}",
                    "short_label": f"{y}Q{q}",
                    "fiscal_label": fiscal_cum,
                    "fy_desc": fy_desc,
                    "split_ok": True,
                    "metrics": _derive_metrics(raw),
                }
            )

    quarters.sort(key=lambda x: (x["year"], x["quarter"]))
    cumulatives.sort(key=lambda x: x["report_date"])
    return quarters, cumulatives, currency


def _fetch_a_share_cumulative_periods(secucode: str) -> tuple[list[dict[str, Any]], str]:
    """拉取 A 股近 5 年累计利润表与现金流量表并标准化为统一字段（单位：亿元）。"""
    inc_cols = (
        "REPORT_DATE,TOTAL_OPERATE_INCOME,OPERATE_INCOME,OPERATE_COST,"
        "RESEARCH_EXPENSE,SALE_EXPENSE,MANAGE_EXPENSE,FAIRVALUE_CHANGE_INCOME,INVEST_INCOME,"
        "OPERATE_PROFIT,TOTAL_PROFIT,INCOME_TAX,FE_INTEREST_EXPENSE,NETPROFIT,PARENT_NETPROFIT,MINORITY_INTEREST,DEDUCT_PARENT_NETPROFIT"
    )
    cf_cols = "REPORT_DATE,NETCASH_OPERATE,CONSTRUCT_LONG_ASSET"
    inc_rows = _em_get("RPT_F10_FINANCE_GINCOME", f'(SECUCODE="{secucode}")', columns=inc_cols, page_size=40)
    cf_rows = _em_get("RPT_F10_FINANCE_GCASHFLOW", f'(SECUCODE="{secucode}")', columns=cf_cols, page_size=40)
    if not inc_rows:
        raise ValueError(f"未查询到 {secucode} 的 A 股财报数据")

    cf_by_date = {str(r.get("REPORT_DATE") or "")[:10]: r for r in cf_rows if r.get("REPORT_DATE")}
    seen: set[str] = set()
    periods: list[dict[str, Any]] = []
    for r in sorted(inc_rows, key=lambda x: str(x.get("REPORT_DATE") or "")):
        d = str(r.get("REPORT_DATE") or "")[:10]
        if not d or d in seen:
            continue
        seen.add(d)
        cf = cf_by_date.get(d, {})
        revenue = _to_yi(r.get("TOTAL_OPERATE_INCOME")) or _to_yi(r.get("OPERATE_INCOME"))
        cost = _to_yi(r.get("OPERATE_COST"))
        gross_profit = (revenue - cost) if (revenue is not None and cost is not None) else None
        rd = _to_yi(r.get("RESEARCH_EXPENSE"))
        sales = _to_yi(r.get("SALE_EXPENSE"))
        admin = _to_yi(r.get("MANAGE_EXPENSE"))
        fv_reval = _to_yi(r.get("FAIRVALUE_CHANGE_INCOME"))
        fv_inv = _to_yi(r.get("INVEST_INCOME"))
        fv_parts = [x for x in (fv_reval, fv_inv) if x is not None]
        fv = sum(fv_parts) if fv_parts else None
        op_profit = _to_yi(r.get("OPERATE_PROFIT"))
        ebt = _to_yi(r.get("TOTAL_PROFIT"))
        income_tax = _to_yi(r.get("INCOME_TAX"))
        int_raw = _to_yi(r.get("FE_INTEREST_EXPENSE"))
        interest_exp = abs(int_raw) if int_raw is not None else None
        net_profit = _to_yi(r.get("NETPROFIT"))
        parent_net_profit = _to_yi(r.get("PARENT_NETPROFIT"))
        minority_interest = _to_yi(r.get("MINORITY_INTEREST"))
        adj_np = _to_yi(r.get("DEDUCT_PARENT_NETPROFIT"))
        ocf = _to_yi(cf.get("NETCASH_OPERATE"))
        capex_raw = _to_yi(cf.get("CONSTRUCT_LONG_ASSET"))
        capex = abs(capex_raw) if capex_raw is not None else None

        periods.append(
            {
                "report_date": d,
                "date_type_code": "",
                "revenue": revenue,
                "cost_of_revenue": cost,
                "gross_profit": gross_profit,
                "rd_expense": rd,
                "sales_expense": sales,
                "admin_expense": admin,
                "fair_value_change": fv,
                "operating_profit": op_profit,
                "ebt": ebt,
                "income_tax": income_tax,
                "interest_expense": interest_exp,
                "da": None,
                "adjusted_net_profit": adj_np,
                "net_profit": net_profit,
                "parent_net_profit": parent_net_profit,
                "minority_interest": minority_interest,
                "operating_cash_flow": ocf,
                "capex": capex,
            }
        )
    return periods, "人民币"


def _report_quarter_info(report_date: str) -> tuple[int, int, str, str]:
    """根据报告期日期返回 (year, quarter[1..4], 累计标签, 单季标签)。"""
    year = int(report_date[:4])
    mmdd = report_date[5:10]
    if mmdd == "03-31":
        return year, 1, f"{year}Q1（一季报）", f"{year}Q1"
    if mmdd == "06-30":
        return year, 2, f"{year}H1（中报）", f"{year}Q2"
    if mmdd == "09-30":
        return year, 3, f"{year}9M（三季报）", f"{year}Q3"
    if mmdd == "12-31":
        return year, 4, f"{year}FY（年报）", f"{year}Q4"
    # 非标准季末日期（如英伟达 10-25 / 01-25、苹果 09-26 等 52/53 周财年）：
    # 按投研通行的单季中点归属法（report_date − 45 天，即覆盖 ≥2 个自然月的季度）对齐自然年季度
    try:
        mid = datetime.strptime(report_date[:10], "%Y-%m-%d") - timedelta(days=45)
        cy = mid.year
        cq = (mid.month - 1) // 3 + 1
        return cy, cq, f"{report_date}（财报）", f"{cy}Q{cq}"
    except ValueError:
        month = int(report_date[5:7])
        q = (month - 1) // 3 + 1
        return year, q, f"{report_date}（财报）", f"{year}Q{q}"


def _derive_metrics(raw: dict[str, Any]) -> dict[str, float | None]:
    """计算全部 16 项指标（含期间费用、核心利润、核心利润率、毛利率、自由现金流）。"""
    rev = raw.get("revenue")
    gp = raw.get("gross_profit")
    rd = raw.get("rd_expense")
    sales = raw.get("sales_expense")
    admin = raw.get("admin_expense")

    # 期间费用 = 研发 + 销售 + 一般行政（至少有一项且缺失项不强行补零，全部缺失则为 None）
    exp_parts = [x for x in (rd, sales, admin) if x is not None]
    opex = sum(exp_parts) if exp_parts else None

    gross_margin = (gp / rev * 100.0) if (gp is not None and rev is not None and rev != 0) else None
    core_profit = (gp - opex) if (gp is not None and opex is not None) else None
    core_profit_margin = (
        (core_profit / rev * 100.0)
        if (core_profit is not None and rev is not None and rev != 0)
        else None
    )

    ocf = raw.get("operating_cash_flow")
    capex = raw.get("capex")
    fcf = (ocf - capex) if (ocf is not None and capex is not None) else None

    op_profit = raw.get("operating_profit")
    ebt = raw.get("ebt")
    interest_exp = raw.get("interest_expense")
    # 行业标准 EBIT（息税前利润）采用经营利润口径，剔除利息收入与非经营性投资收益/公允价值损益干扰；
    # 仅在经营利润缺失时回退至 EBT + |利息支出|
    if op_profit is not None:
        ebit = op_profit
    elif ebt is not None:
        ebit = ebt + (abs(interest_exp) if interest_exp is not None else 0.0)
    else:
        ebit = None
    ebit_margin = (ebit / rev * 100.0) if (ebit is not None and rev is not None and rev != 0) else None
    da = raw.get("da")
    ebitda = (ebit + abs(da)) if (ebit is not None and da is not None) else None

    cost = raw.get("cost_of_revenue")
    if cost is None and rev is not None and gp is not None:
        cost = rev - gp
    np_v = raw.get("net_profit")
    tax = raw.get("income_tax")
    if tax is None and ebt is not None and np_v is not None:
        tax = ebt - np_v
    parent_np = raw.get("parent_net_profit")
    minority = raw.get("minority_interest")
    if minority is None and np_v is not None and parent_np is not None:
        minority = np_v - parent_np
    elif parent_np is None and np_v is not None and minority is not None:
        parent_np = np_v - minority
    elif parent_np is None and np_v is not None:
        parent_np = np_v

    return {
        "revenue": _round2(rev),
        "cost_of_revenue": _round2(cost),
        "gross_profit": _round2(gp),
        "gross_margin": _round2(gross_margin),
        "opex": _round2(opex),
        "rd_expense": _round2(rd),
        "sales_expense": _round2(sales),
        "admin_expense": _round2(admin),
        "fair_value_change": _round2(raw.get("fair_value_change")),
        "operating_profit": _round2(op_profit),
        "ebt": _round2(ebt),
        "income_tax": _round2(tax),
        "ebit": _round2(ebit),
        "ebit_margin": _round2(ebit_margin),
        "adjusted_ebit": _round2(raw.get("adjusted_ebit")),
        "ebitda": _round2(ebitda),
        "core_profit": _round2(core_profit),
        "core_profit_margin": _round2(core_profit_margin),
        "adjusted_net_profit": _round2(raw.get("adjusted_net_profit")),
        "net_profit": _round2(np_v),
        "parent_net_profit": _round2(parent_np),
        "minority_interest": _round2(minority),
        "operating_cash_flow": _round2(ocf),
        "capex": _round2(capex),
        "free_cash_flow": _round2(fcf),
    }


def _build_single_quarters(cum_periods: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """将累计报告期（1-3M / 1-6M / 1-9M / 1-12M）精确拆分为单季数据（Q1/Q2/Q3/Q4）。"""
    by_yq: dict[tuple[int, int], dict[str, Any]] = {}
    for p in cum_periods:
        y, q, _, _ = _report_quarter_info(p["report_date"])
        by_yq[(y, q)] = p

    flow_fields = (
        "revenue",
        "cost_of_revenue",
        "gross_profit",
        "rd_expense",
        "sales_expense",
        "admin_expense",
        "fair_value_change",
        "operating_profit",
        "ebt",
        "income_tax",
        "interest_expense",
        "da",
        "adjusted_net_profit",
        "net_profit",
        "parent_net_profit",
        "minority_interest",
        "operating_cash_flow",
        "capex",
    )

    quarters: list[dict[str, Any]] = []
    for (y, q), cur in sorted(by_yq.items()):
        _, _, cum_label, q_label = _report_quarter_info(cur["report_date"])
        dt_code = str(cur.get("date_type_code") or "").strip()
        # 东财 DATE_TYPE_CODE: 003=财年一季报(3M), 002=中报(6M), 004=三季报(9M), 001=年报(12M)
        # 兼容非自然年财年（如阿里巴巴 3 月 31 日财年结账：06-30=003 直接取单季，03-31=001 减上年 12-31）
        is_fiscal_q1 = (dt_code == "003") if dt_code in ("001", "002", "003", "004") else (q == 1)
        if is_fiscal_q1:
            single_raw = {k: cur.get(k) for k in flow_fields}
            split_ok = True
        else:
            prev_y, prev_q = (y - 1, 4) if q == 1 else (y, q - 1)
            prev_cum = by_yq.get((prev_y, prev_q))
            if prev_cum is None:
                # 缺失前一期累计（如仅披露中报/年报的港股），单季无法精确拆分
                single_raw = {k: None for k in flow_fields}
                split_ok = False
            else:
                single_raw = {}
                for k in flow_fields:
                    cv = cur.get(k)
                    pv = prev_cum.get(k)
                    single_raw[k] = (cv - pv) if (cv is not None and pv is not None) else None
                split_ok = True

        fmeta = _hk_fiscal_meta(cur["report_date"], dt_code)
        fiscal_q = fmeta[0] if fmeta else ""
        fy_desc = fmeta[2] if fmeta else ""
        quarters.append(
            {
                "id": f"{y}Q{q}",
                "year": y,
                "quarter": q,
                "report_date": cur["report_date"],
                "label": f"{q_label}（{fiscal_q}）" if fiscal_q else q_label,
                "cal_label": q_label,
                "fiscal_label": fiscal_q,
                "fy_desc": fy_desc,
                "cum_label": cum_label,
                "split_ok": split_ok,
                "metrics": _derive_metrics(single_raw),
            }
        )
    return quarters


def _build_cumulative_list(cum_periods: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for p in sorted(cum_periods, key=lambda x: x["report_date"]):
        y, q, cum_label, q_label = _report_quarter_info(p["report_date"])
        dt_code = str(p.get("date_type_code") or "").strip()
        fmeta = _hk_fiscal_meta(p["report_date"], dt_code)
        fiscal_cum = fmeta[1] if fmeta else ""
        fy_desc = fmeta[2] if fmeta else ""
        if fiscal_cum:
            cum_label = f"{q_label}止（{fiscal_cum}）"
        out.append(
            {
                "id": p["report_date"],
                "year": y,
                "quarter": q,
                "report_date": p["report_date"],
                "label": cum_label,
                "cal_label": q_label,
                "short_label": q_label,
                "fiscal_label": fiscal_cum,
                "fy_desc": fy_desc,
                "split_ok": True,
                "metrics": _derive_metrics(p),
            }
        )
    return out


def _calc_change(cur: float | None, base: float | None, is_ratio: bool) -> dict[str, Any]:
    """计算同比或环比变化；率类指标给出百分点（pct），金额类指标给出百分比（%）。"""
    if cur is None or base is None:
        return {"value": None, "display": "N/A", "unit": "pct" if is_ratio else "%"}
    if is_ratio:
        diff = round(cur - base, 2)
        return {"value": diff, "display": f"{diff:+.2f} pct", "unit": "pct"}
    if abs(base) < 1e-6:
        return {"value": None, "display": "N/A", "unit": "%"}
    pct = round((cur - base) / abs(base) * 100.0, 2)
    return {"value": pct, "display": f"{pct:+.2f}%", "unit": "%"}


def _build_analysis(
    period_label: str,
    cur_m: dict[str, float | None],
    yoy_label: str | None,
    yoy_m: dict[str, float | None] | None,
    qoq_label: str | None,
    qoq_m: dict[str, float | None] | None,
    table2: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """结合表格 2 的同比、环比数据变化，生成结构化业绩表现分析。"""
    t2 = {row["key"]: row for row in table2}
    notes: list[dict[str, str]] = []

    def _chg(key: str, kind: str) -> float | None:
        r = t2.get(key)
        return (r.get(kind) or {}).get("value") if r else None

    # 1. 营收规模与增长动能
    rev = cur_m.get("revenue")
    rev_yoy = _chg("revenue", "yoy_change")
    rev_qoq = _chg("revenue", "qoq_change")
    if rev is not None:
        parts = [f"{period_label}实现营业收入 {rev:.2f} 亿元"]
        if rev_yoy is not None:
            tone = "强劲增长" if rev_yoy >= 15 else ("稳健增长" if rev_yoy > 0 else "同比承压")
            parts.append(f"同比{yoy_label or '去年同期'} {rev_yoy:+.2f}%（{tone}）")
        if rev_qoq is not None:
            parts.append(f"环比{qoq_label or '上季'} {rev_qoq:+.2f}%")
        notes.append({"title": "营收增长表现", "detail": "，".join(parts) + "。"})

    # 2. 毛利率与核心利润质量
    gm = cur_m.get("gross_margin")
    cp = cur_m.get("core_profit")
    cpm = cur_m.get("core_profit_margin")
    gm_yoy = _chg("gross_margin", "yoy_change")
    cp_yoy = _chg("core_profit", "yoy_change")
    cpm_yoy = _chg("core_profit_margin", "yoy_change")
    if gm is not None or cp is not None:
        segs = []
        if gm is not None:
            s = f"毛利率 {gm:.2f}%"
            if gm_yoy is not None:
                s += f"（同比 {gm_yoy:+.2f} 个百分点）"
            segs.append(s)
        if cp is not None:
            s = f"核心利润（毛利−期间费用）{cp:.2f} 亿元"
            if cp_yoy is not None:
                s += f"（同比 {cp_yoy:+.2f}%）"
            if cpm is not None:
                s += f"，核心利润率 {cpm:.2f}%"
                if cpm_yoy is not None:
                    s += f"（同比 {cpm_yoy:+.2f} pct）"
            segs.append(s)
        notes.append({"title": "主业盈利与核心利润率", "detail": "；".join(segs) + "。"})

    # 3. 期间费用（经营开支）与控费效率
    opex = cur_m.get("opex")
    if opex is not None and rev:
        opex_ratio = opex / rev * 100.0
        opex_yoy = _chg("opex", "yoy_change")
        sub_parts = []
        for k, nm in (("rd_expense", "研发"), ("sales_expense", "销售"), ("admin_expense", "一般行政")):
            v = cur_m.get(k)
            if v is not None:
                yv = _chg(k, "yoy_change")
                sub_parts.append(
                    f"{nm} {v:.2f}亿（占营收 {v / rev * 100.0:.2f}%"
                    + (f"，同比 {yv:+.2f}%" if yv is not None else "")
                    + "）"
                )
        head = f"期间费用合计 {opex:.2f} 亿元，占营收 {opex_ratio:.2f}%"
        if opex_yoy is not None:
            head += f"（同比 {opex_yoy:+.2f}%）"
        notes.append({"title": "期间费用与投入结构", "detail": head + ("；拆分：" + "、".join(sub_parts) if sub_parts else "") + "。"})

    # 4. 经营利润、公允价值变动与净利润
    op = cur_m.get("operating_profit")
    fv = cur_m.get("fair_value_change")
    np_v = cur_m.get("net_profit")
    np_yoy = _chg("net_profit", "yoy_change")
    np_qoq = _chg("net_profit", "qoq_change")
    if op is not None or np_v is not None:
        segs = []
        if op is not None:
            segs.append(f"经营利润 {op:.2f} 亿元")
        if fv is not None:
            segs.append(f"公允价值变动 {fv:+.2f} 亿元（影响当期账面利润波动）")
        if np_v is not None:
            s = f"净利润 {np_v:.2f} 亿元"
            if np_yoy is not None:
                s += f"（同比 {np_yoy:+.2f}%"
                if np_qoq is not None:
                    s += f"，环比 {np_qoq:+.2f}%"
                s += "）"
            segs.append(s)
        notes.append({"title": "经营利润与账面净利润", "detail": "，".join(segs) + "。"})

    # 5. 现金流与自由现金流
    ocf = cur_m.get("operating_cash_flow")
    capex = cur_m.get("capex")
    fcf = cur_m.get("free_cash_flow")
    if ocf is not None or fcf is not None:
        segs = []
        if ocf is not None:
            segs.append(f"经营活动现金净额 {ocf:.2f} 亿元")
        if capex is not None:
            segs.append(f"资本开支 {capex:.2f} 亿元")
        if fcf is not None:
            segs.append(f"自由现金流 {fcf:.2f} 亿元")
        else:
            segs.append("本期财报未单独披露资本开支明细，自由现金流标注 N/A（可切换中报/年报或累计视图查看）")
        notes.append({"title": "现金流与自由现金流", "detail": "，".join(segs) + "。"})

    return notes


def _fetch_a_share_segments(secucode: str) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """拉取 A 股分业务（产品）与分地区主营构成（单位：亿元）。"""
    try:
        rows = _em_get(
            "RPT_F10_FN_MAINOP",
            f'(SECUCODE="{secucode}")',
            columns="REPORT_DATE,MAINOP_TYPE,ITEM_NAME,MAIN_BUSINESS_INCOME,MBI_RATIO,MAIN_BUSINESS_RPOFIT,GROSS_RPOFIT_RATIO",
            page_size=300,
        )
    except Exception:
        return {}, {}

    seg_prod: dict[str, list[dict[str, Any]]] = {}
    seg_ind: dict[str, list[dict[str, Any]]] = {}
    reg_by_date: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        d = str(r.get("REPORT_DATE") or "")[:10]
        mtype = str(r.get("MAINOP_TYPE") or "")
        item = str(r.get("ITEM_NAME") or "").strip()
        inc = _to_yi(r.get("MAIN_BUSINESS_INCOME"))
        if not d or not item or inc is None:
            continue
        rec = {
            "item": item,
            "revenue": _round2(inc),
            "pct_of_revenue": _round2(_num(r.get("MBI_RATIO")) * 100.0) if _num(r.get("MBI_RATIO")) is not None else None,
            "gross_profit": _round2(_to_yi(r.get("MAIN_BUSINESS_RPOFIT"))),
            "gross_margin": _round2(_num(r.get("GROSS_RPOFIT_RATIO")) * 100.0) if _num(r.get("GROSS_RPOFIT_RATIO")) is not None else None,
        }
        if mtype == "2":
            seg_prod.setdefault(d, []).append(rec)
        elif mtype == "1":
            seg_ind.setdefault(d, []).append(rec)
        elif mtype == "3":
            reg_by_date.setdefault(d, []).append(rec)
    seg_by_date: dict[str, list[dict[str, Any]]] = {}
    for d in sorted(set(seg_prod.keys()) | set(seg_ind.keys())):
        prod_pos = [x for x in seg_prod.get(d, []) if (x.get("revenue") or 0) > 0]
        if len(prod_pos) >= 2:
            seg_by_date[d] = seg_prod[d]
        elif seg_ind.get(d):
            seg_by_date[d] = seg_ind[d]
        elif seg_prod.get(d):
            seg_by_date[d] = seg_prod[d]
    return seg_by_date, reg_by_date


def _short_quarter_code(year: int, quarter: int) -> str:
    return f"{quarter}Q{str(year)[-2:]}"


def _build_wrapup_sections(
    all_series: list[dict[str, Any]],
    recent_periods: list[dict[str, Any]],
    selected: dict[str, Any],
    yoy_period: dict[str, Any] | None,
    qoq_period: dict[str, Any] | None,
    mode: str,
    seg_by_date: dict[str, list[dict[str, Any]]],
    reg_by_date: dict[str, list[dict[str, Any]]],
    market: str = "HK",
    adj_ebit_kind: str = "non_ifrs_op",
) -> dict[str, Any]:
    """构建海豚投研（Dolphin Research）风格的横向多季度 Earnings Wrapup 数据结构。"""
    by_yq = {(p["year"], p["quarter"]): p for p in all_series}

    columns = []
    for p in recent_periods:
        short_lbl = _short_quarter_code(p["year"], p["quarter"]) if mode == "quarterly" else p["label"].split("（")[0]
        columns.append(
            {
                "id": p["id"],
                "label": short_lbl,
                "fiscal_label": p.get("fiscal_label") or "",
                "full_label": p["label"],
                "report_date": p["report_date"],
                "is_current": p["id"] == selected["id"],
                "is_yoy": bool(yoy_period and p["id"] == yoy_period["id"]),
            }
        )

    def _yoy_pct(p: dict[str, Any], key: str, is_ratio: bool = False) -> float | None:
        cur = p["metrics"].get(key)
        prev = by_yq.get((p["year"] - 1, p["quarter"]))
        base = prev["metrics"].get(key) if prev else None
        if cur is None or base is None:
            return None
        if is_ratio:
            return round(cur - base, 1)
        if abs(base) < 1e-6:
            return None
        return round((cur - base) / abs(base) * 100.0, 1)

    def _pct_rev(p: dict[str, Any], key: str) -> float | None:
        v = p["metrics"].get(key)
        rev = p["metrics"].get("revenue")
        if v is None or rev is None or abs(rev) < 1e-6:
            return None
        return round(v / rev * 100.0, 1)

    def _make_metric_row(
        label: str,
        key: str,
        *,
        is_ratio: bool = False,
        bold: bool = True,
        sub_type: str | None = None,
    ) -> dict[str, Any]:
        vals = []
        for p in recent_periods:
            v = p["metrics"].get(key)
            vals.append(_round2(v) if v is not None else None)
        cur_v = selected["metrics"].get(key)
        yoy_v = yoy_period["metrics"].get(key) if yoy_period else None
        qoq_v = qoq_period["metrics"].get(key) if qoq_period else None
        return {
            "label": label,
            "kind": "ratio" if is_ratio else "amount",
            "bold": bold,
            "sub": False,
            "values": vals,
            "yoy_summary": _calc_change(cur_v, yoy_v, is_ratio),
            "qoq_summary": _calc_change(cur_v, qoq_v, is_ratio),
        }

    def _make_sub_row(label: str, calc_fn, *, unit: str = "%") -> dict[str, Any]:
        vals = [calc_fn(p) for p in recent_periods]
        return {
            "label": label,
            "kind": "sub_pct",
            "unit": unit,
            "bold": False,
            "sub": True,
            "values": vals,
            "yoy_summary": None,
            "qoq_summary": None,
        }

    adj_ni_lbl = (
        "扣非归母净利润 (Recurring NI)"
        if market == "A"
        else ("经调整净利润 (Non-GAAP Net Income)" if market == "US" else "经调整净利润 (Adjusted NI)")
    )
    if market == "US":
        adj_ebit_lbl = "经调整经营利润 (Non-GAAP OI)"
    elif adj_ebit_kind == "ebita":
        adj_ebit_lbl = "经调整经营利润 (Adjusted EBITA)"
    else:
        adj_ebit_lbl = "经调整经营利润 (Non-IFRS OP)"

    has_adj_ebit = any(p["metrics"].get("adjusted_ebit") is not None for p in recent_periods)

    overview_rows = [
        _make_metric_row("营业总收入 (Total Revenue)", "revenue", bold=True),
        _make_sub_row("yoy", lambda p: _yoy_pct(p, "revenue")),
        _make_metric_row("毛利 (Gross Profit)", "gross_profit", bold=False),
        _make_sub_row("毛利率 (Gross Margin%)", lambda p: p["metrics"].get("gross_margin")),
        _make_metric_row("期间费用 (Operating Expenses)", "opex", bold=True),
        _make_sub_row("占营收比 (% of revenue)", lambda p: _pct_rev(p, "opex")),
        _make_metric_row("销售费用 (Selling & Marketing)", "sales_expense", bold=False),
        _make_sub_row("占营收比 (% of revenue)", lambda p: _pct_rev(p, "sales_expense")),
        _make_metric_row("一般行政费用 (Administrative)", "admin_expense", bold=False),
        _make_sub_row("占营收比 (% of revenue)", lambda p: _pct_rev(p, "admin_expense")),
        _make_metric_row("研发费用 (R&D Expenses)", "rd_expense", bold=False),
        _make_sub_row("占营收比 (% of revenue)", lambda p: _pct_rev(p, "rd_expense")),
        _make_metric_row("公允价值变动(Fair Value & Inv)", "fair_value_change", bold=False),
        _make_sub_row("占营收比 (% of revenue)", lambda p: _pct_rev(p, "fair_value_change")),
        _make_metric_row("经营利润 (Operating Profit)", "operating_profit", bold=True),
        _make_sub_row("yoy", lambda p: _yoy_pct(p, "operating_profit")),
        _make_sub_row("经营利润率 (Operating Margin%)", lambda p: p["metrics"].get("ebit_margin")),
    ]
    if market != "A" and has_adj_ebit:
        overview_rows.extend(
            [
                _make_metric_row(adj_ebit_lbl, "adjusted_ebit", bold=True),
                _make_sub_row("yoy", lambda p: _yoy_pct(p, "adjusted_ebit")),
                _make_sub_row("经调整经营利润率 (% of revenue)", lambda p: _pct_rev(p, "adjusted_ebit")),
            ]
        )
    overview_rows.extend(
        [
            _make_metric_row("核心经营利润 (Core Profit)", "core_profit", bold=True),
            _make_sub_row("yoy", lambda p: _yoy_pct(p, "core_profit")),
            _make_sub_row("核心利润率 (Core Margin%)", lambda p: p["metrics"].get("core_profit_margin")),
            _make_metric_row("净利润 (Net Income)", "net_profit", bold=True),
            _make_sub_row("yoy", lambda p: _yoy_pct(p, "net_profit")),
            _make_sub_row("净利率 (Net Margin%)", lambda p: _pct_rev(p, "net_profit")),
            _make_metric_row(adj_ni_lbl, "adjusted_net_profit", bold=True),
            _make_sub_row("yoy", lambda p: _yoy_pct(p, "adjusted_net_profit")),
        ]
    )

    cashflow_rows = [
        _make_metric_row("经营现金流净额 (Operating CF)", "operating_cash_flow", bold=True),
        _make_sub_row("yoy", lambda p: _yoy_pct(p, "operating_cash_flow")),
        _make_sub_row("占营收比 (% of revenue)", lambda p: _pct_rev(p, "operating_cash_flow")),
        _make_metric_row("资本开支 (CapEx)", "capex", bold=False),
        _make_sub_row("占营收比 (% of revenue)", lambda p: _pct_rev(p, "capex")),
        _make_metric_row("自由现金流 (Free Cash Flow)", "free_cash_flow", bold=True),
        _make_sub_row("占营收比 (% of revenue)", lambda p: _pct_rev(p, "free_cash_flow")),
    ]

    def _prune_empty_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """过滤整行全部为 None（无任何季度数据）的主行及其下属子行（yoy / 占营收比 / 利润率）。"""
        pruned: list[dict[str, Any]] = []
        i = 0
        n = len(rows)
        while i < n:
            main_r = rows[i]
            j = i + 1
            while j < n and rows[j].get("sub"):
                j += 1
            if any(v is not None for v in (main_r.get("values") or [])):
                pruned.append(main_r)
                for sr in rows[i + 1 : j]:
                    if any(v is not None for v in (sr.get("values") or [])):
                        pruned.append(sr)
            i = j
        return pruned

    overview_rows = _prune_empty_rows(overview_rows)
    cashflow_rows = _prune_empty_rows(cashflow_rows)

    sections = []
    if overview_rows:
        sections.append({"group": "Overview", "group_cn": "财务总览", "rows": overview_rows})
    if cashflow_rows:
        sections.append({"group": "Cash Flow", "group_cn": "现金流", "rows": cashflow_rows})

    # 若存在分业务/分地区数据（如 A 股 RPT_F10_FN_MAINOP），按最新报告期前 4 大项目生成 Segment / Region 块
    def _build_breakdown_rows(by_date: dict[str, list[dict[str, Any]]], include_gp: bool) -> list[dict[str, Any]]:
        if not by_date:
            return []
        latest_dates = [p["report_date"] for p in reversed(recent_periods) if p["report_date"] in by_date]
        if not latest_dates:
            return []
        dates = latest_dates if market == "US" and include_gp else latest_dates[:1]
        top_items = list(dict.fromkeys(
            x["item"] for dt in dates
            for x in sorted(by_date[dt], key=lambda r: r["revenue"] or 0, reverse=True)
        ))
        if market != "US" or not include_gp:
            top_items = top_items[:4]
        rows_out = []
        for item_name in top_items:
            rev_vals, pct_vals, gm_vals, om_vals = [], [], [], []
            for p in recent_periods:
                rec = next((x for x in by_date.get(p["report_date"], []) if x["item"] == item_name), None)
                rev_vals.append(rec["revenue"] if rec else None)
                pct_vals.append(rec["pct_of_revenue"] if rec else None)
                om_vals.append(rec.get("operating_margin") if rec else None)
                gm_vals.append(rec["gross_margin"] if rec else None)
            cur_rec = next((x for x in by_date.get(selected["report_date"], []) if x["item"] == item_name), None)
            yoy_rec = next((x for x in by_date.get(yoy_period["report_date"], []) if x["item"] == item_name), None) if yoy_period else None
            qoq_rec = next((x for x in by_date.get(qoq_period["report_date"], []) if x["item"] == item_name), None) if qoq_period else None
            rows_out.append(
                {
                    "label": item_name,
                    "kind": "amount",
                    "bold": True,
                    "sub": False,
                    "values": rev_vals,
                    "yoy_summary": _calc_change(cur_rec["revenue"] if cur_rec else None, yoy_rec["revenue"] if yoy_rec else None, False),
                    "qoq_summary": _calc_change(cur_rec["revenue"] if cur_rec else None, qoq_rec["revenue"] if qoq_rec else None, False),
                }
            )
            rows_out.append(
                {
                    "label": "占营收比 (% of revenue)",
                    "kind": "sub_pct",
                    "unit": "%",
                    "bold": False,
                    "sub": True,
                    "values": pct_vals,
                    "yoy_summary": None,
                    "qoq_summary": None,
                }
            )
            for label, values in (("毛利率 (Gross Margin%)", gm_vals), ("营业利润率 (Operating Margin%)", om_vals)):
                if not include_gp or not any(v is not None for v in values):
                    continue
                rows_out.append(
                    {
                        "label": label,
                        "kind": "sub_pct",
                        "unit": "%",
                        "bold": False,
                        "sub": True,
                        "values": values,
                        "yoy_summary": None,
                        "qoq_summary": None,
                    }
                )
        return rows_out

    seg_rows = _build_breakdown_rows(seg_by_date, include_gp=True)
    if seg_rows:
        seg_suffix = "(中报/年报累计)" if market == "A" else ("(单季)" if mode == "quarterly" else "(累计)")
        sections.append({"group": "Segment", "group_cn": "分业务" + seg_suffix, "rows": seg_rows})
    reg_rows = _build_breakdown_rows(reg_by_date, include_gp=False)
    if reg_rows:
        reg_suffix = "(中报/年报累计)" if market == "A" else ("(单季)" if mode == "quarterly" else "(累计)")
        sections.append({"group": "Region", "group_cn": "分地区" + reg_suffix, "rows": reg_rows})

    return {"columns": columns, "sections": sections}


def _validated_us_segments(periods, by_date):
    """仅展示与当期合并营收相符的拆分。小额正差单列，不摊入业务分部。"""
    result = {}
    for period in periods:
        date = period["report_date"]
        revenue = period["metrics"].get("revenue")
        rows = by_date.get(date) or []
        if not revenue or revenue <= 0 or len(rows) < 2:
            continue
        if len({x["item"] for x in rows}) != len(rows) or any(not x.get("revenue") or x["revenue"] < 0 for x in rows):
            continue
        gap = round(revenue - sum(x["revenue"] for x in rows), 2)
        if gap < -0.005 * len(rows) or gap > max(0.005 * len(rows), revenue * 0.01):
            continue
        items = [dict(x) for x in rows]
        if gap > 0:
            items.append({"item": "未分配差额", "revenue": gap, "gross_profit": None, "gross_margin": None})
        for item in items:
            item["pct_of_revenue"] = round(item["revenue"] / revenue * 100, 2)
        result[date] = items
    return result


def _lookup_seg_for_date(
    report_date: str,
    rev: float,
    *seg_maps: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """按精确日期或 ±10 天容错查找与当期营收量级匹配（0.75x ~ 1.25x）的分业务收入。"""
    def _is_valid(rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        if not rows:
            return []
        pos = [
            {"name": str(s.get("item") or "").strip(), "revenue": float(s["revenue"])}
            for s in rows
            if s.get("item") and s.get("revenue") is not None and float(s["revenue"]) > 0
        ]
        if len(pos) < 2:
            return []
        seg_sum = sum(s["revenue"] for s in pos)
        return pos if (0.75 * rev <= seg_sum <= 1.25 * rev) else []

    for smap in seg_maps:
        if not smap:
            continue
        exact = _is_valid(smap.get(report_date))
        if exact:
            return exact
        try:
            target_dt = datetime.strptime(report_date, "%Y-%m-%d")
        except ValueError:
            continue
        best_diff = 11
        best_pos: list[dict[str, Any]] = []
        for k, rows in smap.items():
            try:
                diff = abs((datetime.strptime(k, "%Y-%m-%d") - target_dt).days)
            except ValueError:
                continue
            if diff < best_diff:
                cand = _is_valid(rows)
                if cand:
                    best_diff = diff
                    best_pos = cand
        if best_pos:
            return best_pos
    return []


def _synthesize_cumulative_segments(
    quarters: list[dict[str, Any]],
    cum_list: list[dict[str, Any]],
    q_seg_by_date: dict[str, list[dict[str, Any]]],
    annual_seg_by_date: dict[str, list[dict[str, Any]]] | None = None,
    *, strict: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    """根据已有的单季分业务收入（Q1/Q2/Q3/Q4），自动按同财年累加合成累计报告期（3M/6M/9M/12M）分业务构成。"""
    out: dict[str, list[dict[str, Any]]] = dict(annual_seg_by_date or {})
    if not q_seg_by_date or not quarters or not cum_list:
        return out

    q_sorted = sorted(quarters, key=lambda x: x["report_date"])
    q_idx_by_date = {p["report_date"]: i for i, p in enumerate(q_sorted)}

    def _span_quarters(cum_p: dict[str, Any]) -> int:
        lbl = str(cum_p.get("label") or "")
        flbl = str(cum_p.get("fiscal_label") or "")
        probe = flbl or lbl
        if "一季报" in probe or "3M" in probe:
            return 1
        if "中报" in probe or "6M" in probe or "半年" in probe:
            return 2
        if "三季报" in probe or "9M" in probe:
            return 3
        if "年报" in probe or "12M" in probe or "FY" in probe:
            return 4
        return int(cum_p.get("quarter") or 1)

    for cp in cum_list:
        d = cp["report_date"]
        c_rev = cp["metrics"].get("revenue")
        if not c_rev or c_rev <= 0:
            continue
        # 若年报已有精确 10-K 分业务且量级匹配，直接沿用
        if d in out and _lookup_seg_for_date(d, c_rev, {d: out[d]}):
            continue
        end_idx = q_idx_by_date.get(d)
        if end_idx is None:
            continue
        k_base = _span_quarters(cp)
        k_cands = [k_base] if "累计季报" not in str(cp.get("label") or "") else [2, 3, k_base]
        matched_items: list[dict[str, Any]] | None = None
        for k in k_cands:
            if end_idx - k + 1 < 0:
                continue
            window = q_sorted[end_idx - k + 1 : end_idx + 1]
            try:
                dt_start = datetime.strptime(window[0]["report_date"], "%Y-%m-%d")
                dt_end = datetime.strptime(window[-1]["report_date"], "%Y-%m-%d")
                if (dt_end - dt_start).days > 330:
                    continue
            except ValueError:
                continue

            agg_rev: dict[str, float] = {}
            agg_gp: dict[str, float] = {}
            gp_count: dict[str, int] = {}
            op_values: dict[str, list[float]] = {}
            all_ok = True
            for qp in window:
                q_rev = qp["metrics"].get("revenue")
                if not q_rev or q_rev <= 0:
                    all_ok = False
                    break
                q_segs = _lookup_seg_for_date(qp["report_date"], q_rev, q_seg_by_date)
                if not q_segs:
                    all_ok = False
                    break
                raw_list = q_seg_by_date.get(qp["report_date"]) or []
                raw_map = {str(x.get("item") or "").strip(): x for x in raw_list}
                if strict and agg_rev and set(raw_map) != set(agg_rev):
                    all_ok = False
                    break
                for s in q_segs:
                    nm = s["name"]
                    agg_rev[nm] = agg_rev.get(nm, 0.0) + float(s["revenue"])
                    op = raw_map.get(nm, {}).get("operating_profit")
                    if op is not None:
                        op_values.setdefault(nm, []).append(op)
                    gpv = raw_map.get(nm, {}).get("gross_profit")
                    if gpv is not None:
                        agg_gp[nm] = agg_gp.get(nm, 0.0) + float(gpv)
                        gp_count[nm] = gp_count.get(nm, 0) + 1
            if not all_ok or len(agg_rev) < 2:
                continue
            tot_seg = sum(agg_rev.values())
            tolerance = 0.01 if strict else 0.25
            if abs(tot_seg - c_rev) > tolerance * c_rev:
                continue
            items_out: list[dict[str, Any]] = []
            for nm, rv in sorted(agg_rev.items(), key=lambda kv: kv[1], reverse=True):
                gpv = agg_gp.get(nm) if gp_count.get(nm) == len(window) else None
                ops = op_values.get(nm, [])
                items_out.append(
                    {
                        "item": nm,
                        "revenue": _round2(rv),
                        "pct_of_revenue": _round2(rv / c_rev * 100.0),
                        "gross_profit": _round2(gpv) if gpv is not None else None,
                        "gross_margin": _round2(gpv / rv * 100.0) if (gpv is not None and rv > 0) else None,
                        "operating_margin": _round2(sum(ops) / rv * 100) if len(ops) == len(window) else None,
                    }
                )
            matched_items = items_out
            break
        if matched_items:
            out[d] = matched_items
    return out


def _build_sankey_series(
    recent_periods: list[dict[str, Any]],
    seg_by_date: dict[str, list[dict[str, Any]]],
    mode: str,
    currency: str,
    annual_seg_by_date: dict[str, list[dict[str, Any]]] | None = None,
    all_series: list[dict[str, Any]] | None = None,
    report_tick_suffix: str = "",
) -> list[dict[str, Any]]:
    """构建近 3 年各报告期收支拆解（利润流转桑基图）序列（含各节点与分业务同比变化），按时间从早到晚排列。"""
    source_series = all_series if all_series else recent_periods
    by_yq = {(p["year"], p["quarter"]): p for p in source_series}

    def _yoy_pct(cur: float | None, base: float | None) -> float | None:
        if cur is None or base is None or abs(base) < 1e-6:
            return None
        return round((cur - base) / abs(base) * 100.0, 2)

    def _get_segs_for_period(period_obj: dict[str, Any]) -> list[dict[str, Any]]:
        p_rev = period_obj["metrics"].get("revenue")
        if p_rev is None or p_rev <= 0:
            return []
        if mode == "cumulative":
            pos = _lookup_seg_for_date(period_obj["report_date"], p_rev, annual_seg_by_date or {}, seg_by_date)
        else:
            pos = _lookup_seg_for_date(period_obj["report_date"], p_rev, seg_by_date, annual_seg_by_date or {})
        if len(pos) < 2:
            return []
        pos = [dict(x) for x in pos]
        pos.sort(key=lambda x: x["revenue"], reverse=True)
        if len(pos) > 6:
            head = pos[:5]
            rest_sum = sum(x["revenue"] for x in pos[5:])
            head.append({"name": "其他", "revenue": rest_sum})
            pos = head
        diff = p_rev - sum(x["revenue"] for x in pos)
        if diff > max(0.005 * p_rev, 0.05):
            existing_other = next((x for x in pos if x["name"] in ("其他", "其他业务", "Others")), None)
            if existing_other is not None:
                existing_other["revenue"] += diff
            else:
                pos.append({"name": "其他", "revenue": diff})
        return pos

    yoy_keys = (
        "revenue",
        "cost_of_revenue",
        "gross_profit",
        "opex",
        "rd_expense",
        "sales_expense",
        "admin_expense",
        "operating_profit",
        "ebt",
        "income_tax",
        "net_profit",
        "parent_net_profit",
        "minority_interest",
    )

    out: list[dict[str, Any]] = []
    for p in recent_periods:
        m = p["metrics"]
        rev = m.get("revenue")
        if rev is None or rev <= 0:
            continue

        yoy_p = by_yq.get((p["year"] - 1, p["quarter"]))
        yoy_m = yoy_p["metrics"] if yoy_p else {}

        # 计算各节点同比变化（%）及去年同期基准，支撑「同比」开关
        yoy_map: dict[str, float | None] = {k: _yoy_pct(m.get(k), yoy_m.get(k)) for k in yoy_keys}
        # 派生节点同比：其他经营净项 / 期间费用及其他（gp - op）/ 非经营净项（ebt - op）
        gp_c, op_c, ebt_c = m.get("gross_profit"), m.get("operating_profit"), m.get("ebt")
        gp_y, op_y, ebt_y = yoy_m.get("gross_profit"), yoy_m.get("operating_profit"), yoy_m.get("ebt")
        opex_c, opex_y = m.get("opex"), yoy_m.get("opex")
        yoy_map["op_out_total"] = _yoy_pct(
            (gp_c - op_c) if (gp_c is not None and op_c is not None) else None,
            (gp_y - op_y) if (gp_y is not None and op_y is not None) else None,
        )
        yoy_map["other_op_net"] = _yoy_pct(
            (op_c - (gp_c - opex_c)) if (op_c is not None and gp_c is not None and opex_c is not None) else None,
            (op_y - (gp_y - opex_y)) if (op_y is not None and gp_y is not None and opex_y is not None) else None,
        )
        yoy_map["non_op_net"] = _yoy_pct(
            (ebt_c - op_c) if (ebt_c is not None and op_c is not None) else None,
            (ebt_y - op_y) if (ebt_y is not None and op_y is not None) else None,
        )

        # 匹配分业务收入及去年同期分业务同比
        pos_segs = _get_segs_for_period(p)
        yoy_seg_map: dict[str, float] = {}
        if yoy_p is not None and pos_segs:
            for ys in _get_segs_for_period(yoy_p):
                yoy_seg_map[ys["name"]] = ys["revenue"]

        segments: list[dict[str, Any]] = []
        for s in pos_segs:
            segments.append(
                {
                    "name": s["name"],
                    "revenue": _round2(s["revenue"]),
                    "pct": _round2(s["revenue"] / rev * 100.0),
                    "yoy": _yoy_pct(s["revenue"], yoy_seg_map.get(s["name"])),
                }
            )

        # 时间轴刻度标签：默认单季视图用 2026Q3；按一季报/中报/三季报/年报筛选时显示如 2024 三季报 / 2025 年报
        cal_lbl = p.get("cal_label") or f"{p['year']}Q{p['quarter']}"
        fiscal_lbl = p.get("fiscal_label") or ""
        if report_tick_suffix:
            if fiscal_lbl:
                tick_label = f"{cal_lbl} ({fiscal_lbl.split('·')[0]})"
                header_label = f"自然年 {cal_lbl}止 · {fiscal_lbl}"
            else:
                tick_label = f"{p['year']} {report_tick_suffix}"
                header_label = tick_label
        else:
            tick_label = cal_lbl
            if mode == "quarterly":
                header_label = f"自然年 {cal_lbl} · {fiscal_lbl}" if fiscal_lbl else cal_lbl
            else:
                lbl = str(p["label"])
                m_cum = re.search(r"（([^）]+)）", lbl)
                if fiscal_lbl:
                    header_label = f"自然年 {cal_lbl}止 · {fiscal_lbl}"
                else:
                    header_label = f"{p['year']} {m_cum.group(1)}" if m_cum else lbl

        out.append(
            {
                "id": p["id"],
                "label": p["label"],
                "tick_label": tick_label,
                "header_label": header_label,
                "fiscal_label": fiscal_lbl,
                "report_date": p["report_date"],
                "currency": currency,
                "segments": segments,
                "yoy": yoy_map,
                "yoy_label": (yoy_p.get("cal_label") or yoy_p["label"]) if yoy_p else None,
                "revenue": m.get("revenue"),
                "cost_of_revenue": m.get("cost_of_revenue"),
                "gross_profit": m.get("gross_profit"),
                "opex": m.get("opex"),
                "rd_expense": m.get("rd_expense"),
                "sales_expense": m.get("sales_expense"),
                "admin_expense": m.get("admin_expense"),
                "fair_value_change": m.get("fair_value_change"),
                "operating_profit": m.get("operating_profit"),
                "ebt": m.get("ebt"),
                "income_tax": m.get("income_tax"),
                "net_profit": m.get("net_profit"),
                "parent_net_profit": m.get("parent_net_profit"),
                "minority_interest": m.get("minority_interest"),
            }
        )
    return out


def _build_sankey_views(
    valid_quarters: list[dict[str, Any]],
    valid_cumulatives: list[dict[str, Any]],
    seg_by_date: dict[str, list[dict[str, Any]]],
    annual_seg_by_date: dict[str, list[dict[str, Any]]],
    currency: str,
) -> dict[str, list[dict[str, Any]]]:
    """构建桑基图顶栏 5 个视图序列：最新（单季 Q1~Q4 近 12 期）以及一季报/中报/三季报/年报（各近 3 年累计）。"""
    # 识别财年结账月份（用于美股无明确中文标签的「累计季报」归类为中报 6M / 三季报 9M）
    fy_months = [
        int(p["report_date"][5:7])
        for p in valid_cumulatives
        if "年报" in str(p.get("label") or "") or "12M" in str(p.get("fiscal_label") or "") or "FY" in str(p.get("label") or "")
    ]
    fy_end_month = fy_months[-1] if fy_months else 12

    def _cum_bucket(p: dict[str, Any]) -> str | None:
        probe = f"{p.get('fiscal_label') or ''} {p.get('label') or ''}"
        if "一季报" in probe or "3M" in probe:
            return "q1"
        if "中报" in probe or "6M" in probe or "半年" in probe:
            return "h1"
        if "三季报" in probe or "9M" in probe:
            return "q3"
        if "年报" in probe or "12M" in probe or "FY" in probe:
            return "fy"
        # 美股「累计季报」按距财年结账月的月差推算 3M / 6M / 9M / 12M
        m = int(p["report_date"][5:7])
        diff = (m - fy_end_month) % 12
        if diff == 0:
            return "fy"
        if 2 <= diff <= 4:
            return "q1"
        if 5 <= diff <= 7:
            return "h1"
        if 8 <= diff <= 10:
            return "q3"
        return {1: "q1", 2: "h1", 3: "q3", 4: "fy"}.get(int(p.get("quarter") or 0))

    buckets: dict[str, list[dict[str, Any]]] = {"q1": [], "h1": [], "q3": [], "fy": []}
    for p in valid_cumulatives:
        b = _cum_bucket(p)
        if b:
            buckets[b].append(p)

    # 美股部分标的累计表不含 3M 一季报（因单季 Q1 即累计一季报），自动用财年 Q1 单季补齐「一季报」
    if not buckets["q1"] and valid_quarters:
        for qp in valid_quarters:
            fl = str(qp.get("fiscal_label") or "")
            m = int(qp["report_date"][5:7])
            diff = (m - fy_end_month) % 12
            if fl.endswith("Q1") or (not fl and qp.get("quarter") == 1) or (2 <= diff <= 4):
                buckets["q1"].append(qp)

    latest_base = valid_quarters[-12:] if valid_quarters else valid_cumulatives[-12:]
    latest_mode = "quarterly" if valid_quarters else "cumulative"
    latest_all = valid_quarters if valid_quarters else valid_cumulatives

    return {
        "latest": _build_sankey_series(
            latest_base,
            seg_by_date,
            latest_mode,
            currency,
            annual_seg_by_date=annual_seg_by_date,
            all_series=latest_all,
        ),
        "q1": _build_sankey_series(
            buckets["q1"][-3:],
            seg_by_date,
            "cumulative",
            currency,
            annual_seg_by_date=annual_seg_by_date,
            all_series=buckets["q1"],
            report_tick_suffix="一季报",
        ),
        "h1": _build_sankey_series(
            buckets["h1"][-3:],
            seg_by_date,
            "cumulative",
            currency,
            annual_seg_by_date=annual_seg_by_date,
            all_series=buckets["h1"],
            report_tick_suffix="中报",
        ),
        "q3": _build_sankey_series(
            buckets["q3"][-3:],
            seg_by_date,
            "cumulative",
            currency,
            annual_seg_by_date=annual_seg_by_date,
            all_series=buckets["q3"],
            report_tick_suffix="三季报",
        ),
        "fy": _build_sankey_series(
            buckets["fy"][-3:],
            seg_by_date,
            "cumulative",
            currency,
            annual_seg_by_date=annual_seg_by_date,
            all_series=buckets["fy"],
            report_tick_suffix="年报",
        ),
    }


def build_financial_tracker_payload(
    query: str,
    mode: str = "quarterly",
    period_id: str | None = None,
    force: bool = False,
    hkex_sync: bool = False,
) -> dict[str, Any]:
    """拉取指定标的近 3 年财报并输出海豚投研风格总览宽表、表格 1、表格 2 与业绩分析。"""
    secucode, name, market = resolve_stock(query)
    cache_key = f"{secucode}"
    now_ts = time.time()
    cached = _CACHE.get(cache_key)
    if cached and not force and not hkex_sync and (now_ts - cached[0]) < _CACHE_TTL_SECONDS:
        base_data = cached[1]
    else:
        if market == "US":
            quarters, cum_list, currency = _fetch_us_periods(secucode)
            try:
                sec_supp = fetch_sec_supplemental_metrics(secucode, years=3, force=True) if hkex_sync else load_sec_cached_metrics(secucode)
            except Exception:
                sec_supp = {"by_filing": [], "announcements": [], "seg_by_date": {}, "reg_by_date": {}, "annual_seg_by_date": {}}
            seg_by_date = dict(sec_supp.get("seg_by_date") or {})
            reg_by_date = dict(sec_supp.get("reg_by_date") or {})
            annual_seg_by_date = dict(sec_supp.get("annual_seg_by_date") or {})
            hkex_supp = {"quarterly": {}, "cumulative": {}, "announcements": sec_supp.get("announcements") or []}
            # 将 SEC 8-K/6-K 解析出的 Non-GAAP 经调整经营利润与经调整净利润按报告期末日期对齐写入美股单季
            for rec in sec_supp.get("by_filing") or []:
                pe = rec.get("period_end")
                fd = rec.get("filing_date")
                matched_p = None
                if pe:
                    try:
                        dt_pe = datetime.strptime(pe, "%Y-%m-%d")
                        best_diff = 999
                        for qp in quarters:
                            diff = abs((datetime.strptime(qp["report_date"], "%Y-%m-%d") - dt_pe).days)
                            if diff <= 10 and diff < best_diff:
                                best_diff = diff
                                matched_p = qp
                    except Exception:
                        pass
                if matched_p is None and fd:
                    try:
                        dt_fd = datetime.strptime(fd, "%Y-%m-%d")
                        for qp in reversed(quarters):
                            delta = (dt_fd - datetime.strptime(qp["report_date"], "%Y-%m-%d")).days
                            if 10 <= delta <= 95:
                                matched_p = qp
                                break
                    except Exception:
                        pass
                if matched_p is not None:
                    if matched_p["metrics"].get("adjusted_ebit") is None and rec.get("adjusted_ebit") is not None:
                        matched_p["metrics"]["adjusted_ebit"] = _round2(rec["adjusted_ebit"])
                    if matched_p["metrics"].get("adjusted_net_profit") is None and rec.get("adjusted_net_profit") is not None:
                        matched_p["metrics"]["adjusted_net_profit"] = _round2(rec["adjusted_net_profit"])
        elif market == "HK":
            cum_periods, currency = _fetch_hk_cumulative_periods(secucode)
            seg_by_date, reg_by_date, annual_seg_by_date = {}, {}, {}
            try:
                if hkex_sync:
                    hkex_supp = fetch_hkex_supplemental_metrics(secucode, years=4, force=True)
                else:
                    hkex_supp = load_hkex_cached_metrics(secucode)
            except Exception:
                hkex_supp = {"quarterly": {}, "cumulative": {}, "announcements": []}
            quarters = _build_single_quarters(cum_periods)
            cum_list = _build_cumulative_list(cum_periods)

            # 港美双重上市标的：若东财港股缺单季（如 Q3/Q4）或单季现金流，优先用 global-stock-data 美股单季报瞬时补齐
            us_secucode = HK_TO_US_MAP.get(secucode)
            if us_secucode:
                try:
                    us_qs, _, _ = _fetch_us_periods(us_secucode)
                    us_by_date = {p["report_date"]: p for p in us_qs}
                    valid_hk_dates = {p["report_date"] for p in quarters if p["metrics"].get("revenue") is not None}
                    for d_us, p_us in us_by_date.items():
                        if d_us not in valid_hk_dates:
                            y_u, q_u, _, q_lbl = _report_quarter_info(d_us)
                            quarters.append(
                                {
                                    "id": q_lbl,
                                    "year": y_u,
                                    "quarter": q_u,
                                    "report_date": d_us,
                                    "label": q_lbl,
                                    "cum_label": f"{d_us}（美股单季报）",
                                    "split_ok": True,
                                    "metrics": dict(p_us["metrics"]),
                                }
                            )
                            valid_hk_dates.add(d_us)
                        else:
                            for hk_p in quarters:
                                if hk_p["report_date"] == d_us and hk_p["metrics"].get("revenue") is not None:
                                    for mk in ("operating_cash_flow", "capex", "free_cash_flow"):
                                        if hk_p["metrics"].get(mk) is None and p_us["metrics"].get(mk) is not None:
                                            hk_p["metrics"][mk] = p_us["metrics"][mk]
                    # 若对应美股已有本地 SEC 6-K 缓存，优先作为 Non-GAAP OI / Adjusted NI 交叉源（兼容港股 PDF 换行及年报 Q4/FY 混排）
                    us_sec_cached = load_sec_cached_metrics(us_secucode)
                    for rec in us_sec_cached.get("by_filing") or []:
                        pe, fd = rec.get("period_end"), rec.get("filing_date")
                        matched_hk = None
                        if pe:
                            matched_hk = next((x for x in quarters if x["report_date"] == pe), None)
                        if matched_hk is None and fd:
                            try:
                                dt_fd = datetime.strptime(fd, "%Y-%m-%d")
                                for qp in reversed(quarters):
                                    delta = (dt_fd - datetime.strptime(qp["report_date"], "%Y-%m-%d")).days
                                    if 10 <= delta <= 95:
                                        matched_hk = qp
                                        break
                            except Exception:
                                pass
                        if matched_hk is not None:
                            if matched_hk["metrics"].get("adjusted_ebit") is None and rec.get("adjusted_ebit") is not None:
                                matched_hk["metrics"]["adjusted_ebit"] = _round2(rec["adjusted_ebit"])
                            if matched_hk["metrics"].get("adjusted_net_profit") is None and rec.get("adjusted_net_profit") is not None:
                                matched_hk["metrics"]["adjusted_net_profit"] = _round2(rec["adjusted_net_profit"])
                except Exception:
                    pass
        else:
            cum_periods, currency = _fetch_a_share_cumulative_periods(secucode)
            seg_by_date, reg_by_date = _fetch_a_share_segments(secucode)
            annual_seg_by_date = {}
            hkex_supp = {"quarterly": {}, "cumulative": {}, "announcements": []}
            quarters = _build_single_quarters(cum_periods)
            cum_list = _build_cumulative_list(cum_periods)

        # 若港股因不披露 9M 累计表（如美团）导致东财缺失 Q3/Q4 单季，则直接用 HKEXnews 公告 PDF 解析出的单季利润表补齐
        quarters = [p for p in quarters if p["metrics"].get("revenue") is not None]
        existing_q_ids = {p["id"] for p in quarters}
        mmdd_map = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}
        for pid, s in (hkex_supp.get("quarterly") or {}).items():
            if pid in existing_q_ids:
                continue
            inc = s.get("income") or {}
            if inc.get("revenue") is None or inc.get("gross_profit") is None:
                continue
            m_pid = re.match(r"^(\d{4})Q([1-4])$", pid)
            if not m_pid:
                continue
            yy, qq = int(m_pid.group(1)), int(m_pid.group(2))
            raw_q: dict[str, float | None] = {
                "revenue": inc.get("revenue"),
                "gross_profit": inc.get("gross_profit"),
                "rd_expense": inc.get("rd_expense"),
                "sales_expense": inc.get("sales_expense"),
                "admin_expense": inc.get("admin_expense"),
                "fair_value_change": inc.get("fair_value_change"),
                "operating_profit": inc.get("operating_profit"),
                "adjusted_net_profit": s.get("adjusted_net_profit"),
                "net_profit": inc.get("net_profit"),
                "operating_cash_flow": s.get("operating_cash_flow"),
                "capex": s.get("capex"),
            }
            quarters.append(
                {
                    "id": pid,
                    "label": pid,
                    "report_date": f"{yy}-{mmdd_map[qq]}",
                    "year": yy,
                    "quarter": qq,
                    "metrics": _derive_metrics(raw_q),
                }
            )
            existing_q_ids.add(pid)

        # 若补齐 Q3 后仍缺 Q4，且有同年 FY（12-31）、H1（06-30）与 Q3，则精确推算 Q4 = FY - H1 - Q3
        cum_by_id = {p["report_date"]: p["metrics"] for p in cum_list}
        q_by_id = {p["id"]: p["metrics"] for p in quarters}
        q4_flow_fields = (
            "revenue",
            "cost_of_revenue",
            "gross_profit",
            "rd_expense",
            "sales_expense",
            "admin_expense",
            "fair_value_change",
            "operating_profit",
            "ebt",
            "income_tax",
            "net_profit",
            "parent_net_profit",
            "minority_interest",
        )
        for rep_date, fy_m in cum_by_id.items():
            if not rep_date.endswith("-12-31"):
                continue
            yy = int(rep_date[:4])
            pid4 = f"{yy}Q4"
            if pid4 in existing_q_ids:
                continue
            h1_m = cum_by_id.get(f"{yy}-06-30")
            q3_m = q_by_id.get(f"{yy}Q3")
            if not h1_m or not q3_m:
                continue
            raw_q4: dict[str, float | None] = {}
            for f in q4_flow_fields:
                v_fy, v_h1, v_q3 = fy_m.get(f), h1_m.get(f), q3_m.get(f)
                raw_q4[f] = round(v_fy - v_h1 - v_q3, 2) if (v_fy is not None and v_h1 is not None and v_q3 is not None) else None
            if raw_q4.get("revenue") is None:
                continue
            s4 = (hkex_supp.get("quarterly") or {}).get(pid4) or {}
            raw_q4["adjusted_net_profit"] = s4.get("adjusted_net_profit")
            raw_q4["operating_cash_flow"] = s4.get("operating_cash_flow")
            raw_q4["capex"] = s4.get("capex")
            quarters.append(
                {
                    "id": pid4,
                    "label": pid4,
                    "report_date": f"{yy}-12-31",
                    "year": yy,
                    "quarter": 4,
                    "metrics": _derive_metrics(raw_q4),
                }
            )
            existing_q_ids.add(pid4)
        quarters.sort(key=lambda x: (x["year"], x["quarter"]))

        # 融合 HKEXnews 业绩公告 PDF 解析出的 Non-IFRS 经调整净利润、经调整经营利润、资本开支与分业务营收（Segment）
        adj_ebit_kind = "ebita" if secucode == "09988.HK" else "non_ifrs_op"
        for p in quarters:
            s = hkex_supp.get("quarterly", {}).get(p["id"]) or {}
            if s.get("segments") and p["report_date"] not in seg_by_date:
                seg_by_date[p["report_date"]] = s["segments"]
            if p["metrics"].get("adjusted_net_profit") is None and s.get("adjusted_net_profit") is not None:
                p["metrics"]["adjusted_net_profit"] = _round2(s["adjusted_net_profit"])
            if p["metrics"].get("adjusted_ebit") is None and s.get("adjusted_ebit") is not None:
                p["metrics"]["adjusted_ebit"] = _round2(s["adjusted_ebit"])
                if s.get("adjusted_ebit_kind"):
                    adj_ebit_kind = str(s["adjusted_ebit_kind"])
            if p["metrics"].get("operating_cash_flow") is None and s.get("operating_cash_flow") is not None:
                p["metrics"]["operating_cash_flow"] = _round2(s["operating_cash_flow"])
            if p["metrics"].get("capex") is None and s.get("capex") is not None:
                p["metrics"]["capex"] = _round2(s["capex"])
            ocf, cap = p["metrics"].get("operating_cash_flow"), p["metrics"].get("capex")
            if p["metrics"].get("free_cash_flow") is None and ocf is not None and cap is not None:
                p["metrics"]["free_cash_flow"] = _round2(ocf - cap)

        for p in cum_list:
            s = hkex_supp.get("cumulative", {}).get(p["id"]) or {}
            if p["metrics"].get("adjusted_net_profit") is None and s.get("adjusted_net_profit") is not None:
                p["metrics"]["adjusted_net_profit"] = _round2(s["adjusted_net_profit"])
            if p["metrics"].get("capex") is None and s.get("capex") is not None:
                p["metrics"]["capex"] = _round2(s["capex"])
            ocf, cap = p["metrics"].get("operating_cash_flow"), p["metrics"].get("capex")
            if p["metrics"].get("free_cash_flow") is None and ocf is not None and cap is not None:
                p["metrics"]["free_cash_flow"] = _round2(ocf - cap)

        if market == "US":
            seg_by_date = _validated_us_segments(quarters, seg_by_date)
            annual_seg_by_date = _validated_us_segments(cum_list, annual_seg_by_date)
        if market in ("HK", "US") and seg_by_date:
            annual_seg_by_date = _synthesize_cumulative_segments(
                quarters,
                cum_list,
                seg_by_date,
                annual_seg_by_date,
                strict=market == "US",
            )
            if market == "US":
                annual_seg_by_date = _validated_us_segments(cum_list, annual_seg_by_date)

        base_data = {
            "secucode": secucode,
            "name": name,
            "market": market,
            "currency": currency,
            "quarters": quarters,
            "cumulatives": cum_list,
            "seg_by_date": seg_by_date,
            "reg_by_date": reg_by_date,
            "annual_seg_by_date": annual_seg_by_date,
            "announcements": hkex_supp.get("announcements") or [],
            "adj_ebit_kind": adj_ebit_kind,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        _CACHE[cache_key] = (now_ts, base_data)

    # 叠加用户本地持久化补充/微调（如手动修正某季经调整净利润或资本开支）
    overrides = load_financial_overrides(secucode)
    if overrides:
        for collection in (base_data["quarters"], base_data["cumulatives"]):
            for p in collection:
                ov = overrides.get(p["id"])
                if not ov:
                    continue
                for k, v in ov.items():
                    if k in p["metrics"]:
                        p["metrics"][k] = _round2(v)
                ocf, cap = p["metrics"].get("operating_cash_flow"), p["metrics"].get("capex")
                if ocf is not None and cap is not None:
                    p["metrics"]["free_cash_flow"] = _round2(ocf - cap)

    use_mode = "cumulative" if mode == "cumulative" else "quarterly"
    series = base_data["cumulatives"] if use_mode == "cumulative" else base_data["quarters"]
    # 过滤有效单季/报告期，展示最近 3 年（最多 12 个季度 / 12 期报告）
    valid_series = [p for p in series if p["metrics"].get("revenue") is not None]
    if not valid_series:
        # 港股若不披露一/三季报导致单季无法拆分，自动降级为累计报告期并提示
        use_mode = "cumulative"
        series = base_data["cumulatives"]
        valid_series = [p for p in series if p["metrics"].get("revenue") is not None]

    if not valid_series:
        raise ValueError(f"{secucode} 暂无可用的近 3 年财报数据")

    recent_3y = valid_series[-12:]
    selected = next((p for p in recent_3y if p["id"] == period_id), None) or recent_3y[-1]

    # 查找同比期（去年同季度）与环比期（上一季度）
    yoy_period = next(
        (p for p in valid_series if p["year"] == selected["year"] - 1 and p["quarter"] == selected["quarter"]),
        None,
    )
    prev_y, prev_q = (selected["year"] - 1, 4) if selected["quarter"] == 1 else (selected["year"], selected["quarter"] - 1)
    qoq_period = (
        next((p for p in valid_series if p["year"] == prev_y and p["quarter"] == prev_q), None)
        if use_mode == "quarterly"
        else None
    )

    cur_m = selected["metrics"]
    yoy_m = yoy_period["metrics"] if yoy_period else {}
    qoq_m = qoq_period["metrics"] if qoq_period else {}
    rev = cur_m.get("revenue")

    mkt = base_data["market"]
    ebit_kind = base_data.get("adj_ebit_kind") or ("ebita" if base_data["secucode"] == "09988.HK" else "non_ifrs_op")
    active_specs: list[dict[str, Any]] = []
    for spec in METRIC_SPECS:
        k = spec["key"]
        if k == "adjusted_ebit" and mkt == "A":
            continue
        # 任意指标在当前展示的近 3 年各期中全部为空时，整行隐藏不显示
        if not any(p["metrics"].get(k) is not None for p in recent_3y):
            continue
        item = dict(spec)
        if k == "adjusted_net_profit":
            if mkt == "A":
                item["label"] = "扣非归母净利润"
            elif mkt == "US":
                item["label"] = "经调整净利润（Non-GAAP Net Income）"
            else:
                item["label"] = "经调整净利润（Adjusted NI）"
        elif k == "adjusted_ebit":
            if mkt == "US":
                item["label"] = "经调整经营利润（Non-GAAP OI）"
            elif ebit_kind == "ebita":
                item["label"] = "经调整经营利润（Adjusted EBITA）"
            else:
                item["label"] = "经调整经营利润（Non-IFRS OP）"
        active_specs.append(item)

    table1: list[dict[str, Any]] = []
    table2: list[dict[str, Any]] = []
    for spec in active_specs:
        k = spec["key"]
        v = cur_m.get(k)
        if spec["is_ratio"]:
            pct_rev = None
            pct_rev_disp = "-"
        elif v is not None and rev is not None and abs(rev) > 1e-6:
            pct_rev = round(v / rev * 100.0, 2)
            pct_rev_disp = f"{pct_rev:.2f}%"
        else:
            pct_rev = None
            pct_rev_disp = "N/A"

        table1.append(
            {
                **spec,
                "value": v,
                "display": (f"{v:.2f}%" if spec["is_ratio"] else f"{v:,.2f}") if v is not None else "N/A",
                "pct_of_revenue": pct_rev,
                "pct_of_revenue_display": pct_rev_disp,
            }
        )

        yv = yoy_m.get(k) if yoy_period else None
        qv = qoq_m.get(k) if qoq_period else None
        table2.append(
            {
                **spec,
                "current": v,
                "current_display": (f"{v:.2f}%" if spec["is_ratio"] else f"{v:,.2f}") if v is not None else "N/A",
                "yoy_base": yv,
                "yoy_base_display": (f"{yv:.2f}%" if spec["is_ratio"] else f"{yv:,.2f}") if yv is not None else "N/A",
                "yoy_change": _calc_change(v, yv, spec["is_ratio"]),
                "qoq_base": qv,
                "qoq_base_display": (f"{qv:.2f}%" if spec["is_ratio"] else f"{qv:,.2f}") if qv is not None else "N/A",
                "qoq_change": _calc_change(v, qv, spec["is_ratio"]),
            }
        )

    analysis = _build_analysis(
        selected["label"],
        cur_m,
        yoy_period["label"] if yoy_period else None,
        yoy_m if yoy_period else None,
        qoq_period["label"] if qoq_period else None,
        qoq_m if qoq_period else None,
        table2,
    )

    wrapup_seg = (
        base_data.get("annual_seg_by_date", {}) or base_data.get("seg_by_date", {})
        if (use_mode == "cumulative" and mkt in ("HK", "US"))
        else base_data.get("seg_by_date", {})
    )
    wrapup = _build_wrapup_sections(
        valid_series,
        recent_3y,
        selected,
        yoy_period,
        qoq_period,
        use_mode,
        wrapup_seg,
        base_data.get("reg_by_date", {}),
        market=mkt,
        adj_ebit_kind=ebit_kind,
    )

    valid_quarters = [p for p in base_data["quarters"] if p["metrics"].get("revenue") is not None]
    valid_cumulatives = [p for p in base_data["cumulatives"] if p["metrics"].get("revenue") is not None]
    sankey_views = _build_sankey_views(
        valid_quarters,
        valid_cumulatives,
        base_data.get("seg_by_date", {}),
        base_data.get("annual_seg_by_date", {}),
        base_data["currency"],
    )
    sankey_series = _build_sankey_series(
        recent_3y,
        base_data.get("seg_by_date", {}),
        use_mode,
        base_data["currency"],
        annual_seg_by_date=base_data.get("annual_seg_by_date", {}),
        all_series=valid_series,
    )

    # 若为非自然年财年（如阿里巴巴 4月–次年3月末、苹果 10月–次年9月末），生成清晰的财年/自然年对照说明
    fiscal_sample = next((p for p in reversed(recent_3y) if p.get("fiscal_label")), None)
    fiscal_year_note = ""
    if fiscal_sample:
        fy_desc = fiscal_sample.get("fy_desc") or "非12月31日结账"
        cal_s = fiscal_sample.get("cal_label") or f"{fiscal_sample['year']}Q{fiscal_sample['quarter']}"
        fy_s = fiscal_sample.get("fiscal_label") or ""
        fiscal_year_note = (
            f"财年口径说明：该公司采用非自然年财年（{fy_desc}），本页图表与表格已统一以自然年季度为基准对齐，"
            f"并同步标注对应财年（如 {fiscal_sample['report_date']} 对应自然年 {cal_s} / 财年 {fy_s}）。"
        )

    ann_list = base_data.get("announcements") or []
    adj_filled = sum(1 for p in recent_3y if p["metrics"].get("adjusted_net_profit") is not None)
    capex_filled = sum(1 for p in recent_3y if p["metrics"].get("capex") is not None)
    return {
        "secucode": base_data["secucode"],
        "name": base_data["name"],
        "market": base_data["market"],
        "currency": base_data["currency"],
        "updated_at": base_data["updated_at"],
        "mode": use_mode,
        "fiscal_year_note": fiscal_year_note,
        "selected_period": {
            "id": selected["id"],
            "label": selected["label"],
            "report_date": selected["report_date"],
        },
        "yoy_period": {"id": yoy_period["id"], "label": yoy_period["label"]} if yoy_period else None,
        "qoq_period": {"id": qoq_period["id"], "label": qoq_period["label"]} if qoq_period else None,
        "available_periods": [
            {"id": p["id"], "label": p["label"], "report_date": p["report_date"]}
            for p in reversed(recent_3y)
        ],
        "wrapup": wrapup,
        "sankey_series": sankey_series,
        "sankey_views": sankey_views,
        "announcements": ann_list,
        "hkex_meta": {
            "synced": bool(ann_list),
            "just_synced": bool(hkex_sync),
            "ann_count": len(ann_list),
            "adj_filled": adj_filled,
            "capex_filled": capex_filled,
            "total_periods": len(recent_3y),
        },
        "table1": table1,
        "table2": table2,
        "history_3y": [
            {"id": p["id"], "label": p["label"], "report_date": p["report_date"], "metrics": p["metrics"]}
            for p in reversed(recent_3y)
        ],
        "analysis": analysis,
    }


if __name__ == "__main__":
    import sys

    q = sys.argv[1] if len(sys.argv) > 1 else "小米集团"
    res = build_financial_tracker_payload(q)
    print(f"{res['name']} ({res['secucode']}) | {res['selected_period']['label']} | currency={res['currency']}")
    for row in res["table2"]:
        print(
            f"{row['label']:<22} cur={row['current_display']:>10} | "
            f"YoY({res['yoy_period']['label'] if res['yoy_period'] else 'N/A'})={row['yoy_base_display']:>10} ({row['yoy_change']['display']:>10}) | "
            f"QoQ({res['qoq_period']['label'] if res['qoq_period'] else 'N/A'})={row['qoq_base_display']:>10} ({row['qoq_change']['display']:>10})"
        )
