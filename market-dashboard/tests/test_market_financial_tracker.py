import unittest
from unittest.mock import patch

import market_financial_tracker as tracker


class FinancialTrackerTests(unittest.TestCase):
    def test_micron_resolves_without_suggest(self):
        with patch.object(tracker.requests, "get", side_effect=ConnectionError) as get:
            for query in ("MU", " mu ", "MU.O", "mu.us", "美光", "美光科技"):
                with self.subTest(query=query):
                    self.assertEqual(tracker.resolve_stock(query), ("MU.O", "美光科技 (MU)", "US"))
            get.assert_not_called()

    @patch.object(tracker, "_CACHE", {})
    @patch.object(tracker.requests, "get")
    def test_us_symbol_uses_one_exact_financial_query(self, get):
        for query, code in ((" amd ", "AMD.O"), ("ko.us", "KO.N"), ("C", "C.N"), ("ABC", "ABC.A")):
            with self.subTest(query=query):
                symbol = code.split(".")[0]
                get.reset_mock()
                get.return_value.json.return_value = {"result": {"pages": 5000, "data": [
                    {"SECUCODE": code, "SECURITY_NAME_ABBR": "公司"},
                ]}}
                self.assertEqual(tracker.resolve_stock(query), (code, f"公司 ({symbol})", "US"))
                get.assert_called_once()
                self.assertEqual(get.call_args.args[0], tracker.EM_SECURITIES_URL)
                self.assertEqual(get.call_args.kwargs["params"]["filter"], f'(SECURITY_CODE="{symbol}")')

    @patch.object(tracker, "_CACHE", {})
    @patch.object(tracker.requests, "get")
    def test_missing_mismatched_and_failed_lookups(self, get):
        for payload, message in (
            ({"success": False, "code": 9201}, "未查到"),
            ({"result": {"data": [{"SECUCODE": "ABCD.O"}]}}, "不匹配"),
            ({"success": False, "code": 500}, "暂不可用"),
            ({}, "暂不可用"),
        ):
            get.return_value.json.return_value = payload
            with self.assertRaisesRegex(ValueError, message):
                tracker.resolve_stock("ABC")

    @patch.object(tracker, "_lookup_name_via_suggest", return_value=None)
    def test_explicit_codes_and_other_markets(self, lookup):
        for query, code in (("ko.n", "KO.N"), ("600519", "600519.SH"), ("1810.hk", "01810.HK")):
            self.assertEqual(tracker.resolve_stock(query)[0], code)
