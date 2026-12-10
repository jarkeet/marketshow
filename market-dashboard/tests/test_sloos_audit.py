"""历史统计的观察窗口与分母检查。"""
import importlib.util
from pathlib import Path
import unittest

import pandas as pd

spec = importlib.util.spec_from_file_location("sloos_audit", Path(__file__).resolve().parents[1] / "scripts/audit_sloos_history.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class SloosAuditTests(unittest.TestCase):
    def test_partial_quarter_not_filled_with_zero(self):
        dates = pd.date_range("2025-01-01", periods=5, freq="MS")
        result = audit.quarterly_recession(pd.Series([0, 1, 0, 0, 0], index=dates))
        self.assertEqual(result.to_dict(), {pd.Period("2025Q1"): 1})

    def test_same_quarter_excluded_from_following_year_and_tail_censored(self):
        quarters = pd.period_range("2000Q1", periods=6, freq="Q")
        values = pd.Series([-25.0]*6, index=quarters)
        recession = pd.Series([1, 0, 0, 0, 0, 0], index=quarters)
        summary, detail = audit.audit_series(values, recession)
        self.assertEqual(detail[0]["recession_same_quarter"], 1)
        self.assertEqual(detail[0]["recession_next_four_quarters"], 0)
        self.assertIsNone(detail[0]["entry_next_four_quarters_from_expansion"])
        self.assertEqual(summary["bands"][1]["next_year_any"], {"hits": 0, "eligible": 2, "pct": 0.0})
        self.assertEqual(summary["bands"][1]["next_year_entry"]["eligible"], 1)
        self.assertIsNone(detail[2]["recession_next_four_quarters"])

    def test_next_four_quarter_hits_are_not_current_recession_hits(self):
        quarters = pd.period_range("2000Q1", periods=8, freq="Q")
        summary, detail = audit.audit_series(pd.Series(15.0,index=quarters), pd.Series([0,0,0,0,1,0,0,0],index=quarters))
        self.assertEqual(detail[0]["recession_next_four_quarters"], 1)
        self.assertEqual(summary["bands"][6]["next_year_entry"], {"hits":4,"eligible":4,"pct":100.0})

    def test_boundaries_and_episode_definition(self):
        self.assertEqual([audit.band_index(v) for v in [-50,-20,-10,-5,5,10,20,50]], [0,2,3,4,4,5,6,8])
        quarters = pd.period_range("2000Q1", periods=6, freq="Q")
        summary, _ = audit.audit_series(pd.Series([20,21,50,20,51,0],index=quarters),pd.Series(0,index=quarters))
        self.assertEqual(summary["episodes"][0]["count"],2)
        self.assertEqual(summary["episodes"][0]["events"][0]["quarters"],2)
        self.assertEqual(sum(b["count"] for b in summary["bands"]),6)

    def test_missing_quarters_are_not_treated_as_continuous(self):
        quarters=pd.PeriodIndex(["2000Q1","2000Q3"],freq="Q")
        with self.assertRaises(ValueError):
            audit.audit_series(pd.Series([30,40],index=quarters),pd.Series([0,0],index=quarters))


if __name__ == "__main__":
    unittest.main()
