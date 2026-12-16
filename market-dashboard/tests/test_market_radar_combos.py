import unittest
import json
import numpy as np
import pandas as pd

import market_radar_combos as combos
from market_quant_backtest import _clean_json


def fixtures(n=450):
    ix = pd.bdate_range("2020-07-01",periods=n)
    market = pd.DataFrame(dict(core=42.,breadth20=.5,count=10),index=ix)
    panel = {}
    for i in range(6):
        f = pd.DataFrame(dict(close=100.,open=100.,val=.4,r20=.01*i,repair=0.,leader=0.),index=ix)
        panel[str(i)] = dict(frame=f,name=str(i),kind="行业")
    return ix,market,panel


class ComboStudyTests(unittest.TestCase):
    def test_recovery_preserves_panic_for_twenty_days(self):
        ix,m,p=fixtures()
        f=p["5"]["frame"]
        f.loc[ix[35]:,"val"]=.25
        m.loc[ix[30],["core","breadth20"]]=[20.,.3]
        frames,_=combos.signals(p,m,ix[-1])
        r=frames["5"]["rules"]
        self.assertEqual(len(r.columns),17)
        self.assertTrue(r.at[ix[49],"VPBS"])
        self.assertFalse(r.at[ix[50],"VPBS"])
        self.assertFalse(r.at[ix[50],"B"])
        self.assertFalse(frames["3"]["rules"].at[ix[49],"S"])
        # Comparing one industry must not change its rank.
        result=combos.study(p,m,ix[0],ix[45],"5")
        self.assertEqual(result["now"][0]["rank"],1)
        self.assertEqual(result["now"][0]["size"],6)
        self.assertIn("VPBS",result["now"][0]["active"])

    def test_no_new_alert_on_missing_or_resumed_data(self):
        mask=np.zeros(360,dtype=bool)
        mask[[10,11,14,31,129,130,135,250]]=True
        valid=np.ones(360,dtype=bool)
        valid[13]=valid[31]=False
        self.assertEqual(np.flatnonzero(combos.entries(mask,valid)).tolist(),[10,135])
        ix,m,p=fixtures()
        m.loc[ix[40],"count"]=7
        p["0"]["frame"].loc[ix[40],"val"]=.2
        result=combos.study(p,m,ix[0],ix[40],"0")
        self.assertFalse(result["now"][0]["ready"])
        self.assertIn("V",result["now"][0]["active"])
        self.assertNotIn("V",result["now"][0]["fresh"])
        self.assertIn("B",result["now"][0]["missing"])

    def test_open_cost_maturity_and_cross_year_embargo(self):
        ix,m,p=fixtures()
        f=p["5"]["frame"]
        f.loc[ix[60],"val"]=.2
        f.loc[ix[61],"open"]=90.
        f.loc[ix[62],"close"]=108.
        def get(stop):
            res=combos.study(p,m,ix[0],ix[stop],"5")
            return next(v for v in res["rows"] if v["key"]=="V")
        self.assertEqual(get(179)["pending"],1)
        r=get(180)
        self.assertEqual((r["n"],r["wins"]),(1,1))
        self.assertAlmostEqual(r["net"],100/90*(1-.00025)**2-1)
        self.assertAlmostEqual(r["delay"],(1-.00025)**2-1)
        self.assertEqual(r["prior"]["n"]+r["recent"]["n"],0)
        self.assertEqual(r["status"],"样本有限")

    def test_matched_lead_and_late_signal(self):
        ix,m,p=fixtures()
        f=p["5"]["frame"]
        f.loc[ix[135],"close"]=85.
        f.loc[ix[136]:ix[155],"close"]=92.
        f.loc[ix[156]:ix[159],"close"]=95.
        f.loc[ix[160]:,"close"]=105.
        f.loc[ix[136],"val"]=.2
        f.loc[ix[158],"repair"]=1.
        m.loc[ix[130],"core"]=19.
        run=combos.study(p,m,ix[0],ix[-1],"5")
        rows={v["key"]:v for v in run["rows"]}
        r=rows["VP"]
        self.assertEqual((r["rallies"],r["early"],r["lead"]),(1,1,24))
        self.assertEqual(r["paired"]["repair"],dict(n=1,days=22,earlier=1,later=0))
        self.assertEqual(rows["repair"]["early"],0)
        self.assertEqual(rows["repair"]["paired"]["VP"]["days"],-22)

    def test_cutoff_and_future_mutation(self):
        ix,m,p=fixtures()
        def replay():
            return json.dumps(_clean_json(combos.study(p,m,ix[0],ix[250])),allow_nan=False)
        before=replay()
        m.loc[ix[251]:,"core"]=1.
        for a in p.values():
            a["frame"].loc[ix[251]:,["close","val","r20"]]=[500.,.02,7.]
        self.assertEqual(before,replay())

    def test_best_quarter_and_same_day_weighting(self):
        records=[dict(day=day,hit=hit,ref=.25,ref_net=.01,net=.05,complete=True,segment=None,
                      low=-.02,delay=.03) for day,hit in [("2020-01-01",1),("2020-01-01",1),("2020-05-01",0)]]
        row=combos.summarize("VP",records,[],0,{})
        self.assertEqual(row["dates"],2)
        self.assertEqual(row["balanced"],.25)
        self.assertEqual(row["stress"]["diff"],-.25)
        self.assertEqual(row["coverage"],None)

    def test_neighboring_cutoffs_do_not_replace_primary(self):
        ix,m,p=fixtures()
        m.loc[ix[55],"core"]=18.
        p["5"]["frame"].loc[ix[55],"val"]=.17
        result=combos.with_sensitivity(p,m,ix[0],ix[-1],"5")
        rows={r["key"]:r for r in result["rows"]}
        self.assertEqual([v["n"] for v in rows["VP"]["sensitivity"]],[0,1,1])
        self.assertEqual(rows["VP"]["n"],1)
        self.assertNotIn("sensitivity",rows["V"])
        self.assertEqual(result["panic_cut"],20)
