"""Verified price-only observations for the radar. Never infer a bar from a valuation."""
from datetime import date
import json
import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
import requests

import market_index_backtest as ib


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def publish(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as folder:
        tmp = Path(folder) / path.name
        tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        tmp.replace(path)


def price_file(spec):
    code = spec["code"]
    if spec.get("ohlcv_source") == "cni":
        return f"cni_{code}.csv", "国证"
    if spec.get("tencent"):
        return f"tencent_{spec['tencent']}.csv", "腾讯"
    return f"csi_{code}.csv", "中证"


def primary(spec, cutoff):
    name, source = price_file(spec)
    path = ib.CACHE_DIR / name
    if not path.exists():
        return pd.DataFrame(columns=["date","close","open","volume","price_source"])
    frame = pd.read_csv(path, parse_dates=["date"])
    frame = frame.loc[frame.date.le(pd.Timestamp(cutoff)) & frame.close.gt(0)].copy()
    frame["price_source"] = source
    frame["open"] = frame.open.where(frame.open.gt(0))
    return frame.sort_values("date")


def valuation_series(spec):
    """Return independently dated observations for bars absent from the model's inner join."""
    custom = ib._load_custom_val_override(spec["slug"])
    if custom is not None:
        return custom.set_index("date").val
    source, code = spec["val_source"], spec["code"]
    if source in ("csi", "csi_only"):
        path = ib.CACHE_DIR / f"csi_{code}.csv"
        if not path.exists():
            return pd.Series(dtype=float)
        values = pd.read_csv(path, parse_dates=["date"], usecols=["date","pe"]).set_index("date").pe
    else:
        symbol = spec.get("danjuan_symbol") or spec.get("jiucai_code") or code
        path = ib.CACHE_DIR / f"{source}_{symbol}_{spec['metric']}.json"
        values = pd.Series(read_json(path), dtype=float)
        values.index = pd.to_datetime(values.index)
    return values[values.gt(0)].sort_index()


def quote_file(spec):
    return ib.CACHE_DIR.parent / "radar_quotes" / (spec["slug"] + ".json")


def check(q, last, previous):
    day = date.fromisoformat(q["date"])
    if not 0 < (day - last).days <= 14:
        return "行情日期不连续"
    if q.get("prev") and q["prev"] != last.isoformat():
        return "上一交易日不一致"
    if not math.isfinite(q["previous"]) or abs(previous - q["previous"]) > .05:
        return "昨收与本地点位不符"
    if not math.isfinite(q["close"]) or q["close"] <= 0:
        return "收盘价无效"
    if q.get("open") is not None:
        if not (0 < q["low"] <= min(q["open"], q["close"]) <=
                max(q["open"], q["close"]) <= q["high"] < math.inf):
            return "开高低收校验失败"
    return ""


def tape(spec, cutoff, old=None):
    frame = primary(spec, cutoff)
    if frame.empty:
        return frame
    quotes = read_json(quote_file(spec))
    if old:
        quotes.setdefault(old["date"], dict(old, source="腾讯收盘"))
    closes = dict(zip(frame.date.dt.date, frame.close))
    rows = []
    for key, q in sorted(quotes.items()):
        if key > cutoff.isoformat() or q["date"] != key:
            continue
        day = date.fromisoformat(key)
        if day.weekday() >= 5 or day in closes:
            continue
        last = max((d for d in closes if d < day), default=None)
        if not last or check(q, last, closes[last]):
            continue
        closes[day] = q["close"]
        rows.append(dict(date=pd.Timestamp(day), close=q["close"], open=q.get("open", float("nan")),
                         volume=q.get("volume", float("nan")), price_source=q["source"]))
    return pd.concat([frame, pd.DataFrame(rows)], ignore_index=True).sort_values("date") if rows else frame


def jiucai(spec):
    symbol = spec["code"] + ".CSI"
    res = requests.get(ib.JIUCAI_HISTORY_URL, params={"code": symbol, "metric": "pe"}, timeout=12)
    res.raise_for_status()
    data = res.json()
    if data.get("code") != symbol or data.get("metric") != "pe":
        raise ValueError("返回指数或口径不匹配")
    # Only the dated index close is comparable. Never substitute another provider's PE.
    return {row["date"]: row["close"] for row in data["series"] if row.get("close") is not None}


def tushare(spec, last, cutoff):
    symbol = spec["code"] + ".CSI"
    res = requests.post("https://api.tushare.pro", json={
        "api_name":"index_daily", "token":os.environ["TUSHARE_TOKEN"],
        "params":{"ts_code":symbol, "start_date":last.strftime("%Y%m%d"),
                  "end_date":cutoff.strftime("%Y%m%d")},
        "fields":"ts_code,trade_date,open,high,low,close,pre_close"
    }, timeout=12, allow_redirects=False)
    res.raise_for_status()
    payload = res.json()
    if payload["code"] != 0:
        raise ValueError("接口返回错误 " + str(payload["code"]))
    data = payload["data"]
    rows = {}
    for values in data["items"]:
        r = dict(zip(data["fields"], values))
        if r["ts_code"] != symbol:
            raise ValueError("返回指数不匹配")
        stamp = r["trade_date"]
        key = date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:])).isoformat()
        if key in rows:
            raise ValueError("交易日重复")
        rows[key] = r
    quotes = from_history({k:r["close"] for k,r in rows.items()}, last, cutoff)
    for q in quotes:
        r = rows[q["date"]]
        if abs(float(r["pre_close"]) - q["previous"]) > .05:
            raise ValueError("昨收校验失败")
        q.update({k:float(r[k]) for k in ("open","high","low")})
    return quotes


def from_history(series, last, cutoff):
    days = sorted(k for k in series if k <= cutoff.isoformat())
    if not days:
        raise ValueError("无可用点位")
    if days[-1] <= last.isoformat():
        raise ValueError("仅至 " + days[-1])
    if last.isoformat() not in days:
        raise ValueError("缺少可核对的昨收")
    return [dict(date=b, prev=a, previous=float(series[a]), close=float(series[b]))
            for a,b in zip(days,days[1:]) if a >= last.isoformat()]


def imported(spec, last, cutoff):
    path = ib.CACHE_DIR.parent / "radar_import" / (spec["code"] + ".csv")
    series = pd.read_csv(path, dtype={"code":str,"date":str})
    if not series.code.eq(spec["code"]).all() or series.date.duplicated().any():
        raise ValueError("导入代码不符或日期重复")
    return from_history(dict(zip(series.date,series.close)), last, cutoff)


def failure(exc):
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return "HTTP " + str(exc.response.status_code)
    if isinstance(exc, requests.Timeout):
        return "请求超时"
    if isinstance(exc, requests.ConnectionError):
        return "连接失败"
    if isinstance(exc, (KeyError, IndexError, TypeError, json.JSONDecodeError)):
        return "数据格式不符"
    if isinstance(exc, ValueError) and any("\u4e00" <= c <= "\u9fff" for c in str(exc)):
        return str(exc)[:60]
    return type(exc).__name__


def collect(spec, cutoff, record, old, tencent):
    """Only persist a verified chain. A subsequent primary bar supersedes any supplement."""
    frame = tape(spec, cutoff, old)
    if frame.empty:
        return ["缺少用于核验昨收的历史行情"]
    last, previous = frame.date.iat[-1].date(), frame.close.iat[-1]
    if last >= cutoff:
        return []
    providers = []
    code = spec["code"]
    if (ib.CACHE_DIR.parent / "radar_import" / (code + ".csv")).exists():
        providers.append(("本地导入", lambda: imported(spec, last, cutoff)))
    closes = record.get("official", {}).get("recentCloses") or record.get("closes")
    if closes:
        providers.append(("中证快照", lambda: from_history(closes, last, cutoff)))
    if code.startswith(("93", "H")):
        if os.environ.get("TUSHARE_TOKEN"):
            providers.append(("Tushare", lambda: tushare(spec, last, cutoff)))
        providers.append(("韭圈儿", lambda: from_history(jiucai(spec), last, cutoff)))
    elif code.startswith(("000","399")) or code in ("899050","980017"):
        providers.append(("腾讯收盘", lambda: [tencent(spec, cutoff)]))
    notes = []
    for source, fetch in providers:
        try:
            updates = {}
            day, prev = last, previous
            for q in fetch():
                if not q:
                    raise ValueError("未返回当日收盘")
                reason = check(q, day, prev)
                if reason:
                    raise ValueError(reason)
                day, prev = date.fromisoformat(q["date"]), q["close"]
                if day.weekday() >= 5:
                    raise ValueError("周末行情未采纳")
                if day > cutoff:
                    raise ValueError("行情超过目标日")
                updates[q["date"]] = dict(q, source=source)
            path = quote_file(spec)
            publish(path, {**read_json(path), **updates})
            last, previous = day, prev
            if last == cutoff:
                return []
            notes.append(source + "仅至 " + day.isoformat())
        except (ValueError, TypeError, KeyError, IndexError, OSError, requests.RequestException) as exc:
            notes.append(source + " " + failure(exc))
    if code.startswith(("93", "H")) and not os.environ.get("TUSHARE_TOKEN"):
        notes.append("Tushare 未配置")
    return notes or ["暂无匹配的备用行情"]
