import sys
from pathlib import Path
import unittest

import pandas as pd
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import market_recovery as e
from market_quant_radar import replay


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.days = pd.bdate_range("2024-01-01", periods=45)
        self.f = pd.DataFrame(dict(close=100., ma5=99., low5=96., fg=15., pressure=0, phase="常态",
                                   rise=.75, r1=.02, r3=.03, jump=.25, breadth20=.3),index=self.days)
        self.f.loc[self.days[1],"pressure"] = 2
        self.market = pd.DataFrame(dict(open=100.,close=100.),index=self.days)
        self.panel = {"hs300": {"prices": self.market}}

    def test_pressure_alone_not_enough_and_upgrade(self):
        self.f.loc[self.days[1],"rise"] = .55
        self.f.loc[self.days[5:7],"phase"] = "修复中"
        state = e.stages(self.f)
        self.assertEqual(state.stage.iloc[:3].tolist(), [e.OFF,e.WATCH,e.EARLY])
        self.assertEqual(state.change.iloc[5], "升级确认")
        self.assertEqual(state.change.iloc[7], "确认退出")
        report=e.alert_review(state,self.market,self.days[1],self.days[-1])
        self.assertEqual(report["median"],3)
        self.assertEqual(report["confirmed"],1)
        self.assertEqual(report["paired"],1)
        pd.testing.assert_frame_equal(state.iloc[:4],e.stages(self.f.iloc[:4]))

    def test_failed_probe_not_paired_with_later_confirmation(self):
        self.f.loc[self.days[2],"close"]=96.
        self.f.loc[self.days[7],"phase"]="修复中"
        state=e.stages(self.f)
        self.assertEqual(state.change.iloc[2],"跌破防线")
        self.assertEqual(state.change.iloc[7],"直接确认")
        self.assertEqual(state.change.iloc[3],"")
        self.assertIsNone(e.alert_review(state,self.market,self.days[1],self.days[-1])["median"])
        self.assertEqual(state.floor.iloc[1],97.)

    def test_expiry_cooldown_and_data_failure(self):
        self.f["pressure"]=2
        state=e.stages(self.f)
        self.assertEqual(state.change.iloc[10],"到期未确认")
        self.assertEqual(state.change.iloc[20],e.EARLY)
        self.f.loc[self.days[2],"fg"]=np.nan
        self.assertEqual(e.stages(self.f).change.iloc[2],"数据缺失")

    def test_only_next_open_and_fixed_confirmation_size(self):
        self.f.loc[self.days[5:9],"phase"]="修复中"
        state=e.stages(self.f)
        plan,_=e.plans(self.panel,state,self.days[1:],lambda d: [])
        self.assertEqual(plan["hs300"][self.days[2]]["targets"],{"hs300":.05})
        self.assertEqual(plan["hs300"][self.days[6]]["targets"],{"hs300":.20})
        self.assertFalse(plan["assist"][self.days[2]]["targets"])
        old,_=e.plans(self.panel,state,self.days[1:],lambda d: [],False)
        self.assertNotIn(self.days[2],old["hs300"])
        self.market.loc[self.days[6],"open"]=110.
        run=replay(self.panel,self.days[1:],plan["hs300"],0.)
        trimmed, removed=e.remove_best_alert(run,plan["hs300"])
        self.assertEqual(removed,str(self.days[1].date()))
        self.assertEqual(trimmed,old["hs300"])

    def test_candidates_require_existing_support_and_price(self):
        a=dict(slug="hs300",current=True,kind="宽基",support=.4,trusted=["model_c"],votes={"model_c":.4})
        self.assertFalse(e.candidates(self.panel,[a],self.days[6]))
        self.market.loc[self.days[6],"close"]=101.
        self.assertEqual(e.candidates(self.panel,[a],self.days[6])[0]["models"],["C"])
        self.assertFalse(e.candidates(self.panel,[dict(a,current=False)],self.days[6]))
        self.assertFalse(e.candidates(self.panel,[dict(a,trusted=[])],self.days[6]))
