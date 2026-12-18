"""CNN原始评级、交易日期与数据源回退的回归检查。"""
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import requests

import market_cnn_fear_greed as cnn


class CNNMarketTests(unittest.TestCase):
    def test_newer_cnn_mirror_corrects_tail_and_keeps_older_precision(self):
        old = Mock(text="Date,Fear Greed,Rating\n2026-12-15,24.028571428,extreme fear\n"
                        "2026-12-16,22.57,extreme fear\n")
        new = Mock(text="date,timestamp,value,classification\n2026-12-15,0,24.028571,extreme fear\n"
                        "2026-12-16,0,28.2,fear\n2026-12-17,0,32.028571,fear\n2026-12-18,0,40,fear\n")
        with patch.object(cnn.requests, "get", side_effect=[requests.HTTPError(), old, new]):
            rows, notice = cnn.fetch_cnn("2026-12-17")
        self.assertEqual([r["score"] for r in rows], [24.028571428, 28.2, 32.028571])
        self.assertEqual(rows[-1]["rating"], "fear")
        self.assertIn("edwardchin811227", notice)

    def test_stale_mirror_does_not_undo_latest_revision(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "cache.json"
            rows = [dict(date="2026-12-16", score=28.2, rating="fear", source="fng"),
                    dict(date="2026-12-17", score=32.028571, rating="fear", source="fng")]
            path.write_text(json.dumps({"version": 1, "cnn": {"rows": rows}}))
            stale = [dict(rows[0], score=22.57, rating="extreme fear", source="mirror")]
            with patch.object(cnn, "fetch_cnn", return_value=(stale, "")), \
                 patch.object(cnn, "fetch_sp500", return_value=[]):
                data = cnn.load_cnn_market_data(path, now=datetime(2026, 12, 18, tzinfo=timezone.utc))
            self.assertEqual(data["fg"], [28.2, 32.028571])

    def test_delayed_mirror_displays_real_date_and_retries_only_cnn(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "cache.json"
            stamp = "2026-12-18T00:00:00+00:00"
            rows = [dict(date=f"2026-12-{day}", score=22.5714, rating="extreme fear", source="mirror")
                    for day in (15, 16)]
            prices = [dict(date=f"2026-12-{day}", close=7000) for day in (15, 16, 17)]
            path.write_text(json.dumps({"version": 1, "cnn": {"rows": rows, "attempted_at": stamp},
                                        "sp500": {"rows": prices, "attempted_at": stamp}}))
            with patch.object(cnn, "fetch_cnn", return_value=(rows, "")) as fetch, \
                 patch.object(cnn, "fetch_sp500") as price:
                data = cnn.load_cnn_market_data(path, now=datetime(2026, 12, 18, 0, 9, tzinfo=timezone.utc))
                fetch.assert_not_called()
                panel = cnn.render_cnn_panel(data)
                self.assertIn("22.57</strong>", panel)
                self.assertIn("2026-12-16 美东", panel)
                self.assertIn("待更新至 12-17", panel)
                cnn.load_cnn_market_data(path, now=datetime(2026, 12, 18, 0, 10, tzinfo=timezone.utc))
                fetch.assert_called_once_with("2026-12-17")
                price.assert_not_called()

    def test_original_rating_survives_display_rounding_and_duplicate_dates(self):
        rows = [dict(date="2026-12-07", score=44.9999, rating="fear", source="cnn"),
                dict(date="2026-12-08", score=55.0, rating="neutral", source="cnn"),
                dict(date="2026-12-08", score=55.0001, rating="greed", source="cnn"),
                dict(date="2026-12-09", score=90, rating="extreme greed", source="cnn")]
        actual = cnn.normalize_cnn_rows(rows, "2026-12-08")
        self.assertEqual(len(actual), 2)
        self.assertEqual(actual[0]["score"], 44.9999)
        self.assertEqual(actual[0]["rating"], "fear")
        self.assertEqual(actual[1]["rating"], "greed")

    def test_invalid_original_rating_and_score_are_rejected(self):
        for score, rating in ((float("nan"), "fear"), (101, "greed"), (50, "unknown")):
            with self.subTest(score=score, rating=rating), self.assertRaises(ValueError):
                cnn.normalize_cnn_rows([dict(date="2026-12-08", score=score,
                                             rating=rating, source="cnn")], "2026-12-08")

    def test_official_utc_date_bucket_keeps_its_calendar_date(self):
        stamp = int(datetime(2026, 12, 8, tzinfo=timezone.utc).timestamp() * 1000)
        response = Mock()
        response.json.return_value = {"fear_and_greed_historical": {"data": [
            {"x": stamp, "y": 44.999, "rating": "fear"}]}}
        with patch.object(cnn.requests, "get", return_value=response):
            rows, notice = cnn.fetch_cnn("2026-12-08")
        self.assertEqual(rows[0]["date"], "2026-12-08")
        self.assertEqual(rows[0]["source"], "cnn")
        self.assertEqual(notice, "")

    def test_official_refusal_uses_mirror_original_rating(self):
        mirror = Mock(text="Date,Fear Greed,Rating\n2026-12-08,44.9999,fear\n")
        with patch.object(cnn.requests, "get", side_effect=[requests.HTTPError("418"), mirror]):
            rows, notice = cnn.fetch_cnn("2026-12-08")
        self.assertEqual(rows[0]["rating"], "fear")
        self.assertEqual(rows[0]["source"], "mirror")
        self.assertIn("镜像", notice)

    def test_us_close_cutoff_observes_daylight_saving(self):
        for instant, expected in (("2026-12-08T20:59:00+00:00", "2026-12-07"),
                                  ("2026-12-08T21:00:00+00:00", "2026-12-08"),
                                  ("2026-07-08T19:59:00+00:00", "2026-07-07"),
                                  ("2026-07-08T20:00:00+00:00", "2026-07-08")):
            self.assertEqual(cnn.completed_day(datetime.fromisoformat(instant)), expected)

    def test_yahoo_null_close_keeps_trading_day_and_excludes_intraday(self):
        stamps = [int(datetime(2026, 12, day, 14, 30, tzinfo=timezone.utc).timestamp())
                  for day in (7, 8, 9)]
        response = Mock()
        response.json.return_value = {"chart": {"result": [{"timestamp": stamps,
            "indicators": {"quote": [{"close": [7200, None, 7300]}]}}]}}
        with patch.object(cnn.requests, "get", return_value=response):
            rows = cnn.fetch_sp500("2026-12-08")
        self.assertEqual(rows, [dict(date="2026-12-07", close=7200),
                                dict(date="2026-12-08", close=None)])
        snapshot = {"sp500": {"rows": rows}, "cnn": {"rows": [
            dict(date="2026-12-08", score=30, rating="fear", source="cnn")]}}
        payload = cnn.market_payload(snapshot, "2026-12-08")
        self.assertEqual(payload["dates"], ["2026-12-08"])
        self.assertEqual(payload["sp500"], [None])

    def test_price_alignment_filters_holidays_and_leaves_delayed_price_empty(self):
        snapshot = {"cnn": {"rows": [dict(date=d, score=44.9999, rating="fear", source="mirror")
                                      for d in ("2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30")]},
                    "sp500": {"rows": [dict(date="2026-11-25", close=7000),
                                         dict(date="2026-11-27", close=7100)]}}
        actual = cnn.market_payload(snapshot, "2026-11-30")
        self.assertEqual(actual["dates"], ["2026-11-25", "2026-11-27", "2026-11-30"])
        self.assertEqual(actual["sp500"], [7000, 7100, None])
        self.assertEqual(actual["ratings"], ["恐慌"] * 3)
        panel = cnn.render_cnn_panel(actual)
        self.assertIn('data-cnn-boundary="45"', panel)
        self.assertIn("公开镜像", panel)

    def test_one_source_failure_preserves_cache_and_allows_other_source_refresh(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "cache.json"
            old = {"version": 1, "cnn": {"rows": [dict(date="2026-12-07", score=25.1,
                    rating="fear", source="mirror")], "retrieved_at": "2026-12-08T00:00:00+00:00"}}
            path.write_text(json.dumps(old), encoding="utf-8")
            now = datetime(2026, 12, 9, 0, tzinfo=timezone.utc)
            with patch.object(cnn, "fetch_cnn", side_effect=requests.Timeout), \
                 patch.object(cnn, "fetch_sp500", return_value=[dict(date="2026-12-07", close=7250)]):
                actual = cnn.load_cnn_market_data(path, now=now)
            self.assertEqual(actual["fg"], [25.1])
            self.assertEqual(actual["sp500"], [7250])
            self.assertTrue(actual["cnn"]["failed"])
            self.assertEqual(actual["cnn"]["retrieved_at"], old["cnn"]["retrieved_at"])
            with patch.object(cnn, "fetch_cnn") as fetch:
                cached = cnn.load_cnn_market_data(path, now=now)
            fetch.assert_not_called()
            self.assertEqual(cached["fg"], [25.1])


if __name__ == "__main__":
    unittest.main()
