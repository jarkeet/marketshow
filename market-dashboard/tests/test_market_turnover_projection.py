"""Regression checks for intraday turnover and the estimated chart bar."""

from datetime import datetime
import math
import unittest
from unittest.mock import patch
from xml.etree.ElementTree import fromstring

import pandas as pd

import market_intraday_sentiment as intraday
from market_sentiment_dashboard import turnover_bar_chart
import market_turnover_projection as projection


class TurnoverProjectionTests(unittest.TestCase):
    def setUp(self):
        self.daily = pd.DataFrame({
            "date": pd.date_range("2026-11-25", periods=6), "amount_yi": [100, 100, 100, 100, 100, 170],
        })

    def test_burst_at_open_gets_less_weight_and_forecast_converges_at_close(self):
        self.assertAlmostEqual(projection.project_full_day_turnover(20, 0.1, 100), 119)
        self.assertEqual(projection.project_full_day_turnover(170, 1.0, 100), 170)
        with patch.object(projection, "_load_profiles") as load:
            early = projection.turnover_projection(datetime(2026, 11, 30, 9, 34), 12, self.daily, "unused.csv")
            closed = projection.turnover_projection(datetime(2026, 11, 30, 15), 169, self.daily, "unused.csv")
        load.assert_not_called()
        self.assertTrue(math.isnan(early[0]))
        self.assertEqual(closed[:2], (170, "全天实际成交额"))

    def test_progress_median_freezes_at_lunch_and_interpolates_afternoon_only_after_open(self):
        starts = pd.date_range("2026-11-25", periods=5)
        rows = [(day.strftime("%Y-%m-%d"), minute, (index + 1) / 48)
                for day in starts for index, minute in enumerate(projection.FIVE_MINUTE_ENDS)]
        profiles = pd.DataFrame(rows, columns=projection.PROFILE_COLUMNS)
        with patch.object(projection, "_load_profiles", return_value=profiles):
            noon = projection.turnover_projection(datetime(2026, 11, 30, 12, 40), 48, self.daily, "unused.csv")
            afternoon = projection.turnover_projection(datetime(2026, 11, 30, 13, 2, 30), 49, self.daily, "unused.csv")
        self.assertEqual(noon[2:], (0.5, 5))
        self.assertAlmostEqual(afternoon[2], (24.5 / 48))

    def test_yesterdays_comparison_matches_seconds_without_requiring_live_index_minutes(self):
        histories = {"20261127": {"1000": 100, "1001": 120, "1500": 500}}
        with patch.object(intraday, "_intraday_amount_map", return_value=histories):
            result = intraday.fetch_same_time_turnover(datetime(2026, 11, 30, 10, 0, 30), 250)
        self.assertEqual(result["comparison_time"], "10:00")
        self.assertEqual(result["previous_same_time_amount_yi"], 220)
        self.assertEqual(result["same_time_amount_delta_yi"], 30)

    def test_missing_five_minute_history_uses_multiple_recent_sessions_or_hides_forecast(self):
        stamp = datetime(2026, 11, 30, 10)
        with patch.object(projection, "_load_profiles", return_value=pd.DataFrame(columns=projection.PROFILE_COLUMNS)):
            fallback = projection.turnover_projection(stamp, 35, self.daily, "unused.csv", [0.2, 0.3, 0.4])
            unavailable = projection.turnover_projection(stamp, 35, self.daily, "unused.csv", [0.2])
        self.assertEqual(fallback[2:], (0.3, 3))
        self.assertTrue(math.isnan(unavailable[0]))

    def test_projected_bar_stacks_actual_and_remaining_amount(self):
        dates = pd.date_range("2026-11-26", periods=2)
        markup = turnover_bar_chart(
            [10000, 20000], [9000, 10000], dates, 22000,
            estimated_date=dates[-1], actual_amount=8000, previous_same_time_amount=7000,
        )
        history, actual, estimate = fromstring(f"<svg>{markup}</svg>")
        self.assertEqual(history.get("data-chart-series"), "日成交额")
        self.assertEqual(actual.get("data-chart-value"), "0.80万亿元")
        self.assertIn("turnover-bar-up", actual.get("class"))
        self.assertEqual(estimate.get("data-chart-value"), "2.00万亿元")
        self.assertEqual(estimate.get("data-chart-extra"), "预计剩余 1.20万亿元")
        self.assertEqual(actual.get("x"), estimate.get("x"))
        self.assertAlmostEqual(float(actual.get("y")), float(estimate.get("y")) + float(estimate.get("height")), places=2)

    def test_chart_keeps_actual_bar_when_forecast_is_missing_or_below_actual(self):
        dates = pd.date_range("2026-11-26", periods=2)
        for forecast in (float("nan"), 7000):
            with self.subTest(forecast=forecast):
                markup = turnover_bar_chart(
                    [10000, forecast], [9000, 10000], dates, 22000,
                    estimated_date=dates[-1], actual_amount=8000, previous_same_time_amount=9000,
                )
                _, actual = fromstring(f"<svg>{markup}</svg>")
                self.assertEqual(actual.get("data-chart-series"), "盘中已成交额")
                self.assertIn("turnover-bar-down", actual.get("class"))
