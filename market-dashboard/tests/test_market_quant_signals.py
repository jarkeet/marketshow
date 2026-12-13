import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib import request as url_request


ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import market_quant_backtest as qb  # noqa: E402
import market_quant_signals as qs  # noqa: E402
import market_watchlist_server as srv  # noqa: E402
from market_index_backtest import evaluate_sample_sufficiency  # noqa: E402


class QuantSignalsServiceTests(unittest.TestCase):
    def test_all_39_indices_assigned_valid_best_model(self):
        self.assertEqual(len(qb.ALL_SLUGS), 39)
        dist = {"model_a": 0, "model_b": 0, "model_c": 0, "model_d": 0}
        for slug in qb.ALL_SLUGS:
            spec = qb.SPEC_MAP[slug]
            _, base_feat, _ = qb._get_cached_data(slug)
            suf = evaluate_sample_sufficiency(base_feat)
            assigned = qs.assign_best_model(spec, suf)
            mk = assigned["model_key"]
            self.assertIn(mk, dist)
            self.assertTrue(assigned["alias"])
            self.assertTrue(assigned["reason"])
            dist[mk] += 1

        # Verify representative optimal model assignments
        assigned_map = {
            slug: qs.assign_best_model(
                qb.SPEC_MAP[slug],
                evaluate_sample_sufficiency(qb._get_cached_data(slug)[1]),
            )["model_key"]
            for slug in qb.ALL_SLUGS
        }
        self.assertEqual(assigned_map["hs300"], "model_a")
        self.assertEqual(assigned_map["zzbank"], "model_d")
        self.assertEqual(assigned_map["h30590"], "model_b")
        self.assertEqual(assigned_map["szcomp"], "model_c")
        self.assertEqual(assigned_map["hsi"], "model_c")
        self.assertEqual(assigned_map["h30533"], "model_c")
        self.assertEqual(dist, {"model_a": 5, "model_b": 1, "model_c": 28, "model_d": 5})
        self.assertEqual(sum(dist.values()), 39)
        self.assertTrue(all(v > 0 for v in dist.values()))

    def test_recent_signals_payload_structure_sorting_and_cache_speed(self):
        payload = qs.get_recent_signals_payload(lookback_days=7)
        self.assertEqual(payload["lookback_days"], 7)
        self.assertEqual(payload["summary"]["total_indices"], 39)
        self.assertEqual(len(payload["items"]), 39)
        self.assertGreaterEqual(payload["summary"]["active_count"], 1)

        priorities = [it["signal"]["priority"] for it in payload["items"]]
        self.assertEqual(priorities, sorted(priorities))

        for it in payload["items"]:
            mk = it["assigned"]["model_key"]
            self.assertIn(mk, it["models"])
            self.assertIn("benchmark", it["models"])
            self.assertGreater(len(it["chart"]["dates"]), 10)
            self.assertIn(mk, it["chart"]["events"])

        t0 = time.perf_counter()
        cached_payload = qs.get_recent_signals_payload(lookback_days=7)
        t1 = time.perf_counter()
        self.assertIs(cached_payload, payload)
        self.assertLess(t1 - t0, 0.2)

    def test_http_endpoints_serve_quant_signals_page_and_api(self):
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
                    bt_html = resp.read().decode("utf-8")
                    self.assertIn("近期活跃信号", bt_html)
                    self.assertIn("/quant-signals/", bt_html)
                with url_request.urlopen(f"{base}/quant-signals/", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    html = resp.read().decode("utf-8")
                    self.assertIn("近期操作信号", html)
                    self.assertIn("/quant-backtest/", html)
                    self.assertIn("/assets/quant-signals.js", html)

                with url_request.urlopen(f"{base}/assets/quant-signals.js", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)

                with url_request.urlopen(f"{base}/api/quant-signals/overview?lookback_days=14", timeout=30) as resp:
                    self.assertEqual(resp.status, 200)
                    data = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(data["lookback_days"], 14)
                    self.assertEqual(len(data["items"]), 39)

                req_ref = url_request.Request(
                    f"{base}/api/quant-signals/refresh",
                    data=json.dumps({"lookback_days": 7}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with url_request.urlopen(req_ref, timeout=30) as resp:
                    self.assertEqual(resp.status, 200)
                    ref_data = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(ref_data["lookback_days"], 7)
                    self.assertEqual(len(ref_data["items"]), 39)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
