"""ICE 美元指数及港美股对照日线。按交易所本地日期对齐，不填补休市日。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import logging
import math
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

CACHE = Path(__file__).resolve().parents[1] / "data" / "dollar-index.json"
SYMBOLS = {"dxy": "DX-Y.NYB", "sp": "^GSPC", "hsi": "^HSI"}
SHANGHAI = ZoneInfo("Asia/Shanghai")
_lock = Lock()
_refreshing = False
_snapshot = None


def parse_daily(result, symbol):
    meta = result["meta"]
    if meta["symbol"] != symbol:
        raise ValueError("行情代码不符")
    zone = ZoneInfo(meta["exchangeTimezoneName"])
    prices = {}

    def add(ts, price):
        if isinstance(price, (float, int)) and math.isfinite(price) and price > 0:
            day = datetime.fromtimestamp(ts, zone).date().isoformat()
            prices[day] = round(price, 4)

    for ts, price in zip(result["timestamp"], result["indicators"]["quote"][0]["close"]):
        add(ts, price)
    stamp = meta["regularMarketTime"]
    add(stamp, meta["regularMarketPrice"])
    if len(prices) < 2:
        raise ValueError("日线数据不足")
    return {"rows": sorted(prices.items()), "quoteTime": stamp}


def fetch_history(symbol, previous, now):
    full = not previous or now - previous.get("fullAt", 0) >= 86400
    period = "10y" if full else "1mo"
    response = requests.get(
        "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol, safe=""),
        params={"interval": "1d", "range": period},
        headers={"User-Agent": "Mozilla/5.0"}, timeout=(4, 10),
    )
    response.raise_for_status()
    fresh = parse_daily(response.json()["chart"]["result"][0], symbol)
    if previous and fresh["quoteTime"] < previous["quoteTime"]:
        raise ValueError("行情早于缓存")
    if full and len(fresh["rows"]) < 2000:
        raise ValueError("历史行情不完整")
    if not full:
        prices = dict(previous["rows"])
        prices.update(fresh["rows"])
        fresh["rows"] = sorted(prices.items())
    fresh["fullAt"] = now if full else previous["fullAt"]
    return fresh


def _refresh(old, now):
    global _snapshot, _refreshing
    data = dict(old.get("series", {}))
    errors = []
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {key: pool.submit(fetch_history, symbol, data.get(key), now)
                    for key, symbol in SYMBOLS.items()}
            for key, job in jobs.items():
                try:
                    data[key] = job.result()
                except Exception as exc:
                    logging.warning("美元指数页面 %s 更新失败 %s", key, exc)
                    errors.append(key)
        updated = {"series": data, "errors": errors, "checked": now}
        with _lock:
            _snapshot = updated
        if data:
            CACHE.parent.mkdir(exist_ok=True, parents=True)
            tmp = CACHE.with_suffix(".tmp")
            tmp.write_text(json.dumps(updated, separators=(",", ":")), encoding="utf-8")
            tmp.replace(CACHE)
    except OSError:
        logging.exception("美元指数缓存写入失败")
    finally:
        with _lock:
            _refreshing = False


def snapshot():
    global _refreshing, _snapshot
    current = datetime.now(SHANGHAI)
    now = int(current.timestamp())
    with _lock:
        if _snapshot is None:
            try:
                _snapshot = json.loads(CACHE.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                _snapshot = {}
        interval = 60 if _snapshot.get("errors") else 300
        if not _refreshing and now - _snapshot.get("checked", 0) >= interval:
            _refreshing = True
            Thread(target=_refresh, args=(_snapshot, now), daemon=True).start()
        return {"series": _snapshot.get("series", {}), "errors": _snapshot.get("errors", []),
                "refreshing": _refreshing,
                "nyDay": current.astimezone(ZoneInfo("America/New_York")).date().isoformat()}
