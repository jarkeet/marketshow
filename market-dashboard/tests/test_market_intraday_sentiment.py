"""盘前、首笔成交和行业字段缺失的回归检查。"""

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import pandas as pd

import market_intraday_sentiment as intraday
from market_sentiment_dashboard import build_daily_sentiment


class IntradaySnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.universe = directory / "universe.csv"
        self.universe.write_text("secid,code\nsh600000,600000\n", encoding="utf-8")
        self.cache = directory / "intraday.csv"
        self.turnover = directory / "turnover.csv"
        self.daily = directory / "daily.csv"
        self.kline = directory / "kline.csv"
        self.clock = self.enterContext(patch.object(intraday, "datetime", wraps=datetime))

    def test_preopen_status_does_not_add_an_intraday_score(self):
        today = pd.Timestamp.today().normalize()
        self.clock.now.return_value = today.to_pydatetime().replace(hour=9, minute=10)
        previous = today - pd.offsets.BDay()
        pd.DataFrame({"date": [previous], "amount_yi": [16000]}).to_csv(self.turnover, index=False)
        pd.DataFrame([{"date": previous, "sentiment_score": 90, "industry_heatmap_json": "{}"}]).to_csv(
            self.cache, index=False
        )

        with patch.object(intraday, "fetch_market_snapshot") as fetch:
            snapshot = intraday.build_intraday_snapshot(intraday_cache_file=self.cache)

        fetch.assert_not_called()
        self.assertEqual(snapshot.data_status.item(), intraday.WAITING_FOR_INTRADAY)
        self.assertEqual(snapshot.industry_heatmap_json.item(), "{}")
        self.assertNotIn("sentiment_score", snapshot)
        self.assertNotIn("amount_yi", snapshot)
        snapshot.to_csv(self.cache, index=False)
        dashboard = build_daily_sentiment(self.turnover, self.daily, self.cache)
        self.assertEqual(dashboard.date.tolist(), [previous])
        self.assertTrue(dashboard.attrs["waiting_for_intraday"])

    def test_zero_volume_and_previous_day_quotes_do_not_count_as_trades(self):
        self.clock.now.return_value = datetime(2026, 6, 1, 9, 31)
        quotes = pd.DataFrame([
            {"quote_time": "20260601093100", "volume_lot": 0, "amount_wan": 0},
            {"quote_time": "20260529150000", "volume_lot": 100, "amount_wan": 100},
        ])
        with patch.object(intraday, "fetch_market_snapshot", return_value=quotes), \
             patch.object(intraday, "fetch_same_time_turnover") as compare:
            snapshot = intraday.build_intraday_snapshot(self.universe, intraday_cache_file=self.cache)

        compare.assert_not_called()
        self.assertEqual(snapshot.data_status.item(), intraday.WAITING_FOR_INTRADAY)

    def test_live_trades_resume_intraday_calculation(self):
        self.clock.now.return_value = datetime(2026, 6, 1, 9, 31)
        dates = pd.bdate_range(end="2026-05-29", periods=25)
        pd.DataFrame({"date": dates, "amount_yi": 16000}).to_csv(self.turnover, index=False)
        pd.DataFrame({"date": dates, "net_advances": 0}).to_csv(self.daily, index=False)
        pd.DataFrame({"date": dates, "secid": "sh600000", "code": "600000", "close": 10, "high": 10}).to_csv(
            self.kline, index=False
        )
        quotes = pd.DataFrame([{
            "secid": "sh600000", "price": 11, "change_pct": 10, "high": 11,
            "volume_lot": 100, "amount_wan": 11, "limit_up_price": 11, "limit_down_price": 9,
            "outer_volume_lot": 70, "inner_volume_lot": 30, "quote_time": "20260601093100",
        }])
        with patch.multiple(
            intraday, fetch_market_snapshot=Mock(return_value=quotes),
            fetch_same_time_turnover=Mock(side_effect=RuntimeError("minute data unavailable")),
            fetch_dragon_tiger_top5=Mock(return_value={}), fetch_main_fund_flow=Mock(return_value=(0.0, "09:31")),
            fetch_index_snapshot=Mock(return_value=[]), fetch_industry_heatmap=Mock(return_value={}),
            fetch_ths_hot_rankings=Mock(return_value={}),
        ):
            snapshot = intraday.build_intraday_snapshot(
                self.universe, self.kline, self.daily, self.turnover, self.cache
            )

        self.assertEqual(snapshot.data_status.item(), "盘中暂估")
        self.assertEqual(snapshot.valid_stock_count.item(), 1)
        self.assertEqual(snapshot.max_limit_streak.item(), 1)


class IndustryHeatmapTests(unittest.TestCase):
    def test_eastmoney_missing_fields_preserve_valid_industries(self):
        rows = [{"f14": f"行业{i}", "f3": i, "f6": "120000000", "f20": "-",
                 "f104": "-", "f105": "4", "f136": "-"} for i in range(80)]
        rows.append({"f14": "未更新行业", "f3": "-", "f6": "-"})
        response = Mock()
        response.json.return_value = {"data": {"diff": rows}}
        with patch.object(intraday, "_eastmoney_get", return_value=response):
            ranking = intraday.fetch_eastmoney_industry_heatmap()

        self.assertEqual(ranking["total"], 80)
        self.assertEqual(ranking["top"][0]["name"], "行业79")
        self.assertEqual(ranking["top"][0]["amount_yi"], 1.2)
        self.assertEqual(ranking["top"][0]["down_count"], 4)
