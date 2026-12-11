import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from market_value_model import compare, project
from market_value_research import build_research, evaluate, market_data, refresh_daily


TERMINAL = {"terminal_growth": 1.5, "terminal_roic": 12}


class ValuationResearchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.research = build_research(self.directory)

    def test_each_sample_uses_its_currency_and_reverse_growth_reproduces_the_reference_price(self):
        for company in self.research["companies"]:
            with self.subTest(company=company["code"]):
                inputs = TERMINAL if company.get("manual_terminal") else {}
                response = evaluate(self.directory, {"code": company["code"], "assumptions": inputs})
                base = response["baseline"]
                key, field = ("cny", "ten") if company["currency"] == "CNY" else ("usd", "nominal")
                observation = company.get("reference_rate")
                if observation is None:
                    latest = self.research["market"][key]["rows"][-1]
                    observation = {"date": latest["date"], "value": latest[field]}
                self.assertEqual(response["rate_date"], observation["date"])
                self.assertEqual(base["rates"]["risk_free"], observation["value"])
                self.assertEqual(len(base["rows"]), 5)
                conversion = response["conversion"]
                quote_factor = conversion["shares_per_unit"] / conversion["fx_rate"]
                self.assertAlmostEqual(base["per_ordinary_share"], base["equity"] / company["facts"]["shares"]["value"])
                self.assertAlmostEqual(base["per_share"], base["per_ordinary_share"] * quote_factor)
                self.assertEqual(response["implied"]["status"], "found")
                for growth in response["implied"]["roots"]:
                    reconstructed = project(company, {**response["assumptions"], "growth": growth}, observation["value"])
                    self.assertAlmostEqual(reconstructed["per_share"] * quote_factor, company["price"]["value"], places=6)

    def test_cross_listed_presets_match_the_research_calculations(self):
        for code in ("1810", "0700", "BABA"):
            with self.subTest(code=code):
                company = next(item for item in self.research["companies"] if item["code"] == code)
                for key in TERMINAL:
                    self.assertNotIn(key, company["assumptions"])
                    with self.assertRaisesRegex(ValueError, "请填写永续增长率和终值新增资本回报率"):
                        evaluate(self.directory, {"code": code, "assumptions": {key: TERMINAL[key]}})
                result = evaluate(self.directory, {"code": code, "assumptions": TERMINAL})
                for name, value in result["presets"].items():
                    applied = evaluate(self.directory, {"code": code, "preset": name, "assumptions": TERMINAL})
                    projection = applied["combined"]
                    self.assertAlmostEqual(projection["per_share"], value)
                    self.assertAlmostEqual(projection["terminal_nopat"], projection["rows"][-1]["nopat"] * 1.015)
                    self.assertAlmostEqual(projection["terminal_reinvestment"], projection["terminal_nopat"] * 1.5 / 12)
                    self.assertAlmostEqual(projection["terminal_value"],
                                           projection["terminal_fcff"] / (projection["rates"]["wacc"] / 100 - 0.015))
                    self.assertAlmostEqual(projection["terminal_pv"],
                                           projection["terminal_value"] / (1 + projection["rates"]["wacc"] / 100) ** 5)

    def test_filing_presets_reconcile_to_the_individual_scenarios_and_accept_manual_edits(self):
        for code in ("1810", "0700", "BABA"):
            with self.subTest(code=code):
                company = next(item for item in self.research["companies"] if item["code"] == code)
                calibration = company["filing_calibration"]
                request = {"code": code, "use_filing_defaults": True, "price": None}
                base = evaluate(self.directory, request)
                self.assertEqual(len(calibration["rows"]), 3)
                for label, value in base["presets"].items():
                    chosen = evaluate(self.directory, {**request, "preset": label})
                    self.assertAlmostEqual(value, chosen["combined"]["per_share"])
                assumptions = base["assumptions"]
                self.assertEqual(assumptions["terminal_growth"], 1.5)
                self.assertEqual(assumptions["terminal_roic"], calibration["terminal_returns"][1])
                changed = evaluate(self.directory, {**request, "assumptions": {"terminal_growth": 0.5}})
                self.assertEqual(changed["baseline"], base["baseline"])
                self.assertEqual(changed["combined"]["rows"], base["combined"]["rows"])
                self.assertNotEqual(changed["combined"]["terminal_pv"], base["combined"]["terminal_pv"])
                with self.assertRaises(ValueError):
                    evaluate(self.directory, {**request, "assumptions": {"working_capital": 0}})

    def test_xiaomi_working_capital_profile_reconciles_with_filing_inputs(self):
        company = next(item for item in self.research["companies"] if item["code"] == "1810")
        profile = company["working_capital_profile"]
        self.assertEqual([row["year"] for row in profile["rows"]], [2022, 2023, 2024, 2025])
        self.assertAlmostEqual(profile["cash_use"], 10273.188)
        self.assertAlmostEqual(profile["revenue_change"], 128977.542)
        self.assertAlmostEqual(profile["rate"], 7.9650982959)
        self.assertNotIn("working_capital", company["inputs"])
        self.assertIn("margin", company["inputs"])
        with self.assertRaises(ValueError):
            evaluate(self.directory, {"code": "1810", "assumptions": {"working_capital": 0}})
        case = evaluate(self.directory, {"code": "1810", "assumptions": TERMINAL})
        row = case["combined"]["rows"][0]
        self.assertAlmostEqual(row["nopat"], row["operating_profit"] * 0.78)
        self.assertAlmostEqual(row["working_capital"], (row["revenue"] - company["facts"]["revenue"]["value"]) * profile["rate"] / 100)
        self.assertAlmostEqual(row["fcff"], row["nopat"] + row["depreciation"] - row["capex"] - row["working_capital"])

    def test_xiaomi_inventory_stress_only_reduces_first_year_cash_flow(self):
        for label in ("保守", "基准", "乐观"):
            with self.subTest(preset=label):
                request = {"code": "1810", "preset": label, "assumptions": TERMINAL}
                normal = evaluate(self.directory, request)["combined"]
                stress = evaluate(self.directory, {**request, "inventory_stress": 25400})
                combined = stress["combined"]
                self.assertAlmostEqual(combined["rows"][0]["fcff"], normal["rows"][0]["fcff"] - 25400)
                self.assertEqual(combined["rows"][1:], normal["rows"][1:])
                self.assertEqual(combined["terminal_pv"], normal["terminal_pv"])
                self.assertAlmostEqual(stress["deltas"]["inventory"], combined["per_share"] - normal["per_share"])

    def test_reverse_valuation_reference_price_is_independent_of_forward_valuation(self):
        scenario = {"code": "1810", "inventory_stress": 25400, "assumptions": {**TERMINAL, "margin": 7}, "price": None}
        forward = evaluate(self.directory, scenario)
        reverse = evaluate(self.directory, {**scenario, "price": 24.28})
        higher_price = evaluate(self.directory, {**scenario, "price": 30})
        self.assertEqual(forward["implied"]["status"], "no_price")
        self.assertEqual(forward["combined"], reverse["combined"])
        self.assertEqual(forward["combined"], higher_price["combined"])
        self.assertNotEqual(reverse["implied"], higher_price["implied"])

    def test_no_company_requires_a_working_capital_input_and_sany_credit_preset_still_works(self):
        for company in self.research["companies"]:
            with self.subTest(code=company["code"]):
                self.assertNotIn("working_capital", company["inputs"])
        sany = evaluate(self.directory, {"code": "600031", "credit_stress": True})
        self.assertEqual(sany["assumptions"]["growth"], 4)
        self.assertEqual(sany["assumptions"]["working_capital"], 25)

    def test_baba_conversion_and_haircut_only_affect_equity_and_quote_bridges(self):
        request = {"code": "BABA", "assumptions": TERMINAL}
        result = evaluate(self.directory, {**request, "fx_rate": 7,
                          "investment_retention": {"non-treasury": 50}})
        baseline, combined, deltas = result["baseline"], result["combined"], result["deltas"]
        self.assertEqual(baseline["enterprise"], combined["enterprise"])
        self.assertAlmostEqual(combined["equity"] - baseline["equity"], 535119 * (0.50 - 0.65))
        self.assertAlmostEqual(combined["per_share"], combined["equity"] / 19246 * 8 / 7)
        self.assertAlmostEqual(deltas["investment"] + deltas["fx"], deltas["total"])
        self.assertLess(deltas["investment"], 0)
        self.assertLess(deltas["fx"], 0)
        with self.assertRaises(ValueError):
            evaluate(self.directory, {**request, "fx_rate": 0})
        with self.assertRaises(ValueError):
            evaluate(self.directory, {**request, "investment_retention": {"non-treasury": 110}})

    def test_bundled_reference_rate_is_available_after_rolling_cache_moves_forward(self):
        series = self.directory / "value_research_cny.json"
        series.write_text(json.dumps({"rows": [{"date": "2027-02-15", "ten": 2}]}), encoding="utf-8")
        request = {"code": "0700", "assumptions": TERMINAL}
        default = evaluate(self.directory, request)
        newer = evaluate(self.directory, {**request, "rate_date": "2027-02-15"})
        self.assertEqual(default["rate_date"], "2026-12-10")
        self.assertEqual(newer["rate_date"], "2027-02-15")
        self.assertEqual(newer["presets"], default["presets"])
        self.assertLess(newer["baseline"]["per_share"], default["baseline"]["per_share"])

    def test_credit_and_rate_shocks_decompose_the_change(self):
        result = evaluate(self.directory, {"code": "600031", "rate_shock_bp": 50,
                          "assumptions": {"growth": 4, "working_capital": 25}})
        delta = result["deltas"]
        self.assertLess(delta["operations"], 0)
        self.assertLess(delta["rates"], 0)
        self.assertAlmostEqual(delta["operations"] + delta["rates"] + delta["interaction"], delta["total"])
        self.assertEqual(result["operations"]["rates"], result["baseline"]["rates"])
        self.assertEqual(result["rates"]["rows"][0]["fcff"], result["baseline"]["rows"][0]["fcff"])

    def test_pins_the_selected_market_observation(self):
        observations = self.research["market"]["usd"]["rows"]
        start = observations[-21]
        end = observations[-1]
        result = evaluate(self.directory, {"code": "MSFT", "rate_date": start["date"],
                          "rate_shock_bp": (end["nominal"] - start["nominal"]) * 100})
        self.assertEqual(result["rate_date"], start["date"])
        self.assertAlmostEqual(result["combined"]["rates"]["risk_free"], end["nominal"])
        with self.assertRaises(ValueError):
            evaluate(self.directory, {"code": "MSFT", "rate_date": "1900-01-01"})

    def test_invalid_model_and_out_of_range_price(self):
        company = self.research["companies"][0]
        with self.assertRaises(ValueError):
            compare(company, 0.5, {"assumptions": {"terminal_growth": 6, "terminal_roic": 6}})
        with self.assertRaises(ValueError):
            compare(company, 1.5, {"price": float("nan")})
        self.assertEqual(compare(company, 1.5, {"price": 10000})["implied"]["status"], "outside_range")

    def test_bundled_rate_splits_reconcile(self):
        market = self.research["market"]
        for row in market["usd"]["rows"]:
            self.assertAlmostEqual(row["nominal"], row["real"] + row["inflation"], places=2)
        for row in market["acm"]["rows"]:
            self.assertAlmostEqual(row["fitted"], row["expected"] + row["premium"], places=5)

    def test_failed_refresh_preserves_existing_snapshot_while_other_sources_update(self):
        usd = self.research["market"]["usd"]["rows"]
        source = self.directory / "value_research_usd.json"
        source.write_text(json.dumps({"rows": usd}), encoding="utf-8")
        old = source.read_bytes()

        def unavailable():
            raise OSError("upstream unavailable")

        def fresh_repo():
            return [{"date": "2026-12-15", "fdr": 1.28}]

        with patch("market_value_research.DAILY_SOURCES", {"usd": unavailable, "repo": fresh_repo}):
            refresh = refresh_daily(self.directory)
            self.assertFalse(refresh["usd"]["ok"])
            self.assertTrue(refresh["repo"]["ok"])
            self.assertEqual(source.read_bytes(), old)
            self.assertEqual(market_data(self.directory)["repo"]["rows"][-1]["date"], "2026-12-15")


if __name__ == "__main__":
    unittest.main()
