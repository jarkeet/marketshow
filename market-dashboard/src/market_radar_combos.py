"""P1 research. All conditions are backward-looking; only the review step uses future prices."""
from itertools import combinations

import numpy as np
import pandas as pd

from market_radar_study import rallies

FACTORS = {"V":"低估值", "P":"近期恐慌", "B":"广度恢复", "S":"相对强势"}
RULES = {"".join(g):" + ".join(FACTORS[k] for k in g)
         for n in range(1,5) for g in combinations(FACTORS,n)}
RULES.update(repair="原低位修复", leader="原趋势领涨")
HORIZON = 120
SPLIT = pd.Timestamp("2021-01-01")
FEE = .00025


def required_count(count, minimum):
    return np.ceil(.8 * count.rolling(60, min_periods=1).max()).clip(lower=minimum)


def enough(count, minimum):
    # Missing quotes must not be counted as declining sectors or new leaders.
    return count >= required_count(count, minimum)


def signals(panel, market, end, panic_cut=20):
    """Compute ranks using the full pool even when the user filters to one index."""
    m = market.loc[:end]
    breadth = m.breadth20.where(enough(m["count"],8))
    floor = breadth.rolling(20).min()
    panic = m.core.rolling(20).min()
    shared = pd.DataFrame({
        "P": (panic<=panic_cut).where(panic.notna()),
        "B": ((floor<=.30)&(breadth>=.40)&((breadth-floor)>=.20-1e-12)).where(floor.notna()),
    },index=m.index)
    frames = {}
    for group in ("行业","宽基"):
        peers = {s:a["frame"].r20 for s,a in panel.items()
                 if a["kind"] in (("行业",) if group=="行业" else ("宽基","风格"))}
        if not peers:
            continue
        score = pd.DataFrame(peers,index=m.index)
        size = score.count(axis=1)
        ranks = score.rank(axis=1,method="average",ascending=False)
        valid = enough(size,4)
        for slug in peers:
            x = panel[slug]["frame"].reindex(m.index)
            flags = shared.copy()
            flags["V"] = (x.val<=.25).where(x.val.notna())
            flags["S"] = (ranks[slug]<=np.ceil(size/3)).where(valid & score[slug].notna())
            ready = flags.notna().all(axis=1) & x.close.notna() & x.open.notna()
            # All variants on a common sample. A gap cannot create a fresh entry.
            rules = pd.DataFrame(index=m.index)
            binary = flags.eq(True)
            for key in RULES:
                if key in ("repair","leader"):
                    rules[key] = x[key].eq(1)
                else:
                    rules[key] = binary[list(key)].all(axis=1)
            frames[slug] = dict(x=x,ready=ready,rules=rules,rank=ranks[slug],size=size,flags=flags)
    return frames, dict(panic=panic, floor=floor, breadth=breadth)


def entries(mask, ready):
    fired = np.zeros(len(mask),dtype=bool)
    eligible = mask[1:] & ~mask[:-1] & ready[1:] & ready[:-1]
    prev = -HORIZON
    for i in np.flatnonzero(eligible)+1:
        if i-prev >= HORIZON:
            fired[i] = True
            prev = i
    return fired


def date_text(ts):
    return ts.date().isoformat()


def inspect_asset(slug, asset, inputs, start, rules=RULES):
    """Calendar-based windows. Keep immature alerts visible, never score them."""
    x, ready = inputs["x"], inputs["ready"].to_numpy()
    dates = x.index
    c = x.close
    cost = (1-FEE)**2
    op = x.open.shift(-1)
    high = (c.rolling(HORIZON).max().shift(-HORIZON)/op-1).to_numpy()
    low = (c.rolling(HORIZON).min().shift(-HORIZON)/op-1).to_numpy()
    ret = (c.shift(-HORIZON)/op*cost-1).to_numpy()
    delay = (c.shift(-HORIZON)/x.open.shift(-2)*cost-1).to_numpy()
    mature = np.isfinite(high)&np.isfinite(ret)&np.isfinite(low)&np.isfinite(delay)
    period = dates>=start
    ref = ready & np.r_[False,ready[:-1]] & period & mature
    before = np.arange(len(dates))+HORIZON<dates.searchsorted(SPLIT)
    late = dates>=SPLIT
    references = {}
    for k,mask in (("full",ref),("prior",ref&before),("recent",ref&late)):
        if mask.any():
            references[k] = (float((high[mask]>=.20-1e-12).mean()),float(ret[mask].mean()))
    marks = list(rallies(c,ready & period))
    price = c.to_numpy()
    records, labels = [], []
    current = dict(slug=slug,name=asset["name"],ready=bool(ready[-1]),
                   rank=inputs["rank"].iat[-1],size=inputs["size"].iat[-1],
                   r20=x.r20.iat[-1],val=x.val.iat[-1],factors=[],missing=[],fresh=[],active=[])
    for k,flag in inputs["flags"].iloc[-1].items():
        if pd.isna(flag):
            current["missing"].append(k)
        elif flag:
            current["factors"].append(k)
    for key in rules:
        active = inputs["rules"][key].to_numpy(dtype=bool)
        fired = entries(active,ready)
        if active[-1]:
            current["active"].append(key)
        if fired[-1]:
            current["fresh"].append(key)
        ix = np.flatnonzero(fired & period)
        for i in ix:
            row = dict(slug=slug, name=asset["name"], key=key, day=date_text(dates[i]),
                       complete=bool(mature[i]))
            if mature[i]:
                sub = "prior" if before[i] else "recent" if late[i] else None
                row.update(entry=date_text(dates[i+1]),exit=date_text(dates[i+HORIZON]),
                           high=high[i],low=low[i],net=ret[i],delay=delay[i],
                           hit=bool(high[i]>=.20-1e-12),segment=sub,
                           ref=references["full"][0],ref_net=references["full"][1],
                           sub_ref=references[sub][0] if sub else None,
                           sub_net=references[sub][1] if sub else None)
            records.append(row)
        for bottom,limit,top in marks:
            j = ix.searchsorted(bottom-10)
            if j<len(ix) and ix[j]<top:
                i = ix[j]
                labels.append(dict(key=key,slug=slug,name=asset["name"],bottom=date_text(dates[bottom]),
                                   limit=date_text(dates[limit]),top=date_text(dates[top]),
                                   day=date_text(dates[i]),early=bool(i<=limit),lead=int(top-i),
                                   since_low=int(i-bottom),move=price[i]/price[bottom]-1))
    return current,records,labels,len(marks)


def avg(rows,k):
    return sum(r[k] for r in rows)/len(rows) if rows else None


def median(rows,k):
    return float(np.median([r[k] for r in rows])) if rows else None


def block(rows,sub=False):
    return dict(n=len(rows), dates=len({r["day"] for r in rows}),
                hit=avg(rows,"hit"),ref=avg(rows,"sub_ref" if sub else "ref"),
                net=avg(rows,"net"),base=avg(rows,"sub_net" if sub else "ref_net"))


def stress(rows):
    """Remove the single most favorable calendar quarter of alerts, not individual trades."""
    if not rows:
        return None
    quarters = {}
    for row in rows:
        d = row["day"]
        k = d[:4]+"Q"+str((int(d[5:7])-1)//3+1)
        quarters.setdefault(k,[]).append(row)
    def excess(group):
        return sum(r["hit"]-r["ref"] for r in group)
    best = max(quarters,key=lambda k:excess(quarters[k]))
    removed = quarters[best]
    n = len(rows)-len(removed)
    return dict(quarters=len(quarters),best=best,removed=len(removed),
                diff=(excess(rows)-excess(removed))/n if n else None)


def summarize(key,records,labels,nr,comparators):
    pending = sum(not r["complete"] for r in records)
    rows = [r for r in records if r["complete"]]
    full = block(rows)
    prior,recent = [block([r for r in rows if r["segment"]==s],True) for s in ("prior","recent")]
    by_date = {}
    for r in rows:
        by_date.setdefault(r["day"],[]).append(r)
    # Count a market-wide event once per date in the sensitivity check.
    day_diff = [avg(rs,"hit")-avg(rs,"ref") for rs in by_date.values()]
    early = [r for r in labels if r["early"]]
    paired = {}
    for other,base in comparators.items():
        diffs = [a["lead"]-base[(a["slug"],a["top"])] for a in labels if (a["slug"],a["top"]) in base]
        paired[other] = dict(n=len(diffs), earlier=sum(v>0 for v in diffs),
                             later=sum(v<0 for v in diffs),days=float(np.median(diffs)) if diffs else None)
    eligible = (full["n"]>=30 and full["dates"]>=10 and len(early)>=5 and
                all(b["n"]>=10 and b["dates"]>=4 for b in (prior,recent)))
    balanced = float(np.mean(day_diff)) if day_diff else None
    stable = eligible and balanced>0 and all(b["hit"]>b["ref"] for b in (full,prior,recent))
    return dict(**full,key=key,name=RULES.get(key,key),prior=prior,recent=recent,pending=pending,
                stress=stress(rows),win=sum(r["net"]>0 for r in rows)/len(rows) if rows else None,
                wins=sum(r["hit"] for r in rows), low=median(rows,"low"),delay=avg(rows,"delay"),
                rallies=nr,early=len(early),lead=median(early,"lead"),offset=median(early,"since_low"),
                coverage=len(early)/nr if nr else None,paired=paired,balanced=balanced,
                status="分段均改善" if stable else "结果不稳" if eligible else "样本有限")


def study(panel, market, start, end, scope="", panic_cut=20):
    frames,shared = signals(panel,market,end,panic_cut)
    all_rows,all_marks,now = [],[],[]
    nr = 0
    for slug,inputs in frames.items():
        a = panel[slug]
        if scope and scope!=slug and not (scope=="industry" and a["kind"]=="行业"):
            continue
        if not inputs["x"].close.notna().any():
            continue
        current,records,labels,count = inspect_asset(slug,a,inputs,start)
        now.append(current)
        all_rows.extend(records)
        all_marks.extend(labels)
        nr += count
    comparators = {k:{(a["slug"],a["top"]):a["lead"] for a in all_marks if a["key"]==k}
                   for k in ("repair","leader","V","P","B","S","VP","VPBS")}
    summary = []
    for key in RULES:
        row = summarize(key,[r for r in all_rows if r["key"]==key],
                        [r for r in all_marks if r["key"]==key],nr,comparators)
        if key in ("repair","leader") and now and all(panel[x["slug"]]["frame"][key].loc[:end].dropna().empty for x in now):
            row["status"]="不适用"
        summary.append(row)
    return dict(start=start,end=end,scope=scope,rows=summary,now=now,panic_cut=panic_cut,
                market={k:v.iat[-1] for k,v in shared.items()},
                events=sorted(all_rows,key=lambda a:a["day"],reverse=True),
                marks=sorted(all_marks,key=lambda a:a["top"],reverse=True))


def with_sensitivity(panel,market,start,end,scope):
    """Neighboring cutoffs are diagnostics only and never select live signals."""
    result = study(panel,market,start,end,scope)
    variants = {}
    for cut in (15,25):
        rows = study(panel,market,start,end,scope,cut)["rows"]
        variants[cut] = {r["key"]:r for r in rows if "P" in r["key"]}
    for row in result["rows"]:
        if "P" not in row["key"]:
            continue
        checks = []
        for cut in (15,20,25):
            v = row if cut==20 else variants[cut][row["key"]]
            checks.append(dict(cut=cut,n=v["n"],dates=v["dates"],hit=v["hit"],ref=v["ref"],
                               early=v["early"],net=v["net"],base=v["base"],
                               trimmed=v["stress"]["diff"] if v["stress"] else None))
        row["sensitivity"] = checks
    return result
