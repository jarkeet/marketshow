import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import market_opportunity as opp
import market_quant_radar as radar


class OpportunityTests(unittest.TestCase):
    def test_panic_is_not_entry_and_cannot_reenter_immediately(self):
        f = pd.DataFrame({"stress": [True, False, False, True, False],
                          "confirm": [True, True, False, False, True],
                          "fg": [14, 25, 50, 17, 45],
                          "weak": [False, False, True, False, False]})
        out = opp.phases(f)
        self.assertEqual(list(out.phase), ["等待确认", "修复中", "常态", "等待确认", "等待确认"])
        self.assertEqual(list(out.event), ["", "修复确认", "修复退出", "", ""])
        self.assertTrue(opp.phases(f.iloc[:2]).phase.equals(out.phase.iloc[:2]))

    def test_calendar_cooldown_and_lag(self):
        idx = pd.bdate_range("2022-01-01", periods=30)
        f = pd.DataFrame(dict(switch=False, extreme=False, event=""), index=idx)
        f.loc[idx[[2, 4, 26, 29]], "switch"] = True
        f.loc[idx[5], "event"] = "修复退出"
        cal = radar._trigger_calendar(f, idx[1], idx[-1])
        self.assertEqual(list(cal), list(idx[[1, 3, 6, 27]]))
        self.assertTrue(all(day > prev for day, (prev, _) in cal.items()))
        delayed = radar._trigger_calendar(f, idx[1], idx[-1], delay=1)
        self.assertEqual(list(delayed), list(idx[[2, 4, 7, 28]]))

    def test_sector_filter_and_cap(self):
        def sector(s, strength, rank):
            return dict(slug=s, kind="行业", trend=2, strength=strength, current=True, rank=rank)
        items = [dict(slug="hs300", kind="宽基", strength=.1),
                 sector("a", .25, 1), sector("b", .22, 2), sector("c", .03, 3)]
        picks = opp.rotation_weights(items, {"a": .04, "b": .02, "c": .01})
        self.assertAlmostEqual(picks["a"], 1/3)
        self.assertEqual(picks["b"], .5)
        self.assertNotIn("c", picks)
        base = {"targets":{"hs300":.2,"a":.2}, "env":{"cap":.65}}
        weights, extra = opp.augment(base, "EF", True, picks)
        self.assertLessEqual(max(weights.values()), .25)
        self.assertLessEqual(sum(weights.values()), .65)
        self.assertAlmostEqual(sum(weights.values()), .4+sum(extra.values()))
        self.assertEqual(opp.augment(base, "base", True, picks)[0], base["targets"])

    def test_event_review_respects_cutoff(self):
        days = pd.bdate_range("2020-01-01", periods=140)
        market = pd.DataFrame({"open":10., "close":12.}, index=days)
        signals = pd.DataFrame(dict(event="",phase="常态"), index=days)
        signals.loc[days[1],"event"] = "修复确认"
        summary = opp.event_review(signals, market, days[1], days[60])
        self.assertEqual(summary["n"], 0)
        self.assertIsNone(summary["events"][0]["60"])
        summary = opp.event_review(signals, market, days[1], days[61])
        self.assertEqual(summary["n"], 1)
        self.assertAlmostEqual(summary["mean"], .2)
        self.assertIsNone(summary["events"][0]["120"])

    def test_equal_interval_replay_and_future_mutation(self):
        days = pd.bdate_range("2019-10-01","2021-02-01")
        prices = pd.DataFrame(dict(open=100.,close=np.linspace(100,130,len(days)),
                                   ma_mid=99.,val_date=days,val_pct=.4,trend=3,
                                   r60=.1,r120=.2,vol=.01,**{k:.5 for k in radar.KEYS}),index=days)
        panel = {"hs300":dict(prices=prices, name="沪深300", code="000300", kind="宽基",
                              source="test", histories={k:[] for k in radar.KEYS}, grades={})}
        mood = pd.Series(55., index=days)
        s = radar.simulate(panel, mood, 2020, 2.5, 2020)
        self.assertEqual(len(s["experiments"]),12)
        self.assertEqual(len(s["experiments"][0]["journal"]),12)
        self.assertEqual(len(s["experiments"][4]["journal"]),4)
        self.assertTrue(all(len(r["navs"])==len(s["curve"]) for r in s["experiments"]))
        prices.loc["2021":, "close"] *= 3.
        mood.loc["2021":] = 2.
        panel["hs300"].pop("quotes")
        panel["hs300"].pop("e_years")
        other = radar.simulate(panel,mood,2020,2.5,2020)
        self.assertEqual(s["experiments"], other["experiments"])
        self.assertEqual(s["review"],other["review"])
        self.assertEqual(s["recovery"]["pairs"],other["recovery"]["pairs"])
