"""Incremental updates and late valuation repairs. Publish a source only after validating its new rows."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
import logging
import threading
import time
import math
import market_radar_quotes as quotes
from tempfile import TemporaryDirectory
from pathlib import Path

import pandas as pd
import requests
import market_index_backtest as ib

LOG = logging.getLogger(__name__)


def closing_quote(spec, cutoff):
    """Supplement the radar only. Do not put quote-only rows in the valuation caches."""
    code = spec["code"]
    if code in ("899050","980017"):
        key = ("bj" if code=="899050" else "sz")+code
        res = requests.get("https://qt.gtimg.cn/q="+key,timeout=10)
        res.raise_for_status()
        parts = res.content.decode("gbk").split('"')[1].split("~")
        stamp = parts[30]
        if (parts[2]!=code or len(stamp)!=14 or stamp[:8]!=cutoff.strftime("%Y%m%d")
                or stamp[8:] < "150000"):
            return None
        return dict(date=cutoff.isoformat(),open=float(parts[5]),close=float(parts[3]),
                    high=float(parts[33]),low=float(parts[34]),volume=float(parts[6]),
                    prev=None,previous=float(parts[4]))
    symbol = spec.get("tencent") or ("sz" if code.startswith("399") else "sh")+code
    if not code.startswith(("000","399")) or symbol.startswith("hk"):
        return None
    res = requests.get(ib.TENCENT_KLINE_URL, params={"param":f"{symbol},day,,,10,none"}, timeout=10)
    res.raise_for_status()
    bars = res.json()["data"][symbol]["day"]
    if len(bars)<2 or bars[-1][0] != cutoff.isoformat():
        return None
    day,op,cl,hi,lo,vol = bars[-1][:6]
    return dict(date=day,open=float(op),close=float(cl),high=float(hi),low=float(lo),
                volume=float(vol),prev=bars[-2][0],previous=float(bars[-2][2]))


def supplement_turnover(cutoff):
    root = ib.CACHE_DIR.parent
    errors = []
    try:
        from market_turnover_sentiment import hs_a_share_turnover
        hs_a_share_turnover(cutoff.isoformat(),cutoff.isoformat(),root/"hs_a_share_turnover.csv")
    except Exception as exc:
        errors.append("成交额 · "+type(exc).__name__)
    return errors


def _append_csv(path, temp, fresh, cutoff):
    if fresh.empty:
        raise ValueError("未返回数据")
    new = fresh.loc[fresh.date <= pd.Timestamp(cutoff)].copy()
    repaired = 0
    if path.exists():
        old = pd.read_csv(path, parse_dates=["date"])
        if "pe" in old and "pe" in new:
            # Only repair blank PE when the same day's price still agrees.
            candidates = new.drop_duplicates("date").set_index("date")
            pe = old.date.map(candidates.pe)
            matches = (old.close - old.date.map(candidates.close)).abs().le(.05)
            mask = ~old.pe.gt(0) & pe.gt(0) & matches
            repaired = int(mask.sum())
            old.loc[mask, "pe"] = pe[mask]
        new = new.loc[new.date > old.date.max()]
        if new.empty and not repaired:
            return 0
        if not old.empty and (new.date.min() - old.date.max()).days > 20:
            raise ValueError("与上次行情间隔超过 20 天，需检查历史缺口")
        merged = pd.concat([old, new], ignore_index=True)
    else:
        merged = new
    if (new.empty and not repaired) or new.date.isna().any() or new.date.duplicated().any():
        raise ValueError("日期缺失、重复或超出目标日")
    merged.sort_values("date").to_csv(temp, index=False, date_format="%Y-%m-%d")
    temp.replace(path)
    return len(new) + repaired


class CsiGate:
    """Pace the shared endpoint and stop the batch on access/rate limits."""
    def __init__(self):
        self.lock = threading.Lock()
        self.blocked = ""
        self.next_call = 0

    def fetch(self, fetch, start, tmp):
        with self.lock:
            if self.blocked:
                raise ValueError(self.blocked + "，本轮暂停请求")
            time.sleep(max(0, self.next_call - time.monotonic()))
            self.next_call = time.monotonic() + 1
            try:
                return fetch(start, tmp)
            except requests.HTTPError as exc:
                if exc.response is not None and exc.response.status_code in (403,429):
                    self.blocked = "中证 " + quotes.failure(exc)
                raise


def _sync_index(spec, folder, cutoff, gate=None, status=None):
    status = status if status is not None else {}
    gate = gate or CsiGate()
    code, slug, metric = spec["code"], spec["slug"], spec["metric"]
    source = spec["val_source"]
    total = 0
    files = []
    if source in ("csi", "csi_only") or spec.get("ohlcv_source") == "csi":
        files.append((f"csi_{code}.csv", lambda start, tmp: ib._fetch_csi_daily(
            code, start.strftime("%Y%m%d"), cutoff.strftime("%Y%m%d"), tmp)))
    if spec.get("tencent"):
        sec = spec["tencent"]
        files.append((f"tencent_{sec}.csv", lambda start, tmp: ib._fetch_tencent_ohlcv(
            sec, start.year, cutoff.year, tmp)))
    if spec.get("ohlcv_source") == "cni":
        files.append((f"cni_{code}.csv", lambda start, tmp: ib._fetch_cni_ohlcv(
            code, start.isoformat(), cutoff.isoformat(), tmp)))
    for name, fetch in files:
        is_csi = name.startswith("csi_")
        try:
            path = ib.CACHE_DIR / name
            current = pd.read_csv(path, parse_dates=["date"]) if path.exists() else pd.DataFrame()
            last = current.date.max().date() if not current.empty else None
            needs_pe = (last and is_csi and source in ("csi", "csi_only") and
                        (~current.tail(7).pe.gt(0)).any())
            if not last or last < cutoff or needs_pe:
                tmp = folder / name
                if last:
                    start = last - timedelta(days=15)
                elif is_csi:
                    start = pd.Timestamp(spec.get("csi_start", "20100101")).date()
                elif name.startswith("cni_"):
                    start = pd.Timestamp(spec.get("cni_start", "2014-01-01")).date()
                else:
                    start = pd.Timestamp(year=int(spec.get("ohlcv_start_year") or 2011), month=1, day=1).date()
                fresh = gate.fetch(fetch, start, tmp) if is_csi else fetch(start, tmp)
                if fresh.empty:
                    raise ValueError("未返回行情")
                if not fresh.close.map(lambda x: math.isfinite(x) and x > 0).all():
                    raise ValueError("收盘价无效")
                total += _append_csv(path, tmp, fresh, cutoff)
                current = pd.read_csv(path, parse_dates=["date"])
            if is_csi and source in ("csi","csi_only"):
                valid = current.loc[current.pe.gt(0) & current.date.le(pd.Timestamp(cutoff))]
                if not valid.empty:
                    status["valuation_date"] = valid.date.max().date().isoformat()
                if current.date.max().date() == cutoff and status.get("valuation_date") != cutoff.isoformat():
                    status["valuation"] = "中证已给出行情，当日 PE 缺失或非正"
        except Exception as exc:
            reason = quotes.failure(exc)
            if name == quotes.price_file(spec)[0]:
                status["price"] = reason
            if is_csi and source in ("csi", "csi_only"):
                status["valuation"] = reason
    try:
        total += _sync_valuation(spec, folder, cutoff, status)
    except Exception as exc:
        status["valuation"] = quotes.failure(exc)
    return total


def _sync_valuation(spec, folder, cutoff, status):
    code, slug, metric = spec["code"], spec["slug"], spec["metric"]
    source = spec["val_source"]
    total = 0
    if source == "balanced":
        path = ib.CACHE_DIR / f"balanced_{code}_{metric}.json"
        current = ib._fetch_balanced_series(slug, code, metric, path)
        last = current.date.max().date().isoformat()
        status["valuation_date"] = last
        if last < cutoff.isoformat():
            rows = ib._balanced_valuation_history({"symbol": code}, metric, cutoff)
            additions = {k: v for k, v in rows.items() if last < k <= cutoff.isoformat()}
            if additions:
                tmp = folder / path.name
                raw = {r.date.date().isoformat(): getattr(r, metric) for r in current.itertuples()}
                tmp.write_text(json.dumps({**raw, **additions}, allow_nan=False), encoding="utf-8")
                tmp.replace(path)
                status["valuation_date"] = max(additions)
                total += len(additions)
    if source in ("danjuan", "jiucai"):
        if source == "danjuan":
            symbol = spec["danjuan_symbol"]
            name = f"danjuan_{symbol}_{metric}.json"
            fetch_val = lambda tmp: ib._fetch_danjuan_series(symbol, metric, cutoff.isoformat(), tmp)
        else:
            symbol = spec["jiucai_code"]
            name = f"jiucai_{symbol}_{metric}.json"
            fetch_val = lambda tmp: ib._fetch_jiucai_history(symbol, metric, tmp)
        path = ib.CACHE_DIR / name
        old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        tmp = folder / name
        stamp = max(old, default="")
        status["valuation_date"] = stamp
        if stamp < cutoff.isoformat():
            series = fetch_val(tmp)
            if series.empty:
                raise ValueError("未返回有效估值")
            additions = {r.date.date().isoformat(): getattr(r, metric) for r in series.itertuples()
                         if stamp < r.date.date().isoformat() <= cutoff.isoformat()}
            if additions:
                tmp.write_text(json.dumps({**old, **additions}, allow_nan=False), encoding="utf-8")
                tmp.replace(path)
                status["valuation_date"] = max(additions)
                total += len(additions)
    return total


def _complete_mood_indices(indices, symbols, cutoff):
    """长区间日线可能晚于最近十日行情。仅在雷达计算中补入核对过的收盘。"""
    day = pd.Timestamp(cutoff)
    additions = []
    for symbol, code, name in symbols:
        history = indices.loc[(indices.secid == symbol) & (indices.date <= day)].sort_values("date")
        if history.empty:
            raise ValueError(f"{name}缺少核验历史")
        last = history.iloc[-1]
        if last.date == day:
            continue
        q = closing_quote(dict(code=code, tencent=symbol), cutoff)
        if (not q or q["date"] != cutoff.isoformat()
                or quotes.check(q, last.date.date(), last.close)
                or not math.isfinite(q["volume"]) or q["volume"] <= 0):
            raise ValueError(f"{name}缺少可核验的收盘行情")
        additions.append(dict(secid=symbol, date=day, **{k:q[k] for k in
                              ("open", "close", "high", "low", "volume")}))
    if not additions:
        return indices
    return pd.concat([indices, pd.DataFrame(additions)], ignore_index=True)


def _sync_mood(folder, cutoff):
    import market_fear_greed as fg
    root = ib.CACHE_DIR.parent
    history = root / fg.DEFAULT_HISTORY_CSV
    if history.exists() and pd.read_csv(history, usecols=["date"]).date.max() >= cutoff.isoformat():
        return 0
    # Use the existing local sentiment datasets and source collectors.
    indices = fg.load_or_update_broad_indices(root / fg.DEFAULT_INDEX_CACHE)
    indices = _complete_mood_indices(indices, fg.BROAD_INDICES, cutoff)
    margin = fg.load_or_update_margin_history(root / fg.DEFAULT_MARGIN_CACHE)
    close = fg.load_or_update_csi_all_closes(root / fg.DEFAULT_CSI_ALL_CACHE)
    frame, _ = fg.calculate_fear_greed_history(
        indices, margin, root / fg.DEFAULT_SENTIMENT_DAILY, csi_all_df=close,
        sentiment_intraday_path=root / fg.DEFAULT_SENTIMENT_INTRADAY)
    temp = folder / fg.DEFAULT_HISTORY_CSV
    fg.save_history_csv(frame, temp)
    fresh = pd.read_csv(temp, parse_dates=["date"]).dropna(subset=["fear_greed_index"])
    return _append_csv(root / fg.DEFAULT_HISTORY_CSV, temp, fresh, cutoff)


def update_sources(specs, cutoff, *, details=None, include_mood=True):
    ib.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    gate = CsiGate()
    records, old = {}, {}
    if details is not None:
        root = ib.CACHE_DIR.parent
        records = quotes.read_json(root / "market_index_valuations.json").get("records", {})
        old = quotes.read_json(root / "radar_closes.json")

    def update(spec):
        name = spec["name"] if spec else "市场情绪"
        status = {}
        try:
            with TemporaryDirectory(dir=ib.CACHE_DIR) as tmp:
                if spec is None:
                    return _sync_mood(Path(tmp), cutoff), None
                if details is not None:
                    slug = spec["slug"]
                    details[slug] = status
                count = _sync_index(spec, Path(tmp), cutoff, gate, status)
                if details is not None:
                    notes = quotes.collect(spec, cutoff, records.get(slug, {}), old.get(slug), closing_quote)
                    status["backup"] = notes
                    frame = quotes.tape(spec, cutoff, old.get(slug))
                    if not frame.empty:
                        status["price_date"] = frame.date.iat[-1].date().isoformat()
                        status["price_source"] = frame.price_source.iat[-1]
                    return count, None
                reason = status.get("price") or status.get("valuation")
                return count, name + " · " + reason if reason else None
        except Exception as exc:
            reason = quotes.failure(exc)
            status["error"] = reason
            LOG.warning("Sync %s: %s", name, reason)
            return 0, name + " · " + reason

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(update, [*specs, None] if include_mood else specs))
    return dict(updated=sum(bool(n) for n, _ in results), errors=[e for _, e in results if e])
