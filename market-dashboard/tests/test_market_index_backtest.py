from datetime import date, datetime
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np
import pandas as pd

import market_index_backtest as bt


def _synthetic_market(days: int = 600, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2020-01-02", periods=days)
    t = np.linspace(0, 2.5 * np.pi, days)
    trend = 3000.0 + 700.0 * np.cos(t)
    noise = rng.normal(0.0, 12.0, days)
    close = np.maximum(1500.0, trend + noise)
    open_px = close * (1.0 + rng.normal(0.0, 0.003, days))
    high = np.maximum(open_px, close) * 1.008
    low = np.minimum(open_px, close) * 0.992
    volume = rng.uniform(8e7, 2e8, days)
    val = np.maximum(8.0, 20.0 + 10.0 * np.cos(t) + rng.normal(0.0, 0.2, days))
    return pd.DataFrame({
        "date": dates,
        "open": open_px,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "val": val,
    })


class BacktestEngineTests(unittest.TestCase):
    def test_strict_zero_lookahead_bias(self):
        base = _synthetic_market(600)
        mutated = base.copy()
        cutoff_idx = 450
        mutated.loc[cutoff_idx + 1:, ["open", "high", "low", "close"]] *= 10.0
        mutated.loc[cutoff_idx + 10:, "val"] = 0.5

        feat_base = bt.compute_features(base)
        feat_mut = bt.compute_features(mutated)
        start_idx = bt.first_valid_signal_index(feat_base)
        cutoff_date = base.loc[cutoff_idx, "date"]

        for col in ("val_pct", "val_z", "g_fund_60", "ma_fast", "ma_mid", "ma120", "rsi14", "atr14", "vr"):
            pd.testing.assert_series_equal(
                feat_base.loc[:cutoff_idx, col],
                feat_mut.loc[:cutoff_idx, col],
                check_names=False,
            )

        p_base, _ = bt.run_value_pyramid(feat_base, start_idx)
        p_mut, _ = bt.run_value_pyramid(feat_mut, start_idx)
        pd.testing.assert_frame_equal(
            p_base[p_base["date"] <= cutoff_date].reset_index(drop=True),
            p_mut[p_mut["date"] <= cutoff_date].reset_index(drop=True),
        )

        t_base, _ = bt.run_valuation_trend(feat_base, start_idx)
        t_mut, _ = bt.run_valuation_trend(feat_mut, start_idx)
        pd.testing.assert_frame_equal(
            t_base[t_base["date"] <= cutoff_date].reset_index(drop=True),
            t_mut[t_mut["date"] <= cutoff_date].reset_index(drop=True),
        )

    def test_zero_cash_interest_default(self):
        self.assertEqual(bt.CASH_ANNUAL_YIELD, 0.0)
        df = _synthetic_market(320, seed=9)
        df["val"] = 40.0  # Constant valuation after warmup -> zero percentile (0.0), wait: make val rising so val_pct=1.0 (flat)
        df["val"] = np.linspace(10.0, 50.0, len(df))
        feat = bt.compute_features(df)
        start_idx = bt.first_valid_signal_index(feat)
        curve, eps = bt.run_value_pyramid(feat, start_idx)
        self.assertEqual(eps, [])
        self.assertTrue((curve["pos"] == 0.0).all())
        self.assertTrue((curve["nav"] == 1.0).all())

    def test_low_valuation_stop_loss_shield_and_pyramid_add(self):
        days = 320
        dates = pd.bdate_range("2020-01-02", periods=days)
        close = np.full(days, 3000.0)
        open_px = np.full(days, 3000.0)
        high = np.full(days, 3015.0)
        low = np.full(days, 2985.0)
        volume = np.full(days, 1e8)
        val = np.full(days, 20.0)

        # Warmup: first 250 days steady at 3000 & val=20. Then drop to deep valuation + oversold recovery.
        # Day 252..260: fall to trigger RSI < 25, then bounce so RSI crosses 30 while val <= 10%
        for i in range(252, 260):
            close[i] = open_px[i] = 3000.0 - (i - 251) * 50.0
            high[i] = close[i] + 5.0
            low[i] = close[i] - 5.0
            val[i] = 10.0
        # Bounce days 260..264 to cross RSI >= 30
        for i in range(260, 265):
            close[i] = 2760.0 + (i - 260) * 10.0
            open_px[i] = close[i] - 5.0
            high[i] = close[i] + 5.0
            low[i] = open_px[i] - 5.0
            val[i] = 10.0
        # Subsequent deep drawdown (-15% from entry ~2770 -> 2350) while val remains deeply cheap (val=8.0, val_pct=0.0)
        for i in range(265, 285):
            close[i] = 2350.0
            open_px[i] = 2340.0  # green candle close > open to allow pyramid dip add
            high[i] = 2360.0
            low[i] = 2330.0
            val[i] = 8.0
        # Recovery to end
        for i in range(285, days):
            close[i] = open_px[i] = 2600.0
            high[i] = 2610.0
            low[i] = 2590.0
            val[i] = 9.0

        df = pd.DataFrame({"date": dates, "open": open_px, "high": high, "low": low, "close": close, "volume": volume, "val": val})
        feat = bt.compute_features(df)
        start_idx = bt.first_valid_signal_index(feat)
        curve, eps = bt.run_value_pyramid(
            feat,
            start_idx,
            bt.ValuePyramidParams(buy_pct=0.20, no_stop_below_val=0.20, shield_min_years=0.0),
        )

        self.assertEqual(len(eps), 1)
        ep = eps[0]
        self.assertEqual(ep["status"], "持仓中")  # Shield prevented panic stop-loss at deep valuation
        self.assertEqual(ep["entry_pos"], 40.0)
        self.assertIsNotNone(ep["dip_add_date"])  # Pyramid dip add triggered at 0.40 -> 0.70
        self.assertIsNotNone(ep["scale_up_date"])  # MA60 confirmation scaled up 0.70 -> 1.00
        self.assertAlmostEqual(curve["pos"].max(), 1.0, places=4)

    def test_stop_loss_blocked_during_surge_then_fires_on_breakdown(self):
        days = 370
        dates = pd.bdate_range("2015-01-02", periods=days)
        close = np.full(days, 3000.0)
        open_px = np.full(days, 3000.0)
        high = np.full(days, 3015.0)
        low = np.full(days, 2985.0)
        volume = np.full(days, 1e8)
        val = np.full(days, 20.0)
        val[:150] = 25.0  # Anchor ~40%-50% percentile when val rises to 21.0 (above 20% shield, below 70% warn)

        # Oversold bottom -> entry around day 261 (~2765, entry_ref_low60 ~ 2595)
        for i in range(252, 260):
            close[i] = open_px[i] = 3000.0 - (i - 251) * 50.0
            high[i] = close[i] + 5.0
            low[i] = close[i] - 5.0
            val[i] = 10.0
        for i in range(260, 265):
            close[i] = 2760.0 + (i - 260) * 10.0
            open_px[i] = close[i] - 5.0
            high[i] = close[i] + 5.0
            low[i] = open_px[i] - 5.0
            val[i] = 10.0
        # Prolonged bear drift at 1600 with deep valuation (shield active since shield_min_years=0.0)
        for i in range(265, 310):
            close[i] = open_px[i] = 1600.0
            high[i] = 1610.0
            low[i] = 1590.0
            val[i] = 8.0
        # Sharp surge to 2200 (still >12% loss vs ~2765 & < entry_ref_low60, val_pct ~45% > 20%,
        # but close is ABOVE MA30 & MA10 -> stop-loss MUST be blocked)
        for i in range(310, 325):
            close[i] = 2150.0 + (i - 310) * 5.0
            open_px[i] = close[i] - 10.0
            high[i] = close[i] + 5.0
            low[i] = open_px[i] - 5.0
            val[i] = 21.0
        # Subsequent real breakdown below MA30, MA10, and falling day-over-day -> stop-loss triggers
        for i in range(325, days):
            close[i] = open_px[i] = 1800.0 - (i - 325) * 10.0
            high[i] = close[i] + 5.0
            low[i] = close[i] - 5.0
            val[i] = 21.0

        df = pd.DataFrame({"date": dates, "open": open_px, "high": high, "low": low, "close": close, "volume": volume, "val": val})
        feat = bt.compute_features(df, ma_fast=30, ma_mid=60, ma_tight=10)
        start_idx = bt.first_valid_signal_index(feat)
        curve, eps = bt.run_value_pyramid(
            feat,
            start_idx,
            bt.ValuePyramidParams(buy_pct=0.20, no_stop_below_val=0.20, shield_min_years=0.0, require_downtrend_for_stop=True),
        )
        self.assertEqual(len(eps), 1)
        ep = eps[0]
        self.assertEqual(ep["exit_reason"], "逻辑证伪止损")
        # Must NOT exit during the 310..324 surge window; exits only after breakdown starting at index 325
        self.assertGreaterEqual(ep["exit_date"], dates[325].strftime("%Y-%m-%d"))
        # Confirm no exit occurred while surging above MA30
        surge_mask = (curve["date"] >= dates[311]) & (curve["date"] <= dates[324])
        self.assertTrue((curve.loc[surge_mask, "pos"] > 0.0).all())

    def test_short_history_disables_shield_and_dip_add(self):
        days = 320
        dates = pd.bdate_range("2020-01-02", periods=days)
        close = np.full(days, 3000.0)
        open_px = np.full(days, 3000.0)
        high = np.full(days, 3015.0)
        low = np.full(days, 2985.0)
        volume = np.full(days, 1e8)
        val = np.full(days, 20.0)

        for i in range(252, 260):
            close[i] = open_px[i] = 3000.0 - (i - 251) * 50.0
            high[i] = close[i] + 5.0
            low[i] = close[i] - 5.0
            val[i] = 10.0
        for i in range(260, 265):
            close[i] = 2760.0 + (i - 260) * 10.0
            open_px[i] = close[i] - 5.0
            high[i] = close[i] + 5.0
            low[i] = open_px[i] - 5.0
            val[i] = 10.0
        # Falling below MA30, MA10, prev_close, and entry_ref_low60 even at deep val_pct=0%
        for i in range(265, days):
            close[i] = 2350.0 - (i - 265) * 5.0
            open_px[i] = close[i] - 5.0
            high[i] = close[i] + 5.0
            low[i] = open_px[i] - 5.0
            val[i] = 8.0

        df = pd.DataFrame({"date": dates, "open": open_px, "high": high, "low": low, "close": close, "volume": volume, "val": val})
        feat = bt.compute_features(df, ma_fast=30, ma_mid=60, ma_tight=10)
        start_idx = bt.first_valid_signal_index(feat)
        # Default shield_min_years=7.0 -> ~1.2y fixture must NOT activate low-val shield or dip-add
        _, eps = bt.run_value_pyramid(feat, start_idx, bt.ValuePyramidParams())
        self.assertGreaterEqual(len(eps), 1)
        self.assertEqual(eps[0]["exit_reason"], "逻辑证伪止损")
        self.assertIsNone(eps[0]["dip_add_date"])

    def test_sample_sufficiency_warning_for_short_and_mature_histories(self):
        short_feat = bt.compute_features(_synthetic_market(600, seed=1))
        short_suf = bt.evaluate_sample_sufficiency(short_feat)
        self.assertFalse(short_suf["sufficient"])
        self.assertFalse(short_suf["meets_10y"])
        self.assertIn("10 年", short_suf["warning"])

        # 2650 business days (~10.2 calendar years) with multi-cycle >30% swing and valuation cycle
        days = 2650
        dates = pd.bdate_range("2015-01-02", periods=days)
        t = np.linspace(0, 4.0 * np.pi, days)
        close = 3000.0 + 1200.0 * np.cos(t)  # peaks 4200, troughs 1800 (-57.1% DD)
        val = 20.0 + 10.0 * np.cos(t)
        long_df = pd.DataFrame({
            "date": dates,
            "open": close,
            "high": close * 1.01,
            "low": close * 0.99,
            "close": close,
            "volume": np.full(days, 1e8),
            "val": val,
        })
        long_feat = bt.compute_features(long_df)
        long_suf = bt.evaluate_sample_sufficiency(long_feat)
        self.assertTrue(long_suf["meets_10y"])
        self.assertTrue(long_suf["has_full_cycle"])
        self.assertTrue(long_suf["sufficient"])
        self.assertEqual(long_suf["warning"], "")

    def test_sanitize_ohlcv_backfills_missing_intraday_without_lookahead(self):
        df = pd.DataFrame({
            "date": pd.bdate_range("2020-01-02", periods=4),
            "open": [np.nan, np.nan, 105.0, np.nan],
            "high": [np.nan, np.nan, 108.0, np.nan],
            "low": [np.nan, np.nan, 103.0, np.nan],
            "close": [100.0, 104.0, 106.0, 99.0],
            "volume": [np.nan, 0.0, 5e7, np.nan],
            "pe": [15.0, 15.5, 16.0, 14.8],
        })
        san = bt._sanitize_ohlcv(df)
        self.assertEqual(san.loc[0, "open"], 100.0)
        self.assertEqual(san.loc[1, "open"], 100.0)  # strictly prev_close, never future
        self.assertEqual(san.loc[2, "open"], 105.0)
        self.assertEqual(san.loc[3, "open"], 106.0)
        self.assertTrue((san["high"] >= np.maximum(san["open"], san["close"])).all())
        self.assertTrue((san["low"] <= np.minimum(san["open"], san["close"])).all())
        self.assertTrue((san["volume"] > 0).all())
        self.assertFalse(san[["open", "high", "low", "close", "volume"]].isna().any().any())

    def test_model_a_report_group_constraints(self):
        groups = bt.MODEL_A_REPORT_GROUPS
        self.assertEqual(len(groups), 5)
        self.assertEqual(len(groups[0]["specs"]), 12)  # 宽基 12 只
        for ind_grp in groups[1:4]:
            self.assertLessEqual(len(ind_grp["specs"]), 8)  # 每份行业主题报告最多 8 只
        hk_grp = groups[4]
        self.assertEqual(len(hk_grp["specs"]), 4)
        self.assertEqual([s["slug"] for s in hk_grp["specs"]], ["hsi", "hstech", "h30533", "931787"])
        all_slugs = [s["slug"] for g in groups for s in g["specs"]]
        self.assertEqual(len(all_slugs), len(set(all_slugs)))

    def test_next_day_open_execution_cost_and_cash_yield(self):
        nav_after, nav_open, fee = bt._simulate_nav_step(
            nav=1.0,
            pos_old=0.0,
            pos_new=0.5,
            prev_close=100.0,
            open_px=105.0,
            close_px=115.5,
            cost_rate=0.00025,
            cash_daily=0.0,
        )
        self.assertAlmostEqual(nav_open, 1.0, places=10)
        self.assertAlmostEqual(fee, 0.5 * 0.00025, places=10)
        expected = (1.0 - fee) * (1.0 + 0.5 * 0.10)
        self.assertAlmostEqual(nav_after, expected, places=10)

    def test_pb_mode_computes_implied_bvps_cleanly(self):
        df = _synthetic_market(350, seed=7)
        feat = bt.compute_features(df)
        start_idx = bt.first_valid_signal_index(feat)
        self.assertTrue((feat["fund"] > 0).all())
        curve, _ = bt.run_valuation_trend(feat, start_idx)
        stats = bt.summarize_curve(curve)
        self.assertGreater(stats["trading_days"], 50)
        self.assertTrue(np.isfinite(stats["cagr_pct"]))
        self.assertTrue(np.isfinite(stats["max_dd_pct"]))

    def test_cni_timestamp_converts_to_shanghai_trading_date(self):
        # 2014-01-01T16:00:00Z == 2014-01-02 00:00:00 Asia/Shanghai
        self.assertEqual(bt._cni_ms_to_date(1388592000000), "2014-01-02")

    def test_sector_trend_zero_lookahead(self):
        base = _synthetic_market(500, seed=11)
        trunc_len = 350
        truncated = base.iloc[:trunc_len].copy().reset_index(drop=True)

        feat_full = bt.compute_sector_trend_features(base)
        feat_trunc = bt.compute_sector_trend_features(truncated)
        start_idx = bt.first_valid_signal_index(bt.compute_features(truncated))

        c_full, _ = bt.run_sector_trend(feat_full, start_idx)
        c_trunc, _ = bt.run_sector_trend(feat_trunc, start_idx)
        last_trunc_date = truncated.loc[trunc_len - 1, "date"]

        pd.testing.assert_frame_equal(
            c_full[c_full["date"] <= last_trunc_date].reset_index(drop=True),
            c_trunc.reset_index(drop=True),
        )

    def test_sector_trend_daily_hard_stop_and_blowoff_trim(self):
        # Build a controlled price path: flat 100 -> steady uptrend -> blow-off surge (+25% over MA60) -> sharp crash (-15%)
        dates = pd.bdate_range("2022-01-03", periods=230)
        closes = np.full(230, 100.0)
        for idx in range(130, 185):
            closes[idx] = 100.0 + (idx - 129) * 0.7  # ~138.5 steady rise -> triggers weekly entry & blow-off
        # Blow-off spike on indices 185..192 to guarantee >=25% above MA60 and >=20% gain
        for idx in range(185, 193):
            closes[idx] = closes[idx - 1] * 1.045
        # Crash from peak on indices 193..215 to guarantee <-12% drop vs avg_cost, below MA20, down day
        for idx in range(193, 220):
            closes[idx] = closes[idx - 1] * 0.96
        df = pd.DataFrame({
            "date": dates,
            "open": closes,
            "high": closes * 1.005,
            "low": closes * 0.995,
            "close": closes,
            "volume": np.full(230, 1e8),
            "val": np.full(230, 20.0),
        })
        feat = bt.compute_sector_trend_features(df)
        curve, eps = bt.run_sector_trend(feat, start_idx=125)
        self.assertGreaterEqual(len(eps), 1)
        self.assertIsNotNone(eps[0]["trim_date"])

        # Separate path where a new entry suffers a sharp mid-week >12% crash (before Friday weekly MA exit)
        dates2 = pd.bdate_range("2022-01-03", periods=200)  # 2022-01-03 is Monday
        closes2 = np.full(200, 100.0)
        for idx in range(130, 145):  # index 144 is 2022-07-22 (Friday) -> enters Monday 145
            closes2[idx] = 100.0 + (idx - 129) * 0.6
        # Keep steady Monday/Tuesday (145, 146), then sharp mid-week crash Wednesday/Thursday (147, 148)
        closes2[145] = closes2[144]
        closes2[146] = closes2[144] * 0.99
        closes2[147] = closes2[144] * 0.92
        closes2[148] = 88.0  # -15.1% below entry_price 103.60 on Thursday -> triggers 日线硬止损 -> exits Friday open
        for idx in range(149, 200):
            closes2[idx] = closes2[148]
        df2 = pd.DataFrame({
            "date": dates2,
            "open": closes2,
            "high": closes2 * 1.005,
            "low": closes2 * 0.995,
            "close": closes2,
            "volume": np.full(200, 1e8),
            "val": np.full(200, 12.0),  # low valuation would have shielded Model A, must NOT shield Model C
        })
        feat2 = bt.compute_sector_trend_features(df2)
        _, eps2 = bt.run_sector_trend(feat2, start_idx=125)
        self.assertTrue(any(ep["exit_reason"] == "日线硬止损" for ep in eps2))

    def test_model_a_finalized_params_and_suitability_notes_intact(self):
        pa = bt.ValuePyramidParams()
        self.assertEqual(pa.buy_pct, 0.20)
        self.assertEqual(pa.no_stop_below_val, 0.20)
        self.assertEqual(pa.ma_fast, 30)
        self.assertEqual(pa.shield_min_years, 7.0)
        self.assertTrue(pa.require_downtrend_for_stop)
        for key in (
            "strategy",
            "prerequisites",
            "strongly_recommended",
            "moderately_suitable",
            "not_suitable_use_model_c",
            "caution_structural_bear_or_whipsaw",
        ):
            self.assertIn(key, bt.MODEL_A_SUITABILITY_NOTES)
            self.assertTrue(bt.MODEL_A_SUITABILITY_NOTES[key])

    def test_sector_trend_midweek_early_entry_and_friday_confirm_or_revoke(self):
        # 140 business days starting Mon 2022-01-03; idx 129 is Mon 2022-07-04, idx 131 is Wed 2022-07-06, idx 133 is Fri 2022-07-08
        n = 155
        dates = pd.bdate_range("2022-01-03", periods=n)
        rng = np.random.default_rng(19)
        vols = 1e8 + rng.uniform(0.0, 2e7, n)

        # Case 1: mid-week surge on Wednesday -> 30% entry Thursday open -> stays strong Friday -> confirmed scale-up
        closes1 = np.full(n, 100.0)
        closes1[126:131] = 99.6  # MA5 < MA20 before Wednesday
        opens1 = closes1.copy()
        opens1[131] = 100.2
        closes1[131] = 103.5     # +3.9% bullish surge on Wed -> crosses above MA20/MA60/MA120 & MA5 > MA20
        vols[131] = 2.8e8        # >1.25x 20d avg volume
        closes1[132:] = 104.0    # stays bullish on Thu/Fri & beyond -> confirms scale-up
        opens1[132:] = 104.0
        df1 = pd.DataFrame({
            "date": dates, "open": opens1, "high": np.maximum(opens1, closes1) * 1.005,
            "low": np.minimum(opens1, closes1) * 0.995, "close": closes1,
            "volume": vols.copy(), "val": np.full(n, 20.0),
        })
        feat1 = bt.compute_sector_trend_features(df1)
        _, eps1 = bt.run_sector_trend(feat1, start_idx=122)
        self.assertGreaterEqual(len(eps1), 1)
        self.assertEqual(eps1[0]["entry_reason"], "周中放量抢跑30%")
        self.assertEqual(eps1[0]["entry_pos"], 30.0)
        self.assertIsNotNone(eps1[0]["scale_up_date"])

        # Case 2: mid-week surge on Wednesday -> Thursday open 30% -> fades below MA60 on Friday (-5%, not hard stop) -> revoked
        closes2 = closes1.copy()
        opens2 = opens1.copy()
        closes2[132] = 102.0
        opens2[132] = 103.0
        closes2[133] = 98.5      # Friday drops below MA60 (~100), so bull=False, loss=-4.8% (not hard stop)
        opens2[133] = 101.0
        closes2[134:] = 97.5
        opens2[134:] = 98.5
        df2 = pd.DataFrame({
            "date": dates, "open": opens2, "high": np.maximum(opens2, closes2) * 1.005,
            "low": np.minimum(opens2, closes2) * 0.995, "close": closes2,
            "volume": vols.copy(), "val": np.full(n, 20.0),
        })
        feat2 = bt.compute_sector_trend_features(df2)
        _, eps2 = bt.run_sector_trend(feat2, start_idx=122)
        self.assertTrue(any(ep["entry_reason"] == "周中放量抢跑30%" and ep["exit_reason"] == "周五未确认撤回抢跑" for ep in eps2))

    def test_three_model_adaptive_routing_rules(self):
        mature_suf = {"sufficient": True, "raw_years": 12.0}
        ten_y_pb_suf = {"sufficient": True, "raw_years": 10.0}
        short_suf = {"sufficient": False, "raw_years": 6.4}

        self.assertEqual(bt.route_index_strategy({"slug": "hs300", "metric": "pe"}, mature_suf)["model_key"], "model_a")
        self.assertEqual(bt.route_index_strategy({"slug": "zzhl", "metric": "pe"}, mature_suf)["model_key"], "model_a")

        for slug in ("zzbank", "zzbroker", "zzcoal"):
            rt = bt.route_index_strategy({"slug": slug, "metric": "pb"}, ten_y_pb_suf)
            self.assertEqual(rt["model_key"], "model_b")
            self.assertFalse(rt["caution"])

        for slug in ("kc50", "hstech"):
            rt = bt.route_index_strategy({"slug": slug, "metric": "pb"}, short_suf)
            self.assertEqual(rt["model_key"], "model_c")

        for slug in ("zzliquor", "h30533", "zznev"):
            rt = bt.route_index_strategy({"slug": slug, "metric": "pe"}, mature_suf)
            self.assertEqual(rt["model_key"], "model_c")
            self.assertFalse(rt["caution"])

        dc_rt = bt.route_index_strategy({"slug": "399965", "metric": "pe"}, mature_suf)
        self.assertEqual(dc_rt["model_key"], "model_c")
        self.assertTrue(dc_rt["caution"])

    def test_mean_reversion_zero_lookahead(self):
        n = 360
        dates = pd.bdate_range("2021-01-04", periods=n)
        rng = np.random.default_rng(7)
        closes = 100.0 + np.cumsum(rng.normal(0.0, 1.2, n))
        closes = np.maximum(closes, 30.0)
        df = pd.DataFrame({
            "date": dates,
            "open": closes * (1.0 + rng.normal(0.0, 0.002, n)),
            "high": closes * 1.01,
            "low": closes * 0.99,
            "close": closes,
            "volume": 1e8 + rng.uniform(0.0, 5e7, n),
            "val": 10.0 + np.sin(np.arange(n) / 18.0) * 3.0,
        })
        trunc_len = 310
        truncated = df.iloc[:trunc_len].copy()
        feat_full = bt.compute_mean_reversion_features(df)
        feat_trunc = bt.compute_mean_reversion_features(truncated)
        start_idx = bt.first_valid_signal_index(feat_trunc)

        c_full, _ = bt.run_mean_reversion(feat_full, start_idx)
        c_trunc, _ = bt.run_mean_reversion(feat_trunc, start_idx)
        last_trunc_date = truncated.loc[trunc_len - 1, "date"]

        pd.testing.assert_frame_equal(
            c_full[c_full["date"] <= last_trunc_date].reset_index(drop=True),
            c_trunc.reset_index(drop=True),
        )

    def test_mean_reversion_entry_deep_val_split_and_ma20_trail(self):
        n = 340
        dates = pd.bdate_range("2021-01-04", periods=n)
        rng = np.random.default_rng(11)
        closes = 100.0 + np.sin(np.arange(n) / 5.0) * 1.0 + rng.normal(0.0, 0.2, n)
        vals = np.linspace(15.0, 20.0, n)

        # Oversold dip at idx 275 with deep low valuation -> enters on idx 276 open
        closes[273:276] = [97.0, 94.0, 90.0]
        vals[273:276] = 10.0  # lowest in 250d history => val_pct == 0% <= 35%
        # Sharp rally from idx 276..292 so Z60 >= 1.5 while valuation remains <= 35% -> split trim 50%
        for k in range(276, 293):
            closes[k] = 95.0 + (k - 275) * 1.1
            vals[k] = 11.0  # still very low percentile (<= 35%)
        # Keep above MA20 until 305, then break below MA20 at 306 -> exit remainder
        for k in range(293, 306):
            closes[k] = closes[k - 1] + 0.1
            vals[k] = 12.0
        closes[306:] = closes[305] - 12.0
        vals[306:] = 12.0

        df = pd.DataFrame({
            "date": dates,
            "open": closes,
            "high": closes * 1.005,
            "low": closes * 0.995,
            "close": closes,
            "volume": np.full(n, 1e8),
            "val": vals,
        })
        feat = bt.compute_mean_reversion_features(df)
        sidx = bt.first_valid_signal_index(feat)
        _, eps = bt.run_mean_reversion(feat, sidx)
        self.assertGreaterEqual(len(eps), 1)
        first_ep = eps[0]
        self.assertEqual(first_ep["entry_reason"], "季线超跌低吸")
        self.assertIsNotNone(first_ep["trim_date"])
        self.assertEqual(first_ep["exit_reason"], "余仓破MA20止盈")

    def test_mean_reversion_hard_stop_cooldown_and_bubble_block(self):
        # Case A: crash triggers -18% hard stop and cooldown blocks immediate re-entry while crashing
        n = 340
        dates = pd.bdate_range("2021-01-04", periods=n)
        closes = 100.0 + np.sin(np.arange(n) / 4.0) * 1.5
        vals = np.full(n, 12.0)
        vals[:260] = np.linspace(10.0, 20.0, 260)

        # Dip at 270 -> enter at 271 open (~95.0)
        closes[269:271] = [97.0, 95.0]
        # Crash from 271 downward: reaches <= -18% below ~95 (<= 77.9) while Z60 stays <= -1.0
        closes[271:282] = [94.0, 90.0, 86.0, 82.0, 77.0, 74.0, 72.0, 71.0, 70.0, 69.0, 68.5]
        # Remain below MA20 & deeply negative Z until 292, only recover above MA20 at 295+
        closes[282:295] = 69.0
        closes[295:] = 78.0

        df_a = pd.DataFrame({
            "date": dates,
            "open": closes,
            "high": closes * 1.005,
            "low": closes * 0.995,
            "close": closes,
            "volume": np.full(n, 1e8),
            "val": vals,
        })
        feat_a = bt.compute_mean_reversion_features(df_a)
        sidx_a = bt.first_valid_signal_index(feat_a)
        curve_a, eps_a = bt.run_mean_reversion(feat_a, sidx_a)
        stop_eps = [ep for ep in eps_a if ep["exit_reason"] == "极端硬止损"]
        self.assertGreaterEqual(len(stop_eps), 1)
        stop_exit_date = pd.Timestamp(stop_eps[0]["exit_date"])
        # During the continuing crash week immediately after hard stop exit, position must remain 0.0 (cooldown)
        post_stop_week = curve_a[
            (curve_a["date"] >= stop_exit_date) & (curve_a["date"] <= stop_exit_date + pd.Timedelta(days=6))
        ]
        self.assertTrue((post_stop_week["pos"] == 0.0).all())

        # Case B: Valuation >= 85% bubble blocks Z60 <= -1.0 contrarian entry
        closes_b = 100.0 + np.sin(np.arange(n) / 4.0) * 1.0
        closes_b[280:285] = [97.0, 94.0, 91.0, 89.0, 88.0]
        closes_b[285:] = 90.0
        vals_b = np.full(n, 30.0)
        vals_b[:260] = np.linspace(10.0, 25.0, 260)
        vals_b[260:] = np.linspace(30.0, 40.0, n - 260)  # stays in >=99% bubble zone
        df_b = pd.DataFrame({
            "date": dates,
            "open": closes_b,
            "high": closes_b * 1.005,
            "low": closes_b * 0.995,
            "close": closes_b,
            "volume": np.full(n, 1e8),
            "val": vals_b,
        })
        feat_b = bt.compute_mean_reversion_features(df_b)
        sidx_b = bt.first_valid_signal_index(feat_b)
        curve_b, eps_b = bt.run_mean_reversion(feat_b, sidx_b)
        self.assertEqual(len(eps_b), 0)
        self.assertTrue((curve_b["pos"] == 0.0).all())

    def test_sector_trend_er20_filter_blocks_choppy_whipsaw(self):
        n = 160
        dates = pd.bdate_range("2022-01-03", periods=n)  # day 0 Mon, idx 134 Fri
        closes = np.full(n, 95.0)
        # 16 days (114..129) of choppy alternating whipsaws -> huge path length, low net move
        for idx in range(114, 130):
            closes[idx] = 96.0 if (idx % 2 == 0) else 102.0
        # Mon..Fri (130..134) climb slightly so Friday 134 satisfies MA5 > MA20 & Close > MA20/MA60
        closes[130:135] = [100.0, 100.5, 101.0, 101.5, 102.0]
        # Afterwards settle back to 94.0 so no clean trend emerges later
        closes[135:] = 94.0

        df = pd.DataFrame({
            "date": dates,
            "open": closes,
            "high": closes * 1.005,
            "low": closes * 0.995,
            "close": closes,
            "volume": np.full(n, 1e8),
            "val": np.full(n, 20.0),
        })
        feat = bt.compute_sector_trend_features(df)
        er_valid = feat["er20"].dropna()
        self.assertTrue(((er_valid >= 0.0) & (er_valid <= 1.0)).all())
        self.assertLess(float(feat.loc[134, "er20"]), 0.20)

        # Default min_er20=0.20 must block the low-efficiency whipsaw entry
        _, eps_filtered = bt.run_sector_trend(feat, start_idx=122, params=bt.SectorTrendParams())
        self.assertEqual(len(eps_filtered), 0)

        # Disabling filter (min_er20=0.0) permits the Friday MA breakout entry
        _, eps_unfiltered = bt.run_sector_trend(feat, start_idx=122, params=bt.SectorTrendParams(min_er20=0.0))
        self.assertGreaterEqual(len(eps_unfiltered), 1)

    def test_expected_close_date_and_staleness_rules(self):
        # Mon 2026-12-14 before 17:00 CST -> expects Fri 2026-12-11
        exp_pre, bound_pre = bt._expected_close_date(datetime(2026, 12, 14, 16, 59, tzinfo=bt.MARKET_TZ))
        self.assertEqual(exp_pre, date(2026, 12, 11))
        self.assertEqual(bound_pre.hour, 17)

        # Mon 2026-12-14 at 17:00 CST -> expects Mon 2026-12-14
        exp_post, _ = bt._expected_close_date(datetime(2026, 12, 14, 17, 0, tzinfo=bt.MARKET_TZ))
        self.assertEqual(exp_post, date(2026, 12, 14))
        self.assertEqual(bt.current_backtest_data_slot(datetime(2026, 12, 14, 20, 0, tzinfo=bt.MARKET_TZ)), "2026-12-14-postclose")

        # Sun 2026-12-13 -> expects Fri 2026-12-11
        exp_sun, _ = bt._expected_close_date(datetime(2026, 12, 13, 12, 0, tzinfo=bt.MARKET_TZ))
        self.assertEqual(exp_sun, date(2026, 12, 11))

        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "cache.csv"
            p.write_text("date,close\n2026-12-11,4000\n", encoding="utf-8")
            mon_evening = datetime(2026, 12, 14, 20, 0, tzinfo=bt.MARKET_TZ)
            # mtime before 17:00 Dec 14 -> stale
            old_ts = datetime(2026, 12, 12, 20, 0, tzinfo=bt.MARKET_TZ).timestamp()
            os.utime(p, (old_ts, old_ts))
            self.assertTrue(bt._is_disk_cache_stale(p, date(2026, 12, 11), now=mon_evening))
            # If latest_cached >= expected -> fresh regardless of mtime
            self.assertFalse(bt._is_disk_cache_stale(p, date(2026, 12, 14), now=mon_evening))
            # If mtime >= boundary -> already checked for this close slot -> not stale
            new_ts = datetime(2026, 12, 14, 17, 5, tzinfo=bt.MARKET_TZ).timestamp()
            os.utime(p, (new_ts, new_ts))
            self.assertFalse(bt._is_disk_cache_stale(p, date(2026, 12, 11), now=mon_evening))
            self.assertTrue(bt._is_disk_cache_stale(p, date(2026, 12, 11), force_refresh=True, now=mon_evening))

    def test_fetch_csi_daily_incremental_fallback_on_network_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            p = Path(tmpdir) / "csi_000300.csv"
            p.write_text(
                "date,open,high,low,close,volume,pe\n2026-12-11,3976.23,3995.91,3952.37,3989.75,2277975.41,13.02\n",
                encoding="utf-8",
            )
            old_ts = datetime(2026, 12, 12, 15, 0, tzinfo=bt.MARKET_TZ).timestamp()
            os.utime(p, (old_ts, old_ts))

            # Network error during incremental refresh must fall back safely to cached CSV
            with mock.patch.object(bt.requests, "get", side_effect=bt.requests.ConnectionError("offline")):
                df_fallback = bt._fetch_csi_daily("000300", "20110101", "20261214", p, force_refresh=True)
            self.assertEqual(len(df_fallback), 1)
            self.assertEqual(pd.Timestamp(df_fallback["date"].iloc[-1]).strftime("%Y-%m-%d"), "2026-12-11")

            # Incremental merge adds new date without duplicating existing rows
            mock_resp = mock.Mock()
            mock_resp.raise_for_status.return_value = None
            mock_resp.json.return_value = {
                "data": [
                    {"tradeDate": "20261211", "open": 3976.23, "high": 3995.91, "low": 3952.37, "close": 3989.75, "tradingVol": 227797541, "peg": 13.02},
                    {"tradeDate": "20261214", "open": 3993.10, "high": 4021.09, "low": 3986.73, "close": 3998.25, "tradingVol": 187391115, "peg": 13.19},
                ]
            }
            with mock.patch.object(bt.requests, "get", return_value=mock_resp):
                df_merged = bt._fetch_csi_daily("000300", "20110101", "20261214", p, force_refresh=True)
            self.assertEqual([pd.Timestamp(d).strftime("%Y-%m-%d") for d in df_merged["date"]], ["2026-12-11", "2026-12-14"])
            self.assertAlmostEqual(float(df_merged["pe"].iloc[-1]), 13.19, places=2)
