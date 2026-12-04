"""Broad-index prices and Shanghai–Shenzhen turnover used for market context."""
from collections import defaultdict
import csv
from datetime import date, datetime
import math

import requests

SYMBOL = "sh000300"
MARKET_SYMBOLS = ("sh000001", "sz399001")
MINUTE_URL = "https://web.ifzq.gtimg.cn/appstock/app/day/query"
KLINE_URL = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/fqkline/get"

# Compare candidate daily index returns with their weighted pool return.
# Use previous-session exchange shares times unadjusted ETF close as the weights.
REFERENCE = {
    "name": "沪深300",
    "code": "000300",
    "correlation": .9802,
    "sampleDays": 726,
    "first": "2023-11-27",
    "last": "2026-11-26",
}


def init_schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS etf_benchmark_closes (
            symbol TEXT, day TEXT, close REAL NOT NULL, PRIMARY KEY(symbol, day));
        CREATE TABLE IF NOT EXISTS etf_market_minutes (
            day TEXT, symbol TEXT, minute INTEGER, price REAL NOT NULL, amount REAL,
            PRIMARY KEY(day, symbol, minute));
    """)


def _fetch_closes(window):
    response = requests.get(KLINE_URL, params={"param": f"{SYMBOL},day,{window},none"}, timeout=8)
    response.raise_for_status()
    rows = response.json()["data"][SYMBOL]["day"]
    closes = []
    for day, _, close, *_ in rows:
        day = date.fromisoformat(day).isoformat()
        value = float(close)
        if math.isfinite(value) and value > 0:
            closes.append((SYMBOL, day, value))
    return closes


def recent_closes(through):
    return [row for row in _fetch_closes(",,400") if row[1] <= through]


def historical_closes(first, through):
    rows = []
    for year in range(first.year, through.year + 1):
        start = max(first, date(year, 1, 1)).isoformat()
        end = min(through, date(year, 12, 31)).isoformat()
        rows.extend(row for row in _fetch_closes(f"{start},{end},640") if start <= row[1] <= end)
    return sorted(rows, key=lambda row: row[1])


def refresh(db, through):
    if db.execute("SELECT 1 FROM etf_benchmark_closes WHERE symbol=? AND day=?", (SYMBOL, through)).fetchone():
        return True
    closes = recent_closes(through)
    if not any(day == through for _, day, _ in closes):
        return False
    with db:
        db.executemany("INSERT OR REPLACE INTO etf_benchmark_closes VALUES (?,?,?)", closes)
    return True


def attach_closes(db, rows):
    if not rows:
        return
    values = dict(db.execute("""
        SELECT day,close FROM etf_benchmark_closes
        WHERE symbol=? AND day BETWEEN ? AND ?
    """, (SYMBOL, rows[0]["day"], rows[-1]["day"])))
    for row in rows:
        row["indexClose"] = values.get(row["day"])


def fetch_market_minutes(client, symbol, now, include_history):
    response = client.get(MINUTE_URL, params={"code": symbol}, timeout=6)
    response.raise_for_status()
    today = now.date().isoformat()
    cutoff = now.hour * 60 + now.minute
    for session in response.json()["data"][symbol]["data"]:
        day = datetime.strptime(session["date"], "%Y%m%d").date().isoformat()
        if day > today or (day != today and not include_history):
            continue
        for print_row in session["data"]:
            parts = print_row.split()
            if len(parts) < 2 or len(parts[0]) != 4 or not parts[0].isdigit():
                continue
            minute = int(parts[0][:2]) * 60 + int(parts[0][2:])
            if not (570 <= minute <= 690 or 780 <= minute <= 900) or (day == today and minute >= cutoff):
                continue
            price = float(parts[1])
            amount = float(parts[3]) if len(parts) >= 4 else None
            if math.isfinite(price) and price > 0:
                yield (day, symbol, minute, price,
                       amount if amount is not None and math.isfinite(amount) and amount >= 0 else None)


def cached_turnover(directory, days):
    """Recover same-time market amounts from the dashboard's verified turnover profiles."""
    try:
        with (directory / "hs_a_share_turnover.csv").open(encoding="utf-8-sig", newline="") as file:
            totals = {row["date"]: float(row["amount_yi"]) * 1e8 for row in csv.DictReader(file)
                      if row["date"] in days}
        curves = defaultdict(dict)
        with (directory / "market_turnover_5m_profile.csv").open(encoding="utf-8-sig", newline="") as file:
            for row in csv.DictReader(file):
                if row["day"] in totals:
                    fraction = float(row["fraction"])
                    if 0 < fraction <= 1 and math.isfinite(totals[row["day"]]) and totals[row["day"]] > 0:
                        curves[row["day"]][int(row["minute"])] = fraction * totals[row["day"]]
        return curves
    except (OSError, ValueError, TypeError, KeyError, csv.Error):
        return {}


def market_context(db, directory, day, history_days):
    dates = set(history_days) | {day}
    curves = cached_turnover(directory, dates - {day})
    exchange = defaultdict(dict)
    prices = {}
    rows = db.execute("""
        SELECT day,symbol,minute,price,amount FROM etf_market_minutes
        WHERE day BETWEEN ? AND ?
    """, (min(dates), day)) if db.execute(
        "SELECT 1 FROM sqlite_schema WHERE name='etf_market_minutes'").fetchone() else ()
    for row in rows:
        row_day, symbol, minute, price, amount = row
        if row_day not in dates:
            continue
        if symbol == SYMBOL and row_day == day:
            prices[minute] = price
        elif symbol in MARKET_SYMBOLS and amount is not None:
            exchange[row_day, minute][symbol] = amount
    # Keep a historical session on one source. Combining providers within a window can
    # create false changes in cumulative turnover at the switching point.
    observed = defaultdict(dict)
    for (row_day, minute), parts in exchange.items():
        if len(parts) == len(MARKET_SYMBOLS):
            observed[row_day][minute] = sum(parts.values())
    observed.update(curves)
    latest = db.execute("""
        SELECT close FROM etf_benchmark_closes WHERE symbol=? AND day<? ORDER BY day DESC LIMIT 1
    """, (SYMBOL, day)).fetchone()
    return {"turnover": dict(observed), "indexPrices": prices,
            "previousClose": latest[0] if latest else None}
