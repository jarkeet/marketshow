"""Model E early warnings. Forward returns belong only to the separate review."""
import numpy as np
import pandas as pd


BENCHMARKS = ("hs300", "sz50", "zz500", "zz1000")
WATCH, EARLY, FULL, OFF = "压力观察", "快速预警", "原版确认", "常态"


def fast_inputs(panel, signals):
    market = panel["hs300"]["prices"]
    close = market.close
    above, rising = {}, {}
    for slug, asset in panel.items():
        if asset["kind"] == "跨境":
            continue
        p = asset["prices"]
        valid = (p.index - p.val_date).dt.days <= 14
        ma20 = p.close.rolling(20).mean()
        above[slug] = (p.close > ma20).astype(float).where(valid & ma20.notna())
        daily = p.close.pct_change(fill_method=None)
        rising[slug] = (daily > 0).astype(float).where(valid & daily.notna())
    pool = pd.DataFrame(above).reindex(market.index)
    moves = pd.DataFrame(rising).reindex(market.index)
    f = signals[["phase", "fg", "dd"]].copy()
    f["close"] = close
    f["count"] = pool.count(axis=1)
    f["breadth20"] = pool.mean(axis=1).where(f["count"] >= 8)
    f["rise"] = moves.mean(axis=1).where(moves.count(axis=1) >= 8)
    f["jump"] = f.breadth20 - f.breadth20.rolling(10, min_periods=5).min()
    f["value"] = (f.dd <= -.12) | (market.val_pct <= .30)
    f["pressure"] = f.value.astype(int) + (f.fg <= 25).astype(int) + (f.breadth20 <= .20).astype(int)
    f["ma5"] = close.rolling(5).mean()
    f["low5"] = close.rolling(5).min()
    f["r1"] = close.pct_change()
    f["r3"] = close.pct_change(3)
    return f


def stages(inputs, rise_cut=.70):
    # V1 has priority, including exits. No early trade can restart on its own exit day.
    last_pressure = last_early = -1000
    started, floor = None, None
    previous = OFF
    records = []
    for i, row in enumerate(inputs.itertuples()):
        event = ""
        if row.pressure >= 2:
            last_pressure = i
        ready = i - last_pressure < 20
        thrust = row.r1 >= .015 or (row.r3 >= .02 and row.jump >= .20)
        eligible = (ready and i - last_early >= 20 and np.isfinite(row.breadth20)
                    and row.close > row.ma5 and row.rise >= rise_cut and thrust
                    and np.isfinite(row.fg) and row.fg < 80)
        stage = WATCH if ready else OFF
        if row.phase == "修复中":
            stage = FULL
            if previous != FULL:
                event = "升级确认" if started is not None else "直接确认"
            started = floor = None
        elif previous == FULL:
            event = "确认退出"
        elif started is not None:
            if row.close < floor:
                event = "跌破防线"
            elif not np.isfinite(row.fg) or not np.isfinite(row.breadth20):
                event = "数据缺失"
            elif row.fg >= 80:
                event = "情绪过热"
            elif i-started >= 10:
                event = "到期未确认"
            if event:
                started = floor = None
            else:
                stage = EARLY
        elif eligible:
            started = last_early = i
            floor = max(row.low5, row.close * .97)
            stage = event = EARLY
        records.append(dict(stage=stage, change=event, floor=floor, remaining=10-(i-started) if started is not None else None,
                            watch_age=i-last_pressure if ready else None, cooldown=max(0, 20-(i-last_early)),
                            thrust=thrust))
        previous = stage
    return pd.DataFrame(records, index=inputs.index)


def candidates(panel, items, day):
    """Only consider positions already supported by trusted default models, not new picks."""
    picks = []
    for item in items:
        if (not item["current"] or item["kind"] == "跨境" or item["support"] < .30
                or not item["trusted"]):
            continue
        close = panel[item["slug"]]["prices"].close.loc[:day].tail(5)
        if len(close) < 5 or close.iloc[-1] <= close.mean():
            continue
        votes = [k[-1].upper() for k in item["trusted"] if item["votes"][k] >= .30]
        if votes:
            picks.append(dict(slug=item["slug"], models=votes, support=item["support"]))
    return sorted(picks, key=lambda a: (-len(a["models"]), -a["support"], a["slug"]))[:3]


def alert_review(st, market, first, last):
    """Keep unconfirmed alerts in the denominator; never pair an expired alert with a later entry."""
    tape = st.loc[:last]
    px = market.loc[:last]
    rows = []
    for signal in tape.index[tape.change == EARLY]:
        i = tape.index.get_loc(signal)
        k = i + 1
        if k >= len(tape) or tape.index[k] < first:
            continue
        entry = px.open.iloc[k]
        outcome = tape.change.iloc[k:k+10]
        outcome = outcome[outcome != ""]
        exit_day = outcome.index[0] if len(outcome) else None
        result = outcome.iloc[0] if len(outcome) else "观察中"
        exit_index = tape.index.get_loc(exit_day) + 1 if exit_day is not None else None
        actual = px.open.iloc[exit_index]/entry-1 if exit_index is not None and exit_index < len(px) else None
        rows.append(dict(day=str(signal.date()), entry=str(tape.index[k].date()), outcome=result,
                         until=str(exit_day.date()) if exit_day is not None else None,
                         lead=exit_index-k if result == "升级确认" else None, move=actual,
                         future10=px.close.iloc[k+9]/entry-1 if k+10 <= len(px) else None,
                         low=px.close.iloc[k:exit_index].min()/entry-1))
    completed = [r for r in rows if r["move"] is not None]
    leads = [r["lead"] for r in rows if r["lead"] is not None]
    eligible = tape.change.iloc[max(0, tape.index.get_loc(first)-1):-1]
    return dict(rows=rows, n=len(rows), complete=len(completed), paired=len(leads),
                confirmed=int(eligible.isin(["升级确认","直接确认"]).sum()),
                median=float(np.median(leads)) if leads else None,
                positive=sum(r["move"] > 0 for r in completed),
                mean=np.mean([r["move"] for r in completed]) if completed else None,
                stopped=sum(r["outcome"] == "跌破防线" for r in rows))


def plans(panel, stages_df, dates, pick_at, include_early=True, delay=0):
    """Separate tactical accounts. Common fixed exposure budget, idle cash earns zero."""
    modes = [s for s in BENCHMARKS if s in panel] + ["assist"]
    schedules = {s:{} for s in modes}
    events = {}
    prior = OFF
    index = stages_df.index
    for i in range(index.get_loc(dates[0])-1, index.get_loc(dates[-1])-delay):
        stage = stages_df.stage.iloc[i]
        weight = .20 if stage == FULL else .05 if stage == EARLY and include_early else 0.
        if (stage == prior or (not weight and prior not in (EARLY, FULL))):
            continue
        signal, day = index[i], index[i+1+delay]
        env = dict(date=str(signal.date()), cap=weight)
        picks = pick_at(signal) if weight else []
        for mode in modes:
            if mode == "assist":
                targets = {a["slug"]: weight/len(picks) for a in picks}
            else:
                df = panel[mode]["prices"]
                targets = {mode: weight} if weight and signal in df.index else {}
            schedules[mode][day] = dict(env=env, targets=targets, reason=stages_df.change.iloc[i] or stage)
        if stage == EARLY and include_early:
            events[str(signal.date())] = picks
        prior = stage if weight else OFF
    return schedules, events


def remove_best_alert(run, plan):
    """Delete one early-only position and retain any subsequent full confirmation.

    Early positions start in cash and remain unchanged until the next decision.
    Rank open-to-open account returns after entry fees, before exit fees.
    """
    best, remove = 0., None
    for trade, close in zip(run["journal"], run["journal"][1:]):
        if (trade["reason"] != EARLY or not trade["target"]
                or trade["skipped"] or close["skipped"]):
            continue
        ratio = close["before"] / trade["before"]
        if ratio - 1 > best:
            best, remove = ratio - 1, pd.Timestamp(trade["day"])
    if remove is None:
        return None, None
    return {k:v for k,v in plan.items() if k != remove}, plan[remove]["env"]["date"]
