import unittest
from datetime import date

import numpy as np
import pandas as pd

from scripts.diagnose_etf_close import status_for_day

DAY = date(2026, 12, 21)
SYMBOL = "1617.T"


def frame(close=101., adj=101.):
    return pd.DataFrame({"Open": [100.], "High": [102.], "Low": [99.], "Close": [close],
                         "Adj Close": [adj], "Volume": [50.]}, index=pd.DatetimeIndex([DAY]))


class TestCloseProbe(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(status_for_day(frame(), SYMBOL, DAY), "valid")

    def test_adjusted_is_not_close(self):
        self.assertEqual(status_for_day(frame(np.nan), SYMBOL, DAY), "missing_close_adj_present")
        self.assertEqual(status_for_day(frame(np.nan, np.nan), SYMBOL, DAY), "missing_close")

    def test_date_and_duplicates(self):
        self.assertEqual(status_for_day(frame(), SYMBOL, date(2026, 12, 22)), "missing_date")
        self.assertEqual(status_for_day(pd.concat([frame(), frame()]), SYMBOL, DAY), "duplicate_date")

    def test_bad_ohlc(self):
        self.assertEqual(status_for_day(frame(200.), SYMBOL, DAY), "invalid_ohlcv")

    def test_multi_index(self):
        data = frame()
        data.columns = pd.MultiIndex.from_product([data.columns, [SYMBOL]])
        self.assertEqual(status_for_day(data, SYMBOL, DAY), "valid")
        self.assertEqual(status_for_day(data.swaplevel(axis=1), SYMBOL, DAY), "valid")

    def test_timezone(self):
        data = frame()
        data.index = pd.DatetimeIndex(["2026-12-20T15:00:00Z"])
        self.assertEqual(status_for_day(data, SYMBOL, DAY), "valid")


if __name__ == "__main__":
    unittest.main()
