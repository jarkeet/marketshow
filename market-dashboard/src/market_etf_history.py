"""Download missing dated ETF replay data without blocking page requests."""

from contextlib import closing
from datetime import date, datetime, time, timedelta
import logging
import sqlite3
from threading import Event, Lock, Thread
from time import monotonic

import requests

from market_etf_monitor import (
    FUNDS, MIN_DAYS, PRIMARY_CODES, TZ, connect, dashboard_data, eastmoney_history,
    finite, init_db, minute_of, session_start,
)
from market_etf_profiles import LOOKBACK_DAYS, SESSION_ENDS


LOG = logging.getLogger(__name__)
RETRY_SECONDS = 300
REQUEST_DELAY = 1.35


def dated_bars(client, fund, through, oldest):
    symbol = fund.code + (".SS" if fund.symbol.startswith("sh") else ".SZ")
    close = datetime.combine(through, time(15, 1), TZ)
    response = client.get("https://api-ddc-wscn.awtmt.com/market/kline", params={
        "prod_code": symbol, "timestamp": int(close.timestamp()), "period_type": 300,
        "tick_count": 1800, "fields": "tick_at,close_px,turnover_value",
    }, headers={"Referer": "https://wallstreetcn.com/"}, timeout=8)
    response.raise_for_status()
    data = response.json()["data"]
    indices = [data["fields"].index(field) for field in ("tick_at", "close_px", "turnover_value")]
    for line in data["candle"][symbol]["lines"]:
        timestamp, price, amount = (finite(line[index]) for index in indices)
        if timestamp is None or price is None or price <= 0 or amount is None or amount < 0:
            continue
        stamp = datetime.fromtimestamp(timestamp, TZ)
        minute = minute_of(stamp)
        if oldest <= stamp.date() <= through and minute in SESSION_ENDS and stamp.second == 0:
            yield (5, stamp.date().isoformat(), minute, fund.code, round(amount), price, "wscn_5m")


def sina_history(client, fund, today, *, through):
    # Sina returns its most recent bars regardless of the replay date.
    response = client.get(
        "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData",
        params={"symbol": fund.symbol, "scale": 5, "ma": "no", "datalen": 1970},
        timeout=8,
    )
    response.raise_for_status()
    records = response.json()
    if not isinstance(records, list):
        raise ValueError("Unexpected Sina five-minute history")
    for record in records:
        stamp = datetime.strptime(record["day"], "%Y-%m-%d %H:%M:%S")
        minute = minute_of(stamp)
        price, amount = finite(record["close"]), finite(record["amount"])
        if (stamp.date() <= through and stamp.date() < today and stamp.second == 0
                and minute % 5 == 0 and session_start(minute) is not None and minute != 575
                and price and price > 0 and amount is not None and amount >= 0):
            yield (5, stamp.date().isoformat(), minute, fund.code, round(amount), price, "sina_5m")


def needs_history(payload):
    return payload["assessment"].get("reason") in {"missing_bars", "short_baseline", "unusable_baseline"}


class HistoryBackfill:
    def __init__(self):
        self._lock = Lock()
        self._stop = Event()
        self._worker = None
        self._tasks = {}

    def request(self, path, payload):
        day = date.fromisoformat(payload["day"])
        today = date.fromisoformat(payload["today"])
        key = (path, day)
        with self._lock:
            task = self._tasks.get(key)
            if task and task["status"] in {"queued", "loading"}:
                return dict(task)
            if not needs_history(payload):
                return {"status": "ready"} if task else None
            if day > today or day.weekday() >= 5:
                return {"status": "no_session"}
            if task and task["status"] in {"incomplete", "unavailable"} and monotonic() - task["finished"] < RETRY_SECONDS:
                return {"status": task["status"]}
            task = {"status": "queued", "done": 0, "total": len(PRIMARY_CODES)}
            self._tasks[key] = task
            if self._worker is None and not self._stop.is_set():
                self._worker = Thread(target=self._run, name="etf-dated-history", daemon=True)
                self._worker.start()
            return dict(task)

    def close(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            with self._lock:
                key = next((key for key, task in self._tasks.items() if task["status"] == "queued"), None)
                if key is None:
                    self._worker = None
                    return
                self._tasks[key]["status"] = "loading"
            path, day = key
            try:
                status = self._download(path, day, key)
            except (requests.RequestException, sqlite3.Error, OSError, ValueError) as error:
                LOG.warning("ETF history for %s: %s", day, error)
                status = "unavailable"
            with self._lock:
                self._tasks[key].update(status=status, finished=monotonic())

    def _download(self, path, day, key):
        init_db(path)
        payload = dashboard_data(path, day.isoformat())
        if not needs_history(payload):
            return "ready"
        today = date.fromisoformat(payload["today"])
        replies = 0
        sources = [eastmoney_history, sina_history]
        with closing(connect(path)) as db, requests.Session() as client:
            client.headers["User-Agent"] = "Mozilla/5.0"
            oldest = day - timedelta(days=LOOKBACK_DAYS)
            cursors = dict.fromkeys(PRIMARY_CODES, min(day, today - timedelta(days=1)))
            while cursors and not self._stop.is_set():
                earlier = {}
                with self._lock:
                    self._tasks[key].update(done=0, total=len(cursors), through=max(cursors.values()).isoformat())
                for index, (code, through) in enumerate(cursors.items(), start=1):
                    if self._stop.wait(REQUEST_DELAY):
                        return "incomplete"
                    try:
                        rows = list(dated_bars(client, FUNDS[code], through, oldest))
                    except (requests.RequestException, KeyError, IndexError, TypeError, ValueError, OverflowError, OSError) as error:
                        LOG.warning("%s dated ETF history through %s: %s", code, through, error)
                        if isinstance(error, requests.HTTPError) and error.response is not None and error.response.status_code in (403, 429):
                            break
                    else:
                        replies += 1
                        with db:
                            db.executemany("INSERT OR IGNORE INTO bars VALUES (?,?,?,?,?,?,?)", rows)
                        if rows:
                            # The page can begin mid-session. Include that day again on the next page.
                            first = date.fromisoformat(min(row[1] for row in rows))
                            cursor = min(first, through - timedelta(days=1))
                            if cursor > oldest:
                                earlier[code] = cursor
                    with self._lock:
                        self._tasks[key]["done"] = index
                assessment = dashboard_data(path, day.isoformat())
                if not needs_history(assessment):
                    return "ready"
                if assessment["assessment"].get("reason") == "missing_bars":
                    break
                cursors = earlier
            with self._lock:
                self._tasks[key].update(done=0, total=len(PRIMARY_CODES), through=day.isoformat())
            for index, code in enumerate(PRIMARY_CODES, start=1):
                if self._stop.is_set() or (index > 1 and self._stop.wait(REQUEST_DELAY)):
                    return "incomplete"
                fund = FUNDS[code]
                for source in sources.copy():
                    try:
                        rows = list(source(client, fund, today, through=day))
                    except (requests.RequestException, KeyError, TypeError, ValueError) as error:
                        LOG.warning("%s ETF history for %s (%s): %s", code, day, source.__name__, error)
                        if isinstance(error, requests.HTTPError) and error.response is not None and error.response.status_code in (403, 429):
                            sources.remove(source)
                        continue
                    replies += 1
                    if self._stop.is_set():
                        return "incomplete"
                    with db:
                        db.executemany("INSERT OR IGNORE INTO bars VALUES (?,?,?,?,?,?,?)", rows)
                    dates = {row[1] for row in rows}
                    if day.isoformat() in dates and len(dates) > MIN_DAYS:
                        sources.remove(source)
                        sources.insert(0, source)
                        break
                with self._lock:
                    self._tasks[key]["done"] = index
        if not needs_history(dashboard_data(path, day.isoformat())):
            return "ready"
        return "incomplete" if replies else "unavailable"
