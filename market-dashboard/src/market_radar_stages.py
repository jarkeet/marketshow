"""Causal, per-index opportunity histories. No outcome labels in this module."""
import numpy as np
import pandas as pd
import market_radar_combos as combos

NAMES = ["常态观察","低估关注","恐慌窗口","初步修复","扩散确认","趋势确认","高位走弱","数据不足"]


def environment(m):
    b = m.breadth20.where(combos.enough(m["count"],8))
    rise = b - b.rolling(20).min()
    return pd.Series(np.select([
        b.isna() | m.trend.isna() | m.core.isna(),
        (m.val>=.75)&(m.ma20<0)&(b<.40),
        (m.core<=20)&(b<.30),
        (m.trend==1)&(m.breadth>=.60),
        (b>=.40)&(rise>=.20)&(m.trend!=1),
        (m.trend==-1)&(b<.30),
        (m.trend==-1)&(m.val<=.25),
        m.trend==1],
        ["数据不足","高位分化","恐慌出清","广泛上行","反弹修复","下行承压","低位筑底","上行分化"],
        default="震荡观察"),index=m.index)


def track(x, factors, core, adaptive=True):
    c = x.close
    # Only completed observations enter adaptive thresholds.
    threshold = x.val.shift().rolling(750,min_periods=250).quantile(.25).clip(.15,.35).fillna(.25)
    sigma = c.pct_change(fill_method=None).shift().rolling(60,min_periods=40).std()
    hurdle = (sigma*1.5).clip(.015,.06)
    if not adaptive:
        threshold = pd.Series(.25,index=x.index)
        hurdle = hurdle.where(hurdle.isna(),.03)
    lows = c.rolling(10).min()
    rebound = c/lows-1
    cheap = x.val.le(threshold)
    panic = core.le(20)
    strong = factors.S.eq(True)
    broad = factors.B.eq(True)
    support = strong|broad
    bounce = (rebound>=hurdle)&(c>c.rolling(5).mean())
    # An episode lasts at most 60 sessions from the first paired observation.
    levels = []
    v = p = seed = turn = confirm = last_help = -1000
    floor = np.nan
    events = []
    ready = c.notna() & x.val.notna() & hurdle.notna() & core.notna()
    for i,(ok,low,fear,up,helped,trend,risk,price) in enumerate(zip(
            ready,cheap,panic,bounce,support,x.trend,x.risk.eq(1),c)):
        if not ok or risk:
            v = p = seed = turn = confirm = last_help = -1000
            level = 7 if not ok else 6
        else:
            if helped:
                last_help=i
            if low:
                v=i
            if fear:
                p=i
            if i-seed>=60 or (turn>=0 and price<floor):
                seed=turn=confirm=-1000
            if i-v<40 and i-p<20 and seed<0:
                seed=i
            level = int(i-v<40)
            if seed>=0:
                level=2
                if turn<0 and up:
                    turn=i
                    floor=lows.iat[i]
                if turn>=0:
                    level=3
                    if i-last_help<10:
                        confirm=last_help
                    if i-confirm<10:
                        level=5 if trend==1 else 4
        levels.append(level)
        events.append((v,p,seed,turn,confirm))
    result = pd.DataFrame(events,index=x.index,columns=["v","p","seed","turn","confirm"])
    result["level"]=levels
    result["threshold"]=threshold
    result["hurdle"]=hurdle
    result["rebound"]=rebound
    result["strong"]=strong
    result["broad"]=broad
    return result


def histories(panel, market):
    inputs,_ = combos.signals(panel,market,market.index[-1])
    out = {s:track(g["x"],g["flags"],market.core) for s,g in inputs.items()}
    for s,a in panel.items():
        if a["kind"]=="跨境":
            x=a["frame"]
            # No domestic sentiment or rankings applied to overseas observations.
            out[s]=pd.DataFrame({"level":np.select([x.val.isna(),(x.val>=.8)&(x.ma20<0),
                                                       x.val<=.25],[7,6,1],default=0)},index=x.index)
    return environment(market),out


def changes(series, labels=None):
    points = np.flatnonzero(series.ne(series.shift()).to_numpy())
    return [dict(date=series.index[i].date().isoformat(),
                 name=labels[int(series.iat[i])] if labels else series.iat[i],
                 days=int(len(series)-i)) for i in points[-6:]]


def describe(frame, cutoff):
    f=frame.loc[:cutoff]
    row=f.iloc[-1]
    level=int(row.level)
    trail=changes(f.level,NAMES)
    result=dict(level=level,name=NAMES[level],trail=trail,days=trail[-1]["days"])
    if "v" not in f:
        return dict(**result, reason="跨境仅观察估值和高位风险，不套用境内情绪与行业排名。")
    def stamp(k):
        pos=int(row[k])
        return f.index[pos].strftime("%Y-%m-%d") if pos>=0 else "—"
    result.update(threshold=row.threshold,hurdle=row.hurdle,rebound=row.rebound,
                  seed=stamp("seed"),cheap=stamp("v"),panic=stamp("p"),turn=stamp("turn"),confirm=stamp("confirm"),
                  strong=row.strong,broad=row.broad)
    if row.turn>=0:
        first=f.iloc[int(row.turn)]
        result.update(trigger_rebound=first.rebound,trigger_hurdle=first.hurdle)
    if row.confirm>=0:
        support=f.iloc[int(row.confirm)]
        result["support"]="、".join(k for k,on in (("广度恢复",support.broad),("同组强势",support.strong)) if on)
    result["reason"]=[
        "近40日未保留低估信号","低估线索仍有效，等待恐慌窗口",
        "已出现低估和恐慌，等待反弹达标并站上5日线",
        "反弹已达标，等待广度修复或同组强势",
        "已有广度或相对强弱支持，等待中期上行",
        "已有修复支持，且120日线向上、价格在其上方",
        "估值或价格处于高位且收盘跌破20日线，停止跟踪",
        "行情、估值、波动或核心情绪不足，暂停判断"][level]
    return result


def attach(view, market, day, history):
    env,assets=history
    view["env"]["stages"]=changes(env.loc[:day])
    if env.loc[day] == "数据不足":
        count = market.loc[:day, "count"]
        required = combos.required_count(count, 8).iat[-1]
        if count.iat[-1] < required:
            view["env"]["required_count"] = int(required)
    b=market.loc[:day,"breadth20"]
    view["env"]["floor20"]=b.rolling(20).min().iat[-1]
    for item in view["items"]:
        f=assets[item["slug"]]
        if f.index[0] <= pd.Timestamp(item["date"]):
            item["stage"]=describe(f,pd.Timestamp(item["date"]))
