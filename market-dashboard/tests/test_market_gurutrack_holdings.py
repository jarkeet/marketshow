import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import requests

from market_gurutrack_holdings import detail, overview, parse_page


def html(*objects):
    flight = "".join(f"{index:x}:{json.dumps(record)}\n" for index, record in enumerate(objects))
    middle = len(flight) // 2
    return "<html>" + "".join(f"<script>self.__next_f.push({json.dumps([1, part])})</script>"
                              for part in (flight[:middle], flight[middle:])) + "</html>"


FILING = {"reportPeriod": "2026-09-30", "filingDate": "2026-11-16", "accessionNo": "test-1",
          "totalValueUsd": 1000, "positions": 1}


def packed_page():
    return html({"packed": [
        ["1", "ACME", "Acme", None, "ADD", 1, 1000, None, 0.25, 40, -0.10, ["2026-06-30", 2, False]],
        ["2", "OLD", "Old", None, "CLOSED", None, None, 300, None, None, None, None],
    ], "deferred": False}, {"counts": {"ALL": 1, "ADD": 1, "CLOSED": 1}}, {
        "slug": "li-lu", "recent": [FILING, {**FILING, "reportPeriod": "2026-06-30", "totalValueUsd": 1100}],
    }, {"latestPriceDate": "2026-12-07"})


class GuruTrackTests(TestCase):
    def test_parse_packed_data_split_across_scripts(self):
        result = parse_page(packed_page(), "li-lu")
        report = result["report"]
        self.assertEqual(report["quote_date"], "2026-12-07")
        self.assertEqual(report["prior_period"], "2026-06-30")
        self.assertEqual(report["rows"][0]["share_change"], 0.25)
        self.assertEqual(report["rows"][0]["held"], ["2026-06-30", 2, False])
        self.assertIsNone(report["rows"][1]["value"])
        self.assertEqual(report["rows"][1]["prior_value"], 300)
        self.assertFalse(report["partial"])

    def test_large_page_preserves_preview_limits(self):
        data = {"slug": "norges-bank", "holdingsFiling": "test-1",
                "filingHistory": [{**FILING, "positions": 5}],
                "holdings": [{"securityId": 1, "ticker": "ACME", "name": "Acme", "valueUsd": 600, "action": "ADD"}],
                "holdingsRestCount": 4, "actionTotals": {"ADD": 2},
                "closed": {"rows": [{"ticker": "OLD", "name": "Old", "valueDelta": -10}], "total": 3},
                "followReturns": {"asOfDate": "2026-09-30", "positions": [
                    {"securityId": 1, "ticker": "ACME", "name": "Acme", "valueUsd": 600},
                    {"securityId": 2, "ticker": "ALFA", "name": "Alfa", "valueUsd": 200},
                ]}}
        result = parse_page(html(data), "norway-gpfg")
        report = result["report"]
        self.assertEqual(result["manager"]["source"], "https://gurutrack.ai/guru/norges-bank")
        self.assertEqual((report["count"], report["total_count"]), (2, 5))
        self.assertEqual(report["summary_counts"], {"add": 2, "removed": 3})
        self.assertTrue(report["partial"])
        summary_only = next(row for row in report["rows"] if row["symbol"] == "ALFA")
        self.assertEqual(summary_only["action"], "unknown")
        self.assertIsNone(summary_only.get("share_change"))

    def test_quarter_page_keeps_period_share_deltas(self):
        content = html({"slug": "li-lu", "filing": "2026-08-14 申报", "quarters": [
            {"href": "/guru/li-lu/2026-q1"}, {"href": "/guru/li-lu/2026-q2"},
        ]}, {"slug": "li-lu", "quarter": "2026-q2", "reportedHoldings": 1, "hasPrevious": True,
              "initial": {"holdings": [[1, "ACME", "Acme", "ADD", 1, 1000, 30]],
                          "moves": [[1, "ACME", "Acme", "ADD", 1, 200, 6],
                                    [2, "OLD", "Old", "CLOSED", None, None, -15]]},
              "initialCounts": {"moves": {"ADD": 1, "CLOSED": 1}}})
        result = parse_page(content, "li-lu", "2026-06-30")
        report = result["report"]
        self.assertEqual(report["prior_period"], "2026-03-31")
        self.assertEqual(report["rows"][0]["shares"], 30)
        self.assertEqual(report["rows"][0]["share_delta"], 6)
        self.assertIsNone(report["rows"][1]["value"])

    def test_each_open_requests_html_and_falls_back_to_own_snapshot(self):
        response = Mock(status_code=200, content=packed_page().encode("utf-8"), headers={"Content-Type": "text/html"})
        with TemporaryDirectory() as folder:
            path = Path(folder) / "guru.sqlite3"
            with patch("market_gurutrack_holdings.requests.get", side_effect=[response, requests.Timeout]) as get:
                self.assertEqual(len(overview(path)["managers"]), 6)
                get.assert_not_called()
                self.assertFalse(detail("li-lu", path=path).get("stale", False))
                count = next(card["count"] for card in overview(path)["managers"] if card["id"] == "li-lu")
                self.assertEqual(count, 1)
                self.assertTrue(detail("li-lu", path=path)["stale"])
                self.assertEqual([call.args[0] for call in get.call_args_list], ["https://gurutrack.ai/guru/li-lu"] * 2)
