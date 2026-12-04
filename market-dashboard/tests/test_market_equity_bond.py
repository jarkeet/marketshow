"""股债利差收盘价来源与缓存的回归检查。"""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd
import requests

import market_hs300_equity_bond as equity_bond


class IndexCloseFallbackTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.official_cache = Path(directory) / "market_valuation_csi500.csv"
        self.tencent_cache = Path(directory) / "market_valuation_csi500_tencent_close.csv"
        self.closes = pd.DataFrame({"date": [pd.Timestamp("2020-01-06")], "close": [5000.0]})

    def test_forbidden_uses_tencent_and_reuses_its_cache(self):
        forbidden = requests.Response()
        forbidden.status_code = 403
        with patch.object(equity_bond.requests, "get", return_value=forbidden) as official, \
             patch.object(equity_bond, "_fetch_tencent_index_range", return_value=self.closes) as tencent:
            first, source = equity_bond._load_index_closes("000905", self.official_cache, force=False)
            cached, cached_source = equity_bond._load_index_closes("000905", self.official_cache, force=False)

        official.assert_called_once()
        tencent.assert_called_once()
        self.assertEqual(tencent.call_args.args[0], "sh000905")
        self.assertFalse(tencent.call_args.kwargs["adjusted"])
        self.assertFalse(self.official_cache.exists())
        self.assertTrue(self.tencent_cache.exists())
        self.assertEqual((source, cached_source), ("腾讯财经", "腾讯财经"))
        pd.testing.assert_frame_equal(first, self.closes)
        pd.testing.assert_frame_equal(cached, self.closes)

    def test_refresh_failures_preserve_tencent_cache(self):
        self.closes.to_csv(self.tencent_cache, index=False)
        with patch.object(equity_bond, "load_or_update_csi_valuation", side_effect=ValueError("empty")), \
             patch.object(equity_bond, "_fetch_tencent_index_range", side_effect=requests.Timeout):
            cached, source = equity_bond._load_index_closes("000905", self.official_cache, force=True)

        self.assertEqual(source, "腾讯财经")
        pd.testing.assert_frame_equal(cached, self.closes)
