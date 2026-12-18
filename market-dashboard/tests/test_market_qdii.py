import json
import unittest
from datetime import date, datetime
from unittest.mock import patch

import market_qdii as q


class QdiiTests(unittest.TestCase):
    def test_fund_previous_year_and_pause_override(self):
        fund = q.parse_fund(
            "单位净值（12-31）： 1.3054 单日累计购买上限1元 申购状态 暂停申购 赎回状态 开放 "
            "管理费率 0.50% 托管费率 0.15% 销售服务费率 0.20%", date(2027, 1, 2))
        self.assertEqual(fund, dict(nav=1.3054, nav_date="2026-12-31", fee=.85, agency=0))

    def test_daily_amounts_and_tiered_fee(self):
        source = ("申购状态 限大额 赎回状态 开放 日累计申购限额 1.20万元 "
                  "管理费率 0.48% 托管费率 0.20% 适用期限 销售服务费率 小于等于1年 0.18% 大于1年 0.00%")
        self.assertEqual(q.parse_fund(source, date.today()), {"agency": 12000, "fee": .86, "tiered": True})
        self.assertEqual(q.parse_fund(source + " 尚未开通天天基金代销", date.today())["agency"], "无代销")
        self.assertNotIn("agency", q.parse_fund("单位净值（01-01）： 1.1000", date.today()))

    def test_limit_sheet_preserves_unavailable_channels(self):
        def row(code, agent, direct):
            cells = ["标普500", "基金", code, "简称", agent, direct, "0.5%", "-", "直销 2026-09-18"]
            return "<tr>" + "".join(f"<td>{v}</td>" for v in cells) + "</tr>"
        limits = q.parse_limits("2026年12月18日纳指100/标普500<table><th>直销限额</th>" +
                                row("022523", "100", "无直销") + row("017641", "1", "10") + "</table>")
        self.assertEqual(limits["rows"]["022523"]["direct"], "无直销")
        self.assertEqual(q.quota_for("017641", limits, "2026-12-17")["direct"], 10)
        self.assertEqual(q.quota_for("017641", limits, "2026-12-18")["direct"], 0)
        self.assertEqual(q.quota_for("019173", limits, "2026-12-18")["channel"], 0)
        limits["rows"]["017641"].update(notice="2027-01-05", direct=100)
        self.assertEqual(q.quota_for("017641", limits, "2027-01-05")["direct"], 100)

    def test_new_notice_only_after_effective_day(self):
        record = {"scan": {"status": "ok"}, "scope": "direct", "announced_at": "2026-11-27",
                  "effective_at": "2026-11-30", "daily_limit": 50, "status": "limited"}
        payload = {"directSales": {"funds": {"000834": record, "008971": dict(record, scan={"status": "review"})}}}
        notices = q.parse_notices('<script type="application/json">' + json.dumps(payload) + '</script>')
        self.assertNotIn("008971", notices)
        self.assertNotIn("direct", q.quota_for("000834", {}, "2026-11-29", notices))
        self.assertEqual(q.quota_for("000834", {}, "2026-11-30", notices)["direct"], 50)

    def test_nav_adjustment_aligned_to_quote_day(self):
        fields = ["1", "ETF", "513100", "2.20"] + [""] * 26 + ["20261218150130"]
        row = q.parse_quotes('v_sh513100="' + "~".join(fields) + '";')["513100"]
        row.update(nav=2, nav_date="2026-12-16")
        history = {"2026-12-16": 100, "2026-12-17": 105, "2026-12-21": 109}
        output = q.premiums(row, history)
        self.assertAlmostEqual(output["premium"], 10)
        self.assertAlmostEqual(output["reference"], (1.1/1.05 - 1) * 100)
        self.assertNotIn("reference", q.premiums(row, {}))
        row.update(nav_date="2026-12-17")
        self.assertAlmostEqual(q.premiums(row, history)["reference"], 10)
        row.update(nav_date="2026-12-19")
        self.assertEqual(q.premiums(row, history), {})

    def test_exclude_intraday_us_bar(self):
        current = datetime(2026, 12, 17, 23, 0, tzinfo=q.CN)
        stamps = [int((current - q.timedelta(days=i)).timestamp()) for i in (2, 1, 0)]
        chart = {"timestamp": stamps, "indicators": {"quote": [{"close": [111, 112, 115]}]}}
        with patch.object(q, "now", return_value=current), patch.object(
                q, "fetch", return_value=json.dumps({"chart": {"result": [chart]}})):
            self.assertEqual(q.get_benchmark("NDX"), {"2026-12-15": 111, "2026-12-16": 112})

    def test_catalog_and_empty_cache(self):
        payload = q.build_payload({}, datetime(2026, 12, 18, tzinfo=q.CN))
        for symbol in ("NDX", "GSPC"):
            rows = [r for r in payload["rows"] if r["symbol"] == symbol]
            self.assertTrue(any(not r["etf"] for r in rows))
            self.assertGreaterEqual(sum(r["etf"] for r in rows), 4)
            self.assertTrue(all("reference" not in r for r in rows))
