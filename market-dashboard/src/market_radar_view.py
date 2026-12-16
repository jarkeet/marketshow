"""Date-aligned descriptive radar. Never reads positions, study results or future labels."""
from datetime import datetime
import gzip
import hashlib
import json
import logging

import numpy as np
import pandas as pd

import market_quant_backtest as qb
import market_quant_radar as legacy
import market_radar_study as research
import market_radar_combos as combos
import market_radar_stages as stages
import market_radar_jobs as jobs
import market_radar_quotes as quotes
from market_radar_jobs import cutoff_day

ROOT = legacy.CACHE_DIR.parent
VERSION = "stages-2.0"
CACHE = {}
SOURCES = {
    "mood": ("market_fear_greed_history", ["fear_greed_index","short_sentiment_score",
              "broad_pressure_score","vol_score","turnover_score","margin_score","rsi_score"]),
    "stock": ("market_sentiment_daily", ["above_ma20_pct","above_ma60_pct","valid_stock_count"]),
    "amount": ("hs_a_share_turnover", ["amount_yi"]),
    "margin": ("market_margin_balance", ["hs_margin_balance_yi"]),
    "bond": ("market_hs300_equity_bond_history", ["equity_bond_spread_pct"]),
    "yield10": ("market_cn10y_bond_yield_cache", ["cn10y_yield_pct"]),
}
FIELDS = ["close","raw","val","location","loc3","dd","ma20","ma60","ma120","ma250",
          "r20","r60","r120","rs60","vol","rsi","rank","peers","flow",
          "cheap","bottom","up","repair","leader","risk"]
ENV = ["val","dd","ma20","ma60","ma120","ma250","core","fg","short","pressure",
       "vol_score","turnover_score","margin_score","rsi_score","breadth","breadth20",
       "count","above_ma20_pct","above_ma60_pct","valid_stock_count","amount_yi",
       "activity","margin20","equity_bond_spread_pct","cn10y_yield_pct","trend"]
LOG = logging.getLogger(__name__)


def refresh(automatic=False):
    # Each completed source is published atomically. Keep reads available during network I/O.
    result = jobs.run(datetime.now(qb.MARKET_TZ), automatic)
    if result is not None and not result.get("busy"):
        with legacy.LOCK:
            CACHE.clear()
            legacy._CACHE.clear()
            qb.clear_quant_caches()
    return result


def supplement_price(x, quote, cutoff):
    if not quote or quote["date"]!=date_str(cutoff):
        return
    if quotes.check(quote, x.index[-1].date(), x.close.iat[-1]):
        return
    x.loc[cutoff] = x.iloc[-1].copy()
    x.loc[cutoff,["open","close","volume"]] = [quote["open"],quote["close"],quote["volume"]]
    x.loc[cutoff,"rsi14"] = np.nan
    x.loc[cutoff,"extra"] = True


def validate(frame):
    if frame.empty or not frame.index.is_unique or not frame.index.is_monotonic_increasing or frame.index.hasnans:
        raise ValueError("日期重复、无序或为空")
    return frame


def features(raw, feat, cutoff, quote=None, tape=None, source="回测行情", spec=None):
    base = validate(feat.set_index("date")).loc[:cutoff].copy()
    base["val_date"] = pd.DatetimeIndex(raw.get("val_date",raw.date))[:len(base)]
    base["extra"] = base.get("extra", False)
    supplement_price(base,quote,cutoff)
    base["price_source"] = base.get("price_source", source)
    if tape is not None and not tape.empty:
        # Keep the original history and its valuation percentiles. Insert missing
        # trading days without manufacturing opens or treating carried PE as a publication.
        bars = tape.set_index("date").loc[base.index[0]:cutoff]
        additions = bars.loc[~bars.index.isin(base.index)]
        if not additions.empty:
            new = additions[["open","close","volume","price_source"]].copy()
            new["extra"] = True
            fields = ["val","val_pct","val_date"]
            observations = base[fields].copy()
            if spec is not None:
                values = quotes.valuation_series(spec)
                for day in new.index.intersection(values.index).sort_values():
                    value = values.at[day]
                    history = observations.loc[observations.index < day, "val"].dropna().sort_index()
                    pct = np.mean([(history.tail(n) < value).mean() for n in (1250,2430)]) if len(history)>=250 else np.nan
                    observations.loc[day] = [value, pct, day]
            new[fields] = observations.sort_index().reindex(new.index, method="ffill")
            base = pd.concat([base, new]).sort_index()
    x = base[["open","close","extra","price_source"]].copy()
    prices = x[["open","close"]].to_numpy(dtype=float)
    missing_open = x.extra & x.open.isna()
    if not np.isfinite(x.close).all() or not np.isfinite(x.open[~missing_open]).all() or (prices <= 0).any():
        raise ValueError("价格缺失或非正")
    x["val_date"] = base.val_date
    age = (x.index - x.val_date).dt.days
    fresh = age.between(0,14) & (base.val > 0)
    x["raw"] = base.val.where(fresh)
    x["val"] = base.val_pct.where(fresh)
    c = x.close
    for n, k in [(250,"location"), (750,"loc3")]:
        lo,hi = c.rolling(n).min(),c.rolling(n).max()
        x[k] = (c-lo)/(hi-lo).replace(0,np.nan)
    x["dd"] = c/c.rolling(250).max()-1
    for n in [20,60,120,250]:
        x[f"ma{n}"] = c/c.rolling(n).mean()-1
        x[f"r{n}"] = c.pct_change(n,fill_method=None)
    x["slope"] = c.rolling(120).mean().pct_change(20,fill_method=None)
    x["vol"] = c.pct_change(fill_method=None).rolling(60).std()*np.sqrt(250)
    if x.extra.any():
        delta = c.diff()
        gain = delta.clip(lower=0).ewm(alpha=1/14, min_periods=14, adjust=False).mean()
        loss = (-delta).clip(lower=0).ewm(alpha=1/14, min_periods=14, adjust=False).mean()
        x["rsi"] = (100 - 100/(1 + gain/loss)).where(loss.ne(0), 100.)
    else:
        x["rsi"] = base.rsi14
    v = base.volume.where(base.volume>1)
    x["flow"] = (v.rolling(5).mean()/v.rolling(60).mean()).where(~base.extra)
    return x


def external(days, errors):
    m = pd.DataFrame(index=days)
    m["stock_estimate"] = False
    for k,(name,cols) in SOURCES.items():
        try:
            src = validate(pd.read_csv(ROOT/(name+".csv"),parse_dates=["date"],index_col="date"))
            src.index = src.index.astype(days.dtype)
            src = src[cols].apply(pd.to_numeric,errors="coerce").replace([np.inf,-np.inf],np.nan)
            if k=="stock":
                # Use an explicitly timed after-close snapshot only for the latest display.
                path = ROOT/"market_sentiment_intraday.csv"
                if path.exists() and days[-1]>src.index[-1]:
                    try:
                        rows = pd.read_csv(path,usecols=["date","snapshot_time",*cols])
                        rows = rows[(rows.date==date_str(days[-1])) &
                                    (rows.snapshot_time >= date_str(days[-1])+" 15:00:00")]
                        if not rows.empty and rows.iloc[-1][cols].notna().all():
                            src.loc[days[-1]] = rows.iloc[-1][cols].astype(float)
                            m.at[days[-1],"stock_estimate"] = True
                    except (ValueError,TypeError,OSError):
                        errors.append("收盘广度快照暂不可用")
            if k == "amount":
                src["activity"] = src.amount_yi.rolling(5).mean()/src.amount_yi.rolling(20).mean()
            if k == "margin":
                src["margin20"] = src.hs_margin_balance_yi.pct_change(20,fill_method=None)
            if k == "mood":
                src = src.where((src>=0)&(src<=100))
                m["latest_fg"] = src.fear_greed_index
            src[k+"_date"] = src.index
            # Date-only feeds with uncertain publication time must predate the close.
            m = pd.merge_asof(m,src,left_index=True,right_index=True,
                              allow_exact_matches=k in ("stock","amount"),
                              tolerance=pd.Timedelta(days=10 if k!="bond" else 14))
        except (OSError,ValueError,KeyError,TypeError) as exc:
            errors.append(name+" · "+type(exc).__name__)
            m[cols] = np.nan
            m[k+"_date"] = pd.NaT
    for col in ("activity","margin20"):
        if col not in m:
            m[col] = np.nan
    if "latest_fg" not in m:
        m["latest_fg"] = np.nan
    # Fixed weights across the entire window. No short-history breadth or limit-up data.
    m["core"] = (25*m.vol_score+20*m.turnover_score+20*m.margin_score+10*m.rsi_score)/75
    return m.rename(columns={"fear_greed_index":"fg","short_sentiment_score":"short",
                             "broad_pressure_score":"pressure"})


def classify(panel, market):
    benchmark = panel["hs300"]["frame"]
    for k in ["val","dd","ma20","ma60","ma120","ma250"]:
        market[k] = benchmark[k]
    def flag(v, valid):
        return v.astype(float).where(valid)
    for asset in panel.values():
        x = asset["frame"]
        x["rs60"] = x.r60 - benchmark.r60.reindex(x.index)
        x["cheap"] = flag(x.val<=.25, x.val.notna())
        x["bottom"] = flag(x.location<=.25, x.location.notna())
        x["up"] = flag((x.ma120>0)&(x.slope>0), x.slope.notna())
        x["rank"] = x["peers"] = np.nan
        x["trend"] = np.select([x.up.eq(1), (x.ma120<0)&(x.slope<0)], [1.,-1.],default=0.)
        x.loc[x.slope.isna(),"trend"] = np.nan
    market["trend"] = benchmark.trend
    for n in [20,60]:
        pool = pd.DataFrame({s:a["frame"][f"ma{n}"] for s,a in panel.items() if a["kind"]!="跨境"}).reindex(market.index)
        count = pool.count(axis=1)
        market["breadth" if n==60 else "breadth20"] = (pool>0).sum(axis=1)/count.where(count>=8)
        if n==60:
            market["count"] = count
    for kind in ("宽基","行业"):
        score = pd.DataFrame({s:(a["frame"].r60+a["frame"].r120)/2
                              for s,a in panel.items() if a["kind"]==kind})
        ranks = score.rank(axis=1,ascending=False,method="min")
        count = score.count(axis=1)
        for s in score:
            x = panel[s]["frame"]
            x["rank"],x["peers"] = ranks[s],count
    for a in panel.values():
        x = a["frame"]
        env = market.reindex(x.index)
        x["fear"] = flag(env.core<=25, env.core.notna())
        x["active"] = flag(env.turnover_score>=60, env.turnover_score.notna())
        x["broad"] = flag(env.breadth>=.60, env.breadth.notna())
        x["repair"] = flag((x.val<=.30)&(x.location<=.35)&(x.ma20>0)&(x.r20>0),
                           x.val.notna()&x.location.notna())
        x["leader"] = flag((x.r60>0)&(x.rs60>0)&(x.ma60>0)&(x["rank"]<=np.ceil(x.peers/4)),
                           x["rank"].notna() & x.rs60.notna() & (x.peers>=4))
        x["risk"] = flag(((x.val>=.8)|(x.location>=.85))&(x.ma20<0),x.val.notna()&x.location.notna())
        if a["kind"]=="跨境":
            x[["repair","leader","risk","rs60"]] = np.nan
        if a is panel["hs300"]:
            x["leader"] = np.nan


def load_panel(cutoff):
    panel,errors = {},[]
    file = ROOT/"radar_closes.json"
    old = quotes.read_json(file)
    for s,spec in qb.SPEC_MAP.items():
        try:
            tape = quotes.tape(spec, cutoff.date(), old.get(s))
            try:
                raw,feat,_ = qb._get_cached_data(s)
            except Exception as exc:
                if tape.empty:
                    raise
                LOG.warning("Only local prices available for %s: %s", s, exc)
                errors.append(spec["name"] + " · 回测数据加载失败，使用独立行情 · " + quotes.failure(exc))
                raw = feat = pd.DataFrame()
            if feat.empty:
                raw = feat = tape.assign(val=np.nan, val_pct=np.nan, val_date=pd.NaT, rsi14=np.nan, extra=True)
            x = features(raw, feat, cutoff, tape=tape, source=quotes.price_file(spec)[1], spec=spec)
            kind = ("跨境" if spec["group_id"].split("_")[1]=="5" or s=="931637" else
                    "风格" if s=="zzhl" else "宽基" if spec["group_id"].split("_")[1]=="1" else "行业")
            panel[s] = dict(frame=x,name=spec["name"],code=spec["code"],kind=kind,
                            metric=spec["metric"].upper(),source=raw.attrs.get("fallback_label") or spec["val_label"])
        except Exception as exc:
            LOG.warning("radar %s: %s",s,exc)
            errors.append(spec["name"]+" · "+type(exc).__name__)
    if "hs300" not in panel:
        raise ValueError("沪深300行情不可用，无法建立交易日历")
    market = external(panel["hs300"]["frame"].index,errors)
    classify(panel,market)
    return panel,market,errors

def date_str(v):
    return None if pd.isna(v) else v.strftime("%Y-%m-%d")


def measures(f,cols):
    def at(n):
        return f.iloc[-1-n][cols].to_dict() if len(f)>n else {}
    return dict(now=at(0), ago5=at(5), ago20=at(20))


def duration(values):
    if not len(values) or pd.isna(values[-1]):
        return None
    diff = np.flatnonzero(values!=values[-1])
    return len(values)-int(diff[-1])-1 if len(diff) else len(values)


def snapshot(panel, market, day):
    m = market.loc[:day]
    sources = {k:date_str(m[k+"_date"].iat[-1]) for k in SOURCES}
    history = m.tail(120)
    cols = ["val","latest_fg","breadth","activity","ma120"]
    env = dict(**measures(m,ENV+["latest_fg"]),sources=sources,
               estimate=bool(m["stock_estimate"].iat[-1]) if "stock_estimate" in m else False,
               lines={k:history[k].tolist() for k in cols},
               days={k:duration(v.to_numpy()) for k,v in {
                   "ma120":m.trend,
                   "val":pd.cut(m.val,[-1,.25,.75,1],labels=False),
                   "latest_fg":pd.cut(m.latest_fg,[-1,20,80,100],labels=False),
                   "breadth":pd.cut(m.breadth,[-1,.35,.65,1],labels=False),
                   "activity":pd.cut(m.activity,[-1,.9,1.1,np.inf],labels=False)}.items()})
    rows = []
    for s,a in panel.items():
        x = a["frame"].loc[:day]
        if x.empty:
            continue
        r = x.iloc[-1]
        valid = x.index[-1] == day
        labels = [k for k in ("repair","leader","risk") if valid and r[k]==1]
        info = {k:v for k,v in a.items() if k!="frame"}
        rows.append(dict(**info, slug=s, **measures(x,FIELDS+["trend"]), date=date_str(x.index[-1]),
                         first=date_str(x.index[0]), val_date=date_str(r.val_date),
                         aligned=valid, extra=r.extra, price_source=r.price_source, labels=labels, age={k:duration(x[k].to_numpy()) for k in labels},
                         line=x.close.tail(250).tolist(), line_start=date_str(x.index[-min(250,len(x))])))
    return dict(version=VERSION,date=date_str(day),env=env,items=rows)


def audit(panel, market):
    def info(s):
        t = s.dropna()
        return dict(start=date_str(t.index[0]) if len(t) else None,
                    end=date_str(t.index[-1]) if len(t) else None,n=len(t))
    sources = {k:info(market[k]) for k in ["fg","core","above_ma20_pct","activity","margin20",
               "equity_bond_spread_pct","cn10y_yield_pct","breadth"]}
    assets = {}
    for s,a in panel.items():
        x = a["frame"]
        gaps = market.index[(market.index>=x.index[0]) & (market.index<=x.index[-1])].difference(x.index)
        assets[s] = dict(name=a["name"],price=info(x.close),valuation=info(x.val),
                         gaps=len(gaps) if a["kind"]!="跨境" else None)
    return dict(sources=sources,assets=assets)


def freeze(payload,root):
    # Content-addressed snapshots preserve earlier observations across revisions.
    body = json.dumps(payload,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()
    digest = hashlib.sha256(body).hexdigest()
    target = root / (payload["date"]+"-"+digest[:16]+".json.gz")
    root.mkdir(parents=True,exist_ok=True)
    try:
        with target.open("xb") as out:
            out.write(gzip.compress(body,mtime=0))
    except FileExistsError:
        if gzip.decompress(target.read_bytes()) != body:
            raise ValueError("归档快照校验失败")
    return digest


def get_view(day=None, study=False, start="2016-01-01", slug="", combination=False):
    with legacy.LOCK:
        cutoff = cutoff_day(datetime.now(qb.MARKET_TZ))
        files = [ROOT/(n+".csv") for n,_ in SOURCES.values()]
        files += [ROOT/"market_index_valuations.json", ROOT/"radar_closes.json", *legacy.CACHE_DIR.glob("*.*")]
        files += list((ROOT/"radar_quotes").glob("*.json"))
        stock = ROOT/"market_sentiment_daily.csv"
        if stock.is_file() and stock.stat().st_mtime < datetime.combine(cutoff,datetime.min.time()).timestamp():
            files.append(ROOT/"market_sentiment_intraday.csv")
        stamp = (cutoff,tuple(sorted((p.name,p.stat().st_mtime_ns,p.stat().st_size) for p in files if p.is_file())))
        if CACHE.get("stamp")!=stamp:
            qb.clear_quant_caches()
            panel,market,errors = load_panel(pd.Timestamp(cutoff))
            CACHE.clear()
            CACHE.update(stamp=stamp,panel=panel,market=market,errors=errors,audit=audit(panel,market))
        panel,market = CACHE["panel"],CACHE["market"]
        dates = market.index[market.index >= "2016-01-01"]
        if dates.empty:
            raise ValueError("无可用行情")
        try:
            target = pd.Timestamp(datetime.strptime(day,"%Y-%m-%d")) if day else dates[-1]
            first = pd.Timestamp(datetime.strptime(start,"%Y-%m-%d"))
        except ValueError as exc:
            raise ValueError("日期格式应为 YYYY-MM-DD") from exc
        if target < dates[0] or target>dates[-1]:
            raise ValueError("日期超出可用行情")
        target = dates[dates.searchsorted(target,side="right")-1]
        if study or combination:
            if first < pd.Timestamp("2016-01-01") or first>target:
                raise ValueError("起始日应在2016年及以后且不晚于观察日")
            if slug and not (combination and slug=="industry") and (slug not in panel or panel[slug]["kind"]=="跨境"):
                raise ValueError("请选择境内标的")
            key = (target,first,slug)
            if combination:
                if CACHE.get("combo_key")!=key:
                    result = combos.with_sensitivity(panel,market,first,target,slug)
                    CACHE.update(combo_key=key,combo_results=qb._clean_json(result))
                return CACHE["combo_results"]
            if CACHE.get("key")!=key:
                result = research.study(panel,first,target,slug)
                CACHE.update(key=key,results=qb._clean_json(result))
            return CACHE["results"]
        view = qb._clean_json(snapshot(panel,market,target))
        if "stages" not in CACHE:
            CACHE["stages"] = stages.histories(panel,market)
        stages.attach(view,market,target,CACHE["stages"])
        view = qb._clean_json(view)
        errors = CACHE["errors"].copy()
        digest = None
        if target == dates[-1] and not day and not errors:
            try:
                digest = freeze(view,ROOT/"radar_snapshots")
            except (OSError,ValueError) as exc:
                errors.append("快照未归档 · "+str(exc))
        status = jobs.summary(view["items"], datetime.now(qb.MARKET_TZ)) if not day else None
        return dict(**view,sync=status,latest=date_str(dates[-1]),cutoff=str(cutoff),
                    dates=[date_str(d) for d in dates], errors=errors, digest=digest,
                    audit=CACHE["audit"] if target==dates[-1] else None)
