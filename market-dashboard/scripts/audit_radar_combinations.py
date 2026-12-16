"""Export the P1 condition study. No refreshing, fitting, or choosing a threshold."""
import csv
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))

import pandas as pd
import market_radar_view as radar
import market_radar_combos as combos


def pct(v):
    return round(v*100,4) if v is not None else None


def save(path, rows):
    if not rows:
        return
    with path.open("w",encoding="utf-8-sig",newline="") as out:
        w = csv.DictWriter(out,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def record(r,scope,cut):
    st = r["stress"] or {}
    row = {"范围":scope,"核心情绪阈值":cut,"条件":r["name"],"检查":r["status"],
           "完整样本":r["n"],"不同触发日":r["dates"],"窗口不完整":r["pending"],
           "命中":r["wins"],"误报":r["n"]-r["wins"],"命中率%":pct(r["hit"]),
           "同期%":pct(r["ref"]),"日期等权改善百分点":pct(r["balanced"]),
           "120日平均净收益%":pct(r["net"]),"同期平均净收益%":pct(r["base"]),
           "延后一天入场净收益%":pct(r["delay"]),"期间最低收益中位数%":pct(r["low"]),
           "120日正收益比例%":pct(r["win"]),"提前覆盖":r["early"],"行情总数":r["rallies"],
           "覆盖率%":pct(r["coverage"]),"距20%中位天数":r["lead"],"距低点中位天数":r["offset"],
           "分布季度数":st.get("quarters"),"最大贡献季度":st.get("best"),
           "剔除后命中差百分点":pct(st.get("diff"))}
    for period,field in [("2016-2020","prior"),("2021起","recent")]:
        b=r[field]
        row.update({period+"次数":b["n"],period+"日期数":b["dates"],
                    period+"命中率%":pct(b["hit"]),period+"对照%":pct(b["ref"])})
    for k in ["repair","leader","VP","VPBS"]:
        p=r["paired"][k]
        name=combos.RULES[k]
        row.update({name+"共同段数":p["n"],"比"+name+"早的段数":p["earlier"],
                    "比"+name+"晚的段数":p["later"],"比"+name+"早的中位天数":p["days"]})
    return row


def export():
    v=radar.get_view()
    if v["errors"]:
        raise RuntimeError(v["errors"])
    folder=radar.ROOT/"radar_audit"/v["date"]
    folder.mkdir(parents=True,exist_ok=True)
    panel,market=radar.CACHE["panel"],radar.CACHE["market"]
    rows=[]
    for cut in (20,15,25):
        for scope,title in [("industry","行业指数"),("","全部境内")]:
            run=combos.study(panel,market,pd.Timestamp("2016-01-01"),pd.Timestamp(v["date"]),scope,cut)
            for r in run["rows"]:
                rows.append(record(r,title,cut))
                if r["key"] in ("VP","VPBS"):
                    print(title,cut,r["key"],r["n"],r["wins"],pct(r["hit"]),pct(r["ref"]),
                          "date",pct(r["balanced"]),r["stress"],"net",pct(r["net"]),pct(r["base"]),
                          "low",pct(r["low"]),"vs repair",r["paired"]["repair"],"vs four",r["paired"]["VPBS"])
            if cut==20 and not scope:
                save(folder/"combination-events.csv",[
                    {"条件":combos.RULES[a["key"]],"标的":a["name"],"触发日":a["day"],
                     "完整窗口":a["complete"],"次日开盘日":a.get("entry"),"到期日":a.get("exit"),
                     "命中":a.get("hit"),"期间最高%":pct(a.get("high")),"期间最低%":pct(a.get("low")),
                     "期末净收益%":pct(a.get("net"))} for a in run["events"]])
                save(folder/"combination-rallies.csv",[
                    {"标的":a["name"],"低点日":a["bottom"],"达到10%":a["limit"],"达到20%":a["top"],
                     "条件":combos.RULES[a["key"]],"首次提醒":a["day"],"早期覆盖":a["early"],
                     "距20%天数":a["lead"],"相对低点天数":a["since_low"]} for a in run["marks"]])
                print("当日低估值与恐慌",[(a["name"],a["ready"]) for a in run["now"] if "VP" in a["active"]])
    save(folder/"combinations.csv",rows)
    print(folder,len(rows))


if __name__=="__main__":
    export()
