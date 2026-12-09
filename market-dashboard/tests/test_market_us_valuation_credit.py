import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
import requests

from market_us_valuation_credit import (
    buffett_fed_history,
    buffett_history,
    cape_history,
    credit_history,
    refresh_source,
    stock_bond_history,
)


class IndicatorHistoryTests(unittest.TestCase):
    def test_buffett_uses_provider_daily_history_and_checks_reported_end_date(self):
        payload = {"indicator_id": "buffett_indicator", "newest": "2026-12-08", "data": [
            {"date": "2026-12-08", "value": 219.12},
            {"date": "1989-01-03", "value": 51.46},
        ]}
        self.assertEqual(buffett_history(payload), [["1989-01-03", 51.46], ["2026-12-08", 219.12]])
        with self.assertRaises(ValueError):
            buffett_history(dict(payload, newest="2026-12-09"))
        with self.assertRaises(ValueError):
            buffett_history(dict(payload, indicator_id="gdp"))

    def test_buffett_fed_aligns_backward_and_converts_walcl_millions_to_billions(self):
        buffett_rows = [
            ["2002-12-10", 80.0],
            ["2026-12-07", 200.0],
            ["2026-12-08", 220.0],
        ]
        gdp = pd.Series([11000.0, 30000.0], index=pd.to_datetime(["2002-10-01", "2026-07-01"]))
        walcl = pd.Series([7500000.0], index=pd.to_datetime(["2026-12-02"]))
        rows = buffett_fed_history(buffett_rows, gdp, walcl)
        self.assertEqual(rows, [
            ["2026-12-07", 160.0, 30.0, 7.5],
            ["2026-12-08", 176.0, 30.0, 7.5],
        ])
        with self.assertRaises(ValueError):
            buffett_fed_history([], gdp, walcl)

    def test_daily_erp_aligns_price_and_rate_keeps_actual_earnings_month(self):
        sheet = pd.DataFrame([
            ["Date", "P", "E", "Rate GS10"],
            [2026.09, 6000, 300, 4.5],
            [2026.10, 6100, None, 4.6],
            [2026.11, 6200, None, 4.7],
        ])
        prices = pd.Series([7500, 7600], index=pd.to_datetime(["2026-12-07", "2026-12-08"]))
        rates = pd.Series([5, 6], index=pd.to_datetime(["2026-12-07", "2026-12-09"]))
        rows = stock_bond_history(sheet, "2026-12", prices, rates)
        self.assertEqual(rows, [["2026-09-30", .5],
                               ["2026-12-07", -1, 4, 5, "2026-09", "estimate", 7500]])
        with self.assertRaises(ValueError):
            stock_bond_history(sheet, "2026-12", prices, rates.iloc[-1:])

    def test_monthly_window_uses_standard_cape_and_requires_240_consecutive_months(self):
        months = pd.period_range("2000-01", periods=244, freq="M")
        sheet = pd.DataFrame([["Date", "TR CAPE", "CAPE"]] + [
            [float(str(month).replace("-", ".")), 99, 10] for month in months
        ])
        rows = cape_history(sheet, "2020-04")
        self.assertEqual(rows[9][0], "2000-10")
        self.assertIsNone(rows[238][2])
        self.assertEqual(rows[-1], ["2020-03", 10, 100])
        self.assertIsNone(cape_history(sheet.drop(index=100), "2020-04")[-1][2])

    def test_credit_excludes_holidays_weekends_and_missing_quotes_before_lookback(self):
        days = pd.date_range("2026-11-01", "2026-12-08")
        rates = pd.Series(4.0, index=days)
        rates.loc[["2026-11-11", "2026-11-26"]] = float("nan")
        spreads = pd.Series([3 + i/100 for i in range(len(days))], index=days)
        spreads.loc["2026-12-01"] = float("nan")
        rows = credit_history(spreads, rates)
        expected = [d for d in days if d.weekday() < 5 and d.dayofyear not in
                    {pd.Timestamp(s).dayofyear for s in ("2026-11-11", "2026-11-26", "2026-12-01")}]
        self.assertEqual([r[0] for r in rows], [d.strftime("%Y-%m-%d") for d in expected])
        self.assertIsNone(rows[19][2])
        self.assertEqual(rows[-1][2], (expected[-1] - expected[-21]).days)
        self.assertEqual(rows[-1][1], 337)

    def test_source_failure_preserves_last_success(self):
        def offline():
            raise requests.Timeout("offline")
        with TemporaryDirectory() as directory:
            cache = Path(directory) / "source.json"
            self.assertEqual(refresh_source(cache, offline)["status"], "empty")
            original = refresh_source(cache, lambda: [["2026-12-07", 363, 15]])
            fallback = refresh_source(cache, offline)
            self.assertEqual(fallback, dict(original, status="cached"))
