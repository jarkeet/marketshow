from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import market_index_valuation as valuation


class IndexValuationTests(unittest.TestCase):
    def test_stale_snapshot_returns_while_a_single_refresh_is_in_progress(self):
        slot = "2026-12-08-day"
        entered, release, completed = Event(), Event(), Event()
        refresh_valuation_queue = valuation._refresh_valuation_queue

        def refresh_queue(slug):
            try:
                refresh_valuation_queue(slug)
            finally:
                completed.set()

        def refresh_mainland(cached, now, current_slot, slugs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("Test never released the upstream refresh")
            cached["records"]["hs300"]["official"]["pe"] = 13
            return {**cached, "slot": current_slot}

        def refresh_hk(cached, now, current_slot, slugs):
            cached["hkSlot"] = current_slot

        def refresh_danjuan(cached, now, current_slot):
            cached["danjuanSlot"] = current_slot

        def snapshot():
            payload = valuation.index_valuation_data(refresh_in_background=True)
            hs300 = next(index for index in payload["indices"] if index["slug"] == "hs300")
            return hs300["pe"], payload["refreshing"]

        with TemporaryDirectory() as workdir:
            path = Path(workdir) / "valuation.json"
            records = {slug: {} for slug in valuation.INDICES}
            records["hs300"]["official"] = {"date": "2026-12-07", "pe": 12}
            valuation._atomic_json({"version": valuation.CACHE_VERSION, "records": records, "fallbackSlot": slot}, path)
            with patch.multiple(valuation, CACHE=path, _PENDING_REFRESHES={}, _RETRY_AFTER={},
                                _refresh_valuation_queue=refresh_queue, _refresh_hk=refresh_hk,
                                _refresh_danjuan=refresh_danjuan), patch.object(
                                    valuation, "_valuation_slot", return_value=slot), patch.object(
                                    valuation, "_refresh", side_effect=refresh_mainland) as upstream:
                try:
                    self.assertEqual(snapshot(), (12, True))
                    self.assertTrue(entered.wait(3))
                    self.assertEqual(snapshot(), (12, True))
                    self.assertEqual(upstream.call_count, 1)
                finally:
                    release.set()
                    self.assertTrue(completed.wait(5))
                self.assertEqual(snapshot(), (13, False))
                self.assertEqual(upstream.call_count, 1)

    def test_summary_uses_the_last_available_valuation_percentile(self):
        start = date(2024, 1, 5)
        values = [[(start + timedelta(weeks=week)).isoformat(), week] for week in range(60)]
        values[-1][1] = None
        history = valuation._weekly_valuation_percentiles(values)
        self.assertEqual(valuation._weekly_valuation_percentiles(values, False), [history[-2]])

    def test_jiucai_rejects_zero_pb_and_stale_daily_rows(self):
        current = {"update_time": "2026-12-07", "pb": 1.42, "pb_pct": 0, "roe": -0.025}
        response = {"category": "gm", "new_update_time": "2026-12-07", "rows": [
            {**current, "code": "000906.SH"},
            {**current, "code": "399965.SZ", "pb": 0, "roe": 0.0806},
            {**current, "code": "980017.CNI", "update_time": "2026-05-19"},
        ]}
        with patch.object(valuation, "_get") as get:
            get.return_value.json.return_value = response
            snapshots = valuation._jiucai_rows("gm")
        self.assertEqual(snapshots, {"000906.SH": {"date": "2026-12-07", "pb": 1.42, "pbPct": 0,
                                                  "pbStart": None, "roe": -2.5}})

    def test_fallback_replaces_pb_as_a_pair_and_uses_only_same_date_for_implied_roe(self):
        start = date(2024, 1, 5)
        pb = {(start + timedelta(weeks=week)).isoformat(): 1 + week / 100 for week in range(60)}
        latest = max(pb)
        record = {"balancedSupplement": {"pb": pb, "pe": {"2024-02-02": 9}}}
        entry = {"pb": 0.9, "pbDate": "2024-01-05", "pe": 31}
        valuation._apply_valuation_fallback(entry, record, True)
        self.assertEqual((entry["pb"], entry["pbPct"], entry["pbDate"], entry["pbSource"], entry["pe"]),
                         (pb[latest], 100, latest, "balanced", 31))
        self.assertNotIn("roe", entry)
        self.assertEqual(entry["pbValues"][-1], [latest, pb[latest]])
        record["balancedSupplement"]["pe"][latest] = 12
        valuation._apply_valuation_fallback(entry, record, False)
        self.assertEqual((entry["roe"], entry["roeDate"], entry["roeSource"]), (13.25, latest, "balanced-implied"))
        entry.update(roe=0, roeSource="danjuan")
        valuation._apply_valuation_fallback(entry, record, False)
        self.assertEqual((entry["roe"], entry["roeSource"]), (0, "danjuan"))

    def test_csi_factsheet_uses_only_the_requested_index_and_report_date(self):
        page = """
              2026年11月30日
          全称 中证800地产指数    指数代码   399965
          1年年化     29.13%    滚动市盈率   35.54
          3年年化     29.88%    市净率      .5
          注：指数指标均采用个股“计算用股本”计算得出
        """
        with patch.object(valuation, "_get") as get, patch.object(valuation, "PdfReader") as reader:
            get.return_value.content = b"pdf"
            reader.return_value.pages[0].extract_text.return_value = page
            result = valuation._csi_factsheet_roe("399965", date(2026, 12, 8))
            self.assertEqual((result["date"], result["roe"]), ("2026-11-30", 1.406866))
            self.assertIsNone(valuation._csi_factsheet_roe("399965", date(2026, 11, 29)))
            with self.assertRaises(ValueError):
                valuation._csi_factsheet_roe("931479", date(2026, 12, 8))
