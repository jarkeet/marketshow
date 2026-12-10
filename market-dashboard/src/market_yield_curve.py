"""用户曲线手册：五级水位、20/60日形态及仅使用截至当日数据的组合判断。"""
from bisect import bisect_right
from io import BytesIO

import pandas as pd
import requests

from market_credit_macro import curve_history


MANUAL_PARAMS = {"windows": [20, 60], "confirm_calendar_days": 30,
                 "strong_confirm_calendar_days": 90, "recent_exit_observations": 60,
                 "rapid_steepening_bp": 25, "hy_max_age_days": 7, "sloos_max_age_days": 150,
                 "bb_calm_max_bp": 300, "bb_calm_max_change20_bp": 25}


def curve_water(spread_bp):
    if spread_bp < -50: return "深度倒挂"
    if spread_bp < 0: return "轻度倒挂"
    if spread_bp < 50: return "平坦 / 临界带"
    if spread_bp <= 150: return "正常陡峭"
    return "极端陡峭"


def manual_shape(dl, ds):
    """手册四形态要求两端同向，单端或异向变化不硬归四形态。"""
    dl, ds = round(float(dl), 4), round(float(ds), 4)
    delta = round(dl-ds, 4)
    if dl < 0 and ds < 0:
        if delta > 0: return "牛陡"
        if delta < 0: return "牛平"
    if dl > 0 and ds > 0:
        if delta > 0: return "熊陡"
        if delta < 0: return "熊平"
    if delta == 0: return "利差未变"
    return "混合 / 单端变化"


def supplement_treasury_tail(long, short, spread, short_code):
    """FRED利差先更新时，仅从财政部同日CSV补缺，不覆盖已有历史端点。"""
    if spread.dropna().empty or long.dropna().empty or short.dropna().empty:
        return long,short
    if spread.dropna().index.max()<=min(long.dropna().index.max(),short.dropna().index.max()):
        return long,short
    year=spread.dropna().index.max().year
    url=f"https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{year}/all"
    try:
        response=requests.get(url,params={"type":"daily_treasury_yield_curve","field_tdr_date_value":str(year),"_format":"csv"},timeout=20)
        response.raise_for_status()
        frame=pd.read_csv(BytesIO(response.content))
        dates=pd.to_datetime(frame["Date"],format="%m/%d/%Y")
        def fill(original,column):
            new=pd.Series(pd.to_numeric(frame[column],errors="coerce").values,index=dates).dropna().sort_index()
            new=new.loc[~new.index.duplicated(keep="last")]
            new=new.loc[(new.index>original.dropna().index.max()) & (new.index<=spread.dropna().index.max())]
            return original.combine_first(new).sort_index()
        return fill(long,"10 Yr"),fill(short,"2 Yr" if short_code=="DGS2" else "3 Mo")
    except (requests.RequestException,ValueError,KeyError):
        return long,short


def manual_curve_history(long, short, spread=None, params=None):
    p = dict(MANUAL_PARAMS, **(params or {}))
    frame = pd.concat({"long": long, "short": short, **({"spread": spread} if spread is not None else {})}, axis=1)
    frame = frame.replace([float("inf"), float("-inf")], float("nan"))
    frame = frame.dropna(subset=["spread"] if spread is not None else ["long","short"]).sort_index()
    frame = frame.loc[(frame.index.dayofweek < 5) & ~frame.index.duplicated(keep="last")]
    # 利差优先用T10Y2Y/T10Y3M；长短端用于解释驱动力。单位均是百分数。
    errors=((frame.long-frame.short-frame.spread)*100).round(4) if spread is not None else pd.Series(0.0,index=frame.index)
    mismatch=errors.abs()>2.0001
    # 水位始终以官方期限利差为准；异常端点只影响该日及引用其端点的动态窗口。
    frame.loc[mismatch,["long","short"]]=float("nan")
    rows = curve_history(frame.long, frame.short, spread_series=frame.spread if spread is not None else None)
    values = frame[["long", "short"]]
    deltas = {w: (values.diff(w)*100).round(4) for w in p["windows"]}
    episode_start = None
    episode_min = None
    last_deep_exit = None
    deep_exit_age = None
    for i, row in enumerate(rows):
        day = pd.Timestamp(row[0])
        s = round(float(frame.loc[day,"spread"])*100,4) if spread is not None else row[1]
        row[1] = s
        row[6] = "倒挂" if s < 0 else "持平" if s == 0 else "正斜率"
        meta = row[10]
        if deep_exit_age is not None:
            deep_exit_age += 1
        inversion_calendar_days = 0
        if s < 0:
            if episode_start is None:
                episode_start, episode_min = day, s
            episode_min = min(episode_min,s)
            inversion_calendar_days = (day-episode_start).days+1
        elif episode_start is not None:
            previous_day = pd.Timestamp(rows[i-1][0])
            duration = (previous_day-episode_start).days+1
            if episode_min < -50 and duration >= p["confirm_calendar_days"]:
                last_deep_exit, deep_exit_age = row[0], 0
            episode_start = episode_min = None
        windows = {}
        for w in p["windows"]:
            d = deltas[w].loc[day]
            if d.isna().any():
                windows[str(w)] = {"shape":"样本不足", "long_change":None,"short_change":None,
                                   "spread_change":None,"rapid_bull":False}
            else:
                dl, ds = float(d.long), float(d.short)
                change = round(dl-ds,4)
                shape = manual_shape(dl,ds)
                windows[str(w)] = {"shape":shape,"long_change":dl,"short_change":ds,
                                   "spread_change":change,
                                   "rapid_bull":shape=="牛陡" and change>=p["rapid_steepening_bp"]}
        meta.update({"static":curve_water(s),"windows":windows,
                     "source_mismatch_bp":float(errors.loc[day]) if mismatch.loc[day] else None,
                     "inversion_calendar_days":inversion_calendar_days,
                     "confirmed_inversion":inversion_calendar_days>=p["confirm_calendar_days"],
                     "confirmed_three_months":inversion_calendar_days>=p["strong_confirm_calendar_days"],
                     "last_deep_exit":last_deep_exit,"deep_exit_age":deep_exit_age,
                     "recent_deep_exit":s>=0 and deep_exit_age is not None and deep_exit_age<=p["recent_exit_observations"]})
        row[7] = windows["20"]["shape"]
    return rows


def manual_decision(two, three, credit=None, sloos=None, bb=None, window=20, params=None):
    """输入必须是已按日期截断的记录；再次检查日期与时效，防止未来/陈旧信用确认。"""
    p = dict(MANUAL_PARAMS, **(params or {}))
    day = three[0]
    def usable(row, max_age):
        return bool(row and 0 <= (pd.Timestamp(day)-pd.Timestamp(row[0])).days <= max_age)
    hy_ok = usable(credit,p["hy_max_age_days"])
    sl_ok = usable(sloos,p["sloos_max_age_days"]) and (len(sloos)<8 or sloos[7]=="release")
    bb_ok = usable(bb,p["hy_max_age_days"])
    hy_stress = hy_ok and credit[1]>500
    sl_stress = sl_ok and max(sloos[1],sloos[2])>20
    bb_calm = bool(bb_ok and len(bb)>=15 and bb[7]<p["bb_calm_max_bp"]
                   and bb[11] is not None and bb[11]<p["bb_calm_max_change20_bp"])
    meta = three[10]
    motion = meta["windows"][str(window)]
    shape = motion["shape"]
    recent_bull = meta["recent_deep_exit"] and motion["rapid_bull"]
    credit_calm = hy_ok and credit[1]<400 and bb_calm and sl_ok and not sl_stress
    result = {"id":"static", "label":"按静态水位观察", "color":"#64748b",
              "static":curve_water(three[1]),"shape":shape,"window":window,
              "macro_confirmed":meta["confirmed_inversion"],
              "credit":{"hy_date":credit[0] if credit else None,"hy_bp":credit[1] if credit else None,
                        "hy_usable":hy_ok,"sloos_date":sloos[0] if sloos else None,
                        "sloos_large":sloos[1] if sloos else None,"sloos_small":sloos[2] if sloos else None,
                        "sloos_usable":sl_ok,"bb_date":bb[0] if bb else None,"bb_calm":bb_calm},
              "explanation":"先按10Y−3M定水位，再核对持续性、动态形态和信用。"}
    def select(key,label,color,text):
        result.update(id=key,label=label,color=color,explanation=text)
        return result
    if recent_bull and (hy_stress or sl_stress):
        return select("crisis","危机确认期（手册红灯）","#b91c1c",
                      "近期结束持续深度倒挂，出现快速牛陡，且HY>500bp或已发布SLOOS任一企业组>20%。手册条件命中，不代表官方危机认定。")
    if recent_bull:
        return select("await_credit","倒挂后快速牛陡，待信用确认","#c2410c",
                      "利率端条件已满足，但尚无有效HY>500bp或SLOOS>20%的确认；不自动升级为危机。")
    if two is None or two[0]!=day:
        return select("missing_pair","主曲线可评级，前哨同日报价缺失","#64748b","只使用10Y−3M静态水位，不拼接不同日期作背离判断。")
    if three[1]<0 and not meta["confirmed_inversion"]:
        return select("noise","倒挂待持续确认","#a16207","日度水位已倒挂，但尚未跨满30个自然日；即使出现双曲线背离，也不作手册的持续宏观预警确认。")
    if two[1]>0 and three[1]<0:
        return select("easing_divergence","降息抢跑背离（高度警惕）","#c2410c",
                      "2Y曲线转正而3M仍倒挂，不能误判为警报解除；这提示预期分化，不能单凭曲线证明已经降息。")
    if two[1]<0 and three[1]>0:
        return select("hiking_divergence","加息抢跑期（手册黄灯）","#a16207",
                      "2Y已倒挂、3M仍为正，先作为政策预期前哨；没有固定的一年以上安全缓冲保证。")
    if three[1]<0 and shape=="牛平" and hy_ok and credit[1]<400:
        return select("tight_consumption","紧缩消耗期（手册橙灯）","#c2410c",
                      "主曲线倒挂且牛平，HY低于400bp；信用尚平静仍需关注持续性，不能据此排除系统性风险。")
    if 50<=three[1]<=150 and shape=="牛陡" and not motion["rapid_bull"] and not meta["recent_deep_exit"] and credit_calm:
        return select("expansion","健康扩张参考（手册绿灯）","#15803d","主曲线正常陡峭、温和牛陡，HY/BB及已发布SLOOS未触发本页压力条件；这是组合参考，不保证未来走势。")
    if shape=="熊陡":
        return select("bear_unknown","熊陡性质待确认","#b45309","可能是复苏，也可能是通胀、期限溢价或债务压力；缺少这些外部证据，程序不擅自判定复苏型或债务恐慌型。")
    return result


def build_curve_rules(sources, params=None):
    p = dict(MANUAL_PARAMS, **(params or {}))
    two = {r[0]:r for r in sources.get("curve2",{}).get("rows",[])}
    def index(key, published=False):
        rows = sources.get(key,{}).get("rows",[])
        if published: rows=[r for r in rows if len(r)<8 or r[7]=="release"]
        rows=sorted(rows,key=lambda r:r[0])
        return [r[0] for r in rows],rows
    indexes={"credit":index("credit"),"sloos":index("sloos",True),"bb":index("ccc")}
    def before(key,day):
        dates,rows=indexes[key]
        i=bisect_right(dates,day)-1
        return rows[i] if i>=0 else None
    rows=[]
    registry={}
    for three in sources.get("curve3",{}).get("rows",[]):
        if len(three)<11 or "windows" not in three[10]: continue
        args={k:before(k,three[0]) for k in indexes}
        decisions={str(w):manual_decision(two.get(three[0]),three,window=w,params=p,**args) for w in p["windows"]}
        compact={"credit":decisions[str(p["windows"][0])]["credit"]}
        for window,decision in decisions.items():
            registry[decision["id"]]={key:decision[key] for key in ["label","color","explanation"]}
            compact[window]={key:decision[key] for key in ["id","static","shape","window","macro_confirmed"]}
        rows.append([three[0],compact])
    return {"rows":rows,"rules":registry,"params":p,"status":"ok" if rows else "empty"}
