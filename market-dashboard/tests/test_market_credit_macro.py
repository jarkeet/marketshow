import unittest

import pandas as pd

from market_credit_macro import ccc_history, ccc_tiering_history, curve_history, curve_movement, sloos_history


class CreditMacroTests(unittest.TestCase):
    def tiering(self, ends, starts=(10.0, 3.5, 2.0, 3.0), periods=41):
        days = pd.bdate_range("2026-01-01", periods=periods)
        series = [pd.Series([start]*(periods-1)+[end], index=days) for start, end in zip(starts, ends)]
        return ccc_tiering_history(*series, pd.Series(4.0,index=days))

    def test_tiering_units_and_same_date_formulas(self):
        row = self.tiering((13.59, 3.97, 2.14, 3.60))[-1]
        self.assertEqual(row[1], 1145)
        self.assertEqual(row[2:4], [1359,360])
        self.assertEqual(row[7:9], [214,397])
        self.assertAlmostEqual(row[9], 6.3505)
        self.assertEqual(row[6], "尾部高压分化")

    def test_ratio_decline_distinguishes_repair_and_contagion(self):
        starts=(13.5, 3.5, 2.0, 3.0)
        self.assertEqual(self.tiering((12.5,3.5,2.0,3.0), starts)[-1][6], "良性修复")
        self.assertEqual(self.tiering((13.5,3.5,2.5,3.0), starts)[-1][6], "恶性传染迹象")
        self.assertEqual(self.tiering((13.5,5.0,3.0,4.0), starts)[-1][6], "阶梯传染预警")

    def test_tiering_early_warning_requires_ccc_to_widen(self):
        self.assertEqual(self.tiering((10.5,3.5,2.0,3.0))[-1][6], "CCC 率先承压")
        self.assertEqual(self.tiering((10.0,3.5,1.0,3.0))[-1][6], "尾部高压分化")

    def test_zero_bb_does_not_create_infinity_or_false_ratio_signal(self):
        row = self.tiering((13.5,3.5,0,3.0))[-1]
        self.assertIsNone(row[9]); self.assertIsNone(row[14])
        self.assertNotIn(row[6], ["良性修复", "恶性传染迹象"])

    def test_tiering_40day_transmission_and_threshold_boundaries(self):
        days=pd.bdate_range("2026-01-01",periods=41)
        ccc=pd.Series(13.5,index=days); bb=pd.Series(3.0,index=days)
        b=pd.Series([2.0]*20+[3.0]*20+[3.5],index=days)
        hy=pd.Series(4.0,index=days); rates=pd.Series(4.0,index=days)
        row=ccc_tiering_history(ccc,b,bb,hy,rates)[-1]
        self.assertEqual(row[10],50); self.assertEqual(row[12],150)
        self.assertEqual(row[6],"阶梯传染预警")
        bb.iloc[-1]=2.99
        self.assertNotEqual(ccc_tiering_history(ccc,b,bb,hy,rates)[-1][6],"阶梯传染预警")

    def test_tiering_uses_common_sessions_and_no_future_window(self):
        days=pd.bdate_range("2026-01-01",periods=41)
        ccc=pd.Series(10.0,index=days); b=pd.Series(3.5,index=days)
        bb=pd.Series(2.0,index=days).drop(days[5]); hy=pd.Series(3.0,index=days)
        rates=pd.Series(4.0,index=days)
        rows=ccc_tiering_history(ccc,b,bb,hy,rates)
        self.assertEqual(len(rows),40)
        self.assertEqual(rows[19][6], "样本不足")
        self.assertIsNotNone(rows[20][4]); self.assertIsNone(rows[-1][12])
        prefix=ccc_tiering_history(ccc.iloc[:30],b.iloc[:30],bb.loc[:days[29]],hy.iloc[:30],rates.iloc[:30])
        self.assertEqual(prefix,rows[:len(prefix)])

    def test_ccc_requires_weak_credit_itself_to_widen(self):
        days = pd.bdate_range("2026-01-01", periods=21)
        ccc = pd.Series([10.0]*20 + [10.5], index=days)
        hy = pd.Series(3.0, index=days)
        treasury = pd.Series(4.0, index=days)
        self.assertEqual(ccc_history(ccc, hy, treasury)[-1][-1], "CCC 率先承压")
        self.assertEqual(ccc_history(ccc*0+10, hy.where(hy.index != days[-1], 2.4), treasury)[-1][-1], "常态波动")
        self.assertEqual(ccc_history(ccc, hy, treasury)[19][-1], "样本不足")

    def test_ccc_uses_common_sessions(self):
        days = pd.bdate_range("2026-01-01", periods=21)
        values = pd.Series(10.0, index=days)
        hy = pd.Series(3.0, index=days).drop(days[5])
        rows = ccc_history(values, hy, values)
        self.assertEqual(len(rows), 20)
        self.assertEqual(rows[-1][-1], "样本不足")

    def test_curve_crossings_use_zero_not_arbitrary_confirmation_days(self):
        days = pd.bdate_range("2026-01-01", periods=6)
        long = pd.Series(4.0, index=days)
        short = pd.Series([4.0,4.01,4.0,3.99,4.01,4.0], index=days)
        rows = curve_history(long, short)
        self.assertEqual([row[8] for row in rows], ["","当日进入倒挂","当日脱离倒挂","","当日进入倒挂","当日脱离倒挂"])
        self.assertEqual(rows[-1][9], days[-1].strftime("%Y-%m-%d"))
        self.assertEqual(rows[-1][6], "持平")
        self.assertEqual(rows[3][10]["days_since_exit"],2)
        self.assertIsNone(rows[4][10]["days_since_exit"])
        self.assertEqual(rows[-1][10]["days_since_exit"],1)

    def test_curve_steepening_direction(self):
        days = pd.bdate_range("2026-01-01", periods=21)
        cases = [(3.8,4.4,"牛陡：短端下降更快"), (4.5,5.1,"熊陡：长端上升更快"), (4.2,4.8,"双向变陡：长升短降")]
        for end_long, end_short, state in cases:
            long = pd.Series([4.0]*20 + [end_long], index=days)
            short = pd.Series([5.0]*20 + [end_short], index=days)
            self.assertEqual(curve_history(long, short)[-1][7], state)

    def test_curve_all_movement_directions_and_one_end_unchanged(self):
        cases=[(-10,-30,"牛陡：短端下降更快"),(0,-1,"牛陡：短端下降更快"),
               (30,10,"熊陡：长端上升更快"),(1,0,"熊陡：长端上升更快"),
               (-30,-10,"牛平：长端下降更快"),(-1,0,"牛平：长端下降更快"),
               (10,30,"熊平：短端上升更快"),(0,1,"熊平：短端上升更快"),
               (10,-10,"双向变陡：长升短降"),(-10,10,"双向变平：长降短升"),
               (30,30,"同幅上行：利差不变"),(-30,-30,"同幅下行：利差不变"),(0,0,"收益率基本未变")]
        for dl,ds,expected in cases:
            with self.subTest(dl=dl,ds=ds):
                self.assertEqual(curve_movement(dl,ds),expected)

    def test_curve_monthly_reference_and_prefix_do_not_use_future_data(self):
        days=pd.bdate_range("2025-01-01","2025-03-10")
        long=pd.Series([4.0+i/100 for i in range(len(days))],index=days)
        short=pd.Series(4.0,index=days)
        full=curve_history(long,short)
        cut=days.get_loc(pd.Timestamp("2025-02-10"))+1
        self.assertEqual(curve_history(long.iloc[:cut],short.iloc[:cut]),full[:cut])
        feb=next(r for r in full if r[0].startswith("2025-02"))
        self.assertEqual(feb[10]["month"],"2025-01")
        january=(long.loc["2025-01"]-short.loc["2025-01"])*100
        self.assertAlmostEqual(feb[10]["month_spread"],january.mean(),places=4)
        self.assertEqual(full[-1][10]["month"],"2025-02")

    def test_curve_left_censored_inversion_and_missing_quotes(self):
        days=pd.bdate_range("2026-01-01",periods=22)
        long=pd.Series(4.0,index=days)
        short=pd.Series(5.0,index=days).drop(days[5])
        rows=curve_history(long,short)
        self.assertEqual(len(rows),21)
        self.assertEqual(rows[0][8],"")
        self.assertTrue(rows[-1][10]["inversion_censored"])
        self.assertEqual(rows[-1][10]["inversion_days"],21)
        self.assertIsNone(rows[19][10]["delta_spread"])
        self.assertEqual(rows[-1][10]["delta_spread"],0)
        self.assertIsNone(rows[-1][9])

    def test_sloos_is_dated_on_release_and_compares_quarters(self):
        dates = pd.to_datetime(["2026-01-01", "2026-04-01"])
        large, small = pd.Series([5.0, 6.0], index=dates), pd.Series([-5.0, -6.0], index=dates)
        release = {"2026-01": ["2026-02-02", "source"], "2026-04": ["2026-05-04", "source"]}
        rows = sloos_history(large, small, release)
        self.assertEqual(rows[-1], ["2026-05-04", 6.0, -6.0, "2026-04", "source", 1.0, -1.0])
        with self.assertRaises(ValueError):
            sloos_history(large, small, {"2026-01": release["2026-01"]})

    def test_sloos_keeps_1990_quarters_without_inventing_release_dates(self):
        dates=pd.to_datetime(["1990-04-01","1990-07-01","1990-10-01"])
        large=pd.Series([54.4,46.7,54.2],index=dates)
        small=pd.Series([52.7,33.9,40.7],index=dates)
        releases={"1990-10":["1990-11-05","verified-source"]}
        rows=sloos_history(large,small,releases,include_undated=True)
        self.assertEqual(len(rows),3)
        self.assertEqual(rows[0][:4],["1990-04-01",54.4,52.7,"1990-04"])
        self.assertEqual(rows[0][7],"quarter")
        self.assertIsNone(rows[0][5])
        self.assertAlmostEqual(rows[1][5],-7.7)
        self.assertEqual(rows[2][0],"1990-11-05")
        self.assertEqual(rows[2][7],"release")
        self.assertEqual(rows[2][4],"verified-source")

    def test_sloos_full_history_labels_latest_unverified_date(self):
        dates=pd.to_datetime(["1990-04-01","1990-07-01"])
        values=pd.Series([54.4,46.7],index=dates)
        rows=sloos_history(values,values,{},include_undated=True)
        self.assertEqual(len(rows),2)
        self.assertTrue(all(row[7]=="quarter" for row in rows))
