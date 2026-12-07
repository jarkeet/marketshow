"""Collect dated ETF shares from exchange disclosures, in individual shares."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from io import BytesIO
import logging
from threading import Lock
from time import monotonic, sleep

import requests

SSE_PAGE = "https://www.sse.com.cn/market/funddata/volumn/etfvolumn/"
SZSE_PAGE = "https://www.szse.cn/market/fund/volume/etf/index.html"
SSE_URL = "https://query.sse.com.cn/commonQuery.do"
SZSE_URL = "https://www.szse.cn/api/report/ShowReport/data"
LOG = logging.getLogger(__name__)


def init_schema(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS etf_share_disclosures(
            day TEXT, code TEXT, shares INTEGER, source TEXT, PRIMARY KEY(day, code));
    """)


def individual_shares(value, units=10000):
    try:
        shares = Decimal(str(value).replace(",", "")) * units
    except InvalidOperation:
        return None
    return round(shares) if shares.is_finite() and shares > 0 else None


def fetch_sse(client, day, codes):
    response = client.get(SSE_URL, params={
        "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L", "isPagination": "false", "STAT_DATE": day,
    }, headers={"Referer": SSE_PAGE}, timeout=7)
    response.raise_for_status()
    for row in response.json()["result"]:
        code = row["SEC_CODE"]
        if row["STAT_DATE"] == day and code in codes and (shares := individual_shares(row["TOT_VOL"])):
            yield day, code, shares, "SSE"


def fetch_szse(client, code, first, last):
    response = client.get(SZSE_URL, params={
        "SHOWTYPE": "JSON", "CATALOGID": "scsj_fund_jjgm", "jjlb": "ETF", "txtDm": code,
        "txtStart": first, "txtEnd": last, "PAGENO": 1,
    }, headers={"Referer": SZSE_PAGE}, timeout=7)
    response.raise_for_status()
    payload = response.json()[0]
    if payload["metadata"]["pagecount"] > 1:
        raise ValueError("ETF share query returned multiple pages")
    for row in payload["data"]:
        day = date.fromisoformat(row["size_date"]).isoformat()
        if first <= day <= last and row["fund_code"] == code and (shares := individual_shares(row["current_size"])):
            yield day, code, shares, "SZSE"


def fetch_szse_history(client, code, first, last):
    """深圳历史导出的基金规模已经是份数。"""
    from openpyxl import load_workbook

    while first <= last:
        end = min(first + timedelta(days=179), last)
        response = client.get(SZSE_URL.removesuffix("/data"), params={
            "SHOWTYPE": "xlsx", "CATALOGID": "scsj_fund_jjgm", "jjlb": "ETF", "txtDm": code,
            "txtStart": first.isoformat(), "txtEnd": end.isoformat(), "PAGENO": 1,
        }, headers={"Referer": SZSE_PAGE}, timeout=16)
        response.raise_for_status()
        book = load_workbook(BytesIO(response.content), read_only=True, data_only=True)
        try:
            # 导出文件的工作表范围标记为 A1，逐行读取时需要重新确定边界。
            book.active.reset_dimensions()
            rows = iter(book.active.values)
            if next(rows, ()) != ("日期", "基金代码", "基金简称", "基金规模(份)"):
                raise ValueError("深交所历史规模导出字段异常")
            for stamp, fund_code, _, value in rows:
                if fund_code is None:
                    continue
                day = date.fromisoformat(str(stamp).strip())
                shares = individual_shares(value, units=1)
                if str(fund_code).strip() != code or not first <= day <= end or not shares:
                    raise ValueError(f"深交所历史份额记录异常：{stamp} {fund_code}")
                yield day.isoformat(), code, shares, "SZSE"
        finally:
            book.close()
        first = end + timedelta(days=1)
        if first <= last:
            sleep(0.5)


def backfill_history(db, codes, days):
    """补录指定交易日期已有披露的份额。已入库记录作为可恢复的进度。"""
    days = sorted(set(days))
    if not days:
        return
    sh_codes = {code for code in codes if not code.startswith("15")}
    sz_codes = set(codes) - sh_codes
    existing = {}
    for day, code in db.execute("SELECT day,code FROM etf_share_disclosures WHERE day BETWEEN ? AND ?",
                                (days[0], days[-1])):
        existing.setdefault(day, set()).add(code)
    work = [(day, sh_codes - existing.get(day, set())) for day in days]
    work = [(day, missing) for day, missing in work if missing]
    lock = Lock()
    last_request = 0.0

    def disclose(item):
        nonlocal last_request
        day, funds = item
        found = {}
        for attempt in range(3):
            with lock:
                sleep(max(0.0, 0.5 - (monotonic() - last_request)))
                last_request = monotonic()
            try:
                found.update((row[1], row) for row in fetch_sse(requests, day, funds))
                if len(found) == len(funds):
                    return list(found.values())
            except (requests.RequestException, ValueError, KeyError, TypeError) as error:
                if attempt == 2:
                    LOG.warning("ETF disclosures %s: %s", day, error)
        LOG.warning("上交所 %s 历史份额覆盖 %s/%s 只待补 ETF", day, len(found), len(funds))
        return list(found.values())

    with ThreadPoolExecutor(max_workers=3) as pool:
        for start in range(0, len(work), 20):
            tasks = work[start:start + 20]
            batch = [row for rows in pool.map(disclose, tasks) for row in rows]
            with db:
                db.executemany("INSERT OR IGNORE INTO etf_share_disclosures VALUES (?,?,?,?)", batch)
            LOG.info("上交所 ETF 历史份额已查询 %s/%s 个交易日", start + len(tasks), len(work))

    with requests.Session() as client:
        client.headers["User-Agent"] = "Mozilla/5.0"
        for code in sorted(sz_codes):
            missing = {day for day in days if code not in existing.get(day, set())}
            if missing:
                rows = list(fetch_szse_history(client, code, date.fromisoformat(min(missing)), date.fromisoformat(max(missing))))
                with db:
                    db.executemany("INSERT OR IGNORE INTO etf_share_disclosures VALUES (?,?,?,?)",
                                   (row for row in rows if row[0] in missing))
                LOG.info("深交所 ETF %s 历史份额已查询 %s 条", code, len(rows))


def refresh(db, codes, today, stop):
    # Use completed prior dates, because Shenzhen can revise the evening publication overnight.
    days = [r[0] for r in db.execute(
        "SELECT DISTINCT day FROM bars WHERE day<? ORDER BY day DESC LIMIT 10", (today,))]
    if not days:
        return False
    sh_codes = {code for code in codes if not code.startswith("15")}
    sz_codes = set(codes) - sh_codes

    def store(request, args):
        try:
            results = list(request(client, *args))
        except (requests.RequestException, ValueError, TypeError, KeyError, IndexError) as error:
            LOG.warning("ETF disclosures %s: %s", args[0], error)
            return
        with db:
            db.executemany("INSERT OR REPLACE INTO etf_share_disclosures VALUES (?,?,?,?)", results)

    with requests.Session() as client:
        client.headers["User-Agent"] = "Mozilla/5.0"
        for day in days:
            if stop.is_set():
                return False
            covered = db.execute("SELECT count(*) FROM etf_share_disclosures WHERE day=? AND source='SSE'",
                                 (day,)).fetchone()[0]
            if covered < len(sh_codes):
                store(fetch_sse, (day, sh_codes))
                stop.wait(1.1)
        for code in sorted(sz_codes):
            if stop.is_set():
                return False
            if not db.execute("SELECT 1 FROM etf_share_disclosures WHERE day=? AND code=?",
                              (days[0], code)).fetchone():
                store(fetch_szse, (code, days[-1], days[0]))
                stop.wait(1.1)
    covered = db.execute("SELECT count(*) FROM etf_share_disclosures WHERE day=?", (days[0],)).fetchone()[0]
    return covered == len(codes)


def disclosure_view(db, day, primary):
    trading_days = [row[0] for row in db.execute("""
        SELECT day FROM (
            SELECT DISTINCT day FROM bars WHERE day<=?
            UNION SELECT DISTINCT day FROM etf_share_disclosures WHERE day<=?
        ) ORDER BY day DESC LIMIT 16
    """, (day, day))]
    if not trading_days:
        return {}, []
    by_day = {}
    for row in db.execute("SELECT * FROM etf_share_disclosures WHERE day BETWEEN ? AND ? ORDER BY day DESC",
                          (trading_days[-1], day)):
        by_day.setdefault(row["day"], {})[row["code"]] = row
    latest = {}
    series = []
    for current, previous in zip(trading_days, trading_days[1:] + [None]):
        entries = by_day.get(current, {})
        if not entries:
            continue
        changes = {}
        for code, row in entries.items():
            prior = by_day.get(previous, {}).get(code)
            change = row["shares"] - prior["shares"] if prior else None
            unusual = change is not None and abs(change) >= prior["shares"] * .35
            latest.setdefault(code, {
                "day": current, "shares": row["shares"], "source": row["source"],
                "change": change, "previousDay": previous if prior else None, "unusual": unusual,
            })
            if change is not None and not unusual:
                changes[code] = change
        if previous:
            coverage = sum(code in changes for code in primary)
            net = sum(changes[code] for code in primary) if coverage == len(primary) else None
            series.append({"day": current, "net": net, "coverage": coverage})
    return latest, list(reversed(series[:12]))
