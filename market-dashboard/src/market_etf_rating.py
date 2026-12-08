"""Measure how many times normal the primary ETF pool is trading."""

from math import ceil
from statistics import mean, median

from market_etf_signal import QUIET_VOLUME_ALERT, VOLUME_ALERT, consecutive, peer_medians, price_direction, volume_context

MODEL_VERSION = 8
SYNC_MINIMUM = 4
MIN_MARKET_DAYS = 10
TAIL_START = 870


def intervention_signal(windows, tail_spikes, volume_level):
    synchronized = [w for w in windows if w["multiple"] >= VOLUME_ALERT
                    and w["fundCount"] >= SYNC_MINIMUM and w["groups"] >= 2]
    events = [{"basis": "tail_spike", "start": spike["end"] - 5, **spike} for spike in tail_spikes]
    for run in consecutive(synchronized):
        if len(run) < 2:
            continue
        peak = max(run, key=lambda window: (window["multiple"], window["amount"]))
        events.append({"basis": "synchronized", "start": run[0]["end"] - 5, "end": run[-1]["end"],
                       "code": peak["codes"][0], "multiple": round(peak["multiple"], 2),
                       "amount": sum(window["amount"] for window in run)})
    if tail_spikes:
        spike = max(tail_spikes, key=lambda row: row["excess"])
        return {"level": "clear", "basis": "tail_spike", "events": events, **spike}
    if events:
        longest = max(events, key=lambda event: (event["end"] - event["start"], event["end"]))
        return {"level": "clear", "basis": "synchronized", "end": longest["end"],
                "minutes": longest["end"] - longest["start"], "events": events}
    if synchronized:
        return {"level": "slight", "basis": "synchronized", "end": synchronized[-1]["end"], "minutes": 5}
    if volume_level != "ordinary" or any(w["multiple"] >= VOLUME_ALERT for w in windows):
        return {"level": "uncertain", "basis": "volume_only"}
    return {"level": "none", "basis": "no_trigger"}


def active_funds(profiles, funds):
    required = ceil(.8 * len(profiles.ends))
    return [fund for fund in funds
            if len(profiles.ends & profiles.current.get(fund.code, {}).keys()) >= required]


def price_breadth(profiles, funds, start, end, minimum_groups):
    changes = {}
    for fund in funds:
        series = profiles.prices.get(fund.code, {})
        initial, finish = series.get(start), series.get(end)
        if initial and initial > 0 and finish and finish > 0:
            changes.setdefault(fund.group, []).append(100 * (finish / initial - 1))
    moves = [median(values) for values in changes.values()]
    up, down = sum(change > 0 for change in moves), sum(change < 0 for change in moves)
    required = max(2, ceil(.6 * len(moves)))
    side = "mixed"
    if len(moves) < minimum_groups:
        side = "unknown"
    elif up >= required:
        side = "up"
    elif down >= required:
        side = "down"
    return {"side": side, "up": up, "down": down, "groups": len(moves),
            "medianReturn": round(median(moves), 2) if moves else None}


def market_window_total(series, ends):
    total = 0
    for end in ends:
        start = series.get(end - 5, series.get(690) if end == 785 else None)
        finish = series.get(end)
        if start is None or finish is None or finish < start:
            return None
        total += finish - start
    return total or None


def index_reaction(market, end):
    prices = market.get("indexPrices", {})
    start = end - 5
    anchor = prices.get(start, prices.get(690) if start == 780 else None)
    finish = prices.get(end)
    prior_close = market.get("previousClose")
    earlier = prices.get(start - 15) if start - 15 >= (780 if start >= 780 else 570) else None
    def change(a, b):
        return 100 * (b / a - 1) if a and b else None
    before = change(prior_close, anchor)
    before15 = change(earlier, anchor)
    during = change(anchor, finish)
    weak = (before is not None and before <= -.30) or (before15 is not None and before15 <= -.35)
    return {"before": round(before, 2) if before is not None else None,
            "before15": round(before15, 2) if before15 is not None else None,
            "during": round(during, 2) if during is not None else None, "weak": weak}


def window_market_multiple(market, day, end, history_days):
    curves = market.get("turnover", {})
    actual = market_window_total(curves.get(day, {}), [end])
    if not actual:
        return None
    samples = [amount for stamp in history_days if (amount := market_window_total(curves.get(stamp, {}), [end]))]
    return round(actual / median(samples), 2) if len(samples) >= MIN_MARKET_DAYS else None


def sustained_periods(windows, sessions, current, codes):
    periods = []
    for run in consecutive(window for window in windows if window["multiple"] >= VOLUME_ALERT):
        if len(run) < 2:
            continue
        ends = [window["end"] for window in run]
        amount = sum(window["amount"] for window in run)
        baseline = median(sum(session[code][end] for code in codes for end in ends)
                          for session in sessions.values())
        peak = max(run, key=lambda window: (window["multiple"], window["amount"]))
        lead = peak["codes"][0] if peak["codes"] else max(codes, key=lambda code: current[code][peak["end"]])
        periods.append({"start": ends[0] - 5, "end": ends[-1], "amount": amount,
                        "multiple": round(amount / baseline, 2), "peakEnd": peak["end"],
                        "peakMultiple": round(peak["multiple"], 2), "peakFunds": len(peak["codes"]),
                        "code": lead})
    return periods


def activity_assessment(profiles, primary, day, market):
    result = {"modelVersion": MODEL_VERSION, "rating": "unknown", "reason": "missing_bars",
              "coverage": 0, "universe": len(primary),
              "baselineRequired": profiles.minimum}
    if not profiles.ends:
        return result
    main = active_funds(profiles, primary)
    groups = {fund.group for fund in primary}
    min_groups = ceil(.7 * len(groups))
    result.update(coverage=len(main), coveredGroups=len({fund.group for fund in main}),
                  groupUniverse=len(groups))
    if len(main) < ceil(.8 * len(primary)) or result["coveredGroups"] < min_groups:
        return result
    main_codes = [fund.code for fund in main]
    ends = sorted(profiles.common(main_codes))
    minimum_windows = ceil(.8 * len(profiles.ends))
    if len(ends) < minimum_windows:
        return result
    sessions = profiles.matching_sessions(main_codes, set(ends))
    result.update(reason="short_baseline", baselineDays=len(sessions), through=ends[-1],
                  comparableAmount=sum(profiles.current[code][end] for code in main_codes for end in ends),
                  matchedWindows=len(ends), expectedWindows=len(profiles.ends))
    if len(sessions) < profiles.minimum:
        return result

    historical_amounts = {date: sum(session[code][end] for code in main_codes for end in ends)
                          for date, session in sessions.items()}
    recent_days = sorted(sessions, reverse=True)[:profiles.minimum]
    cumulative_baseline = mean(historical_amounts[date] for date in recent_days)
    if cumulative_baseline <= 0:
        result["reason"] = "unusable_baseline"
        return result

    cumulative_multiple = result["comparableAmount"] / cumulative_baseline
    windows = []
    tail_spikes = []
    historical_windows = [[] for _ in sessions]
    for end in ends:
        volumes = [[session[fund.code][end] for session in sessions.values()] for fund in main]
        totals = [sum(day) for day in zip(*volumes)]
        baseline = median(totals)
        if baseline <= 0:
            continue
        movers = []
        for fund, values in zip(main, volumes):
            reference = median(values)
            actual = profiles.current[fund.code][end]
            if actual >= max(fund.minimum, VOLUME_ALERT * reference):
                movers.append(fund)
            if (end > TAIL_START and reference > 0 and actual >= 5 * reference
                    and actual - reference >= 100_000_000
                    and actual > sorted(values)[ceil(.95 * len(values)) - 1]):
                tail_spikes.append({"end": end, "code": fund.code, "amount": actual,
                                    "excess": actual - reference, "multiple": round(actual / reference, 2)})
        amount = sum(profiles.current[code][end] for code in main_codes)
        multiple = amount / baseline
        historical_baselines = peer_medians(totals)
        historical_multiples = [total / peer if peer else None for total, peer in zip(totals, historical_baselines)]
        hot = any(factor is not None and factor >= VOLUME_ALERT for factor in historical_multiples)
        fund_baselines = [peer_medians(values) for values in volumes] if hot else ()
        for index, factor in enumerate(historical_multiples):
            if factor is None:
                continue
            count = 0
            if factor >= VOLUME_ALERT:
                count = sum(values[index] >= max(fund.minimum, VOLUME_ALERT * medians[index])
                            for fund, values, medians in zip(main, volumes, fund_baselines))
            historical_windows[index].append({"end": end, "multiple": factor, "fundCount": count})
        prices = price_breadth(profiles, main, 690 if end == 785 else end - 5, end, min_groups)
        price_side = prices["side"] if abs(prices["medianReturn"] or 0) >= .05 else "mixed"
        windows.append({"end": end, "amount": amount, "multiple": multiple,
                        "priceSide": price_side, "fundCount": len(movers),
                        "groups": len({fund.group for fund in movers}),
                        "codes": [fund.code for fund in sorted(
                            movers, key=lambda fund: profiles.current[fund.code][end], reverse=True)]})

    if not windows:
        result["reason"] = "unusable_baseline"
        return result
    result["volumeWindows"] = {"count": sum(window["multiple"] >= VOLUME_ALERT for window in windows),
                               "total": len(windows), "threshold": VOLUME_ALERT}
    result["sustainedPeriods"] = sustained_periods(windows, sessions, profiles.current, main_codes)
    result["volumeEvidence"] = volume_context(result["comparableAmount"], list(historical_amounts.values()),
                                               windows, historical_windows)
    result["intervention"] = intervention_signal(windows, tail_spikes, result["volumeEvidence"]["level"])
    hot_windows = [window for window in windows if window["multiple"] >= VOLUME_ALERT]
    settled = [run[-1]["end"] for run in consecutive(hot_windows) if len(run) >= 3]
    weak_sells = [run[-1]["end"] for run in consecutive(
        window for window in windows if window["multiple"] >= QUIET_VOLUME_ALERT and window["priceSide"] == "down")
        if len(run) >= 3]
    result["_directionInputs"] = {"price": price_direction(hot_windows), "codes": main_codes,
                                  "flowEnd": settled[-1] if settled else None,
                                  "quietEnd": weak_sells[-1] if weak_sells else None}
    ordered = sorted(windows, key=lambda window: (window["multiple"], window["amount"]), reverse=True)
    peak = ordered[0].copy()
    candidates = [row for row in ordered if row["multiple"] >= VOLUME_ALERT and row["codes"]]
    highlights = {}
    if candidates:
        largest = max(candidates, key=lambda row: row["amount"])
        highlights = {row["end"]: row for row in (candidates[0], largest, *candidates)}
    result["bursts"] = [
        {"end": row["end"], "multiple": round(row["multiple"], 2),
         "codes": row["codes"], "groups": row["groups"], "amount": row["amount"]}
        for row in highlights.values()
    ][:3]
    end = peak["end"]
    start = 690 if end == 785 else end - 5
    reaction = index_reaction(market, end)
    reaction["marketMultiple"] = window_market_multiple(market, day, end, sessions)
    price = price_breadth(profiles, main, start, end, min_groups)
    by_end = {row["end"]: row["multiple"] for row in windows}
    preceding = (end - 15, end - 10, end - 5)
    if preceding[0] > (780 if end > 780 else 570) and all(ts in by_end for ts in preceding):
        local = median(by_end[ts] for ts in preceding)
        if local:
            peak["acceleration"] = round(peak["multiple"] / local, 2)
    peak.update(price=price, index=reaction)
    peak.pop("priceSide")
    peak.pop("fundCount")
    peak["multiple"] = round(peak["multiple"], 2)
    result.update(peak=peak, cumulative={"multiple": round(cumulative_multiple, 2), "baseline": cumulative_baseline,
                                        "baselineDays": len(recent_days)})

    for candidate in candidates:
        if len(candidate["codes"]) < SYNC_MINIMUM:
            continue
        moment = candidate["end"]
        start = 690 if moment == 785 else moment - 5
        index_before = index_reaction(market, moment)
        if index_before["weak"] and price_breadth(profiles, main, start, moment, min_groups)["side"] == "up":
            index_before["marketMultiple"] = (
                reaction["marketMultiple"] if moment == end else window_market_multiple(market, day, moment, sessions))
            result["supportWindow"] = {"end": moment, "multiple": round(candidate["multiple"], 2),
                                       "code": candidate["codes"][0], "index": index_before}
            break

    tail_ends = [end for end in ends if end > TAIL_START]
    if tail_ends:
        tail_baseline = median(sum(session[code][end] for code in main_codes for end in tail_ends)
                               for session in sessions.values())
        if tail_baseline > 0:
            tail_amount = sum(profiles.current[code][end] for code in main_codes for end in tail_ends)
            tail_peak = max((row for row in windows if row["end"] > TAIL_START), key=lambda row: row["multiple"], default=None)
            tail_price = price_breadth(profiles, main, TAIL_START, tail_ends[-1], min_groups)
            index_prices = market.get("indexPrices", {})
            index_start, index_end = index_prices.get(TAIL_START), index_prices.get(tail_ends[-1])
            previous_close = market.get("previousClose")
            result["tail"] = {"through": tail_ends[-1], "multiple": round(tail_amount / tail_baseline, 2),
                              "price": tail_price,
                              "indexReturn": round(100 * (index_end / index_start - 1), 2) if index_start and index_end else None,
                              "reclaimedClose": bool(index_start and index_end and previous_close
                                                     and index_start < previous_close <= index_end)}
            if tail_peak:
                result["tail"].update(peakEnd=tail_peak["end"], peakMultiple=round(tail_peak["multiple"], 2),
                                      leadCode=next(iter(tail_peak["codes"]), None),
                                      rebounds=tail_peak["multiple"] >= VOLUME_ALERT and tail_price["side"] == "up")
    result.pop("reason")
    return result
