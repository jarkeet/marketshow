import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import market_dollar_index as dollar


class DollarIndexTests(unittest.TestCase):
    def setUp(self):
        self.stamp = int(datetime(2026, 12, 18, 1, tzinfo=timezone.utc).timestamp())
        self.raw = {
            "meta": {"symbol": "DX-Y.NYB", "exchangeTimezoneName": "America/New_York",
                     "regularMarketTime": self.stamp, "regularMarketPrice": 101.125},
            "timestamp": [self.stamp - i * 86400 for i in range(4, -1, -1)],
            "indicators": {"quote": [{"close": [99.82, None, 0, float("nan"), 101.1]}]},
        }

    def test_local_day_invalid_prices_and_quote_replacement(self):
        history = dollar.parse_daily(self.raw, "DX-Y.NYB")
        self.assertEqual(history["rows"], [("2026-12-13", 99.82), ("2026-12-17", 101.125)])
        self.raw["meta"]["exchangeTimezoneName"] = "Asia/Hong_Kong"
        self.assertEqual(dollar.parse_daily(self.raw, "DX-Y.NYB")["rows"][-1][0], "2026-12-18")

    def test_reject_mismatched_instrument_or_partial_initial_history(self):
        with self.assertRaises(ValueError):
            dollar.parse_daily(self.raw, "DX=F")
        with patch.object(dollar.requests, "get") as request:
            request.return_value.json.return_value = {"chart": {"result": [self.raw]}}
            with self.assertRaises(ValueError):
                dollar.fetch_history("DX-Y.NYB", None, self.stamp)

    def test_incremental_refresh_preserves_older_days_and_rejects_stale_quote(self):
        prior = {"rows": [["2018-01-01", 97], ["2026-12-13", 99]],
                 "fullAt": self.stamp - 3600, "quoteTime": self.stamp - 600}
        with patch.object(dollar.requests, "get") as request:
            request.return_value.json.return_value = {"chart": {"result": [self.raw]}}
            fresh = dollar.fetch_history("DX-Y.NYB", prior, self.stamp)
            self.assertEqual(request.call_args.kwargs["params"]["range"], "1mo")
            self.assertEqual(fresh["rows"], [("2018-01-01", 97), ("2026-12-13", 99.82),
                                             ("2026-12-17", 101.125)])
            with self.assertRaises(ValueError):
                dollar.fetch_history("DX-Y.NYB", dict(prior, quoteTime=self.stamp + 30), self.stamp)

    def test_failure_keeps_independent_cached_series(self):
        previous = {"series": {"hsi": {"quoteTime": 10}, "sp": {"quoteTime": 20}}}

        def refresh(symbol, previous, now):
            if symbol == "^HSI":
                raise TimeoutError("offline")
            return {"quoteTime": now}

        with TemporaryDirectory() as tmp, patch.object(dollar, "CACHE", Path(tmp) / "dxy.json"), \
                patch.object(dollar, "_snapshot", None), patch.object(dollar, "_refreshing", True), \
                patch.object(dollar, "fetch_history", side_effect=refresh), self.assertLogs(level="WARNING"):
            dollar._refresh(previous, 30)
            result = json.loads(dollar.CACHE.read_text(encoding="utf8"))
            self.assertEqual(result["series"]["hsi"]["quoteTime"], 10)
            self.assertEqual(result["series"]["dxy"]["quoteTime"], 30)
            self.assertEqual(result["series"]["sp"]["quoteTime"], 30)
            self.assertEqual(result["errors"], ["hsi"])
            self.assertFalse(dollar._refreshing)
