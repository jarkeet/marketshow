from contextlib import closing
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
import unittest
from unittest.mock import Mock, patch

from openpyxl import Workbook
import requests

from market_etf_profiles import SESSION_ENDS

import market_etf_monitor as monitor
from market_etf_history import HistoryBackfill, dated_bars, sina_history
from market_etf_rating import intervention_signal, sustained_periods
from market_etf_signal import action_signal, peer_medians


class EtfMonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "test.sqlite3"
        monitor.init_db(self.path)

    def test_dated_backfill_is_shared_and_persists_without_replacing_cached_bars(self):
        current = monitor.datetime.now(monitor.TZ).date()
        selected = current - timedelta(days=1)
        while selected.weekday() >= 5:
            selected -= timedelta(days=1)
        day = selected.isoformat()
        code = monitor.PRIMARY_CODES[0]
        with closing(monitor.connect(self.path)) as db, db:
            db.executemany("INSERT INTO bars VALUES (5,?,?,?,10000000,4,'existing')", [
                (session.isoformat(), window, fund_code)
                for session in (selected, selected - timedelta(days=1))
                for window in SESSION_ENDS for fund_code in monitor.PRIMARY_CODES
            ])
            db.execute("UPDATE bars SET amount=20000000 WHERE day=? AND minute=580 AND code=?", (day, code))
        collecting = Event()
        release = Event()
        wait = Event()
        manager = HistoryBackfill()
        self.addCleanup(manager.close)

        def response(client, fund, today, *, through):
            self.assertEqual(through, selected)
            if fund.code == code and not collecting.is_set():
                collecting.set()
                self.assertTrue(release.wait(5))
                raise requests.ConnectionError("temporary connection failure")
            return [(5, (selected - timedelta(days=i)).isoformat(), end, fund.code, 10_000_000, 4, "test")
                    for i in range(31) for end in SESSION_ENDS]

        with patch("market_etf_history.dated_bars", return_value=[]), patch(
                "market_etf_history.eastmoney_history", autospec=True, side_effect=response) as remote, patch(
                "market_etf_history.sina_history", autospec=True, side_effect=response) as fallback, patch(
                "market_etf_history.REQUEST_DELAY", 0):
            short = monitor.dashboard_data(self.path, day)
            self.assertEqual((short["assessment"]["reason"], short["assessment"]["baselineDays"]),
                             ("short_baseline", 1))
            queued = manager.request(self.path, short)
            self.assertEqual((queued["status"], queued["total"]), ("queued", 19))
            try:
                self.assertTrue(collecting.wait(5))
                self.assertEqual(manager.request(self.path, short)["status"], "loading")
            finally:
                release.set()
            deadline = monotonic() + 8
            while monotonic() < deadline:
                payload = monitor.dashboard_data(self.path, day)
                state = manager.request(self.path, payload)
                if state["status"] not in {"queued", "loading"}:
                    break
                wait.wait(.025)
            self.assertEqual(state["status"], "ready")
            self.assertEqual(payload["assessment"]["baselineDays"], 30)
            self.assertEqual(payload["assessment"]["action"]["kind"], "unclear")
            self.assertIsNotNone(payload["assessment"]["peak"]["multiple"])
            self.assertEqual(remote.call_count, 1)
            self.assertEqual(fallback.call_count, len(monitor.PRIMARY_CODES))
            self.assertIsNone(HistoryBackfill().request(self.path, payload))
        with closing(monitor.connect(self.path)) as db:
            self.assertEqual(tuple(db.execute("SELECT amount,source FROM bars WHERE day=? AND minute=580 AND code=?",
                                              (day, code)).fetchone()), (20_000_000, "existing"))

    def test_archive_pages_until_pool_has_thirty_comparable_sessions(self):
        selected = date(2026, 11, 19)
        # Page one has 30 prior dates but a gap in one fund leaves only 29 comparable.
        first = selected - timedelta(days=30)
        def page(client, fund, through, oldest):
            dates = ([selected - timedelta(days=i) for i in range(31)] if through == selected
                     else [first, first - timedelta(days=1)])
            return [(5, day.isoformat(), end, fund.code, 10_000_000, 4, "archive")
                    for day in dates for end in SESSION_ENDS
                    if not (day == first and fund.code == monitor.PRIMARY_CODES[0] and end == 580)]
        manager = HistoryBackfill()
        key = (self.path, selected)
        manager._tasks[key] = {}
        with patch("market_etf_history.dated_bars", side_effect=page) as remote, patch(
                "market_etf_history.REQUEST_DELAY", 0), patch("market_etf_history.eastmoney_history") as fallback:
            self.assertEqual(manager._download(*key, key), "ready")
            self.assertEqual([c.args[2] for c in remote.call_args_list],
                             [selected] * len(monitor.PRIMARY_CODES) + [first] * len(monitor.PRIMARY_CODES))
            fallback.assert_not_called()
        self.assertEqual(monitor.dashboard_data(self.path, selected.isoformat())["assessment"]["baselineDays"], 30)

    def test_archive_maps_fields_and_uses_selected_day_as_cursor(self):
        client = Mock()
        day = date(2026, 11, 19)
        stamp = datetime(2026, 11, 19, 9, 40, tzinfo=monitor.TZ)
        client.get.return_value.json.return_value = {"data": {
            "fields": ["turnover_value", "tick_at", "close_px"], "candle": {
                "159919.SZ": {"lines": [[405.75, stamp.timestamp(), 4.08],
                    [300, (stamp + timedelta(days=1)).timestamp(), 4.1]]}}}}
        rows = list(dated_bars(client, monitor.FUNDS["159919"], day, day))
        self.assertEqual(rows, [(5, day.isoformat(), 580, "159919", 406, 4.08, "wscn_5m")])
        params = client.get.call_args.kwargs["params"]
        self.assertEqual(params["timestamp"], int(stamp.replace(hour=15, minute=1).timestamp()))
        self.assertEqual(params["period_type"], 300)

    def test_eastmoney_dated_history_stops_at_selected_day(self):
        client = Mock()
        client.get.return_value.json.return_value = {"data": {"code": "510300", "klines": [
            "2026-11-26 14:55,4,4,4,4,100,40000",
            "2026-11-27 09:40,4,4,4,4,100,50000",
            "2026-11-30 09:40,4,4,4,4,100,60000",
        ]}}
        rows = list(monitor.eastmoney_history(client, monitor.FUNDS["510300"], date(2026, 12, 1),
                                              through=date(2026, 11, 27)))
        self.assertEqual(client.get.call_args.kwargs["params"]["end"], "20261127")
        self.assertEqual([(row[1], row[4]) for row in rows], [("2026-11-26", 40000), ("2026-11-27", 50000)])

    def test_sina_fallback_uses_reported_amount_and_filters_replay_dates(self):
        client = Mock()
        client.get.return_value.json.return_value = [
            {"day": stamp, "close": "4.08", "volume": "100", "amount": "405.75"}
            for stamp in ["2026-11-25 09:35:00", "2026-11-25 09:40:00",
                          "2026-11-26 09:40:00", "2026-11-27 09:40:00"]
        ]
        rows = list(sina_history(client, monitor.FUNDS["159919"], date(2026, 11, 27),
                                 through=date(2026, 11, 25)))
        self.assertEqual(client.get.call_args.kwargs["params"]["symbol"], "sz159919")
        self.assertEqual(rows, [(5, "2026-11-25", 580, "159919", 406, 4.08, "sina_5m")])

    def test_gap_and_counter_reset_do_not_create_turnover(self):
        day = "2026-11-27"
        code = "510300"
        with closing(monitor.connect(self.path)) as db, db:
            db.executemany("INSERT INTO samples VALUES (?,?,?,?,?,?)", [
                (day, 580, code, 580 * 60 - 3, 1_000, 4.1),
                (day, 581, code, 581 * 60 - 3, 1_300, 4.2),
                (day, 583, code, 583 * 60 - 3, 9_000, 4.3),
                (day, 584, code, 584 * 60 - 3, 140, 4.4),
                (day, 585, code, 585 * 60 - 30, 160, 4.4),
            ])
            for minute in range(581, 586):
                monitor.finalize_minute(db, day, minute)
            self.assertEqual(
                [tuple(r) for r in db.execute("SELECT minute,amount FROM bars")], [(581, 300)]
            )
            self.assertEqual(monitor.window_history(db, day, 585, 1), {})
            self.assertEqual(monitor.session_start(691), None)
            self.assertEqual(monitor.session_start(898), None)

    def test_group_uses_matching_cohort_and_deduplicates(self):
        codes = ("510300", "510310")
        day = "2026-11-27"
        start = date(2026, 10, 1)
        with closing(monitor.connect(self.path)) as db, db:
            for n in range(50):
                past = start + timedelta(days=n)
                if past.weekday() < 5:
                    db.executemany("INSERT INTO bars VALUES (5,?,?,?,?,?,?)",
                                   [(past.isoformat(), end, c, 10_000_000, 4.2, "test")
                                    for end in (600, 605, 620) for c in codes])
            for end in (600, 605, 620):
                db.executemany("INSERT INTO bars VALUES (1,?,?,?,?,?,?)", [
                    (day, minute, c, 5_000_000, 4.3, "test")
                    for minute in range(end - 4, end + 1) for c in codes
                ])
            for end in (600, 600, 601, 605, 620):
                stats, history = monitor.score_windows(db, day, end)
                monitor.record_events(db, day, end, stats, history)
            results = [tuple(row) for row in db.execute(
                "SELECT kind,first,last,amount FROM events ORDER BY first")]
            self.assertEqual(results, [("group", 600, 605, 50_000_000), ("group", 620, 620, 50_000_000)])
            stats, _ = monitor.score_windows(db, day, 595)
            self.assertFalse(stats[codes[0]]["trigger"])

    def test_fewer_than_thirty_days_and_missing_replay(self):
        stats = monitor.dashboard_data(self.path)
        self.assertEqual(len(stats["funds"]), 25)
        self.assertEqual(sum(f["role"] == "main" for f in stats["funds"]), 19)
        self.assertEqual(monitor.replay_data(self.path, "2026-11-27", "510300")["points"], [])
        with self.assertRaises(ValueError):
            monitor.replay_data(self.path, "2026-11-27", "999999")

    def test_missing_current_minute_uses_complete_aligned_turnover_window(self):
        code = "510300"
        trade_day = date(2026, 11, 27)
        with closing(monitor.connect(self.path)) as db, db:
            history = [(trade_day - timedelta(days=i)).isoformat() for i in range(1, 32)]
            db.executemany("INSERT INTO bars VALUES (1,?,?,?,?,?,?)", [
                (day, minute, code, 100, 4, "test") for day in history for minute in range(582, 587)
            ] + [(trade_day.isoformat(), minute, code, 300, 4, "test") for minute in range(581, 586)])
            db.executemany("INSERT INTO bars VALUES (5,?,585,?,500,4,'test')", [(day, code) for day in history])
            stats, _ = monitor.score_windows(db, trade_day.isoformat(), 586)
        self.assertEqual((stats[code]["basis"], stats[code]["clock"], stats[code]["multiple"]), (5, "09:45", 3))

    def test_uses_unrounded_cumulative_quote_amount(self):
        fields = [""] * 38
        fields[2], fields[3], fields[30] = "510300", "4.123", "20261127134518"
        fields[6], fields[7], fields[8] = "500", "300", "190"
        fields[32], fields[35], fields[37] = "2", "4.123/500/1723456", "172"
        body = ('v_sh510300="' + "~".join(fields) + '";').encode()
        stamp = datetime(2026, 11, 27, 13, 45, 20, tzinfo=monitor.TZ)
        quote, = monitor.parse_quotes(body, stamp)
        self.assertEqual(quote.amount, 1_723_456)
        self.assertEqual(quote.code, "510300")
        self.assertEqual(quote.net_buy_estimate, round(1_723_456 * 110 / 500))

    def test_historical_activity_detects_the_pulse_with_or_without_market_context(self):
        trade_day = date(2026, 11, 27)
        day = trade_day.isoformat()
        codes = monitor.PRIMARY_CODES
        now = datetime(2026, 11, 30, 14, tzinfo=monitor.TZ)
        with closing(monitor.connect(self.path)) as db, db:
            db.executemany("INSERT INTO bars VALUES (5,?,?,?,?,?,?)", [
                ((trade_day + timedelta(days=offset)).isoformat(), end, code,
                 {-31: 100_000_000, -30: 40_000_000}.get(offset, 10_000_000), 4, "test")
                for offset in (*range(-31, 0), 0, 1) for end in SESSION_ENDS
                for code in codes
            ])
            db.execute("UPDATE bars SET amount=999999999 WHERE day>?", (day,))
            db.executemany("UPDATE bars SET amount=70000000,price=4.2 WHERE day=? AND minute=790 AND code=?",
                           [(day, code) for code in monitor.PRIMARY_CODES])
            db.executemany("INSERT INTO samples VALUES (?,900,?,54000,600000000,4.2)",
                           [(day, code) for code in monitor.PRIMARY_CODES])
            result = monitor.daily_assessment(db, day, 897, now)
            self.assertEqual((result["rating"], result["baselineDays"]), ("unclear", 31))
            self.assertEqual(result["action"]["price"]["upWindows"], 1)
            self.assertEqual((result["direction"]["reason"], result["quoteBasis"]), ("no_direction", "close"))
            self.assertEqual((result["peak"]["end"], result["peak"]["groups"], len(result["peak"]["codes"])), (790, 7, 19))
            self.assertEqual(result["peak"]["multiple"], 7.0)
            self.assertEqual(result["volumeWindows"], {"count": 1, "total": 46, "threshold": 2})
            self.assertEqual(result["sustainedPeriods"], [])
            self.assertEqual(result["cumulative"], {"multiple": 1.03, "baseline": 9_614_000_000,
                             "baselineDays": 30})
            self.assertEqual(result["turnover"], 19 * 600_000_000)

            market_times = sorted(set(SESSION_ENDS) | {575, 780})
            market = {"turnover": {day: {minute: i + 1 for i, minute in enumerate(market_times)}},
                      "indexPrices": {785: 3960, 790: 3970}, "previousClose": 4000}
            market["turnover"].update({
                (trade_day - timedelta(days=i)).isoformat(): {minute: 2 * (j + 1) for j, minute in enumerate(market_times)}
                for i in range(1, 32)
            })
            adjusted = monitor.daily_assessment(db, day, 897, now, market=market)
            self.assertEqual(adjusted["rating"], "unclear")
            self.assertEqual((adjusted["supportWindow"]["end"], adjusted["supportWindow"]["index"]["before"]), (790, -1.0))
            self.assertEqual(adjusted["supportWindow"]["index"]["marketMultiple"], .5)
            self.assertEqual(adjusted["peak"]["multiple"], result["peak"]["multiple"])
            self.assertEqual(adjusted["cumulative"], result["cumulative"])

            db.executemany("UPDATE bars SET price=3.8 WHERE day=? AND minute=790 AND code=?",
                           [(day, code) for code in monitor.PRIMARY_CODES])
            down = monitor.daily_assessment(db, day, 897, now)
            self.assertEqual((down["rating"], down["action"]["price"]["downWindows"]), ("unclear", 1))

            db.execute("UPDATE bars SET amount=30000000 WHERE day=? AND minute=880", (day,))
            db.execute("UPDATE bars SET price=4.2 WHERE day=? AND minute=895", (day,))
            late = monitor.daily_assessment(db, day, 897, now)
            self.assertEqual((late["tail"]["multiple"], late["tail"]["peakEnd"], late["tail"]["rebounds"]), (1.4, 880, True))
            db.execute("UPDATE bars SET amount=20000000 WHERE day=? AND minute=875", (day,))
            threshold = monitor.daily_assessment(db, day, 897, now)
            self.assertEqual(threshold["volumeWindows"]["count"], 3)
            self.assertEqual([(p["start"], p["end"]) for p in threshold["sustainedPeriods"]], [(870, 880)])

            db.execute("DELETE FROM bars WHERE day<?", (day,))
            result = monitor.daily_assessment(db, day, 897, now)
            self.assertEqual((result["rating"], result["reason"], result["baselineDays"]), ("unknown", "short_baseline", 0))

    def test_sustained_volume_with_a_consistent_price_direction_sets_the_verdict(self):
        trade_day = date(2026, 11, 27)
        day = trade_day.isoformat()
        now = datetime(2026, 11, 30, 14, tzinfo=monitor.TZ)
        with closing(monitor.connect(self.path)) as db, db:
            db.executemany("INSERT INTO bars VALUES (5,?,?,?,10000000,4,'test')", [
                ((trade_day - timedelta(days=offset)).isoformat(), end, code)
                for offset in range(31) for end in SESSION_ENDS for code in monitor.PRIMARY_CODES
            ])
            self.assertEqual(monitor.daily_assessment(db, day, 897, now)["intervention"]["level"], "none")
            db.execute("UPDATE bars SET amount=120000000 WHERE day=? AND minute=895 AND code='510300'", (day,))
            isolated = monitor.daily_assessment(db, day, 897, now)
            self.assertEqual(isolated["volumeWindows"]["count"], 0)
            self.assertEqual(isolated["rating"], "unclear")
            self.assertEqual((isolated["intervention"]["level"], isolated["intervention"]["code"]), ("clear", "510300"))
            db.execute("UPDATE bars SET amount=10000000 WHERE day=? AND minute=895 AND code='510300'", (day,))
            db.executemany("UPDATE bars SET amount=40000000,price=? WHERE day=? AND minute=?",
                           [(4.1, day, 785), (4.2, day, 790), (4.3, day, 795)])
            buy = monitor.daily_assessment(db, day, 897, now)
            self.assertEqual((buy["rating"], buy["volumeEvidence"]["level"]), ("strong_buy", "strong"))
            self.assertEqual(buy["action"]["price"]["upWindows"], 3)
            self.assertEqual(buy["volumeEvidence"]["averageBreadth"], 19)
            self.assertEqual(buy["volumeEvidence"]["longestMinutes"], 15)

            db.executemany("UPDATE bars SET price=? WHERE day=? AND minute=?",
                           [(3.9, day, 785), (3.8, day, 790), (3.7, day, 795)])
            sell = monitor.daily_assessment(db, day, 897, now)
            self.assertEqual((sell["rating"], sell["action"]["price"]["downWindows"]), ("sell", 3))

    def test_flow_conflicts_and_low_amplitude_sell_confirmation(self):
        buyer = {"side": "up", "strongUp": True}
        ambiguous = {"side": "unclear", "strongUp": False}
        negative = {"netRatioLow": -10, "netRatioHigh": -2}
        crosses_zero = {"netRatioLow": -10, "netRatioHigh": 2}
        strong, ordinary = {"level": "strong"}, {"level": "ordinary"}
        conflict = action_signal(strong, buyer, negative)
        self.assertEqual((conflict["kind"], conflict["basis"]), ("unclear", "conflict"))
        self.assertEqual(action_signal(strong, buyer, crosses_zero)["kind"], "strong_buy")
        quiet = action_signal(ordinary, ambiguous, quiet_flow=negative)
        self.assertEqual((quiet["kind"], quiet["basis"]), ("sell", "quiet_flow"))
        self.assertEqual(action_signal(ordinary, ambiguous, quiet_flow=crosses_zero)["kind"], "unclear")
        self.assertEqual(action_signal(ordinary, buyer, quiet_flow=negative)["kind"], "unclear")

    def test_peer_median_excludes_the_session_under_test(self):
        for values in ([5, 2], [3, 5, 1], [2, 10, 6, 3], [4, 1, 4, 30, 12]):
            expected = [median(values[:i] + values[i + 1:]) for i in range(len(values))]
            self.assertEqual(peer_medians(values), expected)

    def test_minute_synchrony_detects_an_earlier_or_later_pulse_outside_the_main_window(self):
        trade_day = date(2026, 11, 27)
        day = trade_day.isoformat()
        history = [(trade_day - timedelta(days=i)).isoformat() for i in range(1, 4)]
        codes = monitor.PRIMARY_CODES
        with closing(monitor.connect(self.path)) as db, db:
            db.executemany("INSERT INTO bars VALUES (1,?,?,?,?,?,?)", [
                (stamp, minute, code, 2_000_000, 4, "test")
                for stamp in (*history, day) for minute in (789, 790, 848) for code in codes
            ])
            db.executemany("UPDATE bars SET amount=8000000 WHERE day=? AND minute=848 AND code=?",
                           [(day, code) for code in codes[:4]])
            main_window = monitor.minute_evidence(db, day, 790, 790, history)
            self.assertEqual(len(main_window["minuteSync"]["codes"]), 0)
            observed = monitor.minute_evidence(db, day, 850, 790, history)
            beat = observed["minuteSync"]
            self.assertEqual(observed["minutePeak"]["minute"], 790)
            self.assertEqual((beat["minute"], beat["baselineDays"], beat["coverage"]), (848, 3, 19))
            self.assertEqual(set(beat["codes"]), set(codes[:4]))

    def test_sustained_periods_split_at_lunch_and_at_low_or_missing_windows(self):
        code = "510300"
        windows = [{"end": end, "amount": 25, "multiple": strength, "codes": [code]}
                   for end, strength in ((685, 2.5), (690, 2.5), (785, 2.5), (790, 2.5),
                                         (795, 1.5), (800, 2.5), (810, 2.5), (815, 2.5))]
        current = {code: {window["end"]: window["amount"] for window in windows}}
        sessions = {
            str(index): {code: {end: values.get(end, 10) for end in current[code]}}
            for index, values in enumerate(({685: 5, 690: 20}, {}, {685: 20, 690: 5}))
        }
        periods = sustained_periods(windows, sessions, current, [code])
        self.assertEqual([(row["start"], row["end"]) for row in periods], [(680, 690), (780, 790), (805, 815)])
        self.assertEqual((periods[0]["amount"], periods[0]["multiple"], periods[0]["peakMultiple"]),
                         (50, 2, 2.5))

    def test_clear_events_include_each_synchronized_run_and_the_tail_spike(self):
        windows = [{"end": end, "amount": 100, "multiple": multiple, "fundCount": 4,
                    "groups": groups, "codes": ["159915"]}
                   for end, multiple, groups in ((660, 2.3, 2), (665, 3.6, 5), (670, 2.1, 1),
                                                 (680, 2.2, 2), (685, 2.1, 2), (795, 2.4, 2))]
        spike = {"end": 880, "code": "512100", "amount": 380_000_000, "excess": 320_000_000, "multiple": 6.33}
        result = intervention_signal(windows, [spike], "ordinary")
        self.assertEqual((result["basis"], result["end"]), ("tail_spike", 880))
        self.assertEqual([(event["basis"], event["start"], event["end"], event["code"]) for event in result["events"]],
                         [("tail_spike", 875, 880, "512100"), ("synchronized", 655, 665, "159915"),
                          ("synchronized", 675, 685, "159915")])
        self.assertEqual((result["events"][1]["amount"], result["events"][1]["multiple"]), (200, 3.6))
        synchronized = intervention_signal(windows, [], "ordinary")
        self.assertEqual((synchronized["end"], synchronized["minutes"]), (685, 10))

    def test_direction_snapshot_keeps_freshness_and_turnover_coverage_checks(self):
        day = "2026-11-27"
        stamp = datetime(2026, 11, 27, 9, 45, tzinfo=monitor.TZ)
        codes = monitor.PRIMARY_CODES
        with closing(monitor.connect(self.path)) as db, db:
            opened = stamp - timedelta(minutes=15)
            monitor.save_quotes(db, [monitor.Quote(code, opened, 4, 0, 1000, 200, 100, 60, 40) for code in codes], day)
            quotes = [monitor.Quote(code, stamp, 4, 0, 4_000_000, 800_000, 1100, 660, 440) for code in codes]
            monitor.save_quotes(db, quotes, day)
            result = monitor.direction_snapshot(db, day, 585, stamp)
            self.assertEqual(result["netBuyEstimate"], 15_200_000)
            self.assertEqual((result["recent"]["from"], result["recent"]["through"], result["recent"]["netRatio"]),
                             ("09:30", "09:45", 20.0))
            self.assertEqual(monitor.direction_snapshot(db, day, 585, stamp + timedelta(minutes=2))["reason"], "stale")
            db.execute("UPDATE daily_direction SET net_buy_estimate=NULL WHERE code IN ('510300','510310','510330','159919')")
            incomplete = monitor.direction_snapshot(db, day, 585, stamp)
            self.assertEqual(incomplete["reason"], "limited_coverage")
            self.assertNotIn("netBuyEstimate", incomplete)

    def test_retired_etf_cache_does_not_count_towards_the_dates_or_historical_limit(self):
        day = "2026-11-27"
        records = [("2026-11-24", "510300", 100), (day, "510300", 150),
                   ("2026-11-26", "588000", 1000), ("2026-11-30", "588000", 1000)]
        with closing(monitor.connect(self.path)) as db, db:
            db.executemany("INSERT INTO bars VALUES (5,?,?,?,?,?,?)", [
                (stamp, minute, code, amount, 4, "test")
                for stamp, code, amount in records for minute in (580, 585)
            ])
            profiles = monitor.TurnoverProfiles(db, day, 585, monitor.FUNDS, minimum=1, limit=1)
        self.assertEqual(profiles.measure(["510300"])["multiple"], 1.5)
        dashboard = monitor.dashboard_data(self.path)
        self.assertEqual(dashboard["day"], day)
        self.assertEqual(dashboard["days"], [day, "2026-11-24"])
        self.assertNotIn("588000", [fund["code"] for fund in dashboard["funds"]])

    def test_recent_direction_rejects_counter_resets_and_lunch_boundary(self):
        day = "2026-11-27"
        end = datetime(2026, 11, 27, 9, 45, tzinfo=monitor.TZ)
        codes = monitor.PRIMARY_CODES
        with closing(monitor.connect(self.path)) as db, db:
            monitor.save_quotes(db, [monitor.Quote(code, end - timedelta(minutes=15), 4, 0, 1_000, 200, 100, 60, 40)
                                     for code in codes], day)
            monitor.save_quotes(db, [monitor.Quote(code, end, 4, 0, 50_000, 100, 60, 40, 20) for code in codes], day)
            self.assertIsNone(monitor.recent_direction(db, day, 585, set(codes)))
            self.assertIsNone(monitor.recent_direction(db, day, 790, set(codes)))

    def test_recent_direction_counts_disagreements_as_uncertainty(self):
        day = "2026-11-27"
        end = datetime(2026, 11, 27, 9, 45, tzinfo=monitor.TZ)
        codes = monitor.PRIMARY_CODES
        with closing(monitor.connect(self.path)) as db, db:
            monitor.save_quotes(db, [monitor.Quote(code, end - timedelta(minutes=15), 4, 0, 1_000, 0, 100, 50, 50)
                                     for code in codes], day)
            monitor.save_quotes(db, [monitor.Quote(code, end, 4, 0, 51_000, 0, 200, 95, 85)
                                     for code in codes], day)
            result = monitor.recent_direction(db, day, 585, set(codes))
        self.assertEqual((result["netRatioLow"], result["netRatio"], result["netRatioHigh"]), (-10, 0, 30))

    def test_verified_closes_keep_asynchronous_quotes_in_the_same_cohort(self):
        day = "2026-11-27"
        stamp = datetime(2026, 11, 27, 15, 1, tzinfo=monitor.TZ)
        codes = monitor.PRIMARY_CODES
        with closing(monitor.connect(self.path)) as db, db:
            db.executemany("INSERT INTO samples VALUES (?,900,?,54000,4000000,4)", [(day, code) for code in codes])
            # Different provider stamps can still represent the identical 15:00 close.
            quotes = [monitor.Quote(code, stamp + timedelta(seconds=(index % 3) * 60),
                                    4, 0, 4_000_000, 800_000) for index, code in enumerate(codes)]
            monitor.save_quotes(db, quotes, day)
            now = stamp + timedelta(minutes=5)
            first = monitor.direction_snapshot(db, day, None, now)
            self.assertEqual((first["coverage"], first["quoteBasis"]), (19, "close"))
            self.assertIn("T15:00:", first["asOf"])
            # An after-hours amount cannot replace the known close in the direction table.
            monitor.save_quotes(db, [monitor.Quote(codes[0], now, 4, 0, 4_010_000, None)], day)
            self.assertEqual(monitor.direction_snapshot(db, day, None, now)["netBuyEstimate"], first["netBuyEstimate"])
            # Quote and close prices must agree when the saved quote is available.
            db.execute("UPDATE quotes SET price=4.01 WHERE code=?", (codes[1],))
            self.assertEqual(monitor.direction_snapshot(db, day, None, now)["coverage"], 18)
            db.execute("DELETE FROM samples WHERE minute=900")
            pending = monitor.direction_snapshot(db, day, None, now)
            self.assertEqual(pending["reason"], "closing_pending")

    def test_lunch_joins_asynchronous_morning_closes_and_keeps_the_half_day_timestamp(self):
        day = "2026-11-27"
        boundary = datetime(2026, 11, 27, 11, 30, tzinfo=monitor.TZ)
        with closing(monitor.connect(self.path)) as db, db:
            quotes = [monitor.Quote(code, boundary + timedelta(seconds=0 if i < 7 else 51), 4, 0, 1_000_000, 80_000)
                      for i, code in enumerate(monitor.PRIMARY_CODES)]
            monitor.save_quotes(db, quotes, day)
            now = boundary + timedelta(minutes=20)
            result = monitor.direction_snapshot(db, day, 690, now)
            self.assertEqual((result["quoteBasis"], result["asOf"], result["coverage"]),
                             ("morning_close", "2026-11-27T11:30:00+08:00", 19))
            self.assertEqual(result["turnover"], 19_000_000)
            self.assertEqual(result["netRatio"], 8.0)

            late = quotes[-1]
            monitor.save_quotes(db, [monitor.Quote(late.code, boundary + timedelta(minutes=90), 4, 0, 3_000_000, 80_000)], day)
            result = monitor.direction_snapshot(db, day, 690, now)
            self.assertEqual((result["coverage"], result["turnover"]), (18, 18_000_000))

    def test_tencent_close_bar_uses_cumulative_amount_at_1500(self):
        client = Mock()
        client.get.return_value.json.return_value = {"data": {"sh510300": {"data": [{
            "date": "20261127",
            "data": ["1456 4.0 1 100", "1457 4.0 2 200", "1458 4.0 3 210",
                     "1459 4.0 3 210", "1500 4.1 5 450", "1530 4.1 7 650"],
        }]}}}
        day = "2026-11-27"
        now = datetime(2026, 11, 27, 15, 31, tzinfo=monitor.TZ)
        closes = []
        bars = list(monitor.tencent_history(client, monitor.FUNDS["510300"], now, closes))
        self.assertEqual(closes, [(day, 900, "510300", 54000, 450, 4.1)])
        self.assertEqual(bars[-1], (1, day, 900, "510300", 250, 4.1, "tencent_close_auction"))
        self.assertEqual([bar[2] for bar in bars], [897, 900])
        self.assertIsNone(monitor.session_start(900))
        with closing(monitor.connect(self.path)) as db, db:
            db.executemany("INSERT INTO bars VALUES (?,?,?,?,?,?,?)", bars)
        replay = monitor.replay_data(self.path, day, "510300")
        self.assertTrue(replay["closeAuction"])
        self.assertEqual(replay["points"][-1], ["15:00", 250, 4.1])

    def test_official_shares_never_fill_missing_day_or_treat_jump_as_flow(self):
        with closing(monitor.connect(self.path)) as db, db:
            monitor_codes = ("510300", "159919")
            for day in ("2026-11-24", "2026-11-25", "2026-11-26"):
                db.execute("INSERT INTO bars VALUES (5,?,585,'510300',1000,4,'test')", (day,))
            db.executemany("INSERT INTO etf_share_disclosures VALUES (?,?,?,?)", [
                ("2026-11-24","510300",1000,"SSE"), ("2026-11-26","510300",1010,"SSE"),
                ("2026-11-25","159919",2000,"SZSE"), ("2026-11-26","159919",4000,"SZSE"),
            ])
            latest, series = monitor.shares.disclosure_view(db, "2026-11-26", monitor_codes)
            self.assertIsNone(latest["510300"]["change"])
            self.assertTrue(latest["159919"]["unusual"])
            self.assertIsNone(series[-1]["net"])
            self.assertEqual(monitor.shares.individual_shares("5,610,288.77"), 56_102_887_700)

    def test_share_summary_keeps_the_latest_disclosure(self):
        code = "510300"
        first = date(2026, 11, 6)
        days = [(first + timedelta(days=i)).isoformat() for i in range(15)]
        with closing(monitor.connect(self.path)) as db, db:
            db.executemany("INSERT INTO etf_share_disclosures VALUES (?,?,1000,'test')", [(day, code) for day in days])
            _, series = monitor.shares.disclosure_view(db, days[-1], [code])
        self.assertEqual([row["day"] for row in series], days[-12:])

    def test_recent_direction_does_not_make_a_historical_conclusion(self):
        stamp = datetime(2026, 11, 27, 14, 12, tzinfo=monitor.TZ)
        with closing(monitor.connect(self.path)) as db, db:
            monitor.save_quotes(db, [monitor.Quote("510300", stamp, 4, 0, 1_000_000, 700_000)], "2026-11-27")
            self.assertEqual(monitor.direction_snapshot(db, "2026-11-26", None, stamp)["reason"], "no_direction")

    def test_historical_share_export_uses_individual_shares(self):
        book = Workbook()
        book.active.append(("日期", "基金代码", "基金简称", "基金规模(份)"))
        book.active.append(("2023-11-30", "159919", "沪深300ETF", "9461916676.00"))
        content = BytesIO()
        book.save(content)
        book.close()
        client = Mock()
        client.get.return_value.content = content.getvalue()

        rows = list(monitor.shares.fetch_szse_history(client, "159919", date(2023, 11, 29), date(2023, 11, 30)))

        self.assertEqual(rows, [("2023-11-30", "159919", 9_461_916_676, "SZSE")])

    def test_discovered_merge_waits_for_disclosure_and_upgrades_to_notice_precision(self):
        actions = monitor.share_actions
        html = """<title>测试基金(510300)</title><table><th>拆分折算比例</th>
            <tr><td>2026年</td><td>2026-11-20</td><td>份额折算</td><td>1:0.4998</td></tr></table>"""
        table = Mock(content=html.encode())
        notice = Mock()
        notice.json.return_value = {"Data": [{"FUNDCODE": "510300", "PUBLISHDATEDesc": "2026-11-23",
            "TITLE": "测试基金基金份额合并结果的公告", "ID": "AN202611230001"}]}
        detail = Mock()
        detail.json.return_value = {"data": {"art_code": "AN202611230001",
            "notice_content": "基金份额合并比例为 0.49977589。份额合并日为2026年11月20日。"}}
        with closing(monitor.connect(self.path)) as db, patch.object(actions.requests, "Session") as session:
            client = session.return_value.__enter__.return_value
            client.get.side_effect = [table, notice, requests.Timeout(), table, notice, detail, table]
            args = db, ["510300"], "2023-12-01", "2026-11-23", ()
            db.execute("INSERT INTO etf_share_disclosures VALUES ('2026-11-19','510300',100000000,'SSE')")
            self.assertFalse(actions.refresh(*args))
            self.assertFalse(actions.effective_actions(db, ["510300"], "2026-11-23", ()))
            db.execute("INSERT INTO etf_share_disclosures VALUES ('2026-11-20','510300',50000000,'SSE')")
            self.assertTrue(actions.effective_actions(db, ["510300"], "2026-11-23", ())[0]["provisional"])
            self.assertTrue(actions.refresh(*args))
            self.assertTrue(actions.refresh(*args))
            saved = actions.effective_actions(db, ["510300"], "2026-11-23", ())
            self.assertEqual(len(saved), 1)
            self.assertFalse(saved[0]["provisional"])
            self.assertEqual(saved[0]["ratio"], "0.49977589")
            rows = monitor.evidence.daily_history(db, date(2026, 11, 23), ["510300"])
            self.assertEqual(rows[-1]["adjusted"]["net"], 22411)
            self.assertEqual(rows[0]["total"], 100000000)

    def test_notice_requires_matching_effective_date_and_rounded_ratio(self):
        from decimal import Decimal
        parse = monitor.share_actions.notice_ratio
        text = "本基金本次基金份额拆分比例为1：2.5。份额拆分日（2024年11月29日）"
        self.assertEqual(parse(text, "2024-11-29", Decimal("2.5000")), Decimal("2.5"))
        self.assertIsNone(parse(text, "2024-11-28", Decimal("2.5000")))
        self.assertIsNone(parse(text, "2024-11-29", Decimal("2.0000")))

    def test_forward_adjustment_uses_exact_merge_ratio_and_preserves_disclosures(self):
        with closing(monitor.connect(self.path)) as db, db:
            db.executemany("INSERT INTO etf_share_disclosures VALUES (?,'510310',?,'SSE')", [
                ("2024-09-19", 121864307400), ("2024-09-20", 62347244000),
                ("2024-09-23", 62403944000),
            ])
            rows = monitor.evidence.daily_history(db, date(2024, 9, 23), ["510310"])
            before = monitor.evidence.daily_history(db, date(2024, 9, 19), ["510310"])
        self.assertEqual(before[-1]["adjusted"]["total"], 121864307400)
        self.assertEqual(rows[0]["total"], 121864307400)
        self.assertEqual(rows[0]["adjusted"]["total"], 60904842690)
        self.assertEqual(rows[1]["flagged"], ["510310"])
        self.assertIsNone(rows[1]["net"])
        self.assertEqual(rows[1]["adjusted"]["net"], 1442401310)
        self.assertEqual(rows[2]["adjusted"]["net"], 56700000)

    def test_adjust_each_fund_before_summing_and_keep_unexplained_jumps(self):
        with closing(monitor.connect(self.path)) as db, db:
            db.executemany("INSERT INTO etf_share_disclosures VALUES (?,?,?,'test')", [
                ("2024-11-28", "159922", 100), ("2024-11-29", "159922", 255),
                ("2024-11-28", "159977", 200), ("2024-11-29", "159977", 205),
                ("2025-09-12", "159922", 510), ("2025-09-12", "159977", 410),
            ])
            rows = monitor.evidence.daily_history(db, date(2025, 9, 12), ["159922", "159977"])
        self.assertEqual([r["adjusted"]["total"] for r in rows], [650, 665, 920])
        self.assertEqual(rows[1]["adjusted"]["net"], 15)
        self.assertEqual(rows[2]["adjusted"]["flagged"], ["159922"])
        self.assertIsNone(rows[2]["adjusted"]["net"])

    def test_benchmark_trading_day_without_disclosures_prevents_multiday_change(self):
        first, missing, last = "2026-11-25", "2026-11-26", "2026-11-27"
        with closing(monitor.connect(self.path)) as db, db:
            db.executemany("INSERT INTO etf_share_disclosures VALUES (?,'510300',?,'test')", [(first, 100), (last, 110)])
            db.executemany("INSERT INTO etf_benchmark_closes VALUES ('sh000300',?,4000)", [(day,) for day in (first, missing, last)])
            rows = monitor.evidence.daily_history(db, date.fromisoformat(last), ["510300"])

        self.assertEqual([row["day"] for row in rows], [first, missing, last])
        self.assertEqual([row["total"] for row in rows], [100, None, 110])
        self.assertIsNone(rows[-1]["net"])
        self.assertIsNone(rows[-1]["adjusted"]["net"])


if __name__ == "__main__":
    unittest.main()
