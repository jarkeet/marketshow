import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import market_e_pairs as pairs
import market_recovery as e
from market_index_backtest import _simulate_nav_step


class PairTests(unittest.TestCase):
    def test_early_confirmation_and_data_outage(self):
        f = pd.DataFrame(dict(close=101., ma5=100., fg=26., rise=.76, r1=.018,
                              breadth20=[.3, .4, .5, .4, .4, np.nan, .5]))
        f.loc[4, ["rise", "r1"]] = [.86, .021]
        states = pd.DataFrame(dict(stage=[e.EARLY]*3+[e.WATCH, e.EARLY, e.FULL, e.FULL]))
        p = pairs.profiles(f, states)
        self.assertEqual(p.fast.tolist(), [1, 1, 1, -1, 1, 0, 2])
        self.assertEqual(p.balanced.tolist(), [0, 1, 1, -1, 1, 0, 2])
        self.assertEqual(p.strict.tolist(), [0, 0, 1, -1, 0, 0, 2])

    def test_next_local_open_and_stale_data(self):
        idx = pd.bdate_range("2022-01-03", periods=30)
        quotes = pd.DataFrame(dict(close=np.arange(30)+10., val_date=idx), index=idx)
        signals = pd.DataFrame(dict(balanced=0), index=idx)
        signals.loc[idx[22]:, "balanced"] = 1
        quotes.loc[idx[24], "val_date"] = idx[0]
        out = pairs.align(signals, quotes)["balanced"]
        np.testing.assert_allclose(out[22:27], [1., 1.1, 1.1, 1., 1.1])
        quotes.close = 100 - np.arange(30)
        signals.balanced = -1
        np.testing.assert_allclose(pairs.align(signals, quotes)["balanced"][19:22], [1., 1., .75])

    def test_overlay_respects_reductions_exits_and_cap(self):
        positions = np.array([0., .4, .35, 0., .95])
        mult = np.array([1.2, .75, 1.2, 1.2, 1.2])
        np.testing.assert_allclose(pairs.adjustment(positions, mult), [0., .3, .3, 0., 1.])

    def test_factors_agree_with_backtest_engine(self):
        w = np.array([.5, .3, .8, 0.])
        op, cl = np.array([90., 80., 102., 93.]), np.array([92., 99., 100., 101.])
        prev = np.r_[op[0], cl[:-1]]
        nav, expected = 1., []
        for i, pos in enumerate(w):
            nav, _, _ = _simulate_nav_step(nav, w[i-1] if i else 0, pos, prev[i], op[i], cl[i], .00025, 0)
            expected.append(nav)
        actual = pairs.factors(op/prev-1, cl/op-1, w, .00025)
        np.testing.assert_allclose(actual.cumprod(), expected)

    def test_best_block_removes_overnight_and_restoration_cost(self):
        idx = pd.bdate_range("2020-01-02", periods=40)
        night = np.zeros(40)
        night[15] = .2
        ref = np.full(40, .5)
        w = ref.copy()
        w[[4, 14]] = .8
        result = pairs.evaluate(idx, night, np.zeros(40), ref, {"balanced":w}, .001, 1, 40)
        self.assertEqual(result["episodes"], 1)
        self.assertEqual(result["base"]["trade_days"], 0)
        self.assertEqual(result["combo"]["trade_days"], 4)
        self.assertEqual(result["best"]["end"], str(idx[14].date()))
        self.assertAlmostEqual(result["best"]["gain"], 0.)

    def test_incremental_rating_requires_years_and_robustness(self):
        result = dict(annual=[dict(full=True, changed=1, base=.01, combo=.02)]*5,
                      tests={k:dict(both=True) for k in ("fast","strict","delay","double")},
                      best=dict(both=True), episodes=12, gain=.03, safer=.02, both=True, matched=.01)
        self.assertEqual(pairs.evidence(result)["score"], 100)
        self.assertEqual(pairs.evidence(result)["level"], "A")
        result["best"]["both"] = False
        self.assertEqual(pairs.evidence(result)["level"], "B")
        result["tests"]["double"]["both"] = False
        self.assertEqual(pairs.evidence(result)["level"], "C")
        result["episodes"] = 5
        self.assertIsNone(pairs.evidence(result)["score"])

    def test_annual_enable_never_looks_ahead(self):
        idx = pd.bdate_range("2016-01-01", "2022-12-30")
        start = idx.searchsorted("2021-01-01")
        day, night = np.zeros(len(idx)), np.zeros(len(idx))
        ref = np.full(len(idx), .5)
        asset = dict(kind="行业", histories={"k":[]})
        w = dict(balanced=ref*1.1)
        r = pairs.evaluate(idx, night, day, ref, w, .00025, start, len(idx))
        def inspect(result):
            years = [x["year"] for x in result["annual"]]
            return dict(level="B" if max(years) == 2020 else "C")
        with patch.object(pairs, "evidence", side_effect=inspect):
            run = pairs._walk_forward(asset,"k",idx,start,2022,night,day,ref,w,r,.00025,
                                      lambda hist, year: dict(level="A"))
        self.assertEqual(run["walk"]["days"], int((idx.year==2021).sum()))
        self.assertAlmostEqual(np.prod([1+x["walk"] for x in r["annual"]])-1, run["walk"]["total"])
        self.assertEqual([x["trusted"] for x in r["annual"]], [True,False])

    def test_quality_only_counts_completed_windows(self):
        idx = pd.bdate_range("2021-01-04", periods=25)
        signals = pd.DataFrame(dict(fast=0), index=idx)
        signals.iloc[[0,1,12]] = 1
        market = pd.DataFrame(dict(open=100.,close=110.), index=idx)
        quality = pairs.alert_quality(signals, market, idx[:15])["fast"]
        self.assertEqual((quality["count"],quality["n"],quality["up"]), (2,1,1))
        self.assertAlmostEqual(quality["median"], .1)
