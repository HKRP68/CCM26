import unittest
from types import SimpleNamespace
from services.franchise_draft_pricing import base_price, performance, adjustment, quote, aggregate

class PriceTests(unittest.TestCase):
    def test_base_prices(self):
        self.assertEqual(base_price(96),2300)
        self.assertEqual(base_price(80),150)
        self.assertEqual(base_price(95),2100)
        self.assertEqual(quote(96,'Batsman',{}, {})['price_lakh'],2300)

    def test_small_sample_is_neutral(self):
        s=dict(matches=3,bat_innings=3,bat_runs=300,bat_balls=100)
        self.assertEqual(adjustment(s,96,'Batsman'),0)

    def test_batter_quality_and_recent_weight(self):
        high=dict(matches=15,bat_innings=15,bat_runs=750,bat_balls=375,bat_outs=10,
                  fifties=8,ducks=0,bat_fours=90,bat_sixes=40)
        low=dict(matches=15,bat_innings=15,bat_runs=120,bat_balls=150,bat_outs=15,ducks=5)
        self.assertGreater(performance(high,'Batsman'),performance(low,'Batsman'))
        self.assertGreater(quote(96,'Batsman',high,low)['price_lakh'],quote(96,'Batsman',low,high)['price_lakh'])
        self.assertEqual(quote(96,'Batsman',high,low)['price_lakh']%50,0)

    def test_bowling_economy_and_wickets(self):
        high=dict(matches=15,bowl_innings=15,bowl_wickets=30,bowl_balls=300,bowl_runs=250,three_fers=5)
        low=dict(matches=15,bowl_innings=15,bowl_wickets=0,bowl_balls=300,bowl_runs=700)
        self.assertGreater(performance(high,'Bowler'),90)
        self.assertLess(performance(low,'Bowler'),10)
        self.assertLessEqual(adjustment(high,96,'Bowler'),450)
        self.assertGreaterEqual(adjustment(low,96,'Bowler'),-300)

    def test_all_rounder_blend(self):
        s=dict(matches=15,bat_innings=15,bat_runs=750,bat_balls=375,bat_outs=10,
               bowl_innings=15,bowl_balls=300,bowl_runs=700)
        b,w=performance(s,'Batsman'),performance(s,'Bowler')
        self.assertAlmostEqual(performance(s,'All-rounder'),.65*max(b,w)+.35*min(b,w))

    def test_floor_and_aggregation(self):
        s=aggregate([SimpleNamespace(matches=2,bat_runs=30),SimpleNamespace(matches=5,bat_runs=70)])
        self.assertEqual(s['matches'],7)
        self.assertEqual(s['bat_runs'],100)
        self.assertGreaterEqual(quote(70,'Bowler',s,s)['price_lakh'],50)

if __name__=='__main__':unittest.main()
