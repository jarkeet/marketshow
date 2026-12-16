"""Causal market signals and two research sleeves for the low-frequency radar."""
import numpy as np
import pandas as pd


def phases(frame):
    """Use only data observable at each close. A stress observation expires after 40 sessions."""
    active = watch = -1000
    last_entry = -1000
    regimes = []
    for i, row in enumerate(frame.itertuples()):
        reason = ""
        if active >= 0:
            if row.weak or row.fg >= 80 or i - active >= 120 or not np.isfinite(row.fg):
                active = watch = -1000
                reason = "修复退出"
        if active < 0 and row.stress:
            watch = i
        if (active < 0 and i-watch < 40 and i-last_entry >= 60
                and row.confirm and 20 < row.fg < 80):
            last_entry = active = i
            reason = "修复确认"
        state = "修复中" if active >= 0 else "等待确认" if i-watch < 40 else "常态"
        regimes.append((state, reason, i-watch if watch >= 0 and state != "常态" else None))
    return pd.DataFrame(regimes, index=frame.index, columns=["phase", "event", "age"])


def market_signals(panel, mood):
    market = panel["hs300"]["prices"]
    days, close = market.index, market.close
    # Quotes count only on observed sessions, never forward-fill suspended constituents.
    breadth = {}
    for slug, asset in panel.items():
        df = asset["prices"]
        if asset["kind"] != "跨境":
            breadth[slug] = (df.close > df.ma_mid).astype(float).where(
                (df.index - df.val_date).dt.days <= 14)
    pool = pd.DataFrame(breadth).reindex(days)
    f = pd.DataFrame(index=days)
    f["count"] = pool.count(axis=1)
    f["breadth"] = pool.mean(axis=1).where(f["count"] >= 8)
    f["recovery"] = f.breadth - f.breadth.rolling(20, min_periods=10).min()
    f["dd"] = close / close.rolling(250, min_periods=120).max() - 1
    f["ma20"] = close.rolling(20).mean()
    f["above"] = close > f.ma20
    prior = mood.rename("fg").to_frame()
    prior.index = prior.index.astype(days.dtype)
    f["fg"] = pd.merge_asof(pd.DataFrame(index=days), prior,
                            left_index=True, right_index=True, allow_exact_matches=False,
                            tolerance=pd.Timedelta(days=10)).fg
    f["stress"] = ((f.dd <= -.15) | (market.val_pct <= .25)) & (f.fg <= 20)
    f["confirm"] = f.above & (f.breadth >= .50) & (f.recovery >= .20)
    f["weak"] = (close < f.ma20).rolling(5).sum() == 5
    f["rotation"] = (market.trend >= 2) & (f.breadth >= .55) & (f.fg < 80) & (f.fg > 20)
    f = f.join(phases(f))
    # A persistent regime flip or a newly extreme mood matters, not each ranking change.
    direction = (market.trend >= 2).astype(int).rolling(5).sum()
    regime = direction.where(direction.isin([0, 5])).ffill()
    f["switch"] = regime.diff().abs() == 5
    f["extreme"] = ((f.fg >= 80) & (f.fg.shift() < 80)) | ((f.fg <= 20) & (f.fg.shift() > 20))
    return f


def schedule(signals, interval=20, include_recovery=True):
    """Common decision clock for all variants. Signal close -> next available open."""
    cooldown = -100
    triggers = {}
    for i, row in enumerate(signals.itertuples()):
        reason = row.event if include_recovery else ""
        if not reason and i - cooldown >= interval:
            reason = "大盘趋势切换" if row.switch else "情绪进入极端" if row.extreme else ""
        if reason:
            cooldown = i
            triggers[row.Index] = reason
    return triggers


def rotation_weights(items, vol):
    """F: leaders with positive absolute and benchmark-relative strength, inverse risk weights."""
    base = next(a["strength"] for a in items if a["slug"] == "hs300")
    eligible = [a for a in items if a["kind"] == "行业" and a["current"] and a["trend"] >= 2
                and a["strength"] > max(0., base) and vol.get(a["slug"], 0) > 0]
    leaders = sorted(eligible, key=lambda a: a["rank"])[:3]
    inv = {a["slug"]: 1 / vol[a["slug"]] for a in leaders}
    return {k: min(.5, w / sum(inv.values())) for k, w in inv.items()}


def augment(base, variant, e_on, leaders):
    """At most 20 percentage points per sleeve. Existing weights always take priority."""
    weights = base["targets"].copy()
    room = max(0., base["env"]["cap"] - sum(weights.values()))
    sleeves = {}
    if "E" in variant and e_on:
        sleeves["E"] = {"hs300": 1.}
    if "F" in variant and leaders:
        sleeves["F"] = leaders
    budget = min(.20, room / max(1, len(sleeves)))
    added = {}
    for key, sleeve in sleeves.items():
        added[key] = 0.
        for slug, share in sleeve.items():
            old = weights.get(slug, 0.)
            size = min(max(.25-old, 0.), budget * share)
            if size > 1e-9:
                weights[slug] = old + size
                added[key] += size
    return weights, added


def event_review(signals, market, first, last, rotation=False):
    """Outcome labels are computed separately and never enter signals or model selection."""
    prices = market.loc[:last]
    events = []
    start = market.index.get_loc(first)
    active = signals.rotation if rotation else signals.phase == "修复中"
    onset = active & ~active.shift(fill_value=False) if rotation else signals.event == "修复确认"
    next_entry = 0
    for day in signals.index[onset]:
        k = market.index.get_loc(day) + 1
        if k < next_entry:
            continue
        next_entry = k + 60
        if not start <= k < len(prices):
            continue
        entry = prices.open.iloc[k]
        item = dict(signal=str(day.date()), entry=str(prices.index[k].date()))
        for horizon in (20, 60, 120):
            item[str(horizon)] = prices.close.iloc[k + horizon - 1] / entry - 1 if k+horizon <= len(prices) else None
        item["low"] = prices.close.iloc[k:k+60].min()/entry-1 if k+60 <= len(prices) else None
        events.append(item)
    outcomes = [x["60"] for x in events if x["60"] is not None]
    unconditional = (prices.close.shift(-59) / prices.open - 1).iloc[start:].dropna()
    # Ex-post coverage diagnostic only: first qualifying start then skip 60 sessions.
    rallies = []
    next_allowed = start
    for day, gain in unconditional[unconditional >= .10].items():
        k = market.index.get_loc(day)
        if k < next_allowed:
            continue
        next_allowed = k + 60
        # Count entries already active on day one or confirmed for the first 20 opens.
        early = active.iloc[k-1:k+19]
        rallies.append(dict(day=str(day.date()), gain=gain,
                            caught=bool(early.any())))
    return dict(events=events, n=len(outcomes), wins=sum(x > 0 for x in outcomes),
                large=sum(x >= .10 for x in outcomes), rallies=rallies,
                mean=np.mean(outcomes) if outcomes else None,
                median=np.median(outcomes) if outcomes else None,
                all_mean=unconditional.mean() if len(unconditional) else None)
