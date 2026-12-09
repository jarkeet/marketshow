import unittest

from market_investor_surveys import aaii_rows, parse_cash_report


class SurveyParsingTests(unittest.TestCase):
    def test_cash_parser_reads_allocation_not_cash_underweight_or_threshold(self):
        row = parse_cash_report(
            "November 2026 Bank of America Global Fund Manager Survey",
            "<p>Net cash allocation is 9% underweight.</p>"
            "<p>Average cash holdings fell to 3.6% of assets from 3.9%.</p>"
            "<p>The cash rule triggers at 4.0%.</p>",
            "https://example.com/report", "2026-11-18")
        self.assertEqual(row, ["2026-11", 3.6, "https://example.com/report", "2026-11-18"])

    def test_cash_parser_handles_unchanged_and_plain_rise(self):
        for sentence, value in (("Cash holdings were unchanged at 3.9% of assets.", 3.9),
                                ("cash rose only modestly to 4.1% from 3.9%", 4.1)):
            row = parse_cash_report("June 2026 Bank of America Global Fund Manager Survey",
                                    sentence, "https://example.com", None)
            self.assertEqual(row[:2], ["2026-06", value])
        with self.assertRaises(ValueError):
            parse_cash_report("June 2026 Bank of America Global Fund Manager Survey",
                              "Net cash allocation is 9% underweight. Rule triggers at 4%.",
                              "https://example.com", None)

    def test_aaii_spread_rolling_average_and_missing_weeks(self):
        records = [dict(period=d, bullish=bull, neutral=30, bearish=70-bull)
                   for d, bull in (("2026-10-01", 40), ("2026-10-08", 45),
                                   ("2026-10-15", 35), ("2026-10-22", 50),
                                   ("2026-11-12", 30))]
        rows = aaii_rows(records[::-1], "mirror")
        self.assertEqual(rows[3][1:6], [30, 50, 30, 20, 15])
        self.assertIsNone(rows[-1][5])
        with self.assertRaises(ValueError):
            aaii_rows([dict(period="2026-10-01", bullish=60, neutral=30, bearish=30)], "mirror")
