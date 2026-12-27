import json
import os
import unittest
from unittest.mock import patch

import pandas as pd

import sector_monitor as sector
from sector_monitor import build_ai_request, build_summary, make_analysis_bundle, prepare_frame


class SectorMonitorTest(unittest.TestCase):
    @patch("sector_monitor.download_csi", side_effect=TimeoutError)
    def test_cached_indicators_are_recomputed_after_timeout(self, _download):
        rows = pd.DataFrame({
            "Date": pd.bdate_range("2023-01-02", periods=510),
            "Code": "930708", "Close": range(1000, 1510), "Robust_Log_Trend": -1,
        })
        with patch.object(sector, "CSV_PATH"), patch.object(pd, "read_csv", return_value=rows):
            cached = sector.load_cached()["930708"]
        data = prepare_frame(sector.download_sector("930708", cached))
        self.assertEqual(len(data), len(rows))
        self.assertIn("缓存", data.attrs["warning"])
        self.assertTrue(data["Robust_Log_Trend"].gt(0).all())

    @patch("sector_monitor.WEB_JSON_PATH")
    @patch("sector_monitor.request_ai_analysis", return_value=({}, "DeepSeek", "model", None))
    @patch("sector_monitor.export_data")
    @patch("sector_monitor.download_csi")
    @patch("sector_monitor.load_cached")
    def test_same_day_correction_preserves_history_and_skips_unchanged(self, load, fetch, export, ai, previous):
        code = "930708"
        end = pd.Timestamp.now(tz=sector.SHANGHAI).tz_localize(None).normalize() - pd.Timedelta(days=1)
        dates = pd.bdate_range(end=end, periods=510)
        cached = pd.DataFrame({"Close": 1000.0, "Amount": 100.0}, index=dates).reindex(columns=sector.RAW_COLUMNS)
        load.return_value = {code: cached}
        previous.read_text.return_value = json.dumps({
            "latest_a_share_date": dates[-1].date().isoformat(),
            "indices": [{"code": code, "source": "中证指数", "quality": {"note": sector.UPDATED_NOTE}}],
        })
        fetch.return_value = pd.DataFrame({"Close": [1000.0]}, index=dates[-1:])
        with patch.object(sector, "INDEXES", {code: sector.INDEXES[code]}):
            self.assertFalse(sector.job())
            ai.assert_not_called()
            fetch.return_value["Close"] = 1001.0
            self.assertTrue(sector.job())
            result = export.call_args.args[0][code]
            self.assertEqual(len(result), len(cached))
            self.assertEqual(result.iloc[-1]["Amount"], 100.0)
            self.assertEqual(result.iloc[-1]["Close"], 1001.0)
            fetch.return_value["Close"] = -1.0
            fallback = sector.download_sector(code, cached)
            self.assertIn("warning", fallback.attrs)
            self.assertEqual(fallback.iloc[-1]["Close"], 1000.0)

    def test_indicators_and_summary_are_continuous(self):
        dates = pd.bdate_range("2023-01-02", periods=260)
        frame = pd.DataFrame(
            {
                "High": range(1010, 1270),
                "Low": range(990, 1250),
                "Close": range(1000, 1260),
                "Amount": [1_000_000_000] * 260,
            },
            index=dates,
        )
        summary = build_summary(prepare_frame(frame))
        self.assertAlmostEqual(summary["amount_ratio20"], 1)
        self.assertAlmostEqual(summary["estimated_inflow_billion"], 0.5)
        self.assertAlmostEqual(summary["estimated_outflow_billion"], 0.5)
        self.assertAlmostEqual(summary["money_flow_ratio_pct"], 0)
        self.assertAlmostEqual(summary["estimated_net_flow_5_billion"], 0)
        self.assertAlmostEqual(summary["estimated_net_flow_20_billion"], 0)
        self.assertAlmostEqual(summary["flow_confidence_pct"], 100)
        self.assertGreater(summary["ema20"], summary["ema50"])
        self.assertEqual(summary["trend"], "多头排列")

    def test_deepseek_request_enables_thinking(self):
        old = os.environ.pop("OPENAI_BASE_URL", None)
        try:
            _, payload, _, provider = build_ai_request({})
        finally:
            if old is not None:
                os.environ["OPENAI_BASE_URL"] = old
        self.assertEqual(provider, "DeepSeek")
        self.assertEqual(payload["thinking"], {"type": "enabled"})
        self.assertEqual(payload["reasoning_effort"], "high")
        self.assertGreaterEqual(payload["max_tokens"], 6000)
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertIn("严禁称为主力资金", payload["messages"][0]["content"])

    def test_ai_evidence_uses_backend_value(self):
        sections = {key: "审慎观察。" for key in ("today", "rotation", "confirmation", "risks", "next")}
        bundle = make_analysis_bundle(
            sections,
            [{"code": "931743", "metric": "daily_return_pct"}, {"code": "bad", "metric": "trend"}],
            {"931743": {"daily_return_pct": 1.23}},
        )
        self.assertEqual(bundle["evidence"][0]["value"], 1.23)
        self.assertEqual(len(bundle["evidence"]), 1)
        with self.assertRaises(ValueError):
            make_analysis_bundle({**sections, "today": "上涨1%。"}, [], {})


if __name__ == "__main__":
    unittest.main()
