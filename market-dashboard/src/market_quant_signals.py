"""Daily optimal-strategy signal scanner across all 39 tracked market indices."""

from __future__ import annotations

from datetime import datetime
import threading
import time
from typing import Any

import pandas as pd

from market_index_backtest import (
    CASH_ANNUAL_YIELD,
    ONE_WAY_COST_RATE,
    current_backtest_data_slot,
    evaluate_acceptance,
    evaluate_sample_sufficiency,
)
from market_index_valuation import MARKET_TZ
from market_quant_backtest import (
    ACCEPTANCE_KIND_BY_MODEL,
    ALL_SLUGS,
    MODEL_CATALOG,
    ORDERED_MODEL_KEYS,
    SPEC_MAP,
    _build_chart_series,
    _clean_json,
    _get_cached_data,
    _get_cached_feat_arrays,
    _parse_model_params,
    _run_cached_single,
    _summarize_cached,
    clear_quant_caches,
    refresh_backtest_datasets,
)


MODEL_A_BEST_SLUGS: frozenset[str] = frozenset({"shcomp", "hs300", "sz50", "chinext", "zzhl"})
MODEL_D_BEST_SLUGS: frozenset[str] = frozenset({"zzbank", "zzbroker", "zzcoal", "zzenergy", "399965"})
MODEL_B_BEST_SLUGS: frozenset[str] = frozenset({"h30590"})

_SIGNALS_LOCK = threading.Lock()
_SIGNALS_CACHE: dict[tuple[str, int], dict[str, Any]] = {}


def assign_best_model(spec: dict[str, Any], sample_sufficiency: dict[str, Any]) -> dict[str, Any]:
    """Deterministically assign each index its best-fitting quantitative strategy (Model A/B/C/D)."""
    slug = spec["slug"]
    raw_years = float(sample_sufficiency.get("raw_years", 0.0))
    sufficient = bool(sample_sufficiency.get("sufficient", False))

    if slug in MODEL_A_BEST_SLUGS and sufficient:
        mk = "model_a"
        bucket = "稳态宽基 / 红利价值"
        reason = "历史满 10 年完整牛熊且估值中枢长期稳态，默认采用模型 A（深值金字塔狙击）"
        caution = False
        caution_text = ""
    elif slug in MODEL_D_BEST_SLUGS:
        mk = "model_d"
        bucket = "金融周期 / 逆向均值回归"
        caution = slug == "399965"
        caution_text = "800地产处于长周期基本面下行阶段，建议以防守观望为主、慎用逆向低吸" if caution else ""
        reason = (
            "高股息/PB金融或传统强周期板块，顺势追涨易打脸，默认采用模型 D（季线逆向均值回归）"
            if not caution
            else "地产板块在四套模型中仅模型 D 回撤相对可控，但仍属长衰退行业（警示参考）"
        )
    elif slug in MODEL_B_BEST_SLUGS:
        mk = "model_b"
        bucket = "宽幅震荡 / 动态控回撤"
        caution = False
        caution_text = ""
        reason = "高波宽幅震荡格局，回测中模型 B（估值趋势动态仓位）收益与回撤比最优"
    else:
        mk = "model_c"
        bucket = "成长景气 / 趋势行业与新指数"
        caution = raw_years < 3.0 or slug == "hstech"
        if raw_years < 3.0:
            caution_text = f"估值历史仅 {raw_years:.1f} 年(<3年)，样本偏短，趋势信号仅作轻仓观察"
        elif slug == "hstech":
            caution_text = "恒生科技偏高波震荡且无连续多年主升，建议严格执行 -12% 日线硬止损纪律"
        else:
            caution_text = ""
        if slug in {"hsi", "szcomp"}:
            reason = "属宽幅震荡指数，升级 ER20≥0.20 趋势过滤后的模型 C 显著滤除拉锯噪音，收益与回撤全面占优"
        elif not sufficient:
            reason = f"历史样本 {raw_years:.1f} 年(<10年)，采用不依赖历史估值分位的模型 C（行业趋势周线共振）"
        else:
            reason = "具备强景气周期与拔估值主升弹性，默认采用模型 C（行业趋势周线共振）"

    m_meta = MODEL_CATALOG[mk]
    return {
        "model_key": mk,
        "alias": m_meta["alias"],
        "short_name": m_meta["short_name"],
        "accent_color": m_meta["accent_color"],
        "bucket": bucket,
        "reason": reason,
        "caution": caution,
        "caution_text": caution_text,
    }


def _model_b_recent_rebalances(
    curve: pd.DataFrame,
    all_dates: list[str],
    cutoff_date: str,
    existing_dates: set[str],
) -> list[dict[str, Any]]:
    """Detect significant non-zero position shifts (>=10%) for continuous Model B inside lookback window."""
    if len(curve) < 2:
        return []
    pos_arr = curve["pos"].to_numpy(dtype=float)
    nav_arr = curve["nav"].to_numpy(dtype=float)
    rebs: list[dict[str, Any]] = []
    for i in range(1, len(pos_arr)):
        d_str = all_dates[i]
        if d_str < cutoff_date or d_str in existing_dates:
            continue
        p_old = float(pos_arr[i - 1])
        p_new = float(pos_arr[i])
        if p_old <= 1e-6 or p_new <= 1e-6:
            continue
        diff = p_new - p_old
        if abs(diff) >= 0.10:
            is_add = diff > 0
            p0 = round(p_old * 100.0, 1)
            p1 = round(p_new * 100.0, 1)
            rebs.append({
                "date": d_str,
                "kind": "add" if is_add else "trim",
                "label": "动态加仓" if is_add else "动态减仓",
                "ep_idx": None,
                "nav": round(float(nav_arr[i]), 4),
                "prev_pos": p0,
                "pos": p1,
                "reason": f"估值与均线得分变化触发连续调仓 ({p0:.0f}% → {p1:.0f}%)",
                "rule": "当目标仓位与当前持仓偏离 ≥ 10% 或周五例行再平衡时，于次日开盘调仓。",
                "metrics": f"仓位变化 {p0:.0f}% → {p1:.0f}% · 净值 {nav_arr[i]:.3f}",
            })
    return rebs


def get_recent_signals_payload(*, lookback_days: int = 7, force_refresh: bool = False) -> dict[str, Any]:
    """Run all 39 indices with their assigned optimal models and summarize active/recent signals."""
    lb = max(1, min(60, int(lookback_days)))
    today_str = datetime.now(MARKET_TZ).strftime("%Y-%m-%d")
    slot = current_backtest_data_slot()

    if force_refresh:
        refresh_backtest_datasets(force_refresh=True)
        with _SIGNALS_LOCK:
            _SIGNALS_CACHE.clear()
    else:
        with _SIGNALS_LOCK:
            cached = _SIGNALS_CACHE.get((slot, lb))
        if cached is not None:
            return cached

    t0 = time.perf_counter()
    cost_rate = ONE_WAY_COST_RATE
    cash_rate = CASH_ANNUAL_YIELD
    oos_start = "2021-01-01"

    parsed_by_model = {mk: _parse_model_params(mk, None) for mk in ORDERED_MODEL_KEYS}

    items: list[dict[str, Any]] = []
    status_counts = {
        "recent_buy": 0,
        "recent_trim": 0,
        "recent_exit": 0,
        "holding": 0,
        "model_b_active": 0,
        "flat": 0,
    }
    model_dist = {mk: 0 for mk in ORDERED_MODEL_KEYS}
    latest_data_date = ""

    for slug in ALL_SLUGS:
        spec = SPEC_MAP[slug]
        _, base_feat, start_idx = _get_cached_data(slug)
        feat_arrays = _get_cached_feat_arrays(slug, base_feat, start_idx)
        suf = evaluate_sample_sufficiency(base_feat)
        assigned = assign_best_model(spec, suf)
        mk = assigned["model_key"]
        model_dist[mk] += 1

        pobj, edict, _ = parsed_by_model[mk]
        bh_curve, _ = _run_cached_single(slug, "benchmark", None, {}, cost_rate, cash_rate)
        bh_full = _summarize_cached(slug, "benchmark", {}, cost_rate, cash_rate, bh_curve, None)

        curve, extra = _run_cached_single(slug, mk, pobj, edict, cost_rate, cash_rate)
        eps = extra if isinstance(extra, list) else None
        st_full = _summarize_cached(slug, mk, edict, cost_rate, cash_rate, curve, eps)
        st_full["acceptance"] = evaluate_acceptance(ACCEPTANCE_KIND_BY_MODEL[mk], st_full, bh_full)

        episodes_by_model = {mk: eps} if eps is not None else {}
        meta_by_model = {mk: extra} if isinstance(extra, dict) else {}

        chart = _build_chart_series(
            {"benchmark": bh_curve, mk: curve},
            mk,
            episodes_by_model,
            feat_arrays=feat_arrays,
            start_idx=start_idx,
            effective_params={mk: edict},
        )

        all_dates = feat_arrays["active_date_strs"]
        latest_date = all_dates[-1] if all_dates else bh_full["end_date"]
        if latest_date > latest_data_date:
            latest_data_date = latest_date
        cutoff_idx = max(0, len(all_dates) - lb)
        cutoff_date = all_dates[cutoff_idx] if all_dates else latest_date

        cur_pos_pct = round(float(curve["pos"].iloc[-1]) * 100.0, 1) if len(curve) else 0.0
        open_ep = eps[-1] if (eps and eps[-1].get("status") == "持仓中") else None
        is_holding = bool(open_ep is not None) if eps is not None else (cur_pos_pct > 0.5)

        ev_all = chart["events"].get(mk, [])
        recent_events = [e for e in ev_all if e["date"] >= cutoff_date]
        if mk == "model_b":
            reb_evs = _model_b_recent_rebalances(curve, all_dates, cutoff_date, {e["date"] for e in recent_events})
            if reb_evs:
                recent_events = sorted(recent_events + reb_evs, key=lambda e: e["date"])

        if is_holding and any(e["kind"] in ("entry", "add") for e in recent_events):
            sig_status = "recent_buy"
            sig_label = "近期建仓/加仓 · 持仓中"
            priority = 0
        elif is_holding and any(e["kind"] == "trim" for e in recent_events):
            sig_status = "recent_trim"
            sig_label = "近期减仓 · 持仓中"
            priority = 1
        elif (not is_holding) and any(e["kind"] in ("exit", "stop") for e in recent_events):
            last_close_ev = [e for e in recent_events if e["kind"] in ("exit", "stop")][-1]
            sig_status = "recent_exit"
            sig_label = "近期止损" if last_close_ev["kind"] == "stop" else "近期清仓"
            priority = 2
        elif is_holding and mk != "model_b":
            sig_status = "holding"
            sig_label = "持续持仓中"
            priority = 3
        elif is_holding and mk == "model_b":
            sig_status = "model_b_active"
            sig_label = f"动态在市 ({cur_pos_pct:.0f}%)"
            priority = 4
        else:
            sig_status = "flat"
            sig_label = "空仓观望"
            priority = 5

        status_counts[sig_status] += 1
        is_active = sig_status != "flat"
        latest_event = recent_events[-1] if recent_events else (ev_all[-1] if ev_all else None)

        # Anchor events belonging to the active holding (or recent closed episode) for the signal banner
        if recent_events:
            banner_events = recent_events
        elif open_ep is not None:
            open_idx = len(eps) - 1
            banner_events = [e for e in ev_all if e.get("ep_idx") == open_idx]
        elif latest_event is not None:
            banner_events = [latest_event]
        else:
            banner_events = []

        activity_date = (
            recent_events[-1]["date"]
            if recent_events
            else (open_ep["entry_date"] if open_ep else (latest_event["date"] if latest_event else "1900-01-01"))
        )
        try:
            activity_ord = datetime.strptime(activity_date, "%Y-%m-%d").toordinal()
        except ValueError:
            activity_ord = 0

        items.append({
            "slug": slug,
            "spec": {
                "slug": spec["slug"],
                "code": spec["code"],
                "name": spec["name"],
                "metric": spec["metric"],
                "group_id": spec["group_id"],
                "group_category": spec["group_category"],
                "val_label": spec.get("val_label", ""),
            },
            "assigned": assigned,
            "signal": {
                "status": sig_status,
                "label": sig_label,
                "priority": priority,
                "is_active": is_active,
                "is_holding": is_holding,
                "cur_pos_pct": cur_pos_pct,
                "cutoff_date": cutoff_date,
                "latest_date": latest_date,
                "activity_date": activity_date,
                "holding_entry_date": open_ep["entry_date"] if open_ep else None,
                "holding_entry_price": open_ep["entry_price"] if open_ep else None,
                "holding_days": open_ep["holding_days"] if open_ep else None,
                "holding_return_pct": open_ep["return_pct"] if open_ep else None,
                "recent_events": recent_events,
                "banner_events": banner_events,
                "latest_event": latest_event,
            },
            "active_start": bh_full["start_date"],
            "active_end": bh_full["end_date"],
            "years": bh_full["years"],
            "sample_sufficiency": suf,
            "benchmark": bh_full,
            "models": {
                "benchmark": bh_full,
                mk: st_full,
            },
            "episodes": episodes_by_model,
            "meta": meta_by_model,
            "chart": chart,
            "_sort_key": (priority, -activity_ord, -float(st_full["total_return_pct"])),
        })

    items.sort(key=lambda it: it["_sort_key"])
    for it in items:
        it.pop("_sort_key", None)

    active_count = len(items) - status_counts["flat"]
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    payload = _clean_json({
        "generated_at": datetime.now(MARKET_TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "run_date": today_str,
        "lookback_days": lb,
        "oos_start": oos_start,
        "elapsed_ms": elapsed_ms,
        "summary": {
            "total_indices": len(items),
            "active_count": active_count,
            "recent_buy_count": status_counts["recent_buy"],
            "recent_trim_count": status_counts["recent_trim"],
            "recent_exit_count": status_counts["recent_exit"],
            "holding_count": status_counts["holding"],
            "model_b_active_count": status_counts["model_b_active"],
            "flat_count": status_counts["flat"],
            "model_distribution": model_dist,
            "latest_data_date": latest_data_date,
        },
        "model_catalog": {
            mk: {
                "key": mk,
                "alias": MODEL_CATALOG[mk]["alias"],
                "short_name": MODEL_CATALOG[mk]["short_name"],
                "accent_color": MODEL_CATALOG[mk]["accent_color"],
                "supports_episodes": MODEL_CATALOG[mk]["supports_episodes"],
            }
            for mk in ORDERED_MODEL_KEYS
        },
        "items": items,
    })

    with _SIGNALS_LOCK:
        if len(_SIGNALS_CACHE) >= 16:
            _SIGNALS_CACHE.clear()
        _SIGNALS_CACHE[(slot, lb)] = payload
    return payload
