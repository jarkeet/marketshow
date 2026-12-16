"""Post-close catch-up owned by the local dashboard server (Beijing time)."""
from contextlib import closing
from datetime import datetime, timedelta
import logging
import sqlite3

import market_quant_backtest as qb
import market_radar_sync as sync
import market_radar_quotes as quotes

ROOT = sync.ib.CACHE_DIR.parent
SLOTS = ("15:05", "15:35", "16:15", "17:05", "17:45", "18:00", "18:15", "19:15", "20:30", "22:00")
LOG = logging.getLogger(__name__)


def cutoff_day(now):
    day = now.date() - timedelta(days=int(now.hour < 15))
    return day - timedelta(days=max(0, day.weekday() - 4))


def cross(spec):
    return spec["group_id"].startswith("report_5_") or spec["slug"] == "931637"


def read_status():
    return quotes.read_json(ROOT / "radar_sync_status.json")


def schedule(now, state):
    target = cutoff_day(now)
    day = target + timedelta(days=1)
    slots = []
    if state.get("target") != target.isoformat() or not state.get("complete"):
        slots = [target.isoformat() + " " + x for x in SLOTS]
        slots.append(day.isoformat() + " 08:30")
    stamp = now.strftime("%Y-%m-%d %H:%M")
    last = state.get("checked", "")[:16]
    due = max((s for s in slots if last < s <= stamp), default=None)
    upcoming = next((s for s in slots if s > stamp), None)
    if not upcoming:
        while day.weekday() >= 5:
            day += timedelta(days=1)
        upcoming = day.isoformat() + " " + SLOTS[0]
    return due, upcoming


def pending(spec, info, target, slot):
    if info.get("price_date", "") < target or info.get("error"):
        return True
    if info.get("valuation_date", "") >= target:
        return False
    # Weekly observations are not missing daily values. Check once more in the evening.
    if spec["val_source"] == "danjuan":
        return slot == "20:30" or bool(info.get("valuation")) or not info.get("valuation_date")
    return True


def run(now, automatic=False):
    ROOT.mkdir(parents=True, exist_ok=True)
    # The reservation is released by SQLite on process exit, including a crash.
    with closing(sqlite3.connect(ROOT / "radar_sync_lock.sqlite", timeout=0)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc):
                raise
            return dict(updated=0, busy=True, errors=[])
        state = read_status()
        due, _ = schedule(now, state)
        if automatic and not due:
            return None
        cutoff = cutoff_day(now)
        target = cutoff.isoformat()
        first = state.get("target") != target
        detail = {} if first else state.get("items", {})
        specs = []
        for slug, spec in qb.SPEC_MAP.items():
            if cross(spec) and cutoff == now.date() and now.hour < 17:
                detail[slug] = {"price":"跨境行情 17:00 后采集", "valuation":"等待跨境收盘"}
            elif not automatic or pending(spec, detail.get(slug, {}), target, due[-5:]):
                specs.append(spec)
        # Give codes without a Tencent listing first use of the rate-limited CSI feed.
        specs.sort(key=lambda spec: not spec["code"].startswith(("H", "93")))
        check_market = first or not automatic or due[-5:] in ("17:05", "20:30", "08:30")
        result = sync.update_sources(specs, cutoff, details=detail, include_mood=check_market)
        if check_market:
            result["errors"].extend(sync.supplement_turnover(cutoff))
        weekly_check = "20:30" if now.date() == cutoff and now.strftime("%H:%M") < "20:30" else ""
        complete = not any(pending(s, detail.get(k, {}), target, weekly_check)
                           for k,s in qb.SPEC_MAP.items())
        state = dict(target=target, checked=now.strftime("%Y-%m-%d %H:%M:%S"),
                     automatic=automatic, items=detail, complete=complete, errors=result["errors"])
        quotes.publish(ROOT / "radar_sync_status.json", state)
        return result


def summary(rows, now):
    target = cutoff_day(now).isoformat()
    state = read_status()
    due, upcoming = schedule(now, state)
    reports = state.get("items", {}) if state.get("target") == target else {}
    current = {row["slug"]:row for row in rows}
    out = []
    for slug, spec in qb.SPEC_MAP.items():
        row, info = current.get(slug, {}), reports.get(slug, {})
        price = row.get("date")
        used_val = row.get("val_date")
        observed = info.get("valuation_date") or ""
        val = max(used_val or "", observed if observed <= target else "") or None
        source = row.get("price_source") or quotes.price_file(spec)[1]
        waiting = cross(spec) and now.date().isoformat() == target and now.hour < 17
        price_issue = ""
        if not price or price < target:
            if waiting:
                price_issue = "跨境行情 17:00 后采集"
            elif not row:
                price_issue = info.get("error") or "无可用历史序列，请检查数据缓存"
            elif info.get("price_date", "") >= target:
                price_issue = "已采到 " + info["price_date"] + "，等待沪深300交易日对齐或点位复核"
            elif info:
                reason = info.get("price") or info.get("error") or "尚未返回目标日行情"
                primary = quotes.price_file(spec)[1]
                if not reason.startswith(primary):
                    reason = primary + " " + reason
                price_issue = " · ".join([reason, *info.get("backup", [])])
            else:
                price_issue = "尚未检查目标日行情"
        weekly = spec["val_source"] == "danjuan"
        val_issue = ""
        if val and val > (used_val or "") and val == target:
            val_issue = "估值已到，等待同期行情" if price_issue else "已采集，尚未并入观察日"
        elif not val or val < target:
            val_issue = info.get("valuation") or info.get("error")
            if not val_issue:
                if not val:
                    val_issue = "缺少有效估值"
                elif weekly:
                    val_issue = "周频披露，沿用最近一期"
                else:
                    val_issue = "数据源尚未返回当日估值" if info else "尚未检查目标日估值"
            if val and (cutoff_day(now) - datetime.fromisoformat(val).date()).days > 14:
                val_issue += "，超过 14 天已停用"
        out.append(dict(slug=slug, name=spec["name"], code=spec["code"], price=price,
                        source=source, price_issue=price_issue, valuation=val,
                        val_source=row.get("source") or spec["val_label"], val_issue=val_issue, weekly=weekly))
    return dict(target=target, checked=state.get("checked"), automatic=state.get("automatic"),
                next=upcoming, due=bool(due), items=out, errors=state.get("errors", []))
