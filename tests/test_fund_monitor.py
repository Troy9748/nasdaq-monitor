import json
import unittest
from unittest.mock import patch

from fund_monitor import build_fund, build_stock, merge_history, parse_holdings

from fund_monitor import FUND_SECTORS, SKIP_LIVE_STOCK_HISTORY, analyze_stocks, enrich_series, keyed_analysis_items, max_drawdown, normalize_sections, parse_json_object, period_return, supported_stock_history_market, yahoo_ticker


class FundMonitorTest(unittest.TestCase):
    def test_merge_history_preserves_prefix_and_recalculates_across_gaps(self):
        cached = [{"date": "2025-01-01", "value": 1}, {"date": "2025-01-03", "value": 4}]
        rows = [{"date": "2025-01-03", "value": 3}, {"date": "2025-01-02", "value": 2},
                {"date": "2025-01-04", "value": 0}, {"date": "2099-01-01", "value": 5}]
        result = merge_history(cached, rows)
        self.assertEqual([row["value"] for row in result], [1, 2, 3])
        self.assertEqual(result[-1]["daily_return_pct"], 50)
        with self.assertRaises(ValueError):
            merge_history(cached, [])

    @patch("fund_monitor.parse_holdings", side_effect=TimeoutError())
    @patch("fund_monitor.parse_fund")
    @patch("fund_monitor.FUND_DIR")
    def test_holdings_timeout_does_not_lose_new_nav(self, directory, parse_fund, _holdings):
        cached = {"series": [{"date": "2025-01-01", "value": 1}], "holdings": [{"stock_id": "105.AAPL"}]}
        (directory / "017641.json").read_text.return_value = json.dumps(cached)
        parse_fund.return_value = {"series": [{"date": "2025-01-02", "value": 2}], "asset_allocation": {}}
        fund = build_fund("017641")
        self.assertEqual(fund["summary"]["latest_date"], "2025-01-02")
        self.assertEqual(fund["holdings"], cached["holdings"])
        self.assertEqual(len(fund["series"]), 2)
        self.assertEqual(fund["nav_source"], "eastmoney")
        parse_fund.return_value = {"series": [{"date": "2024-12-31", "value": 2}], "asset_allocation": {}}
        self.assertEqual(build_fund("017641")["nav_source"], "cached")

    @patch("fund_monitor.request_bytes")
    def test_holdings_do_not_mix_quarters(self, request):
        request.return_value = "".join(
            f"截止至：2025-{day}<tr><td>1</td><td>{code}</td><td>stock</td><td></td><td></td><td></td><td>{weight}%</td></tr>"
            for day, code, weight in (("06-30", "NEW", "5"), ("03-31", "OLD", "8"))
        ).encode()
        date, holdings = parse_holdings("017641")
        self.assertEqual(date, "2025-06-30")
        self.assertEqual([h["code"] for h in holdings], ["NEW"])

    @patch("fund_monitor.request_bytes")
    @patch("fund_monitor.load_cached_stock")
    def test_expired_stock_budget_skips_network(self, load, request):
        load.return_value = {"series": [{"date": "2025-01-01", "value": 1}]}
        stock = build_stock({"stock_id": "105.AAPL", "code": "AAPL", "name": "Apple"}, deadline=0)
        request.assert_not_called()
        self.assertEqual(stock["summary"]["latest_date"], "2025-01-01")

    def test_all_user_funds_have_a_sector(self):
        self.assertEqual(len(FUND_SECTORS), 29)
        self.assertEqual(len(set(FUND_SECTORS)), 29)

    def test_nav_metrics_are_continuous(self):
        series = enrich_series([{"date": f"2026-01-{day:02d}", "value": 100 + day} for day in range(1, 29)])
        self.assertIsNotNone(series[-1]["ma20"])
        self.assertGreater(period_return(series, 5), 0)
        self.assertEqual(max_drawdown(series), 0)

    def test_supported_foreign_stock_history_markets(self):
        self.assertTrue(supported_stock_history_market("000660"))
        self.assertTrue(supported_stock_history_market("005930"))
        self.assertTrue(supported_stock_history_market("105.NVDA"))
        self.assertTrue(supported_stock_history_market("106.BRK_B"))
        self.assertTrue(supported_stock_history_market("116.09899"))

    def test_yahoo_ticker_maps_foreign_holdings(self):
        self.assertEqual(yahoo_ticker("000660", "000660"), "000660.KS")
        self.assertEqual(yahoo_ticker("005930", "005930"), "005930.KS")
        self.assertEqual(yahoo_ticker("106.BRK_B", "BRK_B"), "BRK-B")

    def test_rate_limited_holdings_are_cache_only(self):
        self.assertEqual(SKIP_LIVE_STOCK_HISTORY, {"106.BRK_B", "000660", "005930"})

    def test_parse_json_object_tolerates_wrapped_json(self):
        self.assertEqual(parse_json_object("```json\n{\"ok\": true}\n```")["ok"], True)
        self.assertEqual(parse_json_object("说明：\n{\"ok\": true}\n结束")["ok"], True)

    def test_keyed_analysis_items_accepts_dict_or_list(self):
        self.assertEqual(dict(keyed_analysis_items({"001": {"ok": True}}, "code"))["001"]["ok"], True)
        self.assertEqual(dict(keyed_analysis_items([{"code": "001", "ok": True}, []], "code"))["001"]["ok"], True)

    def test_normalize_sections_accepts_lists(self):
        sections = normalize_sections(["a", {"text": "b"}], ("first", "second"))
        self.assertEqual(sections, {"first": "a", "second": "b"})

    def test_stock_deepseek_analysis_is_off_by_default(self):
        analysis = analyze_stocks([{"stock_id": "x", "name": "X", "news": [], "summary": {}, "financial": None}])
        self.assertEqual(analysis["x"]["source"], "规则分析")


if __name__ == "__main__":
    unittest.main()
