"""港交所披露易（HKEXnews）英文官方业绩公告 PDF 检索与 Non-IFRS 经调整净利润 / 资本开支解析。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import io
import json
from pathlib import Path
import re
from typing import Any

import requests
from pypdf import PdfReader


ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
HKEX_CACHE_PATH = DATA_DIR / "market_hkex_financials_cache.json"
OVERRIDES_PATH = DATA_DIR / "market_financial_overrides.json"

HKEX_PREFIX_URL = "https://www1.hkexnews.hk/search/prefix.do"
HKEX_SEARCH_URL = "https://www1.hkexnews.hk/search/titleSearchServlet.do"
HKEX_BASE_URL = "https://www1.hkexnews.hk"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"
HKEX_HEADERS = {
    "User-Agent": UA,
    "Referer": "https://www1.hkexnews.hk/search/titlesearch.xhtml?lang=en",
}

CACHE_SCHEMA_VERSION = 12

# 轻量级分部名称规范化字典（解决跨 3 年更名对齐与中英文可读性，未命中的港股直接保留英文原名）
SEGMENT_ALIAS_MAP: tuple[tuple[str, str], ...] = (
    (r"^smartphones?$", "智能手机 (Smartphones)"),
    (r"^iot\s+and\s+lifestyle\s+products?$", "IoT与生活消费品"),
    (r"^internet\s+services?$", "互联网服务"),
    (r"^(?:smart\s+ev|nev).*new\s+initiatives?$", "智能电动汽车及AI创新"),
    (r"^other\s+related\s+businesses?$", "其他相关业务"),
    (r"^vas$|^value-added\s+services?$", "增值服务 (VAS)"),
    (r"^marketing\s+services?$|^online\s+advertising$", "营销服务 (广告)"),
    (r"^fintech\s+and\s+business\s+services?$", "金融科技及企业服务"),
    (r"^core\s+local\s+commerce$", "核心本地商业"),
    (r"^new\s+initiatives?$", "新业务"),
    (r"^(?:total\s+)?alibaba\s+(?:china\s+)?e-commerce\s+group$|^taobao\s+and\s+tmall\s+group$", "电商集团 / 淘天"),
    (r"^ai\s+cloud\s+and\s+compute\s+services?$|^cloud\s+intelligence\s+group$", "云智能 / AI云"),
    (r"^alibaba\s+international\s+digital\s+commerce(?:\s+group)?$", "国际数字商业 (AIDC)"),
    (r"^cainiao\s+smart\s+logistics(?:\s+network\s+limited)?$", "菜鸟物流"),
    (r"^local\s+services?\s+group$", "本地生活"),
    (r"^digital\s+media\s+and\s+entertainment(?:\s+group)?$", "大文娱"),
    (r"^ai\s+labs\s+and\s+applications?$", "AI实验室与应用"),
    (r"^all\s+others?$|^others?$", "其他业务"),
)


def _normalize_segment_name(raw: str) -> str:
    s = re.sub(r"\(\d+\)|[¹²³⁴⁵]", "", raw).strip(" -–—:•\t")
    s = re.sub(r"\s+", " ", s)
    low = s.lower()
    for pat, cn in SEGMENT_ALIAS_MAP:
        if re.match(pat, low, re.I):
            return cn
    return s


def _extract_en_segments(pages_text: list[str], year: int) -> list[dict[str, Any]]:
    """通用港股英文公告 PDF 分业务（Segment）营收提取器：支持竖表（小米/腾讯/阿里及多数港股）与横表（美团）。"""
    # 1. 优先扫描竖表（每行一个业务线）
    for txt in pages_text[:20]:
        if not re.search(r"Three\s+months\s+ended", txt, re.I):
            continue
        if not re.search(
            r"revenue[s]?\s+by\s+segment|revenues?\s+of\s+the\s+group\s+and\s+its\s+segments|breakdown\s+of\s+(?:our\s+)?revenue[s]?\s+by\s+segment|segment\s+results",
            txt,
            re.I,
        ):
            continue
        div = _detect_en_unit_divisor(txt)
        col_idx = _detect_cur_rmb_col(txt, year)
        lines = txt.splitlines()

        # 收集同页可能存在的主分部表与子分部展开表（如小米 Smartphone × AIoT 展开为 4 项）
        tables: list[tuple[str, list[tuple[str, float]], float | None]] = []
        in_tbl = False
        cur_rows: list[tuple[str, float]] = []
        for idx_line, line in enumerate(lines):
            if re.search(r"Three\s+months\s+ended", line, re.I):
                in_tbl = True
                cur_rows = []
                continue
            if not in_tbl:
                continue
            s = line.strip()
            if not s:
                continue
            # 识别合计行（兼容跨两行，如小米 "Total revenue of\n smartphone × AIoT segment 83,355.9"）
            s_tot_check = s
            if re.match(r"^Total\s+revenue(?:s)?\s+of\s*$", s, re.I) and idx_line + 1 < len(lines):
                s_tot_check = s + " " + lines[idx_line + 1].strip()
            m_tot = re.match(
                r"^(Total\s+revenue(?:s)?(?:\s+of\s+[^\d]+)?|The\s+Group|Consolidated\s+revenue(?:s)?)\s+[\d,(]",
                s_tot_check,
                re.I,
            )
            if m_tot:
                nums = _extract_table_numbers(s_tot_check)
                tot_v = round(nums[col_idx if col_idx < len(nums) else 0] / div, 2) if nums else None
                if cur_rows and tot_v and tot_v > 0:
                    tables.append((m_tot.group(1).strip(), cur_rows, tot_v))
                cur_rows = []
                in_tbl = False
                continue

            # 跳过表头、日期行、注释、抵消项、未分配项、纯缩进子项（阿里 "- Customer management" 等）
            if re.match(
                r"^(?:[-–•]|Unaudited|Amount|% of|Year-|RMB|US\$|\(|Unallocated|Inter-segment|Elimination|January|February|March|April|May|June|July|August|September|October|November|December)\b",
                s,
                re.I,
            ):
                continue
            if re.search(r"\b(?:billion|million)\b|YoY\s*%|Change|Three\s+months|Six\s+months|Nine\s+months", s, re.I):
                continue
            # 匹配 "Segment Label   12,345.6  ..."
            m_row = re.match(r"^([A-Za-z][A-Za-z0-9\s,&/×\-()]+?)\s+([(\d][\d,\.()]*.*)$", s)
            if not m_row:
                continue
            lbl = m_row.group(1).strip()
            if len(lbl) < 2 or len(lbl) > 60:
                continue
            nums = _extract_table_numbers(m_row.group(2))
            if not nums:
                continue
            pick = nums[col_idx if col_idx < len(nums) else 0]
            yi = round(pick / div, 2)
            if yi > 0:
                cur_rows.append((lbl, yi))

        if not tables:
            continue

        # 主表取总营收最大的那张；若有子分部展开表（合计约等于主表某一行），用子表替换该父行
        tables.sort(key=lambda x: x[2] or 0.0, reverse=True)
        _, main_rows, main_total = tables[0]
        if main_total and main_total > 0:
            # 阿里等表内有 "Total Alibaba E-commerce Group" 汇总行及其子项，若存在 Total XXX 行且保留子项会导致重复加总，优先去重
            has_group_total = any(re.match(r"^Total\s+", lbl, re.I) for lbl, _ in main_rows)
            if has_group_total:
                # 仅保留大板块行（Total XXX 行 + 非子项独立大板块）
                filtered: list[tuple[str, float]] = []
                skip_before_total = True
                for lbl, val in main_rows:
                    if re.match(r"^Total\s+", lbl, re.I):
                        filtered.append((lbl, val))
                        skip_before_total = False
                    elif not skip_before_total:
                        filtered.append((lbl, val))
                if filtered:
                    main_rows = filtered

            merged_rows: list[tuple[str, float]] = list(main_rows)
            for _, sub_rows, sub_tot in tables[1:]:
                if not sub_tot or len(sub_rows) < 2:
                    continue
                for idx_m, (_, mv) in enumerate(merged_rows):
                    if abs(mv - sub_tot) / max(mv, 1.0) < 0.02:
                        merged_rows = merged_rows[:idx_m] + sub_rows + merged_rows[idx_m + 1 :]
                        break

            # 自校验：2~12 个业务线，且合计合理
            if 2 <= len(merged_rows) <= 12:
                out_segs: list[dict[str, Any]] = []
                seen_names: set[str] = set()
                for lbl, val in merged_rows:
                    norm = _normalize_segment_name(lbl)
                    if norm in seen_names:
                        continue
                    seen_names.add(norm)
                    out_segs.append(
                        {
                            "item": norm,
                            "revenue": round(val, 2),
                            "pct_of_revenue": round(val / main_total * 100.0, 1),
                            "gross_profit": None,
                            "gross_margin": None,
                        }
                    )
                if out_segs:
                    return out_segs

    # 2. 横表兜底（如美团 Page 2：列为 Core Local Commerce | New Initiatives | Unallocated | Total）
    for txt in pages_text[:8]:
        if re.search(r"Core\s+Local", txt, re.I) and re.search(r"Three\s+Months\s+Ended", txt, re.I):
            div = _detect_en_unit_divisor(txt)
            for line in txt.splitlines():
                if re.match(r"^\s*Total\s+revenues?\s+[\d,]", line, re.I):
                    nums = _extract_table_numbers(line)
                    if len(nums) >= 3:
                        c1 = round(nums[0] / div, 2)
                        c2 = round(nums[1] / div, 2)
                        tot = round(nums[-1] / div, 2)
                        if tot > 0 and abs((c1 + c2) - tot) / tot < 0.05:
                            return [
                                {
                                    "item": "核心本地商业",
                                    "revenue": c1,
                                    "pct_of_revenue": round(c1 / tot * 100.0, 1),
                                    "gross_profit": None,
                                    "gross_margin": None,
                                },
                                {
                                    "item": "新业务",
                                    "revenue": c2,
                                    "pct_of_revenue": round(c2 / tot * 100.0, 1),
                                    "gross_profit": None,
                                    "gross_margin": None,
                                },
                            ]
    return []


def _load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_financial_overrides(secucode: str) -> dict[str, dict[str, Any]]:
    """读取指定标的的用户自定义补充/修正指标（key 为 period_id，如 '2026Q3'）。"""
    all_ov = _load_json(OVERRIDES_PATH)
    return dict(all_ov.get(secucode) or {})


def save_financial_override(secucode: str, period_id: str, fields: dict[str, float | None]) -> dict[str, Any]:
    """持久化用户对某标的某报告期的指标补充/修正（传入 None 表示清除该字段覆盖）。"""
    all_ov = _load_json(OVERRIDES_PATH)
    stock_ov = dict(all_ov.get(secucode) or {})
    period_ov = dict(stock_ov.get(period_id) or {})
    for k, v in fields.items():
        if v is None:
            period_ov.pop(k, None)
        else:
            period_ov[k] = round(float(v), 2)
    if period_ov:
        stock_ov[period_id] = period_ov
    else:
        stock_ov.pop(period_id, None)
    all_ov[secucode] = stock_ov
    _save_json(OVERRIDES_PATH, all_ov)
    return stock_ov


def _resolve_hkex_stock_id(code_5: str) -> int | None:
    resp = requests.get(
        HKEX_PREFIX_URL,
        params={"callback": "cb", "lang": "EN", "type": "A", "name": code_5, "market": "SEHK"},
        headers=HKEX_HEADERS,
        timeout=15,
    )
    resp.raise_for_status()
    m = re.search(r"\((\{.*\})\)", resp.text)
    if not m:
        return None
    payload = json.loads(m.group(1))
    for item in payload.get("stockInfo") or []:
        if str(item.get("code") or "").zfill(5) == code_5:
            return int(item["stockId"])
    return None


def _parse_en_period_from_title(title: str) -> tuple[int, int] | None:
    """从港交所英文业绩公告标题解析 (year, quarter[1..4])，兼容 MONTH DD, YYYY 与 DD MONTH YYYY。"""
    u = re.sub(r"\s+", " ", title).upper()
    for bad in (
        "BOARD MEETING",
        "PROFIT WARNING",
        "PROFIT ALERT",
        "SUPPLEMENTAL",
        "CLARIFICATION",
        "OVERSEAS REGULATORY",
        "POLL RESULTS",
        "GRANT OF",
        "ELECTION",
        "ANNUAL GENERAL MEETING",
        "DELIVERY RESULTS",
        "SALES RESULTS",
        "OPERATING RESULTS",
    ):
        if bad in u:
            return None
    # 优先匹配阿里「MARCH/JUNE/SEPTEMBER/DECEMBER QUARTER YYYY」与蔚来「YYYY FIRST/SECOND/THIRD/FOURTH QUARTER」格式
    m_mq = re.search(r"\b(MARCH|JUNE|SEPTEMBER|DECEMBER)\s+QUARTER\s+(\d{4})\b", u)
    if m_mq and "RESULTS" in u:
        mq_map = {"MARCH": 1, "JUNE": 2, "SEPTEMBER": 3, "DECEMBER": 4}
        return int(m_mq.group(2)), mq_map[m_mq.group(1)]
    m_yq = re.search(r"\b(\d{4})\s+(FIRST|SECOND|THIRD|FOURTH)\s+QUARTER\b", u)
    if m_yq and "RESULTS" in u:
        q_map = {"FIRST": 1, "SECOND": 2, "THIRD": 3, "FOURTH": 4}
        return int(m_yq.group(1)), q_map[m_yq.group(2)]

    months_pat = r"(JANUARY|FEBRUARY|MARCH|APRIL|MAY|JUNE|JULY|AUGUST|SEPTEMBER|OCTOBER|NOVEMBER|DECEMBER)"
    m = re.search(months_pat + r"\s+\d{1,2},?\s+(\d{4})", u)
    if m:
        month_name, year = m.group(1), int(m.group(2))
    else:
        m2 = re.search(r"\d{1,2}\s+" + months_pat + r",?\s+(\d{4})", u)
        if m2:
            month_name, year = m2.group(1), int(m2.group(2))
        else:
            # 兼容小鹏/蔚来等无具体月份标题："FIRST/SECOND/THIRD/FOURTH QUARTER ... YYYY ... FINANCIAL RESULTS"
            mq = re.search(r"\b(FIRST|SECOND|THIRD|FOURTH)\s+QUARTER(?:\s+AND\s+(?:FISCAL|FULL)\s+YEAR)?\s+(?:OF\s+)?(\d{4})\b", u)
            if mq and "FINANCIAL RESULTS" in u:
                q_map = {"FIRST": 1, "SECOND": 2, "THIRD": 3, "FOURTH": 4}
                return int(mq.group(2)), q_map[mq.group(1)]
            return None
    month_map = {"MARCH": 3, "JUNE": 6, "SEPTEMBER": 9, "DECEMBER": 12}
    month = month_map.get(month_name)
    if not month:
        return None
    if "ANNUAL" in u or "YEAR ENDED" in u or month == 12:
        return year, 4
    if month == 9 or "NINE MONTHS" in u:
        return year, 3
    if month == 6 or "SIX MONTHS" in u or "INTERIM" in u:
        return year, 2
    if month == 3 or "THREE MONTHS" in u:
        return year, 1
    return None


def _detect_en_unit_divisor(text: str) -> float:
    """识别英文财报表格单位，返回转换为「亿元」所需的除数（1 billion = 10 亿，1 million = 0.01 亿，1 thousand = 0.00001 亿）。"""
    u = text.lower()
    # 优先匹配表格头部的千元单位（防止正文出现 "over 100 million users" 误判为百万）
    if re.search(r"in\s+thousands|thousand[s]?\)|rmb['’]?000|hk\$['’]?000|us\$['’]?000|rmb\s+in\s+thousands|rmb\s*thousand|hk\$\s*thousand", u):
        return 100000.0
    if re.search(r"in\s+millions|million[s]?\)|rmb\s+in\s+millions|rmb\s*million|hk\$\s*million", u):
        return 100.0
    if re.search(r"in\s+(?:rmb\s+|hk\$\s+|us\$\s+)?billions|billion[s]?\)", u):
        return 0.1
    return 100.0


def _extract_table_numbers(block: str) -> list[float]:
    """从表格行片段提取主数值列表（跳过百分比、括号脚注 (1)/(2) 与单个数字脚注，兼容括号内空格）。"""
    cleaned = re.sub(r"\(\d\)", " ", block)
    cleaned = re.sub(r"\(\s+", "(", cleaned)
    cleaned = re.sub(r"\s+\)", ")", cleaned)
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


def _detect_cur_rmb_col(text: str, year: int) -> int:
    """识别表格中「当期人民币」所在列下标：IFRS 降序表返回 0；美股/港股双重上市 US-GAAP 升序表（如 RMB RMB RMB US$）返回最后一个 RMB 列。"""
    # 1. 优先检测显式货币列头行（如 "RMB  RMB  RMB  US$"），并在其上方表头窗口内判断年份升/降序
    lines = text.splitlines()
    for li, line in enumerate(lines):
        if re.search(r"\d", line):
            continue
        tokens = re.findall(r"(?:RMB|HK\$|US\$|USD)", line)
        if len(tokens) >= 2 and tokens[-1] in ("US$", "USD"):
            rmb_cnt = sum(1 for t in tokens if t in ("RMB", "HK$"))
            if rmb_cnt >= 1:
                hdr_ctx = "\n".join(lines[max(0, li - 2) : li + 1])
                pos_prev = hdr_ctx.find(str(year - 1))
                pos_cur = hdr_ctx.find(str(year))
                if pos_prev != -1 and pos_cur != -1 and pos_prev < pos_cur:
                    return rmb_cnt - 1
                # 若表头未出现年份，回退全页判断
                p_prev = text.find(str(year - 1))
                p_cur = text.find(str(year))
                if pos_prev == -1 and p_prev != -1 and p_cur != -1 and p_prev < p_cur:
                    return rmb_cnt - 1
                return 0
    # 2. 无货币列头但日期按年份升序排列（如 Page 5 摘要表：Sep 30, 2025 | Jun 30, 2026 | Sep 30, 2026）
    head = text[:900]
    years_found = re.findall(r"\b(20\d{2})\b", head)
    if len(years_found) >= 2 and years_found[0] == str(year - 1) and str(year) in years_found[1:]:
        # 找到最后一个等于 year 的日期列位置（最多 3 列）
        date_years = [y for y in years_found if y in (str(year - 1), str(year))][:3]
        return max(0, len(date_years) - 1)
    return 0


def _extract_en_single_quarter_income(pages_text: list[str], year: int) -> dict[str, float | None]:
    """从英文业绩公告 PDF 的单季利润表提取单季核心利润表字段（兼容 IFRS 降序表与 US-GAAP 升序表）。"""
    out: dict[str, float | None] = {}
    fallback: dict[str, float | None] = {}
    for txt in pages_text[:20]:
        if not re.search(r"Three\s+Months\s+Ended", txt, re.I):
            continue
        if not re.search(r"Gross\s+profit", txt, re.I):
            continue
        div = _detect_en_unit_divisor(txt)
        col_idx = _detect_cur_rmb_col(txt, year)
        lines = txt.splitlines()
        in_q_table = False
        cur: dict[str, float | None] = {}
        for i, line in enumerate(lines):
            if re.search(r"Three\s+Months\s+Ended", line, re.I):
                in_q_table = True
                continue
            if in_q_table and re.search(r"Six\s+Months\s+Ended|Nine\s+Months\s+Ended|Year\s+Ended", line, re.I):
                if cur.get("revenue") is not None:
                    break
                in_q_table = False
                continue
            if not in_q_table:
                continue

            s = line.strip()
            if not s:
                continue
            s_next = s + " " + (lines[i + 1].strip() if i + 1 < len(lines) else "")

            def _pick_yi(text_block: str) -> float | None:
                nums = _extract_table_numbers(text_block)
                if not nums:
                    return None
                idx = col_idx if col_idx < len(nums) else 0
                return round(nums[idx] / div, 2)

            if cur.get("revenue") is None and re.match(r"^(?:Total\s+)?Revenues?\s+[\d,(]", s, re.I):
                cur["revenue"] = _pick_yi(s)
            elif cur.get("gross_profit") is None and re.match(r"^Gross\s+profit\s+[\d,(]", s, re.I):
                cur["gross_profit"] = _pick_yi(s)
            elif cur.get("sales_expense") is None and re.match(r"^Selling\s+and\s+(?:marketing|distribution)\s+expenses?", s, re.I):
                v = _pick_yi(s) if _extract_table_numbers(s) else _pick_yi(s_next)
                cur["sales_expense"] = abs(v) if v is not None else None
            elif cur.get("sales_expense") is None and re.match(r"^Selling,\s+general\s+and\s+administrative", s, re.I):
                v = _pick_yi(s) if _extract_table_numbers(s) else _pick_yi(s_next)
                cur["sales_expense"] = abs(v) if v is not None else None
            elif cur.get("rd_expense") is None and re.match(r"^Research\s+and\s+development", s, re.I):
                v = _pick_yi(s) if _extract_table_numbers(s) else _pick_yi(s_next)
                cur["rd_expense"] = abs(v) if v is not None else None
            elif cur.get("admin_expense") is None and re.match(r"^(?:General\s+and\s+)?administrative\s+expenses?", s, re.I):
                v = _pick_yi(s) if _extract_table_numbers(s) else _pick_yi(s_next)
                cur["admin_expense"] = abs(v) if v is not None else None
            elif cur.get("fair_value_change") is None and re.match(r"^Fair\s+value\s+changes?", s, re.I):
                cur["fair_value_change"] = _pick_yi(s_next)
            elif cur.get("operating_profit") is None and re.match(
                r"^(?:Operating\s+(?:profit(?:/\(loss\))?|income(?:/\(loss\))?|\(loss\)/(?:profit|income)|loss)|(?:Income|Loss)(?:/\((?:loss|income)\))?\s+from\s+operations)\s+[\d,(]",
                s,
                re.I,
            ):
                cur["operating_profit"] = _pick_yi(s)
            elif (
                cur.get("net_profit") is None
                and not re.search(r"per\s+(?:ADS|share)|attributable|before|non-gaap|adjusted", s, re.I)
                and re.match(
                    r"^(?:(?:Profit(?:/\(loss\))?|\(Loss\)/profit|Loss)\s+for\s+the\s+(?:period|quarter)|Net\s+(?:income(?:/\(loss\))?|loss(?:/\(income\))?|\(loss\)/income))\s+[\d,(]",
                    s,
                    re.I,
                )
            ):
                cur["net_profit"] = _pick_yi(s)

        if cur.get("revenue") is not None and cur.get("gross_profit") is not None:
            if cur.get("rd_expense") is not None or cur.get("sales_expense") is not None:
                out = cur
                break
            if not fallback:
                fallback = cur
    return out or fallback


def _parse_en_hkex_pdf(pdf_url: str, year: int, quarter: int) -> dict[str, Any]:
    """解析英文港交所业绩公告 PDF，提取单季/累计 Non-IFRS 经调整净利润与资本开支（单位：亿元）。"""
    resp = requests.get(pdf_url, headers={"User-Agent": UA}, timeout=35)
    resp.raise_for_status()
    reader = PdfReader(io.BytesIO(resp.content))

    max_pages = min(22, len(reader.pages))
    pages_text = [(reader.pages[i].extract_text() or "") for i in range(max_pages)]

    adj_q: float | None = None
    adj_cum: float | None = None
    adj_ebit_q: float | None = None
    adj_ebit_kind: str | None = None
    extra_quarters: dict[str, float] = {}  # 同表附带的同比季/环比季精确值（如 3Q26 表里直接带 3Q25 和 2Q26）
    extra_capex_quarters: dict[str, float] = {}  # 同表附带的同比季 CapEx（如年报表中自带 Q4 与去年 Q4）
    capex_q: float | None = None
    capex_cum: float | None = None
    ocf_q: float | None = None

    adj_re = re.compile(
        r"(?:Non-IFRS\s+(?:Measure|Profit|Net\s+Profit)[^\n]{0,30})?"
        r"(?:Adjusted\s+Net\s+(?:Profit(?:/\(loss\))?|Income(?:/\(loss\))?|\(loss\)/(?:profit|income)|loss(?:/\(profit\))?)"
        r"|Non-IFRS\s+(?:profit(?:/\(loss\))?|\(loss\)/profit|loss)\s+attributable"
        r"|Non-GAAP\s+net\s+(?:income(?:/\(loss\))?|profit(?:/\(loss\))?|\(loss\)/(?:income|profit)|loss(?:/\(income\))?))",
        re.I,
    )
    adj_ebit_re = re.compile(
        r"^(?:Adjusted\s+EBITA|Non-IFRS\s+operating\s+(?:profit|income|loss)(?:/\(loss\))?"
        r"|Non-GAAP\s+(?:operating\s+(?:profit|income|loss)(?:/\(loss\))?|(?:income|profit|loss)(?:/\((?:loss|income|profit)\))?\s+from\s+operations)"
        r"|Adjusted\s+(?:profit|income|loss)(?:/\((?:loss|profit|income)\))?\s+from\s+operations)\b",
        re.I,
    )

    # 1. 解析前 20 页财务摘要表与 Non-GAAP 调节表（兼容阿里第 8 页、理想第 5/16 页、小米/腾讯/美团第 1-4 页）
    for txt in pages_text[:20]:
        div = _detect_en_unit_divisor(txt)
        col_idx = _detect_cur_rmb_col(txt, year)
        lines = txt.splitlines()
        cur_scope = "q"
        if re.search(r"Year\s+ended|Twelve\s+months\s+ended", txt, re.I) and not re.search(r"Three\s+months\s+ended", txt, re.I):
            cur_scope = "cum"
        elif re.search(r"Six\s+months\s+ended|Nine\s+months\s+ended", txt, re.I) and not re.search(r"Three\s+months\s+ended", txt, re.I):
            cur_scope = "cum"

        for i, line in enumerate(lines):
            if re.search(r"Three\s+months\s+ended", line, re.I) and not re.search(r"Six\s+months|Nine\s+months", line, re.I):
                cur_scope = "q"
            elif re.search(r"Six\s+months\s+ended|Nine\s+months\s+ended|Year\s+ended", line, re.I):
                cur_scope = "cum"

            eb_line = line.strip()
            eb_block = eb_line if _extract_table_numbers(eb_line) else " ".join(lines[i : min(i + 2, len(lines))]).strip()
            if (
                cur_scope == "q"
                and adj_ebit_q is None
                and adj_ebit_re.match(eb_block)
                and not re.search(r"margin|billion|million|\bwas\b|\bwere\b|per\s+(?:ADS|share)", eb_block, re.I)
            ):
                eb_nums = _extract_table_numbers(eb_block)
                if eb_nums:
                    eb_idx = col_idx if col_idx < len(eb_nums) else 0
                    eb_v = round(eb_nums[eb_idx] / div, 2)
                    if re.search(r"\bloss\b", eb_block, re.I) and not re.search(r"profit|income|ebita", eb_block, re.I) and eb_v > 0:
                        eb_v = -eb_v
                    adj_ebit_q = eb_v
                    adj_ebit_kind = "ebita" if re.search(r"ebita", eb_block, re.I) else "non_ifrs_op"

            if (
                adj_re.search(line)
                and not re.search(r"See the section|for more information|defined as|billion|million|\bwas\b|\bwere\b|per\s+(?:ADS|share)|attributable\s+to\s+ordinary", line, re.I)
            ):
                # 合并当前行及后 3 行（兼容脚注 "1" 换行）
                block = " ".join(lines[i : min(i + 4, len(lines))])
                # 截断到脚注说明前
                block = re.split(r"See the section|Note\s*\d", block, maxsplit=1)[0]
                if re.search(r"\b(?:billion|million)\b", block, re.I):
                    continue
                nums = _extract_table_numbers(block)
                if not nums:
                    continue
                idx = col_idx if col_idx < len(nums) else 0
                is_strict_loss = bool(re.search(r"net\s+loss\b", line, re.I) and not re.search(r"profit|income", line, re.I))
                def _signed_yi(v: float) -> float:
                    yi = round(v / div, 2)
                    return -abs(yi) if (is_strict_loss and yi > 0) else yi
                cur_yi = _signed_yi(nums[idx])
                if cur_scope == "q" and adj_q is None:
                    adj_q = cur_yi
                    # IFRS 降序表（col_idx == 0）：同表附带同比期 (nums[1]) 与环比期 (nums[2])
                    if col_idx == 0:
                        if len(nums) >= 2:
                            extra_quarters[f"{year - 1}Q{quarter}"] = _signed_yi(nums[1])
                        if len(nums) >= 3:
                            py, pq = (year - 1, 4) if quarter == 1 else (year, quarter - 1)
                            extra_quarters[f"{py}Q{pq}"] = _signed_yi(nums[2])
                    elif col_idx == 1 and len(nums) >= 2:
                        # US-GAAP 升序 2 列（YoY, Cur RMB, Cur US$，如阿里）
                        extra_quarters[f"{year - 1}Q{quarter}"] = _signed_yi(nums[0])
                    elif col_idx == 2 and len(nums) >= 3:
                        # US-GAAP 升序 3 列（YoY, QoQ, Cur）
                        extra_quarters[f"{year - 1}Q{quarter}"] = _signed_yi(nums[0])
                        py, pq = (year - 1, 4) if quarter == 1 else (year, quarter - 1)
                        extra_quarters[f"{py}Q{pq}"] = _signed_yi(nums[1])
                elif cur_scope == "cum" and adj_cum is None:
                    adj_cum = cur_yi
        if adj_q is not None and (quarter == 1 or adj_cum is not None):
            break

    # 2. 正文兜底提取单季经调整净利润（如 "In this quarter, our adjusted net profit reached RMB6.2 billion"）
    joined_head = " ".join(pages_text[:6])
    joined_head_norm = re.sub(r"\s+", " ", joined_head)
    if adj_q is None:
        m = re.search(
            r"(?:in\s+(?:this|the\s+(?:first|second|third|fourth))\s+quarter[^.]{0,120})?adjusted\s+net\s+(?:profit|income)\s+(?:reached|was|amounted\s+to|of)\s+(?:approximately\s+)?(?:RMB|HK\$|US\$)?\s*([0-9,]+(?:\.[0-9]+)?)\s*(billion|million)",
            joined_head_norm,
            re.I,
        )
        if m:
            raw_v = float(m.group(1).replace(",", ""))
            unit = m.group(2).lower()
            adj_q = round(raw_v * 10.0 if unit == "billion" else raw_v / 100.0, 2)

    if quarter == 1:
        if adj_q is not None and adj_cum is None:
            adj_cum = adj_q
        elif adj_cum is not None and adj_q is None:
            adj_q = adj_cum

    # 3. 提取资本开支（CapEx）与单季经营现金流（OCF）：优先匹配表格行（兼容 IFRS 降序表与 US-GAAP 升序表），其次正文表述
    for txt in pages_text:
        div = _detect_en_unit_divisor(txt)
        col_idx = _detect_cur_rmb_col(txt, year)
        has_three_months = bool(re.search(r"Three\s+months\s+ended", txt, re.I))
        for line in txt.splitlines():
            if ocf_q is None and has_three_months and re.match(
                r"^\s*Net\s+cash\s+(?:\(used\s+in\)/)?(?:provided\s+by|used\s+in)(?:/\((?:used\s+in|provided\s+by)\))?\s+operating\s+activities\s+[\d,(]",
                line,
                re.I,
            ):
                nums = _extract_table_numbers(line)
                if nums:
                    idx = col_idx if col_idx < len(nums) else 0
                    ocf_q = round(nums[idx] / div, 2)
            if re.match(r"^\s*Capital\s+expenditures?(?:\s*\([a-z0-9]\))?\s+[\d,(]", line, re.I):
                nums = _extract_table_numbers(line)
                if nums:
                    idx = col_idx if col_idx < len(nums) else 0
                    if col_idx > 0:
                        # US-GAAP 升序单季表（如理想汽车：3Q25, 2Q26, 3Q26 RMB, 3Q26 US$）
                        if capex_q is None:
                            capex_q = round(abs(nums[idx]) / div, 2)
                    elif quarter in (1, 2, 3):
                        if capex_q is None:
                            capex_q = round(abs(nums[0]) / div, 2)
                        if len(nums) >= 4 and capex_cum is None:
                            capex_cum = round(abs(nums[3]) / div, 2)
                    else:
                        # 年报（Q4）：若表头含 Three months ended 且有 >=4 列（如腾讯：4Q25, 3Q25, 4Q24, FY25, FY24）
                        if has_three_months and len(nums) >= 4:
                            if capex_q is None:
                                capex_q = round(abs(nums[0]) / div, 2)
                            if capex_cum is None:
                                capex_cum = round(abs(nums[3]) / div, 2)
                            extra_capex_quarters[f"{year - 1}Q4"] = round(abs(nums[2]) / div, 2)
                        elif capex_cum is None:
                            capex_cum = round(abs(nums[0]) / div, 2)
                    break
        if capex_q is not None and (quarter == 1 or capex_cum is not None or col_idx > 0):
            break

    if (quarter in (1, 2, 3) and capex_q is None) or (quarter == 4 and capex_q is None and capex_cum is None):
        joined_all = re.sub(r"\s+", " ", " ".join(pages_text))
        for pat in (
            r"capital\s+expenditures?(?:[^.]{0,35}?)(?:amounted\s+to|were|was|reached|totaled|of)\s+(?:approximately\s+|about\s+)?(?:RMB|HK\$|US\$)?\s*([0-9,]+(?:\.[0-9]+)?)\s*(billion|million)",
        ):
            m = re.search(pat, joined_all, re.I)
            if m:
                raw_v = float(m.group(1).replace(",", ""))
                unit = m.group(2).lower()
                yi = round(raw_v * 10.0 if unit == "billion" else raw_v / 100.0, 2)
                if quarter in (1, 2, 3) and capex_q is None:
                    capex_q = yi
                elif quarter == 4 and capex_cum is None:
                    capex_cum = yi
                break

    income_q = _extract_en_single_quarter_income(pages_text, year)
    segments_q = _extract_en_segments(pages_text, year)

    return {
        "adjusted_net_profit_q": adj_q,
        "adjusted_net_profit_cum": adj_cum,
        "adjusted_ebit_q": adj_ebit_q,
        "adjusted_ebit_kind": adj_ebit_kind,
        "extra_quarters": extra_quarters,
        "extra_capex_quarters": extra_capex_quarters,
        "capex_q": capex_q,
        "capex_cum": capex_cum,
        "ocf_q": ocf_q,
        "income_q": income_q,
        "segments_q": segments_q,
    }


def fetch_hkex_supplemental_metrics(secucode: str, years: int = 4, force: bool = False) -> dict[str, Any]:
    """拉取港股近 3-4 年 HKEXnews 官方英文业绩公告 PDF 并解析 Non-IFRS 经调整净利润与资本开支（带本地持久缓存）。"""
    code_5 = secucode.split(".")[0].zfill(5)
    all_cache = _load_json(HKEX_CACHE_PATH)
    stock_cache = dict(all_cache.get(secucode) or {})
    if stock_cache.get("schema_version") != CACHE_SCHEMA_VERSION:
        stock_cache = {"schema_version": CACHE_SCHEMA_VERSION}
    parsed_by_link: dict[str, dict[str, Any]] = dict(stock_cache.get("by_link") or {})

    stock_id = stock_cache.get("stock_id")
    if not stock_id or force:
        try:
            stock_id = _resolve_hkex_stock_id(code_5)
        except Exception:
            stock_id = stock_cache.get("stock_id")
    if not stock_id:
        return {"quarterly": {}, "cumulative": {}, "announcements": []}

    today = datetime.now()
    from_date = f"{today.year - years}0101"
    to_date = today.strftime("%Y%m%d")

    announcements_raw: list[dict[str, Any]] = []
    try:
        resp = requests.get(
            HKEX_SEARCH_URL,
            params={
                "sortDir": "0",
                "sortByOptions": "DateTime",
                "category": "0",
                "market": "SEHK",
                "stockId": str(stock_id),
                "documentType": "-1",
                "fromDate": from_date,
                "toDate": to_date,
                "title": "Results",
                "searchType": "0",
                "t1code": "-2",
                "t2Gcode": "-2",
                "t2code": "-2",
                "rowRange": "40",
                "lang": "EN",
            },
            headers=HKEX_HEADERS,
            timeout=15,
        )
        resp.raise_for_status()
        announcements_raw = json.loads(resp.json().get("result") or "[]")
    except Exception:
        announcements_raw = stock_cache.get("announcements_raw") or []

    by_period: dict[tuple[int, int], dict[str, Any]] = {}
    for item in announcements_raw:
        title = str(item.get("TITLE") or "").strip()
        link = str(item.get("FILE_LINK") or "").strip()
        if not link.lower().endswith(".pdf"):
            continue
        parsed_period = _parse_en_period_from_title(title)
        if not parsed_period:
            continue
        # 若同报告期既有「季度业绩公告 (QUARTER ENDED)」又有「法定中期/年度业绩公告」，优先采用含单季表的季度公告
        should_take = parsed_period not in by_period
        if not should_take:
            prev_title = by_period[parsed_period]["title"].upper()
            cur_u = title.upper()
            if ("QUARTER" in cur_u or "THREE MONTHS" in cur_u) and ("QUARTER" not in prev_title and "THREE MONTHS" not in prev_title):
                should_take = True
        if should_take:
            by_period[parsed_period] = {
                "year": parsed_period[0],
                "quarter": parsed_period[1],
                "period_id": f"{parsed_period[0]}Q{parsed_period[1]}",
                "title": title,
                "date_time": str(item.get("DATE_TIME") or ""),
                "link": link,
                "url": HKEX_BASE_URL + link,
            }

    to_parse = [
        info for info in by_period.values() if force or info["link"] not in parsed_by_link
    ]
    if to_parse:
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = {
                pool.submit(_parse_en_hkex_pdf, info["url"], info["year"], info["quarter"]): info
                for info in to_parse
            }
            for fut in as_completed(futs):
                info = futs[fut]
                try:
                    parsed_by_link[info["link"]] = fut.result()
                except Exception:
                    parsed_by_link[info["link"]] = {}

    stock_cache["schema_version"] = CACHE_SCHEMA_VERSION
    stock_cache["stock_id"] = stock_id
    stock_cache["by_link"] = parsed_by_link
    stock_cache["announcements_raw"] = announcements_raw[:20]
    stock_cache["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    all_cache[secucode] = stock_cache
    _save_json(HKEX_CACHE_PATH, all_cache)

    quarterly: dict[str, dict[str, float | None]] = {}
    cumulative: dict[str, dict[str, float | None]] = {}
    announcements_out: list[dict[str, Any]] = []

    # 1. 先填充各公告自身解析出的直接结果
    for (y, q), info in sorted(by_period.items(), reverse=True):
        m = parsed_by_link.get(info["link"]) or {}
        pid = info["period_id"]
        quarterly[pid] = {
            "adjusted_net_profit": m.get("adjusted_net_profit_q"),
            "adjusted_ebit": m.get("adjusted_ebit_q"),
            "adjusted_ebit_kind": m.get("adjusted_ebit_kind") or ("ebita" if secucode == "09988.HK" else "non_ifrs_op"),
            "capex": m.get("capex_q"),
            "operating_cash_flow": m.get("ocf_q"),
            "income": m.get("income_q") or {},
            "segments": m.get("segments_q") or [],
        }
        mmdd = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}[q]
        cumulative[f"{y}-{mmdd}"] = {
            "adjusted_net_profit": m.get("adjusted_net_profit_cum"),
            "capex": m.get("capex_cum"),
        }
        announcements_out.append(
            {
                "period_id": pid,
                "title": info["title"],
                "date_time": info["date_time"],
                "url": info["url"],
            }
        )

    # 2. 用新公告表格中附带的同比/环比精确值补全缺失季度（如 3Q26 表格自带 3Q25 与 2Q26 精确值）
    for (y, q), info in sorted(by_period.items(), reverse=True):
        m = parsed_by_link.get(info["link"]) or {}
        for extra_pid, val in (m.get("extra_quarters") or {}).items():
            if val is not None and quarterly.get(extra_pid, {}).get("adjusted_net_profit") is None:
                quarterly.setdefault(extra_pid, {})["adjusted_net_profit"] = val
        for extra_pid, val in (m.get("extra_capex_quarters") or {}).items():
            if val is not None and quarterly.get(extra_pid, {}).get("capex") is None:
                quarterly.setdefault(extra_pid, {})["capex"] = val

    # 3. 若年报（Q4）未单列 Q4 经调整净利润，但有全年 FY 与 9M，则精确推算 Q4 = FY - 9M
    for (y, q), info in sorted(by_period.items()):
        if q == 4:
            pid = f"{y}Q4"
            if quarterly.get(pid, {}).get("adjusted_net_profit") is None:
                fy_adj = cumulative.get(f"{y}-12-31", {}).get("adjusted_net_profit")
                m9_adj = cumulative.get(f"{y}-09-30", {}).get("adjusted_net_profit")
                if fy_adj is not None and m9_adj is not None:
                    quarterly.setdefault(pid, {})["adjusted_net_profit"] = round(fy_adj - m9_adj, 2)

    return {
        "quarterly": quarterly,
        "cumulative": cumulative,
        "announcements": announcements_out[:12],
    }


def load_hkex_cached_metrics(secucode: str) -> dict[str, Any]:
    """仅从本地缓存读取已解析的港交所业绩公告补充数据（零网络请求，毫秒级返回）。"""
    all_cache = _load_json(HKEX_CACHE_PATH)
    stock_cache = all_cache.get(secucode) or {}
    parsed_by_link = stock_cache.get("by_link") or {}
    announcements_raw = stock_cache.get("announcements_raw") or []
    if not parsed_by_link or not announcements_raw:
        return {"quarterly": {}, "cumulative": {}, "announcements": []}

    by_period: dict[tuple[int, int], dict[str, Any]] = {}
    for item in announcements_raw:
        title = str(item.get("TITLE") or "").strip()
        link = str(item.get("FILE_LINK") or "").strip()
        if not link.lower().endswith(".pdf"):
            continue
        parsed_period = _parse_en_period_from_title(title)
        if not parsed_period:
            continue
        # 若同报告期既有「季度业绩公告 (QUARTER ENDED)」又有「法定中期/年度业绩公告」，优先采用含单季表的季度公告
        if parsed_period in by_period:
            prev_title = by_period[parsed_period]["title"].upper()
            cur_u = title.upper()
            if ("QUARTER" in cur_u or "THREE MONTHS" in cur_u) and ("QUARTER" not in prev_title and "THREE MONTHS" not in prev_title):
                pass
            else:
                continue
        by_period[parsed_period] = {
            "year": parsed_period[0],
            "quarter": parsed_period[1],
            "period_id": f"{parsed_period[0]}Q{parsed_period[1]}",
            "title": title,
            "date_time": str(item.get("DATE_TIME") or ""),
            "link": link,
            "url": HKEX_BASE_URL + link,
        }

    quarterly: dict[str, dict[str, float | None]] = {}
    cumulative: dict[str, dict[str, float | None]] = {}
    announcements_out: list[dict[str, Any]] = []
    for (y, q), info in sorted(by_period.items(), reverse=True):
        m = parsed_by_link.get(info["link"]) or {}
        pid = info["period_id"]
        quarterly[pid] = {
            "adjusted_net_profit": m.get("adjusted_net_profit_q"),
            "adjusted_ebit": m.get("adjusted_ebit_q"),
            "adjusted_ebit_kind": m.get("adjusted_ebit_kind") or ("ebita" if secucode == "09988.HK" else "non_ifrs_op"),
            "capex": m.get("capex_q"),
            "operating_cash_flow": m.get("ocf_q"),
            "income": m.get("income_q") or {},
            "segments": m.get("segments_q") or [],
        }
        mmdd = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}[q]
        cumulative[f"{y}-{mmdd}"] = {
            "adjusted_net_profit": m.get("adjusted_net_profit_cum"),
            "capex": m.get("capex_cum"),
        }
        announcements_out.append(
            {"period_id": pid, "title": info["title"], "date_time": info["date_time"], "url": info["url"]}
        )

    for (y, q), info in sorted(by_period.items(), reverse=True):
        m = parsed_by_link.get(info["link"]) or {}
        for extra_pid, val in (m.get("extra_quarters") or {}).items():
            if val is not None and quarterly.get(extra_pid, {}).get("adjusted_net_profit") is None:
                quarterly.setdefault(extra_pid, {})["adjusted_net_profit"] = val
        for extra_pid, val in (m.get("extra_capex_quarters") or {}).items():
            if val is not None and quarterly.get(extra_pid, {}).get("capex") is None:
                quarterly.setdefault(extra_pid, {})["capex"] = val

    for (y, q), info in sorted(by_period.items()):
        if q == 4:
            pid = f"{y}Q4"
            if quarterly.get(pid, {}).get("adjusted_net_profit") is None:
                fy_adj = cumulative.get(f"{y}-12-31", {}).get("adjusted_net_profit")
                m9_adj = cumulative.get(f"{y}-09-30", {}).get("adjusted_net_profit")
                if fy_adj is not None and m9_adj is not None:
                    quarterly.setdefault(pid, {})["adjusted_net_profit"] = round(fy_adj - m9_adj, 2)

    return {"quarterly": quarterly, "cumulative": cumulative, "announcements": announcements_out[:12]}
