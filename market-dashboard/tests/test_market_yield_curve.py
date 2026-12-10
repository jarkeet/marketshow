import copy
import unittest
from unittest.mock import patch, Mock

import pandas as pd

from market_yield_curve import curve_water, manual_shape, manual_curve_history, manual_decision, build_curve_rules, supplement_treasury_tail


class ManualCurveTests(unittest.TestCase):
    def history(self):
        days=pd.bdate_range("2024-01-01",periods=100)
        long=pd.Series([4.0]*60+[3.8]*40,index=days)
        short=pd.Series([5.0]*60+[3.0]*40,index=days)
        return manual_curve_history(long,short)

    def test_five_static_levels_and_inclusive_150(self):
        cases=[(-50.01,"深度倒挂"),(-50,"轻度倒挂"),(-0.01,"轻度倒挂"),(0,"平坦 / 临界带"),
               (49.99,"平坦 / 临界带"),(50,"正常陡峭"),(150,"正常陡峭"),(150.01,"极端陡峭")]
        for value,label in cases: self.assertEqual(curve_water(value),label)

    def test_four_shapes_do_not_force_mixed_or_stationary_endpoints(self):
        for a,b,label in [(10,30,"熊平"),(-30,-10,"牛平"),(-10,-30,"牛陡"),(30,10,"熊陡"),
                          (0,-10,"混合 / 单端变化"),(10,-10,"混合 / 单端变化"),(10,10,"利差未变")]:
            self.assertEqual(manual_shape(a,b),label)

    def test_duration_filter_deep_exit_and_two_windows(self):
        rows=self.history()
        self.assertFalse(rows[0][10]["confirmed_inversion"])
        confirmed=next(r for r in rows if r[10]["confirmed_inversion"])
        self.assertGreaterEqual(confirmed[10]["inversion_calendar_days"],30)
        exit_row=rows[60]
        self.assertTrue(exit_row[10]["recent_deep_exit"])
        self.assertEqual(exit_row[10]["last_deep_exit"],exit_row[0])
        self.assertTrue(exit_row[10]["windows"]["20"]["rapid_bull"])
        self.assertTrue(exit_row[10]["windows"]["60"]["rapid_bull"])
        self.assertEqual(exit_row[10]["static"],"正常陡峭")

    def test_red_priority_and_strict_credit_thresholds(self):
        three=self.history()[60]; two=copy.deepcopy(three); two[1]=10
        date=three[0]
        self.assertEqual(manual_decision(two,three,[date,501])['id'],'crisis')
        self.assertEqual(manual_decision(two,three,[date,500])['id'],'await_credit')
        self.assertEqual(manual_decision(two,three,sloos=[date,20,21,'2024-01','',None,None,'release'])['id'],'crisis')
        self.assertEqual(manual_decision(two,three,sloos=[date,20,20,'2024-01','',None,None,'release'])['id'],'await_credit')

    def test_future_stale_and_unverified_credit_never_confirm(self):
        three=self.history()[60]; date=pd.Timestamp(three[0]); two=copy.deepcopy(three)
        for hy in [[str((date+pd.Timedelta(days=1)).date()),600],[str((date-pd.Timedelta(days=8)).date()),600]]:
            self.assertEqual(manual_decision(two,three,hy)['id'],'await_credit')
        quarterly=[three[0],60,60,'2024-01','',None,None,'quarter']
        self.assertEqual(manual_decision(two,three,sloos=quarterly)['id'],'await_credit')

    def test_point_in_time_join_excludes_future_credit_and_undated_sloos(self):
        rows=self.history(); target=rows[60][0]
        sources={'curve3':{'rows':rows[:61]},'curve2':{'rows':copy.deepcopy(rows[:61])},
                 'credit':{'rows':[[rows[61][0],600]]},
                 'sloos':{'rows':[[rows[50][0],60,60,'2024-01','',None,None,'quarter']]}}
        result=build_curve_rules(sources)['rows'][-1]
        self.assertEqual(result[0],target)
        self.assertEqual(result[1]['20']['id'],'await_credit')
        self.assertIsNone(result[1]['credit']['hy_date'])
        self.assertIsNone(result[1]['credit']['sloos_date'])

    def test_manual_history_prefix_invariance_and_missing_latest_raw_rates(self):
        days=pd.bdate_range('2024-01-01',periods=85)
        long=pd.Series(4.0,index=days); short=pd.Series([5.0]*60+[3.0]*25,index=days)
        spread=long-short
        full=manual_curve_history(long,short,spread)
        self.assertEqual(manual_curve_history(long.iloc[:65],short.iloc[:65],spread.iloc[:65]),full[:65])
        missing=manual_curve_history(long.iloc[:-1],short.iloc[:-1],spread)
        self.assertEqual(missing[-1][0],str(days[-1].date()))
        self.assertEqual(missing[-1][1],100)
        self.assertIsNone(missing[-1][2])
        self.assertEqual(missing[-1][10]['windows']['20']['shape'],'样本不足')

    def test_official_spread_survives_inconsistent_raw_endpoints(self):
        days=pd.bdate_range('2024-01-01',periods=25)
        long=pd.Series(4.0,index=days);short=pd.Series(3.0,index=days)
        spread=long-short;spread.iloc[-1]=0.9
        row=manual_curve_history(long,short,spread)[-1]
        self.assertEqual(row[1],90)
        self.assertIsNone(row[2])
        self.assertIsNone(row[3])
        self.assertEqual(row[10]['source_mismatch_bp'],10)
        self.assertEqual(row[10]['windows']['20']['shape'],'样本不足')

    @patch('market_yield_curve.requests.get')
    def test_treasury_tail_only_supplements_missing_new_dates(self,get):
        days=pd.to_datetime(['2024-01-02','2024-01-03'])
        long=pd.Series([4.0],index=days[:1]);short=pd.Series([3.0],index=days[:1])
        spread=pd.Series([1.0,0.9],index=days)
        get.return_value=Mock(content=b'Date,10 Yr,2 Yr,3 Mo\n01/02/2024,9,9,9\n01/03/2024,4.1,3.2,3.3\n01/04/2024,4.2,3.1,3.0\n')
        actual_long,actual_short=supplement_treasury_tail(long,short,spread,'DGS2')
        self.assertEqual(actual_long.tolist(),[4.0,4.1])
        self.assertEqual(actual_short.tolist(),[3.0,3.2])
        self.assertEqual(len(actual_long),2)
        get.assert_called_once()

    def test_primary_not_sentinel_and_no_automatic_recovery_bear(self):
        three=self.history()[-1];two=copy.deepcopy(three);two[1]=-100
        self.assertEqual(manual_decision(two,three)['static'],'正常陡峭')
        self.assertEqual(manual_decision(two,three)['id'],'hiking_divergence')
        two[1]=20;three[10]['windows']['20']['shape']='熊陡'
        self.assertEqual(manual_decision(two,three)['id'],'bear_unknown')

    def test_short_inversion_is_not_confirmed_and_exact_zero_not_divergence(self):
        three=self.history()[5];two=copy.deepcopy(three);two[1]=20
        self.assertEqual(manual_decision(two,three)['id'],'noise')
        three=self.history()[-1];two=copy.deepcopy(three);two[1]=0
        self.assertNotIn(manual_decision(two,three)['id'],['hiking_divergence','easing_divergence'])

    def test_recent_deep_exit_expires_and_exact_minus50_is_not_deep(self):
        days=pd.bdate_range('2024-01-01',periods=150)
        long=pd.Series([4.0]*60+[3.8]*90,index=days)
        short=pd.Series([5.0]*60+[3.0]*90,index=days)
        rows=manual_curve_history(long,short)
        self.assertTrue(rows[120][10]['recent_deep_exit'])
        self.assertFalse(rows[121][10]['recent_deep_exit'])
        near=pd.Series([4.5]*60+[3.0]*90,index=days)
        self.assertFalse(manual_curve_history(long,near)[60][10]['recent_deep_exit'])

    def test_green_requires_complete_calm_credit_and_not_recovery_by_guess(self):
        three=copy.deepcopy(self.history()[-1]);two=copy.deepcopy(three);date=three[0]
        three[10]['windows']['20'].update(shape='牛陡',rapid_bull=False)
        three[10]['recent_deep_exit']=False
        bb=[date,0,1000,300,None,None,'',200,350,5,0,24,None,None,0]
        sl=[date,20,20,'2024-01','',None,None,'release']
        self.assertEqual(manual_decision(two,three,[date,399],sl,bb)['id'],'expansion')
        self.assertNotEqual(manual_decision(two,three,[date,400],sl,bb)['id'],'expansion')
        self.assertNotEqual(manual_decision(two,three,[date,399],None,bb)['id'],'expansion')
        bb[11]=25
        self.assertNotEqual(manual_decision(two,three,[date,399],sl,bb)['id'],'expansion')


if __name__=='__main__': unittest.main()
