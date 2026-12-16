import json
import unittest
from datetime import date,datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd

import market_radar_view as view
import market_radar_study as study


def sample(n=950):
    dates = pd.bdate_range("2017-01-02",periods=n)
    c = np.linspace(90, 140, n)
    return pd.DataFrame(dict(date=dates,open=c-.1,close=c,val=15.,val_pct=.18,
                             volume=100.,rsi14=50.))


class ViewTests(unittest.TestCase):
    def test_close_cutoff_weekend(self):
        self.assertEqual(view.cutoff_day(datetime(2026,12,15,14,59)),date(2026,12,14))
        self.assertEqual(view.cutoff_day(datetime(2026,12,15,15)),date(2026,12,15))
        self.assertEqual(view.cutoff_day(datetime(2026,12,14,9)),date(2026,12,11))
        self.assertEqual(view.cutoff_day(datetime(2026,12,13,21)),date(2026,12,11))

    def test_price_and_valuation_are_distinct(self):
        raw = sample()
        last = raw.date.iat[-1]
        day = last+pd.Timedelta(days=1)
        q = dict(date=view.date_str(day),open=142.,high=144.,low=138.,close=141.,
                 prev=view.date_str(last),previous=140.,volume=200.)
        f = view.features(raw,raw,day,q)
        self.assertEqual(f.index[-1],day)
        self.assertEqual(f.val_date.iat[-1],last)
        self.assertEqual(f.location.iat[-1],1.)
        self.assertTrue(f.extra.iat[-1])
        q["previous"]=120.
        self.assertEqual(view.features(raw,raw,day,q).index[-1],last)
        raw["val_date"]=raw.date-pd.Timedelta(days=15)
        self.assertTrue(view.features(raw,raw,day).val.isna().all())
        raw.loc[5,"date"]=raw.date.iat[4]
        with self.assertRaises(ValueError):
            view.features(raw,raw,day)

    def test_lag_and_fixed_sentiment_mix(self):
        days = pd.bdate_range("2026-12-10",periods=5)
        with TemporaryDirectory() as tmp, patch.object(view,"ROOT",Path(tmp)):
            for key,(file,cols) in view.SOURCES.items():
                s = pd.DataFrame({col:[1.,4.,6.,8.,10.] for col in cols},index=days)
                if key=="mood":
                    s.loc[days[2],"margin_score"]=np.nan
                s.to_csv(Path(tmp)/(file+".csv"),index_label="date")
            errors=[]
            m = view.external(days,errors)
            self.assertFalse(errors)
            self.assertEqual(m.latest_fg.iat[1],4.)
            self.assertEqual(m.fg.iat[1],1.)
            self.assertEqual(m.core.iat[2],4.)
            self.assertTrue(np.isnan(m.core.iat[3]))
            self.assertEqual(m.stock_date.iat[2],days[2])

    def test_immutable_snapshot(self):
        with TemporaryDirectory() as tmp:
            snapshot={"date":"2026-12-15","score":1}
            h=view.freeze(snapshot,Path(tmp))
            self.assertEqual(h,view.freeze(snapshot,Path(tmp)))
            snapshot["score"]=2
            self.assertNotEqual(h,view.freeze(snapshot,Path(tmp)))
            self.assertEqual(len(list(Path(tmp).glob("*.gz"))),2)

    def test_classification_does_not_read_future_quotes(self):
        raw=sample()
        day=raw.date.iat[805]
        def build():
            p={}
            for i in range(9):
                f=view.features(raw,raw,raw.date.iat[-1])
                p["hs300" if i==0 else str(i)] = dict(frame=f,name=str(i),kind="行业" if i else "宽基")
            m=pd.DataFrame(index=f.index)
            for k in [*view.ENV,"latest_fg"]:
                m[k]=22.
            for k in view.SOURCES:
                m[k+"_date"]=m.index
            view.classify(p,m)
            snap=view.snapshot(p,m,day)
            out=study.study(p,raw.date.iat[0],day)
            return json.dumps(view.qb._clean_json([snap,out]),allow_nan=False)
        prior=build()
        raw.loc[raw.date>day,["close","val","open"]]*=4
        self.assertEqual(prior,build())


class StudyTests(unittest.TestCase):
    def test_no_repeated_entries(self):
        active=np.zeros(300,dtype=bool)
        active[1:50]=True
        active[58]=active[121]=active[202]=True
        self.assertEqual(list(study.starts(active)),[1,121])

    def test_events_have_real_forward_windows_and_cost(self):
        raw=sample(300).set_index("date")
        raw["open"]=raw["close"]=100.
        raw.loc[raw.index[6],"open"]=120.
        raw.loc[raw.index[7],"close"]=145.
        for k in study.NAMES:
            raw[k]=0.
            raw.loc[raw.index[[5,205]],k]=1.
        stats=study.evaluate(raw,raw.index[0],raw.index[-1])
        row=study.summarize([stats])[0]
        self.assertEqual(row["alerts"],2)
        self.assertEqual(row["hits"],1)
        self.assertEqual(row["horizons"][120]["n"],1)
        self.assertEqual(row["horizons"][60]["n"],2)
        self.assertAlmostEqual(row["horizons"][120]["mean"],100/120*(1-.00025)**2-1)
        self.assertAlmostEqual(row["worst"],100/120-1)
        early=study.evaluate(raw,raw.index[0],raw.index[124])
        self.assertEqual(study.summarize([early])[0]["horizons"][120]["n"],0)

    def test_rally_cutoff_and_early_window(self):
        c=pd.Series(np.full(300,100.))
        c.iloc[130:133]=[80.,89.,99.]
        self.assertEqual(list(study.rallies(c,np.ones(300,dtype=bool))),[(130,131,132)])
        self.assertEqual(list(study.rallies(c.iloc[:132],np.ones(132,dtype=bool))),[])
