import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from urllib import request as url_request

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import market_quant_backtest as qb
import market_watchlist_server as srv


class QuantBacktestServiceTests(unittest.TestCase):
    def test_catalog_contains_four_models_and_39_indices(self):
        cat = qb.get_quant_catalog()
        model_keys = [m["key"] for m in cat["models"]]
        self.assertEqual(model_keys, ["model_a", "model_b", "model_c", "model_d"])
        total_specs = sum(len(g["specs"]) for g in cat["groups"])
        self.assertEqual(total_specs, 39)
        self.assertEqual(cat["total_indices"], 39)
        for m in cat["models"]:
            self.assertTrue(m["overview"])
            self.assertGreaterEqual(len(m["algorithm_steps"]), 3)
            self.assertGreaterEqual(len(m["params_schema"]), 5)
            self.assertTrue(m["suitable_for"])
            self.assertTrue(m["not_suitable_for"])
            self.assertIn("core_thesis", m["design_philosophy"])
            self.assertTrue(m["design_philosophy"]["pain_points_solved"])
            self.assertTrue(m["scenarios"]["best_regime"])
            self.assertTrue(m["scenarios"]["weak_regime"])
            stage_keys = [st["key"] for st in m["lifecycle_stages"]]
            self.assertEqual(stage_keys, ["signals", "entry", "position", "take_profit", "stop_loss"])
            for st in m["lifecycle_stages"]:
                self.assertTrue(st["formulas"])
                self.assertTrue(st["rules"])
                for f in st["formulas"]:
                    self.assertTrue(f["label"])
                    self.assertTrue(f["tex"])
        mc_meta = next(m for m in cat["models"] if m["key"] == "model_c")
        er_param = next(p for p in mc_meta["params_schema"] if p["key"] == "min_er20")
        self.assertEqual(er_param["default"], 0.20)
        self.assertIn("ER}_{20}", mc_meta["lifecycle_stages"][0]["formulas"][1]["tex"])

    def test_run_custom_backtest_multi_model_and_custom_params(self):
        default_res = qb.run_custom_backtest({
            "primary_model": "model_d",
            "compare_models": ["model_a", "model_b"],
            "include_benchmark": True,
            "selected_slugs": ["zzbank", "zzcoal"],
            "run_sensitivity": True,
        })
        self.assertEqual(default_res["active_models"], ["model_d", "model_a", "model_b"])
        self.assertTrue(default_res.get("latest_data_date"))
        self.assertEqual(default_res["custom_diffs"], {})
        self.assertEqual(len(default_res["indices"]), 2)
        bank_item = default_res["indices"][0]
        self.assertEqual(bank_item["slug"], "zzbank")
        self.assertIn("benchmark", bank_item["models"])
        self.assertIn("model_d", bank_item["models"])
        self.assertIn("model_a", bank_item["models"])
        self.assertIn("model_b", bank_item["models"])
        self.assertIn("model_d", bank_item["episodes"])
        self.assertIn("model_b", bank_item["meta"])
        self.assertGreater(len(bank_item["chart"]["dates"]), 10)
        self.assertEqual(len(bank_item["chart"]["dates"]), len(bank_item["chart"]["navs"]["model_d"]))
        chart_events = bank_item["chart"]["events"]
        self.assertIn("model_d", chart_events)
        self.assertIn("model_a", chart_events)
        self.assertIn("model_b", chart_events)
        self.assertTrue(any(ev["kind"] == "entry" for ev in chart_events["model_d"]))
        self.assertTrue(any(ev["kind"] in {"exit", "stop"} for ev in chart_events["model_d"]))
        for mk_evs in chart_events.values():
            for ev in mk_evs:
                self.assertEqual(bank_item["chart"]["dates"][ev["x_idx"]], ev["date"])
                self.assertIn(ev["kind"], {"entry", "add", "trim", "exit", "stop"})
                self.assertTrue(ev.get("rule"))
                self.assertTrue(ev.get("metrics"))
        self.assertTrue(default_res["sensitivity"]["configs"])
        self.assertTrue(any(cfg["is_current"] for cfg in default_res["sensitivity"]["configs"]))

        # Override Model D parameters (tighter z_entry and -15% hard stop)
        custom_res = qb.run_custom_backtest({
            "primary_model": "model_d",
            "compare_models": ["model_b"],
            "include_benchmark": True,
            "selected_slugs": ["zzbank"],
            "run_sensitivity": True,
            "params": {
                "model_d": {
                    "z_entry": -1.2,
                    "hard_stop": -0.15,
                }
            },
        })
        self.assertIn("model_d", custom_res["custom_diffs"])
        self.assertEqual(len(custom_res["custom_diffs"]["model_d"]), 2)
        self.assertNotEqual(
            custom_res["indices"][0]["models"]["model_d"]["total_return_pct"],
            bank_item["models"]["model_d"]["total_return_pct"],
        )

        # Model C multi-add episode (H30533 #24: 2020-04-20 confirm + 2020-04-27 scale up) must emit both add markers
        h30533_slug = next(k for k, v in qb.SPEC_MAP.items() if v["code"] == "H30533")
        c_res = qb.run_custom_backtest({
            "primary_model": "model_c",
            "compare_models": [],
            "selected_slugs": [h30533_slug],
            "include_benchmark": False,
            "run_sensitivity": False,
        })
        c_item = c_res["indices"][0]
        ep24_idx = next(i for i, ep in enumerate(c_item["episodes"]["model_c"]) if ep["entry_date"] == "2020-04-17")
        ep24_adds = [
            ev for ev in c_item["chart"]["events"]["model_c"]
            if ev["ep_idx"] == ep24_idx and ev["kind"] == "add"
        ]
        self.assertEqual([ev["date"] for ev in ep24_adds], ["2020-04-20", "2020-04-27"])
        self.assertEqual([(ev["prev_pos"], ev["pos"]) for ev in ep24_adds], [(30.0, 75.0), (75.0, 96.0)])
        ep24_entry = next(
            ev for ev in c_item["chart"]["events"]["model_c"]
            if ev["ep_idx"] == ep24_idx and ev["kind"] == "entry"
        )
        self.assertIn("ER20", ep24_entry["rule"])
        self.assertIn("ER20", ep24_entry["metrics"])

        # Customizing Model C min_er20=0.0 on HSI reverts to legacy unfiltered behavior
        hsi_default = qb.run_custom_backtest({
            "primary_model": "model_c",
            "compare_models": [],
            "selected_slugs": ["hsi"],
            "include_benchmark": False,
            "run_sensitivity": False,
        })
        hsi_nofilter = qb.run_custom_backtest({
            "primary_model": "model_c",
            "compare_models": [],
            "selected_slugs": ["hsi"],
            "include_benchmark": False,
            "run_sensitivity": False,
            "params": {"model_c": {"min_er20": 0.0}},
        })
        self.assertIn("model_c", hsi_nofilter["custom_diffs"])
        self.assertNotEqual(
            hsi_default["indices"][0]["models"]["model_c"]["total_return_pct"],
            hsi_nofilter["indices"][0]["models"]["model_c"]["total_return_pct"],
        )

        # H30533 switched to Xueqiu/Danjuan PB (strictly causal BVPS-derived daily) -> Model A cumulative return turns positive
        self.assertEqual(qb.SPEC_MAP[h30533_slug]["metric"], "pb")
        self.assertEqual(qb.SPEC_MAP[h30533_slug]["val_source"], "danjuan")
        h30533_a_res = qb.run_custom_backtest({
            "primary_model": "model_a",
            "compare_models": [],
            "selected_slugs": [h30533_slug],
            "include_benchmark": False,
            "run_sensitivity": False,
        })
        self.assertGreater(h30533_a_res["indices"][0]["models"]["model_a"]["total_return_pct"], 0.0)

    def test_run_custom_backtest_validation_errors(self):
        with self.assertRaises(ValueError):
            qb.run_custom_backtest({"primary_model": "model_x", "selected_slugs": ["zzbank"]})
        with self.assertRaises(ValueError):
            qb.run_custom_backtest({"primary_model": "model_d", "selected_slugs": []})
        with self.assertRaises(ValueError):
            qb.run_custom_backtest({
                "primary_model": "model_d",
                "selected_slugs": ["zzbank"],
                "params": {"model_d": {"z_entry": 2.0, "z_exit": 1.0}},
            })

    def test_http_endpoints_serve_page_catalog_and_backtest(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            dash_path = Path(tmpdir) / "dashboard.html"
            dash_path.write_text("<h1>A股市场情绪仪表盘</h1>", encoding="utf-8")
            wl_path = Path(tmpdir) / "watchlist.json"
            server = srv.WatchlistHTTPServer(("127.0.0.1", 0), srv.WatchlistHandler, dash_path, wl_path)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{port}"
                with url_request.urlopen(f"{base}/quant-backtest/", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode("utf-8")
                    self.assertIn("指数定量策略回测工作台", html)
                    self.assertIn("/quant-backtest/", html)

                with url_request.urlopen(f"{base}/api/quant-backtest/catalog", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    cat = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(cat["total_indices"], 39)

                req = url_request.Request(
                    f"{base}/api/quant-backtest/run",
                    data=json.dumps({
                        "primary_model": "model_d",
                        "compare_models": ["model_b"],
                        "selected_slugs": ["zzbank"],
                        "include_benchmark": True,
                        "run_sensitivity": False,
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with url_request.urlopen(req, timeout=15) as resp:
                    self.assertEqual(resp.status, 200)
                    body = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(len(body["indices"]), 1)
                    self.assertEqual(body["indices"][0]["slug"], "zzbank")

                # Warm cache speed check on all 39 indices × 4 models
                t0 = time.perf_counter()
                req_all = url_request.Request(
                    f"{base}/api/quant-backtest/run",
                    data=json.dumps({
                        "primary_model": "model_d",
                        "compare_models": ["model_a", "model_b", "model_c"],
                        "selected_slugs": qb.ALL_SLUGS,
                        "include_benchmark": True,
                        "run_sensitivity": True,
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with url_request.urlopen(req_all, timeout=30) as resp:
                    self.assertEqual(resp.status, 200)
                    all_body = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(len(all_body["indices"]), 39)
                t1 = time.perf_counter()
                # Second call (warm curve cache) must be very fast
                with url_request.urlopen(req_all, timeout=15) as resp2:
                    self.assertEqual(resp2.status, 200)
                t2 = time.perf_counter()
                self.assertLess(t2 - t1, 5.0)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)
