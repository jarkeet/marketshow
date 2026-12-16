import unittest
import numpy as np
import pandas as pd
import market_radar_stages as stages


class StageTests(unittest.TestCase):
    def setUp(self):
        self.days=pd.bdate_range("2017-01-01",periods=420)
        self.x=pd.DataFrame(dict(close=100.,val=.6,risk=0.,trend=-1.),index=self.days)
        self.flags=pd.DataFrame(dict(S=False,B=False),index=self.days)
        self.core=pd.Series(50.,index=self.days)
        self.x.iloc[300,1]=.10
        self.core.iloc[321]=15.
        self.x.iloc[325:340,0]=104.
        self.flags.iloc[327,0]=True

    def run_track(self):
        return stages.track(self.x,self.flags,self.core)

    def test_coverage_message_uses_observation_day_only(self):
        market = pd.DataFrame(dict(count=[34,26,28,40], breadth20=.4, breadth=.3,
                                   trend=-1., core=29., val=.5, ma20=.01), index=self.days[:4])
        history = stages.environment(market)
        self.assertEqual(history.iat[1], "数据不足")
        self.assertNotEqual(history.iat[2], "数据不足")
        for i, expected in [(1,28), (2,None)]:
            view = dict(env={}, items=[])
            stages.attach(view, market, market.index[i], (history, {}))
            self.assertEqual(view["env"].get("required_count"), expected)

    def test_memory_promotion_and_expiration(self):
        result=self.run_track()
        self.assertEqual(result.level.iloc[[300,321,325,327,337,402]].tolist(),[1,2,3,4,3,0])
        self.assertEqual(stages.describe(result,self.days[330])["support"],"同组强势")
        self.assertEqual(stages.describe(result,self.days[330])["seed"],str(self.days[321].date()))

    def test_no_future_and_dynamic_limits(self):
        first=self.run_track().iloc[:330]
        self.x.iloc[330:,0]=170
        self.core.iloc[330:]=1.
        self.flags.iloc[330:]=True
        pd.testing.assert_frame_equal(first,self.run_track().iloc[:330])
        self.assertAlmostEqual(first.threshold.iat[-1],.35)
        self.assertAlmostEqual(first.hurdle.iat[299],.015)
        self.x.val=.08
        self.assertAlmostEqual(self.run_track().threshold.iat[300],.15)

    def test_gap_and_risk_reset(self):
        self.x.iloc[326,2]=1.
        self.assertEqual(self.run_track().level.iloc[326:328].tolist(),[6,0])
        self.x.iloc[326,0]=np.nan
        self.assertEqual(self.run_track().level.iloc[326:328].tolist(),[7,0])

    def test_lost_floor_and_stale_panic(self):
        self.x.iloc[328,0]=95.
        self.assertEqual(self.run_track().level.iat[328],2)
        self.x.iloc[300,1]=.8
        self.x.iloc[341,1]=.10
        self.assertEqual(self.run_track().level.iat[341],1)
