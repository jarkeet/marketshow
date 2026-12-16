"""Event research only. Future labels are built after clipping to the observation date."""
import numpy as np
import pandas as pd

HORIZONS = (20, 60, 120, 250)
NAMES = {
    "cheap": "估值分位 ≤ 25%",
    "bottom": "价格区间 ≤ 25%",
    "fear": "核心情绪 ≤ 25",
    "broad": "指数广度 ≥ 60%",
    "active": "宽基量能分 ≥ 60",
    "up": "中期上行",
    "repair": "低位修复",
    "leader": "趋势领涨",
    "risk": "风险升温",
}


def starts(flag, gap=120):
    """First close entering a state, with a fixed forward-only cooldown."""
    v = np.asarray(flag, dtype=bool)
    last = -gap
    for i in np.flatnonzero(v & ~np.roll(v, 1)):
        if i and i-last >= gap:
            yield int(i)
            last = i


def rallies(close, valid):
    """Retrospective labels. First +20% from a trailing 120-session trough.
    After a hit require a new trough after the hit and a 120-session separation.
    """
    floor = close.rolling(120).min()
    ix = np.flatnonzero(close >= 1.2*floor)
    prev = -120
    c = close.to_numpy()
    for i in ix:
        if i-prev < 120:
            continue
        low = i-119+int(np.argmin(c[i-119:i+1]))
        if low <= prev or low < 10 or not valid[low-10:i+1].all():
            continue
        prev = i
        # Allow an alert up to 10 days before the trough through the first +10% close.
        limit = low+int(np.argmax(c[low:i+1] >= c[low]*1.1))
        yield low, limit, i


def evaluate(frame, start, end):
    f = frame.loc[:end]
    dates, c = f.index, f.close
    data = {}
    if len(f) < 2:
        return data
    cost = .00025
    entry = f.open.shift(-1)
    returns = {h: (c.shift(-h)/entry * (1-cost)**2 - 1).to_numpy() for h in HORIZONS}
    maximum = (c.rolling(120).max().shift(-120)/entry-1).to_numpy()
    minimum = (c.rolling(120).min().shift(-120)/entry-1).to_numpy()
    period = dates >= start
    for key in NAMES:
        available = f[key].notna().to_numpy() & period
        active = f[key].fillna(0).to_numpy() == 1
        alerts = np.array([i for i in starts(active) if available[i] and pd.notna(f[key].iat[i-1])], dtype=int)
        # Compare each instrument only with its own evaluable dates.
        series = {}
        for h in HORIZONS:
            base = returns[h][available & np.isfinite(returns[h])]
            sample = alerts[np.isfinite(returns[h][alerts])]
            series[h] = (returns[h][sample], base)
        complete = alerts[np.isfinite(maximum[alerts])]
        control = maximum[available & np.isfinite(maximum)]
        marks = list(rallies(c, available))
        seen = sum(bool(((alerts >= lo-10) & (alerts <= stop)).any()) for lo,stop,_ in marks)
        events = [dict(day=dates[i], entry=dates[i+1], r=returns[120][i], high=maximum[i],
                       low=minimum[i]) for i in complete]
        data[key] = dict(series=series, hits=int((maximum[complete]>=.2).sum()),
                         base_hits=int((control>=.2).sum()), worst=minimum[complete],
                         rallies=len(marks), seen=seen, events=events, alerts=len(alerts))
    return data


def summarize(studies):
    def rate(n,d):
        return n/d if d else None

    out = []
    for key,label in NAMES.items():
        group = [s[key] for s in studies if key in s]
        if not group:
            continue
        def total(k):
            return sum(g[k] for g in group)
        horizons = {}
        for h in HORIZONS:
            pairs = [g["series"][h] for g in group]
            values = np.concatenate([v for v,_ in pairs])
            count = len(values)
            # Same asset mix as the alert sample. No overweighting of long histories.
            ref = sum(len(v)*b.mean() for v,b in pairs if len(v))
            horizons[h] = dict(n=count, mean=rate(values.sum(),count),
                               ref=rate(ref,count), win=rate(int((values>0).sum()),count),
                               median=float(np.median(values)) if count else None)
        low = np.concatenate([g["worst"] for g in group])
        ref_hit = sum(len(g["worst"])*g["base_hits"]/len(g["series"][120][1])
                      for g in group if len(g["worst"]))
        out.append(dict(key=key,name=label,horizons=horizons,alerts=total("alerts"),
                        dates=len({v["day"] for g in group for v in g["events"]}),
                        hits=total("hits"), hit=rate(total("hits"),len(low)),
                        ref_hit=rate(ref_hit,len(low)), seen=total("seen"), rallies=total("rallies"),
                        worst=float(np.median(low)) if len(low) else None,
                        assets=sum(bool(len(g["worst"])) for g in group)))
    return out


def study(panel, start, end, slug=""):
    studies = {}
    events = []
    for s, asset in panel.items():
        if asset["kind"] == "跨境" or (slug and s != slug):
            continue
        stats = evaluate(asset["frame"], start, end)
        studies[s] = stats
        for key,row in stats.items():
            events.extend(dict(**v, slug=s, name=asset["name"], rule=NAMES[key]) for v in row["events"])
    return dict(start=start, end=end, rows=summarize(studies.values()),
                events=sorted(events, key=lambda v:v["day"], reverse=True),
                by_asset={s:summarize([g]) for s,g in studies.items()} if not slug else {})
