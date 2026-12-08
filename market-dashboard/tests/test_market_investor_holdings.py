from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from market_investor_holdings import bundled_filings, detail, save_filings, sec_position
from market_investor_sources import parse_nbim_filing


def filing(accession, period, rows, *, kind="base", amendment_number=0):
    return {"accession": accession, "period": period, "rows": rows, "manager": "duan-yongping",
            "url": "https://www.sec.gov/", "kind": kind, "amendment_number": amendment_number}


def position(cusip, shares, value, option=""):
    return sec_position("TEST ISSUER", "COM", cusip, value, shares, "SH", option)


class InvestorHoldingsTests(TestCase):
    def test_bundled_totals_reconcile_to_edgar_covers(self):
        self.assertEqual(len(bundled_filings()), 10)
        for report in bundled_filings():
            delta = sum(row["value"] for row in report["rows"]) - report["reported_total"]
            self.assertEqual(delta, report["value_delta"])
            self.assertLessEqual(abs(delta), 1)

    def test_revision_and_supplement_update_the_comparison(self):
        stock = "037833100"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "holdings.sqlite3"
            save_filings(path, [
                filing("old", "2026-06-30", [position(stock, 50, 300)]),
                filing("new", "2026-09-30", [position(stock, 70, 450)]),
                filing("restated", "2026-09-30", [position(stock, 40, 350)], kind="restatement", amendment_number=1),
                filing("added", "2026-09-30", [position(stock, 100, 700, "PUT")], kind="add", amendment_number=2),
            ])
            report = detail("duan-yongping", path=path)["report"]
        stock_row = next(row for row in report["rows"] if not row["option"])
        self.assertEqual(stock_row["share_delta"], -10)
        self.assertEqual(stock_row["action"], "trim")
        self.assertEqual(report["count"], 2)
        self.assertEqual(report["total"], 1050)

    def test_missing_quarter_does_not_imply_disclosure_changes(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "holdings.sqlite3"
            save_filings(path, [
                filing("old", "2026-03-31", [position("037833100", 50, 300)]),
                filing("new", "2026-09-30", [position("084670702", 70, 450)]),
            ])
            report = detail("duan-yongping", path=path)["report"]
        self.assertIsNone(report["prior_period"])
        self.assertEqual([row["action"] for row in report["rows"]], ["unknown"])

    def test_nbim_reports_percentage_point_change_without_shares(self):
        nbim_row = {"id": "issuer", "cc": "US", "n": "Company", "a": {"n": 300}, "at": 0,
                    "o": 1, "eq": {"vid": "CO", "s": "Technology"}}
        earlier = parse_nbim_filing([nbim_row], "2025-12-31", "old", "https://www.nbim.no/")
        later = parse_nbim_filing([{**nbim_row, "o": 2.5}], "2026-06-30", "new", "https://www.nbim.no/")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "holdings.sqlite3"
            save_filings(path, [earlier, later])
            row = detail("norway-gpfg", path=path)["report"]["rows"][0]
        self.assertEqual(row["ownership_delta"], 1.5)
        self.assertIsNone(row["shares"])
        self.assertIsNone(row["share_change"])
