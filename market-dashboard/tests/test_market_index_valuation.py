from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import market_index_market as index_market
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

    def test_new_broad_based_indices_configuration(self):
        self.assertEqual(valuation.INDICES["kczz"], ("000680", "科创综指", "宽基"))
        self.assertEqual(valuation.INDICES["cyb50"], ("399673", "创业板50", "宽基"))
        self.assertEqual(valuation.INDICES["bz50"], ("899050", "北证50", "宽基"))
        self.assertIn("399673", valuation.CNI_CODES)
        self.assertIn("399673", valuation.MAINLAND_BALANCED_METRICS)
        self.assertEqual(valuation.MAINLAND_BALANCED_METRICS["399673"], ("pe", "pb"))
        self.assertIn("000680", valuation.BALANCED_PB_FALLBACK_CODES)
        self.assertNotIn("899050", valuation.BALANCED_PB_FALLBACK_CODES)
        self.assertNotIn("899050", valuation.MAINLAND_BALANCED_METRICS)

    def test_new_broad_based_indices_provider_symbols(self):
        self.assertEqual(valuation._jiucai_symbol("bz50", "899050"), "899050.BJ")
        self.assertEqual(valuation._jiucai_symbol("kczz", "000680"), "000680.SH")
        self.assertEqual(valuation._jiucai_symbol("cyb50", "399673"), "399673.SZ")
        self.assertEqual(valuation._danjuan_symbol("bz50", "899050"), "BJ899050")
        self.assertEqual(valuation._danjuan_symbol("kczz", "000680"), "SH000680")
        self.assertEqual(valuation._danjuan_symbol("cyb50", "399673"), "SZ399673")

    def test_refresh_needs_triggers_danjuan_and_fallback_when_new_index_missing(self):
        slot = "2026-12-11-day"
        records = {slug: {} for slug in valuation.INDICES if slug != "bz50"}
        cached = {
            "slot": slot,
            "hkSlot": slot,
            "danjuanSlot": slot,
            "fallbackSlot": slot,
            "records": records,
        }
        mainland, _, refresh_danjuan, refresh_fallback, _ = valuation._refresh_needs(
            cached, valuation.CACHE_VERSION, slot, None
        )
        self.assertIn("bz50", mainland)
        self.assertTrue(refresh_danjuan)
        self.assertTrue(refresh_fallback)

    def test_market_quotes_routing_for_new_broad_based_indices(self):
        self.assertEqual(index_market._eastmoney_id("bz50", "899050"), "0.899050")
        now = datetime(2026, 12, 11, 15, 35, 0, tzinfo=valuation.MARKET_TZ)

        def make_line(key, name, code, price, chg, amount_wan):
            fields = [""] * 40
            fields[1] = name
            fields[2] = code
            fields[3] = str(price)
            fields[30] = "20261211153000"
            fields[32] = str(chg)
            fields[35] = f"{price}/100/{int(amount_wan * 10000)}"
            fields[37] = str(amount_wan)
            fields[38] = "1.25"
            return f'v_{key}="' + "~".join(fields) + '";'

        payload = "\n".join([
            make_line("bj899050", "北证50", "899050", 810.76, -1.58, 1062603.37),
            make_line("sh000680", "科创综指", "000680", 1532.21, -2.47, 5000000),
            make_line("sz399673", "创业板50", "399673", 2274.26, -1.06, 4000000),
        ]).encode("gbk")

        with patch.object(index_market.requests, "get") as mock_get:
            mock_get.return_value.content = payload
            quotes = dict(index_market._tencent_quotes(now))
            requested_url = mock_get.call_args[0][0]

        self.assertIn("bj899050", requested_url)
        self.assertIn("sh000680", requested_url)
        self.assertIn("sz399673", requested_url)
        self.assertEqual(quotes["bz50"]["latestPrice"], 810.76)
        self.assertEqual(quotes["kczz"]["latestPrice"], 1532.21)
        self.assertEqual(quotes["cyb50"]["latestPrice"], 2274.26)

    def test_official_pe_fetches_from_2000_strips_jan1_and_keeps_full_history(self):
        rows = [
            {"tradeDate": "20000101", "close": 1895.64, "peg": None},
            {"tradeDate": "20000703", "close": 1895.64, "peg": None},
            {"tradeDate": "20110628", "close": 2750.0, "peg": 14.5},
            {"tradeDate": "20150612", "close": 5166.35, "peg": 22.8},
            {"tradeDate": "20261211", "close": 3400.0, "peg": 13.2},
        ]
        with patch.object(valuation, "_get") as mock_get:
            mock_get.return_value.json.return_value = {"data": rows}
            result = valuation._official_pe("000001", date(2026, 12, 11))

        self.assertEqual(mock_get.call_args.kwargs["params"]["startDate"], "20000101")
        close_dates = [day for day, _ in result["closes"]]
        pe_dates = [day for day, _ in result["values"]]
        self.assertNotIn("2000-01-01", close_dates)
        self.assertEqual(close_dates[0], "2000-07-03")
        self.assertTrue(any(day < "2016-01-01" for day in close_dates))
        self.assertTrue(any(day < "2016-01-01" for day in pe_dates))
        self.assertEqual(pe_dates[0], "2011-06-28")

    def test_cni_closes_fetches_10_year_chunks_and_tolerates_empty_early_chunks(self):
        now = datetime(2026, 12, 11, 16, 30, 0, tzinfo=valuation.MARKET_TZ)

        def ts(iso):
            return int(datetime.fromisoformat(iso).replace(tzinfo=valuation.MARKET_TZ).timestamp() * 1000)

        responses = [
            {"data": None},
            {"data": {"indexCode": "399006", "item": ["timestamp", "close"], "data": [[ts("2010-05-31"), 1000.0]]}},
            {"data": {"indexCode": "399006", "item": ["timestamp", "close"], "data": [[ts("2026-12-10"), 2200.0]]}},
        ]
        with patch.object(valuation, "_get") as mock_get:
            mock_get.return_value.json.side_effect = responses
            closes = valuation._cni_closes("399006", now)

        self.assertEqual(mock_get.call_count, 3)
        chunk_starts = [call.kwargs["params"]["startDate"] for call in mock_get.call_args_list]
        self.assertEqual(chunk_starts, ["2000-01-01", "2010-01-01", "2020-01-01"])
        self.assertEqual(closes, {"2010-05-31": 1000.0, "2026-12-10": 2200.0})

    def test_cache_upgrade_from_v6_preserves_records_and_triggers_refresh_all(self):
        slot = "2026-12-11-day"
        with TemporaryDirectory() as workdir:
            path = Path(workdir) / "valuation.json"
            records = {slug: {"valuations": {"2026-12-10": {"date": "2026-12-10", "pe": 12}}} for slug in valuation.INDICES}
            valuation._atomic_json({
                "version": 6, "slot": slot, "hkSlot": slot, "danjuanSlot": slot, "fallbackSlot": slot,
                "records": records,
            }, path)
            with patch.object(valuation, "CACHE", path):
                cached, version = valuation._read_valuation_cache()
        self.assertEqual(version, 6)
        self.assertEqual(cached["version"], valuation.CACHE_VERSION)
        self.assertIn("hs300", cached["records"])
        self.assertEqual(cached["records"]["hs300"]["valuations"]["2026-12-10"]["pe"], 12)
        mainland, hong_kong, *_ = valuation._refresh_needs(cached, version, slot, None)
        self.assertEqual(len(mainland), sum(1 for k in valuation.INDICES if k not in valuation.HK_INDICES))
        self.assertEqual(len(hong_kong), len(valuation.HK_INDICES))

    def test_apply_danjuan_keeps_longer_csi_pe_history_as_primary(self):
        # CSI starts earlier (2011-06-28) than Danjuan (2016-12-12): CSI stays primary, Danjuan becomes referencePe.
        csi_entry = {
            "peValues": [["2011-06-28", 14.32], ["2026-12-11", 12.8]],
            "peHistory": [["2017-07-07", 35.0]],
            "peHistorySource": "csi",
            "start": "2011-06-28",
        }
        record = {"danjuanHistory": {"pe": {"2016-12-12": 13.27, "2026-12-11": 12.5}}}
        valuation._apply_danjuan(csi_entry, record, "SH000300", True)
        self.assertEqual(csi_entry["peHistorySource"], "csi")
        self.assertEqual(csi_entry["peValues"][0][0], "2011-06-28")
        self.assertEqual(csi_entry["referencePe"]["source"], "danjuan")
        self.assertEqual(csi_entry["referencePe"]["values"][0][0], "2016-12-12")

        # Danjuan starts earlier (2019-12-31) than CSI (2020-07-10): Danjuan becomes primary, CSI becomes referencePe.
        kc_entry = {
            "peValues": [["2020-07-10", 80.0], ["2026-12-11", 75.0]],
            "peHistory": [],
            "peHistorySource": "csi",
            "start": "2020-07-10",
        }
        kc_record = {"danjuanHistory": {"pe": {"2019-12-31": 70.0, "2026-12-11": 76.0}}}
        valuation._apply_danjuan(kc_entry, kc_record, "SH000688", True)
        self.assertEqual(kc_entry["peHistorySource"], "danjuan")
        self.assertEqual(kc_entry["peValues"][0][0], "2019-12-31")
        self.assertEqual(kc_entry["referencePe"]["source"], "csi")
        self.assertEqual(kc_entry["referencePe"]["values"][0][0], "2020-07-10")

        # CSIH30533 prefers Danjuan PE-TTM as primary even when CSI PE starts earlier, moving CSI PE to referencePe.
        h30533_entry = {
            "peValues": [["2015-01-02", 43.48], ["2026-12-10", 17.42]],
            "peHistory": [["2015-12-31", 69.23]],
            "peHistorySource": "csi",
            "start": "2015-01-02",
        }
        h30533_record = {"danjuanHistory": {"pe": {"2016-12-12": 43.96, "2026-12-11": 13.10}}}
        valuation._apply_danjuan(h30533_entry, h30533_record, "CSIH30533", True)
        self.assertEqual(h30533_entry["peHistorySource"], "danjuan")
        self.assertEqual(h30533_entry["peValues"][0][0], "2016-12-12")
        self.assertEqual(h30533_entry["referencePe"]["source"], "csi")
        self.assertEqual(h30533_entry["referencePe"]["values"][0][0], "2015-01-02")
