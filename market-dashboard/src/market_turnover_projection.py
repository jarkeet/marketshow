"""Estimate full-session A-share turnover from historical intraday profiles."""

from datetime import time
import math
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile

import numpy as np
import pandas as pd
import requests


HISTORY_DAYS = 20
FIRST_PROJECTION = time(9, 35)
CLOSE = time(15)
PROFILE_COLUMNS = ["day", "minute", "fraction"]
FIVE_MINUTE_ENDS = tuple(range(575, 691, 5)) + tuple(range(785, 901, 5))
LUNCH_INDEX = FIVE_MINUTE_ENDS.index(690)
PROFILE_MINUTES = FIVE_MINUTE_ENDS[:LUNCH_INDEX + 1] + (780,) + FIVE_MINUTE_ENDS[LUNCH_INDEX + 1:]
EASTMONEY_HISTORY = "https://push2his.eastmoney.com/api/qt/stock/kline/get"


def market_minute(now):
    minute = now.hour * 60 + now.minute + now.second / 60
    if 690 <= minute <= 780:
        return 690
    return min(900, max(570, minute))


def _fetch_market_bars(client, code, days):
    response = client.get(EASTMONEY_HISTORY, params={
        "secid": code, "klt": 5, "fqt": 0, "lmt": 1600, "end": "20500101",
        "fields1": "f1,f2,f3,f4,f5,f6", "fields2": "f51,f57",
    }, timeout=8)
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or data.get("code") != code.split(".")[1] or not data.get("klines"):
        raise ValueError(f"东方财富未返回 {code} 的五分钟成交额")
    bars = {}
    for row in data["klines"]:
        stamp, amount = row.split(",")
        day, clock = stamp.split()
        if day not in days:
            continue
        hour, minute = map(int, clock.split(":"))
        key = (day, hour * 60 + minute)
        value = float(amount)
        if key in bars or not math.isfinite(value) or value < 0:
            raise ValueError(f"{code} 五分钟成交额异常：{stamp}")
        bars[key] = value / 1e8
    return bars


def _fetch_profiles(completed):
    days = dict(zip(completed["day"], completed["amount_yi"]))
    with requests.Session() as client:
        client.headers.update({"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"})
        sh = _fetch_market_bars(client, "1.000001", days)
        sz = _fetch_market_bars(client, "0.399106", days)
    rows = []
    for day, official_close in days.items():
        keys = [(day, minute) for minute in FIVE_MINUTE_ENDS]
        if not all(key in sh and key in sz for key in keys):
            continue
        cumulative = np.cumsum([sh[key] + sz[key] for key in keys])
        close = cumulative[-1]
        # Index turnovers are proxies. Reject incomplete or incompatible daily scopes.
        if close <= 0 or abs(close / official_close - 1) > 0.05:
            continue
        rows.extend(zip([day] * len(keys), FIVE_MINUTE_ENDS, cumulative / close))
    return pd.DataFrame(rows, columns=PROFILE_COLUMNS)


def _load_profiles(path, completed):
    try:
        cached = pd.read_csv(path, usecols=PROFILE_COLUMNS, dtype={"day": str, "minute": int, "fraction": float})
        cached = cached[cached.day.isin(completed.day)].copy()
    except (OSError, ValueError, pd.errors.ParserError):
        cached = pd.DataFrame(columns=PROFILE_COLUMNS)

    if (not cached.empty and cached.day.max() == completed.day.iloc[-1]
            and cached.day.nunique() >= min(15, len(completed))):
        return cached

    try:
        fresh = _fetch_profiles(completed)
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        print(f"[WARN] historical turnover profile refresh failed: {error}")
        return cached
    if fresh.empty:
        return cached

    profiles = fresh if cached.empty else pd.concat([cached, fresh], ignore_index=True)
    profiles = profiles.drop_duplicates(["day", "minute"], keep="last")
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".turnover-profile-", delete=False) as handle:
            temporary_path = Path(handle.name)
        try:
            profiles.to_csv(temporary_path, index=False)
            temporary_path.replace(path)
        finally:
            temporary_path.unlink(missing_ok=True)
    except OSError as error:
        print(f"[WARN] historical turnover profile cache could not be saved: {error}")
    return profiles


def project_full_day_turnover(actual, progress, typical_total):
    """Blend typical and current pace for the untraded portion of the session."""
    if not (math.isfinite(actual) and actual >= 0 and 0 < progress <= 1
            and math.isfinite(typical_total) and typical_total > 0):
        raise ValueError("全天成交额估算需要有效的累计成交额、进度和历史基准")
    remaining_fraction = 1 - progress
    # 今日成交节奏采用 progress 权重，乘开后可消掉 actual / progress 的分母。
    return actual + remaining_fraction * (typical_total * remaining_fraction + actual)


def turnover_projection(now, actual, turnover, cache_path, recent_progress=()):
    today = pd.Timestamp(now.date())
    by_date = turnover.assign(date=turnover.date.dt.normalize()).drop_duplicates("date", keep="last")
    valid_amount = by_date.amount_yi.gt(0) & np.isfinite(by_date.amount_yi)
    if now.time() >= CLOSE:
        confirmed = by_date.loc[by_date.date.eq(today) & valid_amount, "amount_yi"]
        amount = float(confirmed.iloc[-1]) if not confirmed.empty else actual
        return amount, "全天实际成交额", None, 0
    if now.time() < FIRST_PROJECTION:
        return float("nan"), "09:35 后开始全天预估", None, 0

    completed = by_date.loc[by_date.date.lt(today) & valid_amount, ["date", "amount_yi"]]
    completed = completed.sort_values("date").tail(HISTORY_DAYS)
    if completed.empty:
        return float("nan"), "历史成交额不足，暂不估算", None, 0
    completed = completed.assign(day=completed.date.dt.strftime("%Y-%m-%d"))
    profiles = _load_profiles(Path(cache_path), completed)
    minute = market_minute(now)
    samples = []
    for _, session in profiles.groupby("day"):
        session = session.sort_values("minute")
        if tuple(session.minute) == FIVE_MINUTE_ENDS:
            fractions = session.fraction.to_numpy(dtype=float)
            if np.isfinite(fractions).all() and 0 < fractions[0] <= 1 and fractions[-1] == 1 and (np.diff(fractions) >= 0).all():
                fractions = np.insert(fractions, LUNCH_INDEX + 1, fractions[LUNCH_INDEX])
                samples.append(float(np.interp(minute, PROFILE_MINUTES, fractions)))
    if len(samples) < 5:
        if len(recent_progress) > len(samples):
            samples = list(recent_progress)
        method = f"近 {len(samples)} 日同期成交进度（样本较少）"
    else:
        method = f"近 {len(samples)} 日同期成交进度中位数"
    if len(samples) < 2:
        return float("nan"), "历史成交进度不足，暂不估算", None, len(samples)
    progress = median(samples)
    result = project_full_day_turnover(actual, progress, float(completed.amount_yi.median()))
    return result, method, progress, len(samples)
