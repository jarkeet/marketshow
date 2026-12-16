from datetime import date, datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import pandas as pd
import requests

import market_radar_jobs as jobs
import market_radar_quotes as quotes
import market_radar_sync as sync
import market_radar_view as view


DAY = date(2026, 12, 15)
SPEC = dict(slug="semi", code="H30184", name="半导体", metric="pe", val_source="csi_only",
            val_label="中证 PE", group_id="report_3_sector")


def bars():
    return pd.DataFrame(dict(date=pd.to_datetime(["2026-12-11","2026-12-14","2026-12-15"]),
                             open=[98.,101.,103.], close=[100.,102.,104.], volume=123.,
                             pe=[21.,None,None]))


class SyncTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "backtest_cache"
        self.cache.mkdir()
        for p in (patch.object(sync.ib, "CACHE_DIR", self.cache), patch.object(jobs,"ROOT",self.root),
                  patch.dict(jobs.qb.SPEC_MAP, {"semi":SPEC}, clear=True)):
            p.start()
            self.addCleanup(p.stop)
        self.csv = self.cache / "csi_H30184.csv"
        bars().head(1).to_csv(self.csv,index=False)

    def test_mood_supplements_only_verified_missing_bar(self):
        symbols = [("sz399001", "399001", "深证成指"), ("sh000300", "000300", "沪深300")]
        indices = pd.concat([bars().head(2).assign(secid="sz399001"), bars().assign(secid="sh000300")])
        quote = dict(date=DAY.isoformat(), prev="2026-12-14", previous=102., open=103.,
                     close=104., high=105., low=101., volume=123.)
        with patch.object(sync, "closing_quote", return_value=quote) as fetch:
            result = sync._complete_mood_indices(indices, symbols, DAY)
            self.assertEqual(len(result), 6)
            self.assertEqual(result.iloc[-1].secid, "sz399001")
            self.assertEqual(result.iloc[-1].date, pd.Timestamp(DAY))
            sync._complete_mood_indices(result, symbols, DAY)
            fetch.assert_called_once()
            for invalid in (None, dict(quote, previous=97.), dict(quote, volume=0.),
                            dict(quote, date="2026-12-14")):
                fetch.return_value = invalid
                with self.assertRaises(ValueError):
                    sync._complete_mood_indices(indices, symbols, DAY)

    def test_price_without_pe_then_late_repair(self):
        df = bars()
        with patch.object(sync.ib,"_fetch_csi_daily",return_value=df):
            status = {}
            self.assertEqual(sync._sync_index(SPEC,self.root,DAY,status=status),2)
            self.assertIn("PE",status["valuation"])
        base = df.head(1).assign(val=21.,val_pct=.34,rsi14=40.)
        x = view.features(base,base,pd.Timestamp(DAY),tape=quotes.tape(SPEC,DAY),spec=SPEC)
        self.assertEqual(x.close.to_list(),[100,102,104])
        self.assertEqual(x.val_date.iat[-1],df.date.iat[0])
        self.assertEqual(x.val.iat[-1],.34)
        df["pe"] = [29,22,23]
        with patch.object(sync.ib,"_fetch_csi_daily",return_value=df):
            self.assertEqual(sync._sync_index(SPEC,self.root,DAY),2)
            self.assertEqual(sync._sync_index(SPEC,self.root,DAY),0)
        self.assertEqual(pd.read_csv(self.csv).pe.tolist(), [21.,22.,23.])

    def test_independent_valuation_arrives_between_quotes(self):
        df = bars()
        df.loc[1,"pe"] = 20.
        df.to_csv(self.csv,index=False)
        base = df.head(1).assign(val=21.,val_pct=.34,rsi14=40.)
        x = view.features(base,base,pd.Timestamp(DAY),tape=quotes.tape(SPEC, DAY),spec=SPEC)
        self.assertEqual(x.raw.tolist(),[21.,20.,20.])
        self.assertEqual(x.val_date.iat[-1],df.date.iat[1])
        self.assertEqual(x.val_date.iat[0],df.date.iat[0])

    def test_403_does_not_block_price_or_repeatedly_hit_csi(self):
        spec = dict(SPEC, val_source="csi", tencent="sh000001")
        tc = self.cache / "tencent_sh000001.csv"
        bars().head(1).to_csv(tc,index=False)
        response = requests.Response()
        response.status_code = 403
        gate = sync.CsiGate()
        with patch.object(sync.ib,"_fetch_csi_daily",side_effect=requests.HTTPError(response=response)) as fetch, \
             patch.object(sync.ib,"_fetch_tencent_ohlcv",return_value=bars()):
            info = {}
            sync._sync_index(spec,self.root,DAY,gate,info)
            self.assertIn("403",info["valuation"])
            self.assertNotIn("price",info)
            self.assertEqual(pd.read_csv(tc).close.tolist(),[100,102,104])
            sync._sync_index(spec,self.root,DAY,gate,info)
            self.assertIn("暂停",info["valuation"])
            self.assertEqual(fetch.call_count,1)

    @patch.dict("os.environ", {"TUSHARE_TOKEN":""})
    def test_fallback_chain_is_price_only_and_official_wins(self):
        series = {"2026-12-11":100.004,"2026-12-14":101,"2026-12-15":103,"2026-12-16":108}
        with patch.object(quotes,"jiucai",return_value=series):
            self.assertFalse(quotes.collect(SPEC,DAY,{},None,None))
        frame = quotes.tape(SPEC,DAY)
        self.assertEqual(frame.close.tolist(),[100,101,103])
        self.assertTrue(pd.isna(frame.open.iat[-1]))
        self.assertEqual(frame.price_source.iat[-1],"韭圈儿")
        self.assertEqual(len(pd.read_csv(self.csv)),1)
        self.assertEqual(len(quotes.tape(SPEC,date(2026,12,14))),2)
        bars().to_csv(self.csv,index=False)
        self.assertEqual(quotes.tape(SPEC,DAY).close.tolist(),[100,102,104])

    @patch.dict("os.environ", {"TUSHARE_TOKEN":""})
    def test_mismatch_stale_and_no_estimates(self):
        for data, reason in [({"2026-12-11":30,"2026-12-15":400},"昨收"),
                             ({"2026-12-11":100},"仅至"),
                             ({},"无可用点位")]:
            with patch.object(quotes,"jiucai",return_value=data):
                notes = quotes.collect(SPEC, DAY, {}, None, None)
            self.assertIn(reason," ".join(notes))
            self.assertFalse(quotes.quote_file(SPEC).exists())

    def test_import_and_code_validation(self):
        folder = self.root / "radar_import"
        folder.mkdir()
        path = folder / "H30184.csv"
        bars().assign(code="931479").to_csv(path,index=False)
        with self.assertRaises(ValueError):
            quotes.imported(SPEC,date(2026,12,11),DAY)
        bars().assign(code="H30184").to_csv(path,index=False)
        self.assertFalse(quotes.collect(SPEC,DAY,{},None,None))
        self.assertEqual(quotes.tape(SPEC,DAY).price_source.iat[-1],"本地导入")

    @patch.dict("os.environ", {"TUSHARE_TOKEN":"test"})
    def test_tushare_checks_code_and_previous_close(self):
        response = Mock()
        items = [["H30184.CSI","20261215",104,102,103,105,101],
                 ["H30184.CSI","20261214",102,100,101,103,99]]
        response.json.return_value = {"code":0,"data":{"fields":"ts_code trade_date close pre_close open high low".split(),"items":items}}
        with patch.object(requests,"post",return_value=response):
            self.assertEqual(quotes.tushare(SPEC,date(2026,12,14),DAY)[0]["close"],104)
            items[0][3] = 77
            with self.assertRaises(ValueError):
                quotes.tushare(SPEC,date(2026,12,14),DAY)

    def test_schedule_catch_up_and_repeat_suppression(self):
        now = datetime(2026,12,15,17,49)
        self.assertEqual(jobs.schedule(now,{}),("2026-12-15 17:45","2026-12-15 18:00"))
        with patch.object(sync,"update_sources",return_value={"updated":0,"errors":[]}) as update, \
             patch.object(sync,"supplement_turnover",return_value=[]):
            jobs.run(now, automatic=True)
            self.assertIsNone(jobs.run(now, automatic=True))
            self.assertEqual(update.call_count,1)
            jobs.run(datetime(2026,12,15,18,16),automatic=True)
            self.assertEqual(update.call_count,2)
        with sqlite3.connect(self.root / "radar_sync_lock.sqlite") as lock:
            lock.execute("BEGIN IMMEDIATE")
            self.assertTrue(jobs.run(now)["busy"])
        lock.close()

    def test_ready_assets_skipped_and_cross_waits(self):
        done = {"price_date":str(DAY),"valuation_date":str(DAY)}
        self.assertFalse(jobs.pending(SPEC,done,str(DAY),"18:15"))
        self.assertTrue(jobs.pending(SPEC,dict(done,valuation_date="2026-12-14"),str(DAY),"18:15"))
        hk = dict(SPEC,group_id="report_5_hongkong")
        with patch.dict(jobs.qb.SPEC_MAP,{"semi":hk}), \
             patch.object(sync,"update_sources",return_value={"updated":0,"errors":[]}) as update, \
             patch.object(sync,"supplement_turnover",return_value=[]):
            jobs.run(datetime(2026,12,15,16),automatic=True)
            self.assertEqual(update.call_args.args[0],[])
            jobs.run(datetime(2026,12,15,17,6),automatic=True)
            self.assertEqual(update.call_args.args[0],[hk])

    def test_price_and_valuation_status_are_independent(self):
        quotes.publish(self.root/"radar_sync_status.json",dict(target=str(DAY),items={
            "semi":{"valuation":"HTTP 403","price":"HTTP 403","backup":["韭圈儿 仅至 2026-12-14"]}}))
        row = dict(slug="semi",date="2026-12-14",val_date="2026-12-14")
        now = datetime(2026,12,15,18)
        info = jobs.summary([row],now)["items"][0]
        self.assertIn("韭圈儿",info["price_issue"])
        info = jobs.summary([dict(row,date=str(DAY))],now)["items"][0]
        self.assertFalse(info["price_issue"])
        self.assertIn("403",info["val_issue"])
