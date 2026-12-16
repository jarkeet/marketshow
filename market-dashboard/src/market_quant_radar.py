"""Low-frequency research. Fixed model defaults, annual evidence, monthly portfolio."""
from datetime import datetime, timedelta
import logging
import threading

import numpy as np
import pandas as pd

import market_quant_backtest as qb
import market_opportunity as opp
import market_recovery as recovery
import market_e_pairs
from market_index_backtest import CACHE_DIR, ONE_WAY_COST_RATE
from market_radar_sync import update_sources

MOOD = CACHE_DIR.parent / "market_fear_greed_history.csv"
KEYS = qb.ORDERED_MODEL_KEYS
LOCK = threading.Lock()
_CACHE = {}
LOG = logging.getLogger(__name__)


def _cutoff(now):
    day = now.date() - timedelta(days=int(now.hour < 17))
    return day - timedelta(days=max(0, day.weekday() - 4))


def sync_radar():
    with LOCK:
        try:
            return update_sources(qb.SPEC_MAP.values(), _cutoff(datetime.now(qb.MARKET_TZ)))
        finally:
            _CACHE.clear()
            qb.clear_quant_caches()


def _drawdown(returns):
    nav = np.r_[1., np.cumprod(1 + returns)]
    return float((nav / np.maximum.accumulate(nav) - 1).min())


def annual_evidence(curve, benchmark):
    """Descriptive matching only. Never use a year's realized exposure to trade that year."""
    if not curve.date.equals(benchmark.date):
        raise ValueError("基准日期不匹配")
    rows = []
    daily = pd.DataFrame({
        "r": curve.nav.pct_change(), "b": benchmark.nav.pct_change(),
        "w": curve.pos, "turn": curve.turnover,
    }).set_index(curve.date).dropna()
    for year, group in daily.groupby(daily.index.year):
        if (len(group) < 200 or group.index[0].month != 1 or group.index[-1].month != 12
                or group.index[-1].day < 24):
            continue
        r = group.r.to_numpy()
        exposure = group.w.mean()
        ref = group.b.to_numpy() * exposure
        net = (1 + r).prod() - 1
        matched = (1 + ref).prod() - 1
        # The existing simulator charges turnover multiplicatively at the open.
        fee = group.turn.to_numpy() * ONE_WAY_COST_RATE
        stressed = ((1 + r) * (1 - 2 * fee) / (1 - fee)).prod() - 1
        rows.append(dict(year=int(year), days=len(group), active=int((group.w > .01).sum()),
                         exposure=exposure, net=net, matched=matched, excess=net - matched,
                         hold=(1 + group.b).prod() - 1, stress=stressed - matched,
                         dd=_drawdown(r), ref_dd=_drawdown(ref)))
    return rows


def grade(rows, year):
    history = [r for r in rows if year - 8 <= r["year"] < year]
    # A year spent entirely in cash is not an independent success.
    valid = [r for r in history if r["active"] >= 20]
    n = len(valid)
    wins = sum(r["excess"] > 0 for r in valid)
    median = float(np.median([r["excess"] for r in valid])) if n else None
    stress = sum(r["stress"] > 0 for r in valid)
    defense = sum(r["dd"] >= r["ref_dd"] for r in valid)
    parts = [round(20 * min(n / 6, 1)), round(30 * wins / max(n, 1)),
             round(20 * min(1, max(0, (median or 0) / .03))),
             round(15 * stress / max(n, 1)), round(15 * defense / max(n, 1))]
    score = sum(parts)
    if n < 3:
        level, reason = "—", "有效年份不足 3 年"
    elif score >= 80 and n >= 5 and wins / n >= .6 and stress / n >= .6 and median > 0:
        level, reason = "A", "跨年及双倍成本检验较稳定"
    elif score >= 60 and wins / n >= .5 and median > 0:
        level, reason = "B", "存在历史支持，稳定性仍待跟踪"
    elif score >= 40:
        level, reason = "C", "超额或跨年一致性有限"
    else:
        level, reason = "D", "暂缺正向证据"
    return dict(level=level, reason=reason, score=score if n >= 3 else None, parts=parts,
                n=n, wins=wins, median=median, stress=stress, defense=defense, history=history)


def _load(slug, cutoff):
    raw, feat, start = qb._get_cached_data(slug)
    bench, _ = qb._run_cached_single(slug, "benchmark", None, {}, ONE_WAY_COST_RATE, 0)
    prices = feat.set_index("date")[["open", "close", "val_pct", "ma_mid", "ma120"]].loc[:cutoff].copy()
    prices["val_date"] = pd.DatetimeIndex(raw.get("val_date", raw.date))[:len(prices)]
    if not prices.index.is_monotonic_increasing or not prices.index.is_unique or prices.empty:
        raise ValueError("行情日期异常")
    close = prices.close
    prices["r60"] = close.pct_change(60)
    prices["r120"] = close.pct_change(120)
    prices["vol"] = close.pct_change().rolling(60).std()
    prices["trend"] = ((close > prices.ma_mid).astype(int) + (close > prices.ma120).astype(int)
                       + (prices.ma_mid > prices.ma_mid.shift(20)).astype(int))
    histories = {}
    for key in KEYS:
        obj, params, _ = qb._parse_model_params(key, None)
        curve, _ = qb._run_cached_single(slug, key, obj, params, ONE_WAY_COST_RATE, 0)
        histories[key] = annual_evidence(curve, bench)
        prices[key] = curve.set_index("date").pos
    prices = prices.iloc[start:]
    if prices.empty:
        raise ValueError("预热期不足")
    spec = qb.SPEC_MAP[slug]
    group = spec["group_id"].split("_")[1]
    kind = ("跨境" if group == "5" or slug == "931637" else
            "宽基" if group == "1" or slug == "zzhl" else "行业")
    return dict(name=spec["name"], code=spec["code"], kind=kind, prices=prices,
                source=raw.attrs.get("fallback_label") or spec["val_label"], histories=histories,
                grades={})


def _environment(panel, mood, day):
    market = panel["hs300"]["prices"].loc[day]
    # Allow a reporting lag; never use the current day's mood at its own close.
    i = mood.index.searchsorted(day) - 1
    stamp = mood.index[i] if i >= 0 else None
    fg = float(mood.iloc[i]) if stamp is not None and (day - stamp).days <= 10 else None
    val, trend = float(market.val_pct), int(market.trend)
    base = .85 if val <= .3 else .65 if val < .8 else .4
    multiplier = 1 if trend >= 2 else .65 if trend == 1 else .4
    mood_cap = .4 if fg is None or fg >= 80 else .55 if fg <= 20 else 1.
    cap = round(min(base * multiplier, mood_cap), 4)
    return dict(date=str(day.date()), fg=fg, fg_date=str(stamp.date()) if stamp is not None else None,
                val=val, trend=trend, base=base, multiplier=multiplier, mood_cap=mood_cap, cap=cap)


def snapshot(panel, mood, day, detail=False):
    env = _environment(panel, mood, day)
    items = []
    for slug, asset in panel.items():
        df = asset["prices"]
        i = df.index.searchsorted(day, side="right") - 1
        if i < 0:
            continue
        point = df.iloc[i]
        current = df.index[i] == day and (day - point.val_date).days <= 14
        year = df.index[i].year
        if year not in asset["grades"]:
            asset["grades"][year] = {key: grade(rows, year) for key, rows in asset["histories"].items()}
        grades = asset["grades"][year]
        votes = {k: float(point[k]) for k in KEYS}
        trusted = [k for k in KEYS if grades[k]["level"] in ("A", "B")]
        # Equal votes, including zero positions. No daily model optimization.
        support = float(np.mean([votes[k] for k in trusted])) if trusted else 0.
        item = dict(slug=slug, name=asset["name"], code=asset["code"], kind=asset["kind"],
                    date=str(df.index[i].date()), val_date=str(point.val_date.date()), current=current, source=asset["source"],
                    trend=int(point.trend), val=float(point.val_pct), r60=float(point.r60),
                    r120=float(point.r120), support=support, votes=votes, trusted=trusted,
                    rank=None, weight=0., strength=.5 * (point.r60 + point.r120))
        if detail:
            item["grades"] = grades
        items.append(item)
    for kind in ("宽基", "行业"):
        group = sorted([a for a in items if a["kind"] == kind and a["current"]],
                       key=lambda a: (-a["strength"], a["slug"]))
        for j, item in enumerate(group):
            item.update(rank=j + 1, count=len(group))
    targets = {}
    for a in sorted(items, key=lambda x: (x["kind"], x["rank"] or 999, x["slug"])):
        slots = 1 if a["kind"] == "宽基" else 3
        if not a["current"]:
            reason = "数据未对齐"
        elif a["kind"] == "跨境":
            reason = "跨境仅观察"
        elif not a["trusted"]:
            reason = "证据待积累"
        elif a["support"] < .3:
            reason = "模型支持不足"
        elif a["trend"] < 2:
            reason = "等待趋势确认"
        elif a["strength"] <= 0 or a["rank"] > max(slots, int(np.ceil(a["count"] / 3))):
            reason = "轮动未入围"
        elif sum(1 for x in items if x["weight"] and x["kind"] == a["kind"]) >= slots:
            reason = "候补观察"
        else:
            reason = "重点观察"
            a["weight"] = targets[a["slug"]] = round(env["cap"] / 4, 6)
        a["reason"] = reason
    return dict(env=env, items=items, targets=targets)


def replay(panel, dates, decisions, cost):
    """Trade prior closes at the next open. Mark holdings daily, retain cash."""
    cash, units, last = 1., {}, {}
    navs, journal, exposures = [], [], []
    fees = turnover = 0.
    missing = set()
    for day in dates:
        quotes = {}
        for slug in set(units) | set(decisions.get(day, {}).get("targets", {})):
            asset = panel[slug]
            if "quotes" not in asset:
                df = asset["prices"]
                asset["quotes"] = dict(zip(df.index, zip(df.open, df.close)))
            if day in asset["quotes"]:
                quotes[slug] = asset["quotes"][day]
            else:
                missing.add((slug, day))
        if day in decisions:
            decision = decisions[day]
            target = decision["targets"]
            locked = sum(units[s] * last[s] for s in units if s not in quotes)
            before = cash + locked + sum(units.get(s, 0.) * p[0] for s, p in quotes.items())
            desired = {s: before * target.get(s, 0.) for s in quotes}
            scale = min(1., max(0., before - locked) / max(sum(desired.values()), 1e-12))
            changes = {}
            for s, (op, _) in quotes.items():
                old = units.get(s, 0.) * op
                new = desired[s] * scale
                delta = new - old
                cash -= delta + abs(delta) * cost
                fees += abs(delta) * cost
                turnover += abs(delta) / before
                if new:
                    units[s] = new / op
                else:
                    units.pop(s, None)
                if abs(delta) > 1e-10:
                    changes[s] = delta / before
            journal.append(dict(day=str(day.date()), signal=decision["env"]["date"], before=before,
                                reason=decision.get("reason", ""), added=decision.get("added", {}),
                                cap=decision["env"]["cap"], target=target, changes=changes,
                                skipped=list((set(target) | set(units)) - quotes.keys())))
        last.update({s: p[1] for s, p in quotes.items()})
        navs.append(cash + sum(u * last[s] for s, u in units.items()))
        exposures.append(1 - cash/navs[-1])
    return dict(navs=navs, journal=journal, fees=fees, turnover=turnover, gaps=len(missing),
                exposure=np.mean(exposures), holdings={s: u * last[s] / navs[-1] for s, u in units.items()})


def _stats(navs, years):
    arr = np.r_[1., navs]
    return dict(total=navs[-1] - 1, cagr=navs[-1] ** (1 / years) - 1 if years >= 1 else None,
                dd=(arr / np.maximum.accumulate(arr) - 1).min())


def _opportunity(panel, mood, signals, day, memo):
    if day not in memo:
        base = snapshot(panel, mood, day)
        row = signals.loc[day]
        vol = {s: a["prices"].at[day, "vol"] for s, a in panel.items() if day in a["prices"].index}
        leaders = opp.rotation_weights(base["items"], vol) if row.rotation else {}
        memo[day] = dict(env=base["env"], targets=base["targets"], leaders=leaders,
                         recovery=row.phase == "修复中")
    return memo[day]


def _annual(dates, navs):
    years = {}
    prior = 1.
    for d, n in zip(dates, navs):
        years[d.year] = years.get(d.year, 1.) * n / prior
        prior = n
    return {str(y): n - 1 for y, n in years.items()}


def _make_plan(panel, mood, signals, memo, calendar, variant):
    plan = {}
    for d, (prev, reason) in calendar.items():
        base = _opportunity(panel, mood, signals, prev, memo)
        targets, added = opp.augment(base, variant, base["recovery"], base["leaders"])
        plan[d] = dict(env=base["env"], targets=targets, reason=reason, added=added)
    return plan


def _trigger_calendar(signals, first, last, interval=20, delay=0, recovery=True):
    triggers = opp.schedule(signals, interval, recovery)
    result = {}
    index = signals.index
    for i in range(index.get_loc(first) - 1, index.get_loc(last) - delay):
        day = index[i]
        if not result or day in triggers:
            result[index[i+1+delay]] = (day, triggers.get(day, "初始配置"))
    return result


def _recovery_study(panel, mood, signals, dates, cost, memo, rallies):
    inputs = recovery.fast_inputs(panel, signals)
    states = recovery.stages(inputs)
    market = panel["hs300"]["prices"]
    today = market.index[-1]

    def pick_at(day):
        key = ("assist", day)
        if key not in memo:
            memo[key] = recovery.candidates(panel, snapshot(panel, mood, day)["items"], day)
        return memo[key]

    live = dict(**inputs.loc[today].to_dict(), **states.loc[today].to_dict(), picks=pick_at(today))
    review = recovery.alert_review(states, market, dates[0], dates[-1])
    cover = []
    for row in rallies:
        k = market.index.get_loc(pd.Timestamp(row["day"]))
        cover.append(dict(**row, fast=bool((states.stage.iloc[k-1:k+19] == recovery.EARLY).any())))
    accounts = []
    for title, early, delay, cut in [("原版", False, 0, .70), ("提前版", True, 0, .70),
                                     ("延迟一日", True, 1, .70), ("上涨占比65%", True, 0, .65),
                                     ("上涨占比75%", True, 0, .75)]:
        stage = states if cut == .70 else recovery.stages(inputs, cut)
        plans, events = recovery.plans(panel, stage, dates, pick_at, early, delay)
        if title == "提前版":
            for row in review["rows"]:
                row["picks"] = events.get(row["day"], [])
        for mode, plan in plans.items():
            run = replay(panel, dates, plan, cost)
            without = removed = None
            if title == "提前版":
                trimmed, removed = recovery.remove_best_alert(run, plan)
                if trimmed is not None:
                    without = replay(panel, dates, trimmed, cost)["navs"][-1] - 1
            stats = _stats(run["navs"], (dates[-1]-dates[0]).days/365.25)
            accounts.append(dict(title=title, mode=mode, name="辅助已有信号" if mode=="assist" else panel[mode]["name"],
                                 **stats, exposure=run["exposure"], gaps=run["gaps"], without=without, removed=removed,
                                 trades=sum(bool(x["changes"]) for x in run["journal"]),
                                 annual=_annual(dates, run["navs"])))
    pairs = market_e_pairs.study(panel, inputs, states, dates, cost, KEYS, grade)
    return dict(live=live, review=review, cover=cover, accounts=accounts, pairs=pairs)


def simulate(panel, mood, start, bps, end=None, memo=None):
    market = panel["hs300"]["prices"]
    signals = opp.market_signals(panel, mood)
    triggers = opp.schedule(signals)
    memo = memo if memo is not None else {}
    calendars = {"month": {}, "quarter": {}, "event": {}}
    index = market.index
    for prev, day in zip(index, index[1:]):
        if day.year < start or (end and day.year > end):
            continue
        if prev.month != day.month:
            calendars["month"][day] = (prev, "月初")
            if day.month in (1, 4, 7, 10):
                calendars["quarter"][day] = (prev, "季初")
    if not calendars["month"] or not calendars["quarter"]:
        raise ValueError("所选年份没有可执行的调仓信号")
    dates = index[(index >= min(calendars["month"])) & (index.year <= (end or index[-1].year))]
    calendars["event"] = _trigger_calendar(signals, dates[0], dates[-1])
    cost = bps / 10000
    years = (dates[-1] - dates[0]).days / 365.25
    bench = market.loc[dates, "close"].to_numpy() / market.at[dates[0], "open"] * (1 - cost)
    half = replay(panel, dates, {d: dict(env=dict(date=str(p.date()), cap=.5), targets={"hs300": .5})
                                 for d, (p, _) in calendars["month"].items()}, cost)["navs"]
    experiments = []
    for clock, calendar in calendars.items():
        for variant in ("base", "E", "F", "EF"):
            plan = _make_plan(panel, mood, signals, memo, calendar, variant)
            run = replay(panel, dates, plan, cost)
            stress = replay(panel, dates, plan, 2 * cost)
            navs = run.pop("navs")
            # Diagnostic using realized average exposure; not an investable ex-ante strategy.
            matched = replay(panel, dates, {d: dict(env=p["env"], targets={"hs300": run["exposure"]})
                                            for d, p in plan.items()}, cost)
            stats = _stats(navs, years)
            annual = _annual(dates, navs)
            if variant == "base":
                reference = annual
            experiments.append(dict(**run, clock=clock, variant=variant, stats=stats,
                                    trades=sum(bool(j["changes"]) for j in run["journal"]),
                                    navs=[round(v, 6) for v in navs], annual=annual,
                                    improvements=sum(annual[y] > reference[y] + 1e-9 for y in annual),
                                    stress=stress["navs"][-1] - 1,
                                    matched=matched["navs"][-1] - 1))
    sensitivity = []
    for label, interval, delay, recovery in [
            ("间隔15日", 15, 0, True), ("间隔25日", 25, 0, True),
            ("延迟1日成交", 20, 1, True), ("取消修复触发", 20, 0, False)]:
        calendar = _trigger_calendar(signals, dates[0], dates[-1], interval, delay, recovery)
        for variant in ("base", "E", "F", "EF"):
            plan = _make_plan(panel, mood, signals, memo, calendar, variant)
            test = replay(panel, dates, plan, cost)
            sensitivity.append(dict(label=label, variant=variant, **_stats(test["navs"], years)))
    today = index[-1]
    live = _opportunity(panel, mood, signals, today, memo)
    enhanced, added = opp.augment(live, "EF", live["recovery"], live["leaders"])
    current = dict(**signals.loc[today].to_dict(), leaders=live["leaders"], enhanced=enhanced,
                   added=added, trigger=triggers.get(today))
    first = experiments[0]
    review = opp.event_review(signals, market, dates[0], dates[-1])
    return dict(bps=bps, experiments=experiments, sensitivity=sensitivity,
                **{key: first[key] for key in ("holdings", "journal", "turnover", "gaps", "fees")},
                current=current, review=review,
                recovery=_recovery_study(panel, mood, signals, dates, cost, memo, review["rallies"]),
                diffusion=opp.event_review(signals, market, dates[0], dates[-1], rotation=True),
                stats=[first["stats"], _stats(bench, years), _stats(half, years)],
                curve=[[str(d.date()), first["navs"][i], round(bench[i], 6), round(half[i], 6)]
                       for i, d in enumerate(dates)])


def _read_panel(cutoff):
    panel, errors = {}, []
    for slug in qb.ALL_SLUGS:
        try:
            panel[slug] = _load(slug, cutoff)
        except Exception as exc:
            LOG.warning("Radar %s: %s", slug, exc)
            errors.append(qb.SPEC_MAP[slug]["name"] + " · " + type(exc).__name__)
    if "hs300" not in panel:
        raise ValueError("沪深300行情或估值不可用，无法确定共同交易日")
    try:
        mood = pd.read_csv(MOOD, parse_dates=["date"], index_col="date")["fear_greed_index"]
        mood = pd.to_numeric(mood, errors="coerce").dropna().sort_index()
        mood = mood[mood.between(0, 100)]
    except (OSError, ValueError, KeyError):
        mood = pd.Series(index=pd.DatetimeIndex([]), dtype=float)
        errors.append("恐惧贪婪数据不可用，采用保守仓位上限")
    return panel, mood, errors


def get_radar(start=2021, bps=2.5, refresh=False, end=None):
    now = datetime.now(qb.MARKET_TZ)
    if not (2016 <= start <= now.year and 0 <= bps <= 100 and (end is None or start <= end <= now.year)):
        raise ValueError("起始年或交易成本超出范围")
    cutoff = _cutoff(now)
    with LOCK:
        paths = [MOOD, CACHE_DIR.parent / "market_index_valuations.json", *CACHE_DIR.glob("*.*")]
        stamp = (cutoff, tuple(sorted((p.name, p.stat().st_mtime_ns) for p in paths if p.exists())))
        if refresh or _CACHE.get("stamp") != stamp:
            qb.clear_quant_caches()
            panel, mood, errors = _read_panel(pd.Timestamp(cutoff))
            dates = panel["hs300"]["prices"].index
            latest = snapshot(panel, mood, dates[-1], True)
            previous = snapshot(panel, mood, dates[max(0, len(dates)-6)])
            old = {a["slug"]: a["reason"] for a in previous["items"]}
            for item in latest["items"]:
                item["previous"] = old.get(item["slug"])
            latest.update(errors=errors, previous_date=previous["env"]["date"],
                          stale=dates[-1].date() < cutoff, cutoff=str(cutoff),
                          models={k: qb.MODEL_CATALOG[k]["short_name"] for k in KEYS})
            _CACHE.clear()
            _CACHE.update(stamp=stamp, panel=panel, mood=mood, latest=latest, memo={})
        if _CACHE.get("params") != (start, end, bps):
            _CACHE["result"] = simulate(_CACHE["panel"], _CACHE["mood"], start, bps, end, _CACHE["memo"])
            _CACHE["params"] = (start, end, bps)
        result = _CACHE["result"]
        return qb._clean_json(dict(**_CACHE["latest"], simulation=result))
