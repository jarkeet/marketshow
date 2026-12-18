"""Local ETF turnover monitor. Amounts use CNY and bar times mark interval ends."""

from argparse import ArgumentParser
from collections import defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
import json
import logging
import math
from pathlib import Path
import re
import sqlite3
from statistics import mean, median
from threading import Event, Thread
import time
from zoneinfo import ZoneInfo

import requests

import market_etf_benchmark as benchmark
import market_etf_actions as share_actions
import market_etf_evidence as evidence
import market_etf_shares as shares
from market_etf_profiles import TurnoverProfiles, archive_minutes
from market_etf_rating import MODEL_VERSION, SYNC_MINIMUM, VOLUME_ALERT, activity_assessment
from market_etf_signal import action_signal

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "market_etf_monitor.sqlite3"
TZ = ZoneInfo("Asia/Shanghai")
QUOTE_URL = "https://qt.gtimg.cn/q="
DAY_URL = "https://web.ifzq.gtimg.cn/appstock/app/day/query"
HISTORY_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
MIN_DAYS = 30
HISTORY_DAYS = 60
AM_SESSION = (570, 690)
PM_SESSION = (780, 897)
SESSIONS = (AM_SESSION, PM_SESSION)
BOUNDARY_TOLERANCE = 22
CLOSE_MINUTE = 900
CLOSE_AMOUNT_TOLERANCE = 500
LOG = logging.getLogger(__name__)

HUIJIN_HISTORY = "https://www.pbcsf.tsinghua.edu.cn/__local/3/2E/DC/40695B706B16C86F79330D398EA_E275D40F_3E5ECA.pdf#page=25"
GUOXIN_REPORT = "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-03-31/560170_20260331_G58R.pdf"
CHENGTONG_REPORT = "https://static.cninfo.com.cn/finalpage/2026-03-27/1225036603.PDF"

# Per-fund floor, in CNY millions. Floors are initial alert parameters.
GROUPS = (
    ("hs300", "沪深300", "main", (("510300", "华泰柏瑞", 10), ("510310", "易方达", 5),
                                ("510330", "华夏", 5), ("159919", "嘉实", 5))),
    ("sh50", "上证50", "main", (("510050", "华夏", 5), ("510100", "易方达", 1))),
    ("zz500", "中证500", "main", (("510500", "南方", 8), ("512500", "华夏", 3), ("159922", "嘉实", 2))),
    ("zz1000", "中证1000", "main", (("512100", "南方", 8), ("159845", "华夏", 5),
                                  ("560010", "广发", 3), ("159629", "富国", 2))),
    ("chinext", "创业板指", "main", (("159915", "易方达", 8), ("159952", "广发", 3),
                                   ("159977", "天弘", 2))),
    ("star50", "科创50", "main", (("588080", "易方达", 5), ("588050", "工银瑞信", 2))),
    ("sh180", "上证180", "main", (("510180", "华安", 1),)),
    ("sz100", "深证100", "history", (("159901", "易方达", 1),)),
    ("zz800", "中证800", "history", (("515800", "汇添富", 1),)),
    ("msci50", "MSCI中国A50", "history", (("560050", "汇添富", 1),)),
    ("finance180", "上证180金融", "history", (("510230", "国泰", 1),)),
    ("guoxin", "央企科技引领", "theme", (("560170", "南方", 1),)),
    ("chengtong", "诚通央企科创", "theme", (("159335", "融通", 1),)),
)
EVIDENCE = {
    "main": ("中央汇金历史持仓", "2024-12-31", HUIJIN_HISTORY),
    "history": ("中央汇金历史持仓", "2024-12-31", HUIJIN_HISTORY),
    "guoxin": ("国新投资", "2025-12-31", GUOXIN_REPORT),
    "chengtong": ("中国诚通", "2025-12-31", CHENGTONG_REPORT),
    "510300": ("中央汇金及汇金资管", "2025-12-31",
               "https://static.howbuy.com/gkxx/ggfile/2026/2026-3/2026-03-31/5129309.pdf"),
    "588080": ("中央汇金及汇金资管", "2025-12-31",
               "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-03-31/588080_20260331_9RCR.pdf"),
}


@dataclass(frozen=True)
class Fund:
    code: str
    provider: str
    group: str
    index: str
    role: str
    minimum: int

    @property
    def symbol(self):
        return ("sz" if self.code.startswith("15") else "sh") + self.code


FUNDS = {code: Fund(code, provider, group, label, role, floor * 1_000_000)
         for group, label, role, rows in GROUPS for code, provider, floor in rows}
SYMBOLS = {fund.symbol: code for code, fund in FUNDS.items()}
FUND_PLACEHOLDERS = ",".join("?" for _ in FUNDS)
PRIMARY_CODES = tuple(code for code, fund in FUNDS.items() if fund.role == "main")
MIN_DIRECTION_FUNDS = math.ceil(len(PRIMARY_CODES) * .8)
PRIMARY_GROUPS = {group: {code for code, _, _ in funds} for group, _, role, funds in GROUPS if role == "main"}
PRIMARY_GROUP_COUNT = len(PRIMARY_GROUPS)
MIN_DIRECTION_GROUPS = math.ceil(PRIMARY_GROUP_COUNT * .7)
RECENT_DIRECTION_MINUTES = 15
RECENT_DIRECTION_DELAY = 2


@dataclass(frozen=True)
class Quote:
    code: str
    stamp: datetime
    price: float
    change: float | None
    amount: int
    net_buy_estimate: int | None = None
    volume_lots: float | None = None
    outside_lots: float | None = None
    inside_lots: float | None = None


def minute_of(stamp):
    return stamp.hour * 60 + stamp.minute


def session_start(minute):
    return next((start for start, end in SESSIONS if start < minute <= end), None)


def clock(minute):
    return f"{minute // 60:02d}:{minute % 60:02d}"


def finite(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def connect(path):
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    return db


def init_db(path):
    with closing(connect(path)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        shares.init_schema(db)
        share_actions.init_schema(db)
        benchmark.init_schema(db)
        db.executescript("""
            CREATE TABLE IF NOT EXISTS quotes(
                code TEXT PRIMARY KEY, stamp TEXT, price REAL, change REAL, amount INTEGER);
            CREATE TABLE IF NOT EXISTS daily_direction(
                day TEXT, code TEXT, stamp TEXT, amount INTEGER, net_buy_estimate INTEGER,
                PRIMARY KEY(day, code));
            CREATE TABLE IF NOT EXISTS samples(
                day TEXT, minute INTEGER, code TEXT, seconds INTEGER, amount INTEGER, price REAL,
                PRIMARY KEY(day, minute, code));
            CREATE TABLE IF NOT EXISTS etf_direction_samples(
                day TEXT, minute INTEGER, code TEXT, seconds INTEGER, volume REAL, outside REAL, inside REAL,
                PRIMARY KEY(day, minute, code));
            CREATE TABLE IF NOT EXISTS bars(
                span INTEGER, day TEXT, minute INTEGER, code TEXT, amount INTEGER, price REAL, source TEXT,
                PRIMARY KEY(span, day, minute, code));
            CREATE INDEX IF NOT EXISTS bars_clock ON bars(span, minute, day);
            CREATE INDEX IF NOT EXISTS bars_code ON bars(span, day, code, minute);
            CREATE TABLE IF NOT EXISTS events(
                group_id TEXT, day TEXT, first INTEGER, last INTEGER, peak INTEGER, kind TEXT,
                amount INTEGER, pct INTEGER, codes TEXT, basis INTEGER,
                PRIMARY KEY(group_id, day, first));
            CREATE INDEX IF NOT EXISTS events_day ON events(day, last);
            CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT);
        """)


def quote_direction_ratio(volume, outside, inside):
    if (volume is not None and volume > 0 and outside is not None and inside is not None
            and outside >= 0 and inside >= 0 and .8 <= (outside + inside) / volume <= 1.005):
        return (outside - inside) / max(volume, outside + inside)
    return None


def interval_direction_bounds(volume, outside, inside):
    if volume is None or volume <= 0 or outside is None or outside < 0 or inside is None or inside < 0:
        return None
    classified = outside + inside
    if not .5 <= classified / volume <= 1.5:
        return None
    # The quote's total and side counters may update at different times.
    # Assign the full difference to either side before confirming a direction.
    net = outside - inside
    difference = abs(volume - classified)
    return max(-1, (net - difference) / volume), min(1, (net + difference) / volume)


def parse_quotes(body, now):
    for symbol, raw in re.findall(r'v_(\w+)="([^"]+)"', body.decode("gb18030", errors="replace")):
        fields = raw.split("~")
        code = SYMBOLS.get(symbol)
        if not code or len(fields) <= 37 or fields[2] != code:
            continue
        try:
            stamp = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=TZ)
        except ValueError:
            continue
        if stamp > now + timedelta(seconds=5):
            continue
        price = finite(fields[3])
        parts = fields[35].split("/")
        amount = finite(parts[2]) if len(parts) == 3 else None
        if amount is None:
            amount_wan = finite(fields[37])
            amount = amount_wan * 10000 if amount_wan is not None else None
        if price and price > 0 and amount is not None and amount >= 0:
            # The quote reports volume in lots for total, outside (buy) and inside (sell).
            volume, outside, inside = map(finite, fields[6:9])
            ratio = quote_direction_ratio(volume, outside, inside)
            net = round(amount * ratio) if ratio is not None and amount > 0 else None
            yield Quote(code, stamp, price, finite(fields[32]), round(amount), net, volume, outside, inside)


def save_quotes(db, quotes, today):
    for quote in quotes:
        qday = quote.stamp.date().isoformat()
        stamp = quote.stamp.isoformat(timespec="seconds")
        db.execute("""
            INSERT INTO quotes VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET stamp=excluded.stamp, price=excluded.price,
                change=excluded.change, amount=excluded.amount WHERE excluded.stamp >= quotes.stamp
        """, (quote.code, stamp, quote.price, quote.change, quote.amount))
        if minute_of(quote.stamp) >= AM_SESSION[0]:
            db.execute("""
                INSERT INTO daily_direction VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(day,code) DO UPDATE SET stamp=excluded.stamp, amount=excluded.amount,
                    net_buy_estimate=excluded.net_buy_estimate
                WHERE excluded.stamp >= daily_direction.stamp AND NOT EXISTS (
                    SELECT 1 FROM samples closing
                    WHERE closing.day=excluded.day AND closing.code=excluded.code AND closing.minute=?
                      AND substr(daily_direction.stamp,12,5)>='15:00'
                      AND daily_direction.net_buy_estimate IS NOT NULL
                      AND abs(daily_direction.amount-closing.amount)<=?
                      AND (excluded.net_buy_estimate IS NULL OR abs(excluded.amount-closing.amount)>?)
                )
            """, (qday, quote.code, stamp, quote.amount, quote.net_buy_estimate, CLOSE_MINUTE,
                  CLOSE_AMOUNT_TOLERANCE, CLOSE_AMOUNT_TOLERANCE))
        minute = minute_of(quote.stamp)
        if quote.stamp.second:
            minute += 1
        if qday != today or (session_start(minute) is None and minute not in (570, 780)):
            continue
        seconds = minute_of(quote.stamp) * 60 + quote.stamp.second
        db.execute("""
            INSERT INTO samples VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(day, minute, code) DO UPDATE SET seconds=excluded.seconds,
                amount=excluded.amount, price=excluded.price WHERE excluded.seconds >= samples.seconds
        """, (qday, minute, quote.code, seconds, quote.amount, quote.price))
        if quote.net_buy_estimate is not None and quote.volume_lots is not None:
            db.execute("""
                INSERT INTO etf_direction_samples VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(day,minute,code) DO UPDATE SET seconds=excluded.seconds, volume=excluded.volume,
                    outside=excluded.outside, inside=excluded.inside WHERE excluded.seconds >= etf_direction_samples.seconds
            """, (qday, minute, quote.code, seconds, quote.volume_lots, quote.outside_lots, quote.inside_lots))


def finalize_minute(db, day, minute):
    if session_start(minute) is None:
        return
    db.execute("""
        INSERT OR IGNORE INTO bars
        SELECT 1, a.day, a.minute, a.code, a.amount-b.amount, a.price, 'tencent_snapshot'
        FROM samples a JOIN samples b ON b.day=a.day AND b.code=a.code AND b.minute=a.minute-1
        WHERE a.day=? AND a.minute=? AND a.amount>=b.amount
          AND a.seconds>=a.minute*60-? AND b.seconds>=b.minute*60-?
    """, (day, minute, BOUNDARY_TOLERANCE, BOUNDARY_TOLERANCE))


def window_history(db, day, minute, span, days=None):
    """A five-minute window is eligible only when all constituent minutes exist."""
    if span == 1:
        start = session_start(minute)
        if start is None or minute < start + 5:
            return {}
    elif minute % 5 or session_start(minute) is None or minute == 575:
        # The provider's first morning five-minute bar can include the opening auction.
        return {}
    oldest = (date.fromisoformat(day) - timedelta(days=140)).isoformat()
    first = minute - 4 if span == 1 else minute
    if days is None:
        days = {row[0] for row in db.execute(
            f"SELECT DISTINCT day FROM bars WHERE day<? AND day>=? AND code IN ({FUND_PLACEHOLDERS}) "
            "ORDER BY day DESC LIMIT ?",
            (day, oldest, *FUNDS, HISTORY_DAYS))}
    result = defaultdict(dict)
    for row in db.execute(f"""
        SELECT day,code,sum(amount) AS amount FROM bars
        WHERE span=? AND minute BETWEEN ? AND ? AND day BETWEEN ? AND ? AND code IN ({FUND_PLACEHOLDERS})
        GROUP BY day,code HAVING count(*)=?
    """, (span, first, minute, oldest, day, *FUNDS, 5 if span == 1 else 1)):
        if row["day"] == day or row["day"] in days:
            result[row["day"]][row["code"]] = row["amount"]
    return dict(result)


def percentile(history, value):
    return round(100 * sum(previous <= value for previous in history) / len(history), 1)


def quantile(history, p):
    return sorted(history)[math.ceil(p * len(history)) - 1]


def score_windows(db, day, minute):
    rolling = window_history(db, day, minute, 1)
    alignment = minute - minute % 5
    # Use matched five-minute clocks while the rolling minute archive builds up.
    five = window_history(db, day, alignment, 5)
    aligned_live = (rolling if alignment == minute else window_history(db, day, alignment, 1)).get(day, {})
    history_by_mode = {1: rolling, 5: five}
    metrics = {}
    for code, fund in FUNDS.items():
        history = [rows[code] for d, rows in rolling.items() if d != day and code in rows]
        value = rolling.get(day, {}).get(code)
        basis = 1
        aligned = aligned_live.get(code, five.get(day, {}).get(code))
        aligned_history = [rows[code] for d, rows in five.items() if d != day and code in rows]
        rolling_ready = value is not None and len(history) >= MIN_DAYS and median(history) > 0
        aligned_ready = aligned is not None and len(aligned_history) >= MIN_DAYS and median(aligned_history) > 0
        if not rolling_ready and (aligned_ready or len(aligned_history) > len(history)):
            history, value, basis = aligned_history, aligned, 5
        med = median(history) if history else 0
        ready = value is not None and med > 0 and len(history) >= MIN_DAYS
        metrics[code] = {
            "amount": value,
            "baselineDays": len(history),
            "basis": basis,
            "clock": clock(minute if basis == 1 else alignment),
            "percentile": percentile(history, value) if ready else None,
            "multiple": round(value / med, 2) if ready else None,
            "trigger": bool(ready and value >= max(quantile(history, .95), 2 * med, fund.minimum)),
        }
    return metrics, history_by_mode


def record_events(db, day, minute, metrics, history_by_mode):
    for group, _, role, rows in GROUPS:
        if role != "main":
            continue
        candidates = [code for code, _, _ in rows if metrics[code]["trigger"]
                      and (metrics[code]["basis"] == 1 or minute % 5 == 0)]
        if not candidates:
            continue
        # Compare group turnover with the same set of funds at the same clock.
        leader = max(candidates, key=lambda code: metrics[code]["amount"])
        event_codes = [leader]
        result = metrics[leader]
        amount, pct, basis = result["amount"], result["percentile"], result["basis"]
        kind = "single"
        for mode in (1, 5):
            matched = [code for code in candidates if metrics[code]["basis"] == mode]
            if len(matched) < 2:
                continue
            totals = [sum(values[code] for code in matched) for d, values in history_by_mode[mode].items()
                      if d != day and all(code in values for code in matched)]
            total = sum(metrics[code]["amount"] for code in matched)
            if len(totals) >= MIN_DAYS and total >= quantile(totals, .99):
                event_codes, amount, pct, basis, kind = matched, total, percentile(totals, total), mode, "group"
                break
        existing = db.execute("""
            SELECT * FROM events WHERE day=? AND group_id=? AND last BETWEEN ? AND ?
            ORDER BY last DESC LIMIT 1
        """, (day, group, max(session_start(minute), minute - 10), minute)).fetchone()
        if existing:
            peak = kind == "group" and existing["kind"] == "single"
            peak = peak or (kind == existing["kind"] and amount > existing["amount"])
            if peak:
                db.execute("""
                    UPDATE events SET last=?,peak=?,kind=?,amount=?,pct=?,codes=?,basis=?
                    WHERE group_id=? AND day=? AND first=?
                """, (minute, minute, kind, amount, pct, json.dumps(event_codes), basis,
                      group, day, existing["first"]))
            elif minute > existing["last"]:
                db.execute("UPDATE events SET last=? WHERE group_id=? AND day=? AND first=?",
                           (minute, group, day, existing["first"]))
        else:
            db.execute("INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (group, day, minute, minute, minute, kind, amount, pct, json.dumps(event_codes), basis))


def update_state(db, now, phase, coverage):
    db.execute("INSERT OR REPLACE INTO state VALUES ('collector',?)",
               (json.dumps({"stamp": now.isoformat(timespec="seconds"), "phase": phase, "count": coverage}),))


def collect(path, stop):
    with closing(connect(path)) as db, requests.Session() as client:
        client.headers["User-Agent"] = "Mozilla/5.0"
        finished = None
        bootstrapped = False
        while not stop.is_set():
            now = datetime.now(TZ)
            day = now.date().isoformat()
            minute = minute_of(now)
            active = now.weekday() < 5 and (569 <= minute <= 690 or 779 <= minute <= CLOSE_MINUTE + 4)
            try:
                quotes = []
                if active or not bootstrapped:
                    response = client.get(QUOTE_URL + ",".join(SYMBOLS), timeout=5)
                    response.raise_for_status()
                    now = datetime.now(TZ)
                    quotes = list(parse_quotes(response.content, now))
                    if not quotes:
                        raise ValueError("empty ETF quote batch")
                    bootstrapped = True
                fresh = [q for q in quotes if -5 <= (now - q.stamp).total_seconds() <= 25]
                with db:
                    save_quotes(db, quotes, day)
                    target = minute_of(now) - (now.second < 10)
                    if active and session_start(target) is not None and (day, target) != finished:
                        finalize_minute(db, day, target)
                        if db.execute("SELECT 1 FROM bars WHERE span=1 AND day=? AND minute=? LIMIT 1",
                                      (day, target)).fetchone():
                            metrics, history = score_windows(db, day, target)
                            record_events(db, day, target, metrics, history)
                        finished = (day, target)
                    continuous = active and (570 <= minute < 690 or 780 <= minute < 897)
                    if active and PM_SESSION[1] <= minute < CLOSE_MINUTE:
                        phase = "auction"
                    else:
                        phase = ("live" if fresh else "waiting") if continuous else "closed"
                    update_state(db, now, phase, len(fresh))
            except (requests.RequestException, ValueError, sqlite3.Error) as error:
                LOG.warning("ETF collector: %s", error)
                try:
                    with db:
                        update_state(db, now, "waiting", 0)
                except sqlite3.Error:
                    LOG.exception("ETF collector could not update its status")
            # Wake for the afternoon boundary even after the quiet lunch heartbeat.
            stop.wait(7 if active else 15)


def start_collector(path):
    init_db(path)
    stop = Event()
    worker = Thread(target=collect, args=(path, stop), name="etf-quotes", daemon=True)
    catchup = Thread(target=warm_minute_history, args=(path, stop), name="etf-history", daemon=True)
    reference = Thread(target=refresh_reference_data, args=(path, stop), name="etf-reference", daemon=True)
    market = Thread(target=collect_market_context, args=(path, stop), name="etf-market", daemon=True)
    workers = (worker, catchup, reference, market)
    for thread in workers:
        thread.start()
    return stop, workers


def collect_market_context(path, stop):
    loaded = set()
    refreshed = None
    with closing(connect(path)) as db, requests.Session() as client:
        client.headers["User-Agent"] = "Mozilla/5.0"
        while not stop.is_set():
            now = datetime.now(TZ)
            minute = minute_of(now)
            active = now.weekday() < 5 and (570 <= minute <= 692 or 780 <= minute <= 906)
            slot = (now.date(), minute // 2 if active else 0)
            if slot != refreshed:
                symbols = (benchmark.SYMBOL, *benchmark.MARKET_SYMBOLS)
                for symbol in symbols:
                    if stop.is_set():
                        return
                    try:
                        rows = list(benchmark.fetch_market_minutes(client, symbol, now, symbol not in loaded))
                        with db:
                            db.executemany("INSERT OR REPLACE INTO etf_market_minutes VALUES (?,?,?,?,?)", rows)
                        if rows:
                            loaded.add(symbol)
                    except (requests.RequestException, KeyError, TypeError, ValueError, sqlite3.Error) as error:
                        LOG.warning("%s ETF market context: %s", symbol, error)
                if len(loaded) == len(symbols):
                    refreshed = slot
            stop.wait(45)


def refresh_reference_data(path, stop):
    refreshed = None
    next_action_check = 0
    archived = None
    benchmarked = None
    with closing(connect(path)) as db:
        while not stop.is_set():
            now = datetime.now(TZ)
            day = now.date().isoformat()
            # Use Shenzhen's following-morning official figures.
            cutoff = now.date() if minute_of(now) >= 525 else now.date() - timedelta(days=1)
            try:
                if cutoff != refreshed:
                    if shares.refresh(db, FUNDS, cutoff.isoformat(), stop):
                        refreshed = cutoff
                if archived != day and minute_of(now) >= CLOSE_MINUTE + 1:
                    if db.execute("SELECT 1 FROM bars WHERE span=1 AND day=? LIMIT 1", (day,)).fetchone():
                        warm_minute_history(path, stop)
                        coverage = db.execute(
                            f"SELECT count(*) FROM samples WHERE day=? AND minute=? AND code IN ({FUND_PLACEHOLDERS})",
                            (day, CLOSE_MINUTE, *FUNDS)).fetchone()[0]
                        if coverage == len(FUNDS) or minute_of(now) >= CLOSE_MINUTE + 30:
                            archived = day
                    else:
                        archived = day
            except (ValueError, sqlite3.Error) as error:
                LOG.warning("ETF reference data: %s", error)
            try:
                close_day = db.execute("SELECT max(day) FROM bars WHERE span=1 AND minute=? AND day<=?",
                                       (CLOSE_MINUTE, day)).fetchone()[0]
                if close_day and close_day != benchmarked and benchmark.refresh(db, close_day):
                    benchmarked = close_day
            except (requests.RequestException, KeyError, TypeError, ValueError, sqlite3.Error) as error:
                LOG.warning("ETF benchmark close: %s", error)
            if time.monotonic() >= next_action_check and not stop.is_set():
                complete = False
                try:
                    complete = share_actions.refresh(db, PRIMARY_CODES, evidence.history_start(now.date()).isoformat(),
                                                     day, evidence.SHARE_ACTIONS, stop)
                except sqlite3.Error as error:
                    LOG.warning("ETF 份额折算更新失败: %s", error)
                next_action_check = time.monotonic() + (21600 if complete else 3600)
            delay = 900 if cutoff != refreshed else 180
            current = datetime.now(TZ)
            if archived != day and PM_SESSION[0] <= minute_of(current) <= CLOSE_MINUTE:
                until_close = (CLOSE_MINUTE + 1 - minute_of(current)) * 60 - current.second
                delay = min(delay, until_close)
            stop.wait(delay)


def tencent_history(client, fund, now, closing_samples):
    response = client.get(DAY_URL, params={"code": fund.symbol}, timeout=6)
    response.raise_for_status()
    payload = response.json()["data"][fund.symbol]["data"]
    today = now.date().isoformat()
    for session in payload:
        day = datetime.strptime(session["date"], "%Y%m%d").date().isoformat()
        if day > today:
            continue
        previous = None
        for text in session["data"]:
            parts = text.split()
            if len(parts) < 4 or not re.fullmatch(r"\d{4}", parts[0]):
                continue
            minute = 60 * int(parts[0][:2]) + int(parts[0][2:])
            price, amount = finite(parts[1]), finite(parts[3])
            if not price or price <= 0 or amount is None or amount < 0:
                continue
            if minute > CLOSE_MINUTE or (day == today and minute >= minute_of(now)):
                break
            if minute == CLOSE_MINUTE:
                closing_samples.append((day, minute, fund.code, minute * 60, round(amount), price))
                if previous and previous[0] == PM_SESSION[1] and round(amount) >= previous[1]:
                    yield (1, day, minute, fund.code, round(amount) - previous[1], price, "tencent_close_auction")
                break
            if session_start(minute) is not None and previous and previous[0] == minute - 1:
                increment = round(amount) - previous[1]
                if increment >= 0:
                    yield (1, day, minute, fund.code, increment, price, "tencent_minute")
            if minute <= PM_SESSION[1]:
                previous = (minute, round(amount))


def eastmoney_history(client, fund, today, limit=3000, *, through=None):
    response = client.get(HISTORY_URL, params={
        "secid": ("1." if fund.symbol.startswith("sh") else "0.") + fund.code,
        "klt": 5, "fqt": 0, "lmt": limit, "end": through.strftime("%Y%m%d") if through else "20500101",
        "fields1": "f1,f2,f3,f4,f5,f6", "fields2": "f51,f52,f53,f54,f55,f56,f57",
    }, headers={"Referer": "https://quote.eastmoney.com/"}, timeout=8)
    response.raise_for_status()
    data = response.json()["data"]
    if data is None:
        return
    if data["code"] != fund.code:
        raise ValueError(f"Unexpected history code for {fund.code}")
    for raw in data["klines"]:
        parts = raw.split(",")
        stamp = datetime.strptime(parts[0], "%Y-%m-%d %H:%M")
        minute = minute_of(stamp)
        price, amount = finite(parts[2]), finite(parts[6])
        if (stamp.date() < today and (through is None or stamp.date() <= through)
                and minute % 5 == 0 and session_start(minute) is not None
                and minute != 575 and price and price > 0 and amount is not None and amount >= 0):
            yield (5, stamp.date().isoformat(), minute, fund.code, round(amount), price, "eastmoney_5m")


def warm_minute_history(path, stop=None):
    as_of = datetime.now(TZ)
    history = []
    closing_samples = []
    with requests.Session() as client:
        client.headers["User-Agent"] = "Mozilla/5.0"
        for fund in FUNDS.values():
            if stop is not None and stop.is_set():
                break
            try:
                history.extend(tencent_history(client, fund, as_of, closing_samples))
            except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as error:
                LOG.warning("%s Tencent minute history: %s", fund.code, error)
    try:
        with closing(connect(path)) as db, db:
            db.executemany("INSERT OR REPLACE INTO bars VALUES (?,?,?,?,?,?,?)", history)
            db.executemany("INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?,?)", closing_samples)
            fold_through = as_of.date() if minute_of(as_of) > CLOSE_MINUTE else as_of.date() - timedelta(days=1)
            archive_minutes(db, (fold_through - timedelta(days=8)).isoformat(), fold_through.isoformat(), FUNDS)
        LOG.info("ETF minute backfill: %s bars covering %s products", len(history), len({row[3] for row in history}))
    except sqlite3.Error:
        LOG.exception("ETF minute backfill could not be saved")


def backfill(path, five_only=False):
    init_db(path)
    if not five_only:
        warm_minute_history(path)
    with closing(connect(path)) as db, requests.Session() as client:
        client.headers["User-Agent"] = "Mozilla/5.0"
        today = datetime.now(TZ).date()
        for fund in FUNDS.values():
            existing = db.execute(
                "SELECT count(DISTINCT day) FROM bars WHERE span=5 AND code=? AND day>=?",
                (fund.code, (today - timedelta(days=50)).isoformat()),
            ).fetchone()[0]
            if existing >= MIN_DAYS:
                continue
            try:
                rows = list(eastmoney_history(client, fund, today))
                if not rows:
                    raise ValueError("Empty five-minute history")
                with db:
                    db.executemany("INSERT OR REPLACE INTO bars VALUES (?,?,?,?,?,?,?)", rows)
                print(f"{fund.code} 5m: {len(rows)} bars, {len({row[1] for row in rows})} dates", flush=True)
            except (requests.RequestException, ValueError, KeyError, TypeError, IndexError) as error:
                LOG.warning("%s Eastmoney history: %s", fund.code, error)
            time.sleep(1.35)


def rebuild_events(path, day):
    day = date.fromisoformat(day).isoformat()
    init_db(path)
    with closing(connect(path)) as db, db:
        minutes = [row[0] for row in db.execute(
            "SELECT DISTINCT minute FROM bars WHERE day=? ORDER BY minute", (day,))]
        if not minutes:
            return 0
        db.execute("DELETE FROM events WHERE day=?", (day,))
        for minute in minutes:
            if session_start(minute) is not None:
                metrics, history = score_windows(db, day, minute)
                record_events(db, day, minute, metrics, history)
        return db.execute("SELECT count(*) FROM events WHERE day=?", (day,)).fetchone()[0]


def direction_metrics(rows):
    amount = sum(row["amount"] for row in rows)
    net = sum(row["net_buy_estimate"] for row in rows)
    return net, net / amount if amount else 0


def index_directions(valid, pool):
    ratios = {}
    for group, codes in PRIMARY_GROUPS.items():
        selected = [row for row in valid if row["code"] in codes]
        amount = sum(row["amount"] for row in pool if row["code"] in codes)
        covered = sum(row["amount"] for row in selected)
        if len(selected) >= math.ceil(len(codes) * .6) and covered > 0 and covered >= .8 * amount:
            ratios[group] = direction_metrics(selected)[1]
    return ratios


def recent_direction(db, day, end, codes):
    session = session_start(end)
    start = end - RECENT_DIRECTION_MINUTES
    if session is None or start < session:
        return None
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='etf_direction_samples'").fetchone():
        return None

    pool = []
    valid = []
    for row in db.execute("""
        SELECT a.code, a.amount-b.amount AS amount, x.volume-y.volume AS volume,
               x.outside-y.outside AS outside, x.inside-y.inside AS inside
        FROM samples a JOIN samples b ON b.day=a.day AND b.code=a.code AND b.minute=?
        LEFT JOIN etf_direction_samples x ON x.day=a.day AND x.code=a.code AND x.minute=a.minute AND x.seconds=a.seconds
        LEFT JOIN etf_direction_samples y ON y.day=b.day AND y.code=b.code AND y.minute=b.minute AND y.seconds=b.seconds
        WHERE a.day=? AND a.minute=? AND a.amount>b.amount AND a.seconds>=a.minute*60-? AND b.seconds>=b.minute*60-?
    """, (start, day, end, BOUNDARY_TOLERANCE, BOUNDARY_TOLERANCE)):
        if row["code"] not in codes:
            continue
        pool.append(row)
        bounds = interval_direction_bounds(row["volume"], row["outside"], row["inside"])
        if bounds is not None:
            lower, upper = (round(row["amount"] * fraction) for fraction in bounds)
            valid.append({"code": row["code"], "amount": row["amount"], "net_buy_estimate": (lower + upper) / 2,
                          "lower": lower, "upper": upper})
    total = sum(row["amount"] for row in pool)
    covered = sum(row["amount"] for row in valid)
    if (len(valid) < MIN_DIRECTION_FUNDS or not total or covered < .8 * total
            or len(index_directions(valid, pool)) < MIN_DIRECTION_GROUPS):
        return None
    lower_net = sum(row["lower"] for row in valid)
    upper_net = sum(row["upper"] for row in valid)
    net = max(0, lower_net) + min(0, upper_net)
    return {"from": clock(start), "through": clock(end), "coverage": len(valid),
            "turnoverCoveragePct": round(100 * covered / total, 1), "netBuyEstimate": net,
            "netRatio": round(100 * net / covered, 1), "netRatioLow": round(100 * lower_net / covered, 1),
            "netRatioHigh": round(100 * upper_net / covered, 1)}


def direction_snapshot(db, day, window, now):
    direction = {"coverage": 0, "universe": len(PRIMARY_CODES), "reason": "no_direction"}
    rows = list(db.execute("""
        SELECT d.*, q.price AS quote_price FROM daily_direction d
        LEFT JOIN quotes q ON q.code=d.code AND q.stamp=d.stamp WHERE d.day=?
    """, (day,)))
    primary_rows = [row for row in rows if row["code"] in PRIMARY_CODES]
    if not primary_rows:
        return direction
    latest = max(datetime.fromisoformat(row["stamp"]) for row in primary_rows)
    direction["asOf"] = latest.isoformat(timespec="seconds")
    today = now.date().isoformat()
    market_open = any(start <= minute_of(now) < end for start, end in SESSIONS)
    if day == today and market_open and now - latest > timedelta(seconds=45):
        return {**direction, "reason": "stale"}
    assessment_minute = minute_of(now if day == today else latest)
    during_lunch = AM_SESSION[1] <= assessment_minute < PM_SESSION[0]
    quote_cutoff = minute_of(latest)
    end_of_day = day < today or (day == today and minute_of(now) >= CLOSE_MINUTE)
    if end_of_day and (day == today or minute_of(latest) >= CLOSE_MINUTE):
        closes = {row["code"]: row for row in db.execute(
            "SELECT code,amount,price FROM samples WHERE day=? AND minute=?", (day, CLOSE_MINUTE))}
        matched = []
        for row in rows:
            close = closes.get(row["code"])
            if (close and minute_of(datetime.fromisoformat(row["stamp"])) >= CLOSE_MINUTE
                    and abs(row["amount"] - close["amount"]) <= CLOSE_AMOUNT_TOLERANCE
                    and (row["quote_price"] is None or abs(row["quote_price"] - close["price"]) < .0001)):
                matched.append(row)
        if sum(row["code"] in PRIMARY_CODES and row["net_buy_estimate"] is not None
               for row in matched) < MIN_DIRECTION_FUNDS:
            return {**direction, "reason": "closing_pending"}
        direction.update(asOf=day + "T15:00:00+08:00", quoteBasis="close")
    else:
        matched = [row for row in rows if abs(latest - datetime.fromisoformat(row["stamp"])) <= timedelta(seconds=30)]
        direction["quoteBasis"] = "intraday"
        if during_lunch:
            morning_close = datetime.fromisoformat(f"{day}T{clock(AM_SESSION[1])}:00").replace(tzinfo=TZ)
            afternoon_open = datetime.fromisoformat(f"{day}T{clock(PM_SESSION[0])}:00").replace(tzinfo=TZ)
            near_close = morning_close - timedelta(seconds=BOUNDARY_TOLERANCE)
            # During recess the two exchanges can publish the same session's closing quotes at different times.
            morning = [row for row in rows if near_close <= datetime.fromisoformat(row["stamp"]) < afternoon_open]
            if any(row["code"] in PRIMARY_CODES for row in morning):
                matched = morning
                quote_cutoff = AM_SESSION[1]
                direction.update(asOf=morning_close.isoformat(timespec="seconds"), quoteBasis="morning_close")
    main = [row for row in matched if row["code"] in PRIMARY_CODES]
    valid = [row for row in main if row["net_buy_estimate"] is not None and row["amount"] > 0
             and abs(row["net_buy_estimate"]) <= row["amount"]]
    turnover = sum(row["amount"] for row in main)
    direction.update(coverage=len(valid), turnover=turnover, turnoverCoverage=len(main))
    valid_turnover = sum(row["amount"] for row in valid)
    group_ratios = index_directions(valid, main)
    direction.update(coveredGroups=len(group_ratios), groupUniverse=PRIMARY_GROUP_COUNT,
                     directionTurnoverCoveragePct=round(100 * valid_turnover / turnover, 1) if turnover else 0)
    if (len(valid) < MIN_DIRECTION_FUNDS or not turnover or valid_turnover < .8 * turnover
            or len(group_ratios) < MIN_DIRECTION_GROUPS):
        return {**direction, "reason": "limited_coverage"}
    net, ratio = direction_metrics(valid)
    recent = None
    if window is not None:
        end = min(window, quote_cutoff)
        expected_end = min(quote_cutoff, PM_SESSION[1])
        if AM_SESSION[1] < expected_end <= PM_SESSION[0]:
            expected_end = AM_SESSION[1]
        if expected_end - end <= RECENT_DIRECTION_DELAY:
            recent = recent_direction(db, day, end, {row["code"] for row in valid})
    direction.pop("reason")
    return {**direction, "netBuyEstimate": net, "netRatio": round(ratio * 100, 1),
            "indexNetRatio": round(mean(group_ratios.values()) * 100, 1), "recent": recent}


def minute_evidence(db, day, through, end, history_days):
    """Use actual one-minute bars and compare each minute to its own historical clock."""
    days = [day, *tuple(history_days)[:10]]
    date_params = ",".join("?" for _ in days)
    code_params = ",".join("?" for _ in PRIMARY_CODES)
    observations = defaultdict(lambda: defaultdict(dict))
    for minute, session, code, amount in db.execute(f"""
        SELECT minute,day,code,amount FROM bars
        WHERE span=1 AND day IN ({date_params}) AND code IN ({code_params}) AND minute<=?
          AND (minute BETWEEN 576 AND 690 OR minute BETWEEN 781 AND 897)
    """, (*days, *PRIMARY_CODES, through)):
        observations[minute][session][code] = amount
    strongest = []
    synchronized = []
    for minute, sessions in observations.items():
        current = sessions.get(day, {})
        if end - 4 <= minute <= end and len(current) == len(PRIMARY_CODES):
            strongest.append((sum(current.values()), minute))
        if len(current) < MIN_DIRECTION_FUNDS:
            continue
        samples = [values for stamp, values in sessions.items() if stamp != day and current.keys() <= values.keys()]
        if len(samples) < 3:
            continue
        movers = [code for code, amount in current.items() if amount >= max(
            FUNDS[code].minimum / 5, VOLUME_ALERT * median(values[code] for values in samples))]
        synchronized.append({"minute": minute, "codes": movers, "coverage": len(current),
                             "baselineDays": len(samples), "amount": sum(current.values()),
                             "concurrent": len(movers) >= SYNC_MINIMUM})
    result = {}
    if strongest:
        amount, minute = max(strongest)
        result["minutePeak"] = {"minute": minute, "amount": amount}
    if synchronized:
        result["minuteSync"] = max(synchronized, key=lambda signal: (len(signal["codes"]), signal["amount"]))
    return result


def daily_assessment(db, day, window, now, profiles=None, market=None):
    if profiles is None:
        profiles = TurnoverProfiles(db, day, window or 0, PRIMARY_CODES, minimum=MIN_DAYS, limit=HISTORY_DAYS)
    result = activity_assessment(profiles, [FUNDS[code] for code in PRIMARY_CODES], day, market or {})
    result["direction"] = direction_snapshot(db, day, window, now)
    peak = result.get("peak")
    if peak:
        peak.update(minute_evidence(db, day, window or peak["end"], peak["end"], profiles.history))
        inputs = result.pop("_directionInputs")
        codes = set(inputs["codes"])
        flow_end, quiet_end = inputs["flowEnd"], inputs["quietEnd"]
        flow = recent_direction(db, day, flow_end, codes) if flow_end else None
        quiet_flow = flow
        if quiet_end != flow_end:
            quiet_flow = recent_direction(db, day, quiet_end, codes) if quiet_end else None
        signal = action_signal(result["volumeEvidence"], inputs["price"], flow, quiet_flow)
        if signal["basis"] == "quiet_flow" and result["intervention"]["level"] in ("none", "uncertain"):
            result["intervention"] = {"level": "slight", "basis": "quiet_flow"}
        result.update(action=signal, rating=signal["kind"])
    cutoff = result.get("through")
    if cutoff is not None:
        result.update(asOf=f"{day}T{clock(cutoff)}:00+08:00", quoteBasis="intraday")
    today = now.date().isoformat()
    if day < today or (day == today and minute_of(now) >= CLOSE_MINUTE):
        closes = [row["amount"] for row in db.execute(
            "SELECT code,amount FROM samples WHERE day=? AND minute=? AND seconds>=? AND amount>0",
            (day, CLOSE_MINUTE, CLOSE_MINUTE * 60 - BOUNDARY_TOLERANCE)) if row["code"] in PRIMARY_CODES]
        if len(closes) == len(PRIMARY_CODES):
            result.update(turnover=sum(closes), turnoverBasis="close")
            if cutoff is not None and cutoff >= PM_SESSION[1] - 2:
                result.update(asOf=day + "T15:00:00+08:00", quoteBasis="close")
    elif day == today and AM_SESSION[1] <= minute_of(now) < PM_SESSION[0] and cutoff == AM_SESSION[1]:
        result["quoteBasis"] = "morning_close"
    direction = result["direction"]
    if ("turnover" not in result and direction.get("turnoverCoverage") == len(PRIMARY_CODES)
            and direction.get("reason") not in ("stale", "closing_pending") and day == today):
        result.update(turnover=direction["turnover"], turnoverBasis="quote", turnoverAsOf=direction["asOf"])
    if "turnover" not in result and "comparableAmount" in result:
        result.update(turnover=result["comparableAmount"], turnoverBasis="matched")
    return result


def empty_dashboard(day):
    return {"day": day, "days": [], "collector": None, "events": [],
            "funds": [fund_payload(fund) for fund in FUNDS.values()], "window": None,
            "today": datetime.now(TZ).date().isoformat(),
            "assessment": {"modelVersion": MODEL_VERSION, "rating": "unknown", "reason": "missing_bars"},
            "shareSeries": []}


def fund_payload(fund):
    item = asdict(fund)
    evidence = EVIDENCE.get(fund.code) or EVIDENCE.get(fund.group) or EVIDENCE.get(fund.role)
    if evidence:
        label, day, url = evidence
        item["evidence"] = {"holder": label, "day": day, "url": url}
        published = {"510300": 73_513_073_833, "588080": 21_606_708_460,
                     "560170": 861_278_520, "159335": 121_843_522}
        if fund.code in published:
            item["evidence"]["shares"] = published[fund.code]
    return item


def dashboard_data(path, day=None):
    if day:
        day = date.fromisoformat(day).isoformat()
    if not path.is_file():
        return empty_dashboard(day)
    with closing(connect(path)) as db:
        days = [row[0] for row in db.execute(f"""
            SELECT day FROM (
                SELECT DISTINCT day FROM bars WHERE code IN ({FUND_PLACEHOLDERS})
                UNION SELECT DISTINCT substr(stamp,1,10) AS day FROM quotes WHERE code IN ({FUND_PLACEHOLDERS})
                UNION SELECT DISTINCT day FROM daily_direction WHERE code IN ({FUND_PLACEHOLDERS})
            ) ORDER BY day DESC LIMIT 90
        """, (*FUNDS, *FUNDS, *FUNDS))]
        day = day or (days[0] if days else None)
        data = empty_dashboard(day)
        data["days"] = days
        row = db.execute("SELECT value FROM state WHERE key='collector'").fetchone()
        if row:
            data["collector"] = json.loads(row[0])
        if day is None:
            return data
        quotes = {row["code"]: dict(row) for row in db.execute(
            "SELECT * FROM quotes WHERE substr(stamp,1,10)=?", (day,))}
        bars = {row["code"]: dict(row) for row in db.execute(f"""
            SELECT code,price,minute FROM (
                SELECT code,price,minute,row_number() OVER(PARTITION BY code ORDER BY span,minute DESC) AS n
                FROM bars WHERE day=? AND code IN ({FUND_PLACEHOLDERS})
            ) WHERE n=1
        """, (day, *FUNDS))}
        placeholders = ",".join("?" for _ in PRIMARY_CODES)
        common_window = db.execute(f"""
            SELECT minute FROM bars WHERE day=? AND code IN ({placeholders})
            GROUP BY span,minute HAVING count(*)>=? ORDER BY minute DESC LIMIT 1
        """, (day, *PRIMARY_CODES, MIN_DIRECTION_FUNDS)).fetchone()
        window = common_window[0] if common_window else max((bar["minute"] for bar in bars.values()), default=None)
        continuous_window = min(window, PM_SESSION[1]) if window is not None else None
        metrics = score_windows(db, day, continuous_window)[0] if continuous_window is not None else {}
        profiles = TurnoverProfiles(db, day, continuous_window or 0, FUNDS, minimum=MIN_DAYS, limit=HISTORY_DAYS)
        disclosures, data["shareSeries"] = shares.disclosure_view(db, day, PRIMARY_CODES)
        recorded = {row["code"]: dict(row) for row in db.execute("SELECT * FROM daily_direction WHERE day=?", (day,))}
        closes = {row["code"]: dict(row) for row in db.execute(
            "SELECT code,amount,price FROM samples WHERE day=? AND minute=? AND seconds>=? AND amount>0",
            (day, CLOSE_MINUTE, CLOSE_MINUTE * 60 - BOUNDARY_TOLERANCE))}
        for item in data["funds"]:
            code = item["code"]
            item["quote"] = quotes.get(code)
            item["bar"] = bars.get(code)
            item["close"] = closes.get(code)
            item["metrics"] = metrics.get(code)
            item["dayTurnover"] = profiles.measure([code])
            item["recentTurnover"] = profiles.spark(code)
            item["direction"] = recorded.get(code)
            item["share"] = disclosures.get(code)
        data["window"] = clock(window) if window is not None else None
        market = benchmark.market_context(db, path.parent, day, profiles.history) if continuous_window else None
        data["assessment"] = daily_assessment(db, day, continuous_window, datetime.now(TZ), profiles, market)
        for event in db.execute("SELECT * FROM events WHERE day=? ORDER BY last DESC, amount DESC", (day,)):
            data["events"].append({
                "group": event["group_id"], "first": clock(event["first"]), "last": clock(event["last"]),
                "peak": clock(event["peak"]), "kind": event["kind"], "amount": event["amount"],
                "percentile": event["pct"], "codes": json.loads(event["codes"]), "basis": event["basis"],
            })
        return data


def evidence_data(path):
    rows = []
    actions = []
    if path.is_file():
        with closing(connect(path)) as db:
            today = datetime.now(TZ).date()
            actions = share_actions.effective_actions(db, PRIMARY_CODES, today.isoformat(), evidence.SHARE_ACTIONS)
            rows = evidence.daily_history(db, today, PRIMARY_CODES, actions=actions)
            benchmark.attach_closes(db, rows)
    return {"holdings": evidence.holdings(FUNDS), "shares": rows, "fundCount": len(PRIMARY_CODES),
            "shareActions": [a for a in actions if rows and rows[0]["day"] <= a["day"] <= rows[-1]["day"]],
            "benchmark": benchmark.REFERENCE}


def replay_data(path, day, code):
    day = date.fromisoformat(day).isoformat()
    fund = FUNDS.get(code)
    if not fund:
        raise ValueError("未知 ETF 代码")
    points = []
    close_auction = False
    span = 1
    if path.is_file():
        with closing(connect(path)) as db:
            span = db.execute("SELECT min(span) FROM bars WHERE day=? AND code=?", (day, code)).fetchone()[0] or 1
            bars = list(db.execute("SELECT minute,amount,price,source FROM bars WHERE span=? AND day=? AND code=? ORDER BY minute",
                                   (span, day, code)))
            points = [[clock(row["minute"]), row["amount"], row["price"]] for row in bars]
            close_auction = bool(bars and bars[-1]["source"] == "tencent_close_auction")
    return {"code": code, "day": day, "span": span, "points": points, "closeAuction": close_auction}


if __name__ == "__main__":
    parser = ArgumentParser(description="Backfill local ETF minute bars and five-minute baselines")
    parser.add_argument("--db", type=Path, default=DB_PATH)
    parser.add_argument("--five-only", action="store_true", help="Only import five-minute reference bars")
    parser.add_argument("--share-history", action="store_true", help="Backfill three years of daily ETF shares and index closes")
    parser.add_argument("--replay", metavar="YYYY-MM-DD", help="Recompute saved events from local minute bars")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    if args.replay:
        print(f"{args.replay}: {rebuild_events(args.db, args.replay)} replay events")
    elif args.share_history:
        init_db(args.db)
        today = datetime.now(TZ).date()
        first = evidence.history_start(today)
        closes = benchmark.historical_closes(first - timedelta(days=14), today - timedelta(days=1))
        if not closes or not any(day < first.isoformat() for _, day, _ in closes):
            raise RuntimeError("无法确认历史交易日及起始日前一交易日")
        start = max(day for _, day, _ in closes if day < first.isoformat())
        closes = [row for row in closes if row[1] >= start]
        with closing(connect(args.db)) as db:
            with db:
                db.executemany("INSERT OR IGNORE INTO etf_benchmark_closes VALUES (?,?,?)", closes)
            shares.backfill_history(db, PRIMARY_CODES, [day for _, day, _ in closes])
            share_actions.refresh(db, PRIMARY_CODES, first.isoformat(), today.isoformat(), evidence.SHARE_ACTIONS)
            rows = evidence.daily_history(db, today, PRIMARY_CODES)
        print(f"ETF share history: {len(rows)} dates, {sum(row['total'] is not None for row in rows)} totals, "
              f"{sum(row['net'] is not None for row in rows)} daily changes", flush=True)
    else:
        backfill(args.db, args.five_only)
