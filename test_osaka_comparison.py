import unittest
from datetime import date
from market_data.osaka_comparison import compare_osaka

class TestOsakaComparison(unittest.TestCase):
    def setUp(self):
        self.day = date(2026,11,27)
        self.trading_day = date(2026,11,30)
        self.data = dict(source="manual", product="OSE_NIKKEI_225_FUTURES_LARGE",
            official_closes_verified=True, ose_trading_date_verified=True,
            derived_publication_allowed=True, manual_review_required=False, trading_date="2026-11-30", evaluation_base_date="2026-11-27",
            contract_month="2026-12", day_contract_month="2026-12",
            comparison_basis="night_close_vs_day_close",
            day_quote_datetime="2026-11-27T15:45:00+09:00",
            quote_datetime="2026-11-28T06:00:00+09:00",
            value=58970, previous_close=58830)
    def test_valid(self):
        self.assertAlmostEqual(compare_osaka(self.data,self.day,self.trading_day)["change_pct"], 140/58830*100)
    def test_invalid(self):
        for key,value in [("day_contract_month","2027-03"),("previous_close",0),
            ("value",float("nan")),("value",True),("trading_date","2026-11-27"),("evaluation_base_date","2026-11-26"),
            ("quote_datetime","2026-11-28T06:00:00"),("comparison_basis","settlement"),
            ("value",70000),("source",""), ("product","mini"),
            ("official_closes_verified",False), ("ose_trading_date_verified",False),
            ("derived_publication_allowed",False), ("manual_review_required",True)]:
            with self.subTest(key=key,value=value), self.assertRaises(ValueError):
                compare_osaka(dict(self.data,**{key:value}),self.day,self.trading_day)

    def test_missing_price_and_anomaly_boundary(self):
        missing = dict(self.data)
        del missing["value"]
        with self.assertRaises(KeyError):
            compare_osaka(missing, self.day, self.trading_day)
        for value in (57000, 63000):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "large change"):
                compare_osaka(dict(self.data, previous_close=60000, value=value), self.day, self.trading_day)

    def test_unlisted_contract_month(self):
        with self.assertRaisesRegex(ValueError, "listed range"):
            compare_osaka(
                dict(self.data, contract_month="2099-12", day_contract_month="2099-12"),
                self.day, self.trading_day,
            )
