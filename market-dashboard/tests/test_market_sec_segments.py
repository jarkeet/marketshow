import unittest

import market_financial_tracker as tracker
import market_sec_parser as sec


def table(*rows):
    return "<table>" + "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>"
        for row in rows
    ) + "</table>"


class SegmentTests(unittest.TestCase):
    def test_fiscal_quarter_and_vertical_margins(self):
        html = table(
            ["Financial Results for the first quarter of fiscal 2027, which ended December 3, 2026."],
            ["Quarterly Business Unit Financial Results (in millions)"],
            ["Cloud Memory Business Unit"], ["Revenue", "$ 20,909", "16,283"],
            ["Gross margin", "83 %", "83 %"], ["Operating margin", "78 %", "76 %"],
            ["Retail Division"], ["Revenue", "1,200", "800"], ["Operating margin", "(4) %"],
        )
        parsed = sec._parse_sec_earnings_html(html, "2026-12-17")
        self.assertEqual(parsed["period_end"], "2026-12-03")
        cloud, retail = parsed["segments"]
        self.assertEqual(cloud["item"], sec._norm_us_seg_name("Operating segments | CMBU"))
        self.assertEqual((cloud["revenue"], cloud["gross_margin"], cloud["operating_margin"]), (209.09, 83, 78))
        self.assertEqual(retail["operating_margin"], -4)

    def test_horizontal_revenue_and_total(self):
        html = table(["Financial Results for quarter ended March 31, 2025"],
                     ["Revenue by segment"], ["Software", "$ 1,250"], ["Hardware", "$ 750"],
                     ["Total revenue", "$ 2,000"])
        parsed = sec._parse_sec_earnings_html(html, "2025-04-30")
        self.assertEqual([r["revenue"] for r in parsed["segments"]], [12.5, 7.5])

    def test_member_order_losses_and_duplicate_dates(self):
        html = table(
            ["Results by Segment ($ in Millions)", "3 Months Ended", "9 Months Ended"],
            ["May 28, 2026", "May 29, 2025", "May 28, 2026"],
            ["Number of reportable segments | segment", "", "", "2"],
            ["Revenue", "4000", "2000", "8000"],
            ["Operating segments | Alpha"], ["Segment reporting information"],
            ["Revenue", "3000", "1000", "5000"], ["Gross margin", "1500", "400", "3000"],
            ["Operating income (loss)", "(300)", "200", "500"],
            ["Beta | Operating segments"], ["Revenue", "1000", "1000", "3000"],
        )
        _, periods = sec._parse_sec_r_table(html)
        a, b = periods["2026-05-28"]
        self.assertEqual((a["gross_margin"], a["operating_margin"]), (50, -10))
        self.assertEqual((b["item"], b["revenue"]), ("Beta", 10))
        self.assertEqual(sec._parse_sec_r_table(html, allow_annual=True)[1], {})

    def test_reconciliation_preserves_reported_amounts(self):
        periods = [{"report_date": "d", "metrics": {"revenue": 100}}]
        rows = [{"item": "A", "revenue": 60}, {"item": "B", "revenue": 39.96}]
        checked = tracker._validated_us_segments(periods, {"d": rows})["d"]
        self.assertEqual([r["revenue"] for r in checked], [60, 39.96, 0.04])
        for bad in (rows + rows, [rows[0], {"item": "C", "revenue": 20}]):
            self.assertEqual(tracker._validated_us_segments(periods, {"d": bad}), {})

    def test_nine_month_total_cannot_use_only_two_quarters(self):
        dates = ["2025-03-31", "2025-06-30", "2025-09-30"]
        periods = [{"report_date": d, "metrics": {"revenue": v}} for d, v in zip(dates, [20, 30, 50])]
        rows = {d: [{"item": "A", "revenue": v}, {"item": "B", "revenue": v}] for d, v in zip(dates, [10, 15, 25])}
        cum = [{"report_date": dates[-1], "metrics": {"revenue": 100}, "label": "累计季报"}]
        result = tracker._synthesize_cumulative_segments(periods, cum, rows, strict=True)
        self.assertEqual([r["revenue"] for r in result[dates[-1]]], [50, 50])
