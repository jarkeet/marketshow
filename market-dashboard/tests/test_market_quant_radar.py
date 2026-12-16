import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import market_quant_radar as radar
import market_radar_sync as sync


def record(year, edge=.04):
    return dict(year=year, active=60, excess=edge, stress=edge-.001, dd=-.1, ref_dd=-.12)


class RadarTests(unittest.TestCase):
    def test_no_leakage_and_no_grade_for_idle_models(self):
        rows = [record(i) for i in range(2015, 2027)]
        self.assertEqual(radar.grade(rows, 2021), radar.grade(rows[:6], 2021))
        self.assertEqual(radar.grade(rows, 2021)["level"], "A")
        self.assertEqual(radar.grade(rows, 2019)["level"], "B")
        self.assertEqual(radar.grade(rows, 2017)["level"], "—")
        self.assertEqual(radar.grade([dict(r, active=19) for r in rows], 2026)["level"], "—")
        self.assertEqual(len(radar.grade(rows, 2026)["history"]), 8)
        poor = [dict(r, excess=-.05, stress=-.06, dd=-.2) for r in rows]
        self.assertEqual(radar.grade(poor, 2026)["level"], "D")

    def test_annual_evidence_uses_daily_cost_and_drops_partial_year(self):
        days = pd.bdate_range("2023-12-29", "2025-06-01")
        base = pd.DataFrame({"date": days, "pos": .5, "turnover": .1, "nav": 1.})
        rows = radar.annual_evidence(base, base)
        self.assertEqual([r["year"] for r in rows], [2024])
        self.assertEqual(rows[0]["matched"], 0.)
        self.assertLess(rows[0]["stress"], 0.)

    def test_annual_freeze_market_caps_and_missing_valuation(self):
        day = pd.Timestamp("2025-10-31")
        days = pd.DatetimeIndex([day, day + pd.Timedelta(days=3)])
        def asset(kind, strength):
            df = pd.DataFrame(dict(trend=3, r60=strength, r120=strength, val_pct=.2,
                                   val_date=days, **{k: .7 for k in radar.KEYS}), index=days)
            return dict(kind=kind, name="示例", code="test", prices=df, source="test", grades={},
                        histories={k: [record(y) for y in range(2018, 2026)] for k in radar.KEYS})
        panel = {"hs300": asset("宽基", .1), "hk": asset("跨境", .9),
                 **{str(i): asset("行业", i/10) for i in range(1, 8)}}
        panel["7"]["prices"].loc[day, "val_date"] = pd.Timestamp("2025-10-01")
        mood = pd.Series([82., 20.], index=[day-pd.Timedelta(days=1), day])
        s = radar.snapshot(panel, mood, day)
        self.assertEqual(s["env"]["fg"], 82.)
        self.assertEqual(s["env"]["cap"], .4)
        self.assertEqual(s["targets"], {"hs300": .1, "6": .1, "5": .1, "4": .1})
        panel["5"]["prices"].at[days[1], "r60"] = 0
        self.assertEqual(radar.snapshot(panel, mood, day)["targets"], s["targets"])
        for k in radar.KEYS:
            panel["hs300"]["prices"].at[day, k] = 0.
        self.assertNotIn("hs300", radar.snapshot(panel, mood, day)["targets"])
        self.assertIsNone(radar.snapshot(panel, mood.iloc[:0], day)["env"]["fg"])

    def test_open_execution_drift_gaps_and_cost(self):
        days = pd.bdate_range("2025-01-31", periods=4)
        df = pd.DataFrame({"open": [5., 10., 20.], "close": [5., 15., 20.]},
                          index=days[[0, 1, 3]])
        plan = {days[1]: dict(env=dict(date=str(days[0]), cap=.5), targets={"x": .5})}
        sim = radar.replay({"x": {"prices": df}}, days, plan, .001)
        self.assertEqual(sim["navs"], [1., 1.2495, 1.2495, 1.4995])
        self.assertEqual(sim["gaps"], 1)
        self.assertEqual(sim["turnover"], .5)
        self.assertAlmostEqual(sim["holdings"]["x"], 1/1.4995)

    def test_incremental_updates_preserve_history_and_exclude_partial_day(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "old.csv"
            path.write_text("date,close\n2024-01-03,42\n", encoding="utf-8")
            new = pd.DataFrame({"date": pd.date_range("2024-01-03", periods=3), "close": [1,2,3]})
            n = sync._append_csv(path, Path(temp) / "new.csv", new, datetime(2024, 1, 4).date())
            self.assertEqual(n, 1)
            self.assertEqual(pd.read_csv(path).close.tolist(), [42,2])
            with patch.object(sync.ib, "CACHE_DIR", Path(temp)), patch.object(
                    sync, "_sync_index", side_effect=[ValueError("unavailable"), 4]), patch.object(
                    sync, "_sync_mood", return_value=0):
                report = sync.update_sources([{"name": "A"}, {"name": "B"}], None)
                self.assertEqual(report["updated"], 1)
                self.assertEqual(len(report["errors"]), 1)

    def test_cutoff_and_validation(self):
        self.assertEqual(str(radar._cutoff(datetime(2026,12,14,14))), "2026-12-11")
        self.assertEqual(str(radar._cutoff(datetime(2026,12,14,18))), "2026-12-14")
        with self.assertRaises(ValueError):
            radar.get_radar(2001)
        with self.assertRaises(ValueError):
            radar.get_radar(bps=float("nan"))
