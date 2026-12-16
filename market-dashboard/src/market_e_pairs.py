"""Paired E diagnostics. Never select a different rule for a particular index."""
import numpy as np
import pandas as pd

import market_recovery as e

BASE_COST = .00025
TOL = 1e-9


def profiles(inputs, states):
    """Daily indications, not orders. The model weights below are applied at the following open."""
    early = states.stage.eq(e.EARLY)
    # Require participation on the first day or recovery that survives a second close.
    above = inputs.close > inputs.ma5
    strong = (inputs.rise >= .85) & (inputs.r1 >= .02)
    held = above & above.shift(fill_value=False) & early.shift(fill_value=False)
    watch = states.stage.eq(e.WATCH)
    full = states.stage.eq(e.FULL)
    available = inputs.fg.notna() & inputs.breadth20.notna() & (inputs.fg < 80)
    out = pd.DataFrame(index=inputs.index)
    for name, gate in [
        ("fast", above),
        ("balanced", above & (strong | held)),
        ("strict", held & (inputs.breadth20 >= .5) & (inputs.fg > 20)),
    ]:
        # Confirm once per alert. Local trend and the original exit still take priority.
        start = early & gate & available
        armed = start.groupby((~early).cumsum()).cummax() & early
        out[name] = np.select([full, armed, watch], [2, 1, -1], default=0)
        out.loc[~available, name] = 0
    return out


def align(signals, prices):
    """Use only market and local closes strictly before this index's execution date."""
    idx = prices.index
    prior = signals.index.searchsorted(idx, side="left") - 1
    valid = (prior >= 0) & ((idx - signals.index[prior.clip(min=0)]).days <= 10)
    local = prices.close
    fresh = pd.Series((idx - prices.val_date).dt.days <= 14, index=idx)
    # Entry/exit hysteresis for trend confirmation avoids repeated single-day trades.
    weak = local < local.rolling(20).mean()
    below = (weak & weak.shift(fill_value=False)).shift(fill_value=False).to_numpy()
    above = (local > local.rolling(5).mean()).shift(fill_value=False).to_numpy()
    valid &= fresh.shift(fill_value=False).to_numpy()
    result = {}
    for key in signals:
        phase = np.where(valid, signals[key].to_numpy()[prior.clip(min=0)], 0)
        result[key] = np.select([(phase == -1) & below, (phase == 1) & above,
                                 (phase == 2) & above], [.75, 1.10, 1.20], default=1.)
    return result


def adjustment(pos, multiplier):
    # E cannot initiate a position, use leverage, or buy on a base-model reduction.
    w = np.minimum(1., pos * multiplier)
    reducing = np.flatnonzero(np.diff(pos) < -TOL) + 1
    for i in reducing:
        w[i] = min(w[i], w[i-1])
    return w


def factors(overnight, intraday, weights, cost):
    old = np.r_[0., weights[:-1]]
    return (1 + old*overnight) * (1 - cost*np.abs(weights-old)) * (1 + weights*intraday)


def metrics(returns, w, years, previous=0.):
    nav = np.r_[1., np.cumprod(returns)]
    trades = np.abs(np.diff(w, prepend=previous))
    return dict(total=nav[-1]-1, cagr=nav[-1]**(1/years)-1 if years >= 1 else None,
                dd=(nav/np.maximum.accumulate(nav)-1).min(), exposure=float(w.mean()),
                turnover=trades.sum(), trade_days=int((trades > TOL).sum()))


def difference(orig, alt):
    gain, safer = alt["total"]-orig["total"], alt["dd"]-orig["dd"]
    return dict(gain=gain, safer=safer, both=gain>TOL and safer>TOL)


def episodes(w, ref, gap=10):
    # Merge overlapping effects within ten sessions, including sparse adjustments.
    ix = np.flatnonzero(np.abs(w-ref)>TOL)
    if not len(ix):
        return []
    return [(int(x[0]), int(x[-1])+1) for x in np.split(ix, np.flatnonzero(np.diff(ix)>gap)+1)]


def evaluate(dates, night, day, ref, weights, cost, lo, hi):
    """Both legs inherit the previous close's position when measuring a subperiod."""
    sl = slice(lo,hi)
    years = (dates[hi-1]-dates[lo]).days/365.25
    def gross(w, fee=cost):
        return factors(night,day,w,fee)[sl]

    def calc(w, fee=cost):
        return metrics(gross(w, fee), w[sl], years, w[lo-1] if lo else 0.)

    w = weights["balanced"]
    a, b = calc(ref), calc(w)
    r0, r1 = gross(ref), gross(w)
    blocks = episodes(w[sl], ref[sl])
    best = None
    if blocks:
        # Entry and first restoration day both affect returns. Reprice after removing
        # the single most profitable incremental block, retaining the base trades.
        excess = np.log(r1/r0)
        i,j = max(blocks, key=lambda pair: excess[pair[0]:pair[1]+1].sum())
        if excess[i:j+1].sum() > TOL:
            reduced = w.copy()
            reduced[lo+i:lo+j] = ref[lo+i:lo+j]
            best = dict(start=str(dates[lo+i].date()), end=str(dates[lo+j-1].date()),
                        **difference(a, calc(reduced)))
    tests = {k:difference(a, calc(v)) for k,v in weights.items() if k!="balanced"}
    tests["double"] = difference(calc(ref, cost*2), calc(w, cost*2))
    # Same mean exposure, for attribution only; never used to generate trading positions.
    scale = b["exposure"]/a["exposure"] if a["exposure"] > TOL else 1.
    matched = calc(np.minimum(1., ref*scale))
    annual = []
    sub = dates[sl]
    y = sub.year.to_numpy()
    for year in np.unique(y):
        indices = np.flatnonzero(y == year)
        x,z = indices[0],indices[-1]+1
        full = len(indices)>=200 and sub[x].month==1 and sub[z-1].month==12 and sub[z-1].day>=24
        changed = int(np.sum(np.abs(w[sl][x:z]-ref[sl][x:z])>TOL))
        annual.append(dict(year=int(year), full=bool(full), changed=changed,
                           base=r0[x:z].prod()-1, combo=r1[x:z].prod()-1))
    return dict(base=a, combo=b, **difference(a,b), tests=tests, best=best,
                matched=b["total"]-matched["total"], episodes=len(blocks), annual=annual,
                days=int((np.abs(w[sl]-ref[sl])>TOL).sum()))


def evidence(result):
    """Incremental reproducibility, not a profit forecast or a statistical p-value."""
    if not result:
        return dict(level="—", score=None, reason="没有完整历史", n=0, wins=0)
    years = [x for x in result["annual"] if x["full"] and x["changed"]]
    n = len(years)
    wins = sum(x["combo"]-x["base"] > TOL for x in years)
    tests = result["tests"]
    robust = sum(tests[k]["both"] for k in ("fast","strict","delay","double"))
    survives = bool(result["best"] and result["best"]["both"])
    parts = [round(20*min(n/5, result["episodes"]/12,1)), round(25*wins/max(n,1)),
             10*int(result["gain"]>TOL) + 10*int(result["safer"]>TOL),
             5*robust, 10*int(survives), 5*int(result["matched"]>TOL)]
    score = sum(parts)
    if n < 3 or result["episodes"] < 6:
        level, reason, score = "—", "不足3个有效年或6段干预", None
    elif result["both"] and score >= 80 and n>=5 and wins/n >= .6 and survives and robust>=3:
        level, reason = "A", "历史双改善，剔除最佳一段后仍成立"
    elif result["both"] and score >= 60 and wins/n >= .5 and robust>=2 and tests["double"]["both"]:
        level, reason = "B", "历史双改善，跨年或压力表现有待跟踪"
    elif result["gain"]>TOL or result["safer"]>TOL:
        level, reason = "C", "只有单项改善或稳定性有限"
    else:
        level, reason = "D", "没有观察到增益"
    return dict(level=level, reason=reason, score=score, parts=parts, wins=wins, n=n, robust=robust,
                survives=survives, episodes=result["episodes"], gain=result["gain"], safer=result["safer"])


def _walk_forward(asset, key, idx, start, year, night, day, ref, w, result, cost, base_grade):
    # Grades are frozen on the first trading day and are never backfilled into earlier years.
    cache = asset.setdefault("e_years", {})
    cross = asset["kind"] == "跨境"
    enabled = np.zeros(len(idx), dtype=bool)
    grades = {}
    for y in range(idx[start-1].year, year+1):
        left = max(1, idx.searchsorted(pd.Timestamp(y-8,1,1)))
        right = idx.searchsorted(pd.Timestamp(y,1,1))
        if (key,y) not in cache:
            history = (evaluate(idx,night,day,ref,w,BASE_COST,left,right)
                       if right-left >= 600 else None)
            rating = evidence(history)
            original = base_grade(asset["histories"][key],y)["level"]
            if cross:
                rating.update(level="—", score=None, reason="跨境只作观察")
            cache[key,y] = original, rating
        original,rating = cache[key,y]
        trusted = original in ("A","B") and rating["level"] in ("A","B")
        grades[y] = dict(original=original,level=rating["level"],trusted=trusted)
        if trusted:
            enabled[right:idx.searchsorted(pd.Timestamp(y+1,1,1))] = True
    # Inherit the exposure established before the measurement period.
    chosen = np.where(enabled,w["balanced"],ref)
    path = factors(night,day,chosen,cost)[start:]
    years = (idx[-1]-idx[start]).days/365.25
    actual = metrics(path,chosen[start:],years,chosen[start-1])
    calendar = idx[start:].year.to_numpy()
    for row in result["annual"]:
        row.update(grades[row["year"]])
        row["walk"] = path[calendar == row["year"]].prod()-1
    return dict(original=original,rating=rating,trusted=trusted,
                walk=dict(**actual, **difference(result["base"],actual),
                          days=int(np.sum(np.abs(chosen[start:]-ref[start:])>TOL))))


def alert_quality(signals, market, dates):
    """Ex-post HS300 diagnostic. Do not feed these returns into the trading rule."""
    bars = market.loc[dates]
    future = bars.close.shift(-10) / bars.open.shift(-1) - 1
    quality = {}
    for key in signals:
        active = signals[key].eq(1)
        starts = (active & ~active.shift(fill_value=False)).loc[dates]
        sample = future[starts].dropna()
        quality[key] = dict(count=int(starts.sum()), n=len(sample), up=int((sample > 0).sum()),
                            median=float(sample.median()) if len(sample) else None)
    return quality


def study(panel, inputs, states, dates, cost, keys, base_grade):
    signals = profiles(inputs,states)
    rows = []
    for slug, asset in panel.items():
        p = asset["prices"].loc[:dates[-1]]
        if len(p)<2:
            continue
        idx = p.index
        start = max(1, idx.searchsorted(dates[0]))
        if start>=len(p):
            continue
        op,cl = p.open.to_numpy(),p.close.to_numpy()
        night,day = np.r_[0.,op[1:]/cl[:-1]-1],cl/op-1
        mult = align(signals,p)
        year = dates[-1].year
        for key in keys:
            ref = p[key].to_numpy(dtype=float)
            w = {k:adjustment(ref,v) for k,v in mult.items()}
            main = mult["balanced"]
            w["delay"] = adjustment(ref,np.r_[1.,main[:-1]])
            w["risk"] = adjustment(ref,np.minimum(main,1.))
            w["boost"] = adjustment(ref,np.maximum(main,1.))
            result = evaluate(idx,night,day,ref,w,cost,start,len(p))
            rolling = _walk_forward(asset,key,idx,start,year,night,day,ref,w,result,cost,base_grade)
            rows.append(dict(slug=slug,key=key,from_date=str(idx[start].date()),to_date=str(idx[-1].date()),
                             cross=asset["kind"]=="跨境", **rolling, **result))
    quality = alert_quality(signals, panel["hs300"]["prices"], dates)
    return dict(rows=rows, rating_year=dates[-1].year,
                profile=int(signals.at[dates[-1], "balanced"]), quality=quality)
