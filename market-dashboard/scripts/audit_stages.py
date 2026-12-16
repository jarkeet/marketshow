"""Run from the project root with PYTHONPATH=src. Uses only local radar inputs."""
import json
import pandas as pd
import numpy as np
import market_radar_view as view
import market_radar_combos as cb


def audit():
    snapshot=view.get_view()
    panel,market=view.CACHE["panel"],view.CACHE["market"]
    end=market.index[-1]
    start=pd.Timestamp("2016-01-01")
    frames,_=cb.signals(panel,market,end)
    stages=view.CACHE["stages"][1]
    names={**cb.RULES,"fixed":"固定低估线","fixed_turn":"固定修复线","window":"恐慌窗口及以上","turn":"初步修复及以上","confirm":"扩散确认及以上"}
    rows,marks,total=[],[],0
    for slug,inputs in frames.items():
        stage=stages[slug]
        fixed=view.stages.track(inputs["x"],inputs["flags"],market.core,adaptive=False)
        inputs["rules"]["fixed"]=fixed.level.between(2,5)
        inputs["rules"]["fixed_turn"]=fixed.level.between(3,5)
        for k,n in (("window",2),("turn",3),("confirm",4)):
            inputs["rules"][k]=stage.level.between(n,5)
        inputs["ready"] &= stage.level.ne(7)
        _,events,labels,count=cb.inspect_asset(slug,panel[slug],inputs,start,names)
        rows.extend(events)
        marks.extend(labels)
        total+=count
    pairs={k:{(a["slug"],a["top"]):a["lead"] for a in marks if a["key"]==k}
           for k in ("repair","VPBS","VP")}
    report=[]
    for key,name in names.items():
        events=[r for r in rows if r["key"]==key]
        labels=[r for r in marks if r["key"]==key]
        r=cb.summarize(key,events,labels,total,pairs)
        r.update(key=key,name=name)
        report.append(r)
        if key in ("fixed","fixed_turn","VP","VPBS","repair","window","turn","confirm"):
            print(name, r["n"],*[round(100*(v or 0),2) for v in
                (r["hit"],r["coverage"],r["net"],r["low"],r["prior"]["hit"],r["recent"]["hit"])],
                r["status"],r["paired"]["VPBS"],r["paired"]["repair"])
    root=view.ROOT/"radar_audit"
    root.mkdir(exist_ok=True)
    pd.DataFrame(rows).to_csv(root/"stage_events.csv",index=False,encoding="utf-8-sig")
    pd.DataFrame(marks).to_csv(root/"stage_pairs.csv",index=False,encoding="utf-8-sig")
    # Resample calendar years jointly to retain correlated alerts within a year.
    mature=pd.DataFrame(rows).query("complete == True").copy()
    mature["year"]=mature.day.str[:4]
    groups=mature.groupby(["year","key"]).hit.agg(["sum","size"])
    counts=groups.unstack(fill_value=0)
    rng=np.random.default_rng(117)
    batches=rng.integers(len(counts),size=(5000,len(counts)))
    def sampled(k):
        hits=counts["sum"][k].to_numpy()[batches].sum(axis=1)
        sizes=counts["size"][k].to_numpy()[batches].sum(axis=1)
        return hits/np.where(sizes>0,sizes,np.nan)
    intervals={}
    for other in ["VPBS","repair","VP","fixed"]:
        intervals[other]=np.nanpercentile(sampled("window")-sampled(other),[2.5,97.5]).tolist()
    print("year bootstrap",intervals)
    data=dict(intervals=intervals,start=str(start.date()),end=str(end.date()),rallies=total,rows=report)
    (root/"stage_results.json").write_text(json.dumps(view.qb._clean_json(data),ensure_ascii=False,
                                                     indent=2,allow_nan=False),encoding="utf-8")
    print(total,snapshot["env"]["stages"][-1])
    print([(x["name"],x["stage"]["level"]) for x in snapshot["items"]])


if __name__=="__main__":
    audit()
