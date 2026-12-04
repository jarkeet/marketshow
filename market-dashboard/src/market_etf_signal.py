"""Calibrate volume evidence by session and infer direction from matched windows."""

from statistics import mean


VOLUME_ALERT = 2
QUIET_VOLUME_ALERT = 1.5


def peer_medians(values):
    """Return the median seen by each historical session when that session is excluded."""
    ordered = sorted(enumerate(values), key=lambda pair: pair[1])
    middle = (len(values) - 1) // 2
    lower = (len(values) - 2) // 2
    result = [0] * len(values)
    for position, (original, _) in enumerate(ordered):
        low = ordered[lower + (position <= lower)][1]
        high = ordered[middle + (position <= middle)][1]
        result[original] = (low + high) / 2
    return result


def consecutive(windows):
    runs = []
    for window in windows:
        if not runs or window["end"] != runs[-1][-1]["end"] + 5:
            runs.append([])
        runs[-1].append(window)
    return runs


def volume_features(windows):
    hot = [window for window in windows if window["multiple"] >= VOLUME_ALERT]
    return {"peak": max((window["multiple"] for window in windows), default=0),
            "frequency": len(hot) / len(windows) if windows else 0,
            "longest": 5 * max(map(len, consecutive(hot)), default=0),
            "breadth": mean(window["fundCount"] for window in hot) if hot else 0}


def percentile(reference, value):
    return sum((sample < value) + .5 * (sample == value) for sample in reference) / len(reference)


def volume_context(amount, historical_amounts, windows, historical_windows):
    current = volume_features(windows)
    history = [volume_features(candidate) for candidate in historical_windows]
    ranks = {name: percentile([profile[name] for profile in history], value) for name, value in current.items()}
    ranks["cumulative"] = percentile(historical_amounts, amount)
    ranks["persistence"] = min(ranks.pop("frequency"), ranks.pop("longest"))
    broad_activity = max(ranks["persistence"], ranks["cumulative"]) >= .75
    active = broad_activity and sum(value >= .75 for value in ranks.values()) >= 2
    strong = ranks["persistence"] >= .80 and sum(value >= .80 for value in ranks.values()) >= 3
    return {"level": "strong" if strong else "active" if active else "ordinary",
            "percentiles": {key: round(100 * value, 1) for key, value in ranks.items()},
            "longestMinutes": current["longest"], "averageBreadth": round(current["breadth"], 1)}


def price_direction(windows):
    weights = {"up": 0, "down": 0}
    counts = {"up": 0, "down": 0}
    total = 0
    for window in windows:
        weight = window["amount"] * (1 - 1 / window["multiple"])
        total += weight
        side = window["priceSide"]
        if side in weights:
            weights[side] += weight
            counts[side] += 1
    up, down = (weights[key] / total if total else 0 for key in ("up", "down"))
    side = "unclear"
    if up >= .55 and up - down >= .20 and counts["up"] >= 2:
        side = "up"
    elif down >= .55 and down - up >= .20 and counts["down"] >= 2:
        side = "down"
    strong_up = up >= .65 and counts["up"] >= 3
    return {"side": side, "strongUp": strong_up, "upShare": round(100 * up, 1),
            "downShare": round(100 * down, 1), "upWindows": counts["up"], "downWindows": counts["down"]}


def action_signal(volume, direction, flow=None, quiet_flow=None):
    kind = "unclear"
    basis = "price" if direction["side"] != "unclear" else "mixed"
    side = direction["side"]
    flow_side = None
    if flow and flow["netRatioLow"] > 0:
        flow_side = "up"
    elif flow and flow["netRatioHigh"] < 0:
        flow_side = "down"

    if flow_side and side != "unclear" and side != flow_side:
        basis = "conflict"
    elif volume["level"] in ("active", "strong") and side != "unclear":
        basis = "price_and_flow" if flow_side else "price"
        if side == "up":
            kind = "strong_buy" if volume["level"] == "strong" and direction["strongUp"] else "buy"
        else:
            kind = "sell"
    elif (quiet_flow and quiet_flow["netRatioHigh"] < 0 and side != "up"
          and volume["level"] != "strong"):
        kind, basis = "sell", "quiet_flow"
    return {"kind": kind, "basis": basis, "price": direction,
            "flow": quiet_flow if basis == "quiet_flow" else flow}
