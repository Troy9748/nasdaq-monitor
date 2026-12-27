import unittest
from unittest.mock import patch

import pandas as pd

import monitor


class MarketContextTest(unittest.TestCase):
    def test_late_partial_release_preserves_cache_and_source(self):
        dates = pd.date_range("2026-12-21", periods=4)
        stored = pd.DataFrame(
            {"VXN": [18., 20.], "Treasury10Y": [4., 5.], "BreadthEMA200Pct": [60., 64.]},
            index=dates[[0, 2]],
        )
        yahoo = pd.DataFrame({"VXN": 99., "VXNSource": "Yahoo（临时）"}, index=dates)

        def fred(series_id):
            if series_id == "DGS10":
                raise TimeoutError
            return pd.Series([22.], index=dates[[1]])

        def secondary(column):
            if column == "VXN":
                return pd.Series([90., 21.], index=dates[:2])
            return pd.Series([5.1], index=dates[3:])

        with (
            patch("monitor.load_context_history", return_value=stored),
            patch("monitor.load_previous_context", return_value={"breadth": {"as_of": "2026-12-16"}}),
            patch("monitor.download_fred_series", side_effect=fred),
            patch("monitor._official_context", side_effect=secondary),
            patch("monitor.download_recent_context", return_value=yahoo),
            patch("monitor.download_benchmark_history", side_effect=TimeoutError),
            patch("monitor.download_component_rows", return_value=[]),
            patch("monitor._component_symbols", side_effect=TimeoutError),
        ):
            history, context = monitor.build_market_context(market_date=dates[-1].date())
        self.assertEqual(history["VXN"].tolist(), [18., 22., 20., 99.])
        self.assertEqual(history.at[dates[2], "BreadthEMA200Pct"], 64.)
        self.assertEqual(context["vxn"]["source"], "Yahoo（临时）")
        self.assertEqual(context["treasury10y"]["source"], "美国财政部")
        self.assertIsNone(context["breadth"])

    def test_breadth_uses_exact_day_and_membership(self):
        dates = pd.bdate_range("2026-01-01", periods=245)
        symbols = [f"S{i}" for i in range(100)]
        close = pd.DataFrame({name: range(1, 246) for name in symbols}, index=dates)
        close.iloc[-2, 0] = None
        close.iloc[-1, 1:] = 1
        history = pd.DataFrame({"BreadthEMA200Pct": [70.]}, index=dates[-3:-2])
        with (
            patch("monitor.download_component_rows", return_value=[]),
            patch("monitor._component_symbols", side_effect=lambda d: symbols if d == dates[-1] else symbols[:-2]),
            patch("monitor._component_closes", return_value=close) as download,
        ):
            result, current = monitor._update_breadth(history, dates[-1], dates, {})
        download.assert_called_once()
        self.assertEqual(result.at[dates[-2], "BreadthSampleSize"], 97)
        self.assertEqual(result.at[dates[-2], "BreadthEMA200Pct"], 100.)
        self.assertEqual(current["sample_size"], 100)
        self.assertEqual(current["above_ema200_pct"], 1.)

    def test_partial_benchmark_result_only_repairs_same_instrument(self):
        date = pd.Timestamp("2026-12-24")
        data = pd.DataFrame({("Close", "^GSPC"): [7000.], ("Close", "^NDXE"): [None]}, index=[date])
        with (
            patch("monitor.yf.download", return_value=data),
            patch("monitor.download_fred_series", return_value=pd.Series([4.], index=[date])) as fred,
            patch("monitor._nasdaq_equal_weight", return_value=pd.Series([9000.], index=[date])),
        ):
            result = monitor.download_benchmark_history(market_date=date.date())
        fred.assert_called_once_with("DTB3")
        self.assertEqual(result.at[date, "SP500"], 7000.)
        self.assertEqual(result.at[date, "NDXEqualWeight"], 9000.)
        self.assertTrue(pd.isna(result.at[date, "Russell2000"]))
        self.assertTrue(pd.isna(result.at[date, "QQQ"]))

    def test_no_rolling_back_endpoints_or_inventing_observations(self):
        dates = pd.bdate_range("2025-01-01", periods=270)
        data = pd.DataFrame({"Close": range(100, 370)}, index=dates)
        history = pd.DataFrame({"SP500": 50., "QQQ": 60., "Treasury3M": 4., "BreadthEMA200Pct": 50.}, index=dates)
        history.iloc[-1, 0] = None
        history.iloc[25:, 2] = None
        history.iloc[-6, 3] = None
        context = {"breadth": {"as_of": str(dates[-1].date())}}
        summary = monitor.build_relative_strength(data, history)
        self.assertIsNone(summary["benchmarks"]["SP500"]["excess_return_pct"]["1年"])
        self.assertIsNone(summary["qqq_cash_excess_1y_pct"])
        monitor.enrich_breadth_context(data, history, context)
        self.assertIsNone(context["breadth"]["acceleration_5d_pct_points"])
