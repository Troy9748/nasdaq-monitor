import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const readJson = async (name) => JSON.parse(await readFile(new URL(`../public/data/${name}`, import.meta.url), "utf8"));

test("generated data satisfies the dashboard contract", async () => {
  const [market, context, analysis] = await Promise.all([
    readJson("nasdaq100.json"),
    readJson("context.json"),
    readJson("analysis.json"),
  ]);

  assert.equal(market.latest_date, market.summary.market_date);
  assert.equal((await readJson("health.json")).data.market_date, market.latest_date);
  assert.equal(market.series.length, context.series.length);
  assert.ok(market.series.every((point, i, rows) => point.date === context.series[i].date &&
    point.close > 0 && (!i || point.date > rows[i - 1].date)));
  const audit = market.summary.context.calibration;
  if (audit?.status) {
    assert.equal(audit.missing_rows, 0);
    assert.equal(audit.pending_rows + audit.supplemental_rows, market.series.filter(p => p.is_provisional).length);
    assert.equal(market.series.findLast(p => p.source === "FRED").date, market.summary.provenance.authoritative_through);
    assert.equal(market.summary.freshness.expected_market_date, market.latest_date);
    assert.deepEqual(audit, context.calibration);
  }
  assert.ok(["normal", "watch", "important", "critical"].includes(market.summary.alert.code));
  assert.ok(market.regime_analysis.stats["多头"].forward["60日"].samples > 0);
  assert.equal(market.summary.robust_log_trend.end_date, market.latest_date);
  assert.ok(market.summary.robust_log_trend.annualized_growth_pct > 0);
  assert.ok(market.summary.robust_log_trend.deviation_percentile > 0);
  assert.equal(market.summary.robust_log_trend.uncertainty.samples, 200);
  assert.equal(market.summary.asof_robust_log_trend.training_end < market.latest_date, true);
  assert.ok(market.summary.trend_model_stability.history.length > 20);
  assert.ok(market.series.every((point) => point.robust_trend > 0 && point.robust_lower > 0 && point.robust_upper > 0 && point.robust_percentile > 0));
  assert.ok(market.series.slice(-252).every((point) => point.asof_robust_trend > 0 && point.asof_robust_percentile > 0));
  assert.ok(market.series.slice(-252).every((point) => point.ema20 > 0 && point.sma200 > 0));
  assert.ok(market.series.slice(-252).every((point) => point.bollinger_lower > 0 && point.bollinger_upper > point.bollinger_lower));
  assert.ok(market.series.slice(-252).every((point) => Number.isFinite(point.macd) && Number.isFinite(point.macd_signal) && Number.isFinite(point.roc20_pct)));
  assert.match(market.summary.provenance.data_fingerprint_sha256, /^[a-f0-9]{64}$/);
  assert.ok(market.summary.composite_score.score >= 0 && market.summary.composite_score.score <= 100);
  assert.deepEqual(Object.keys(market.summary.composite_score.components), ["趋势", "动量", "宽度", "风险", "长期位置"]);
  assert.ok(market.summary.risk_dashboard.expected_shortfall95_1d_pct >= market.summary.risk_dashboard.historical_var95_1d_pct);
  assert.equal(market.summary.walk_forward_validation.uses_future_data, false);
  assert.equal(market.summary.walk_forward_validation.transaction_cost_bps, 10);
  assert.equal(market.summary.stress_scenarios.length, 4);
  assert.ok(market.summary.data_quality.score >= 0 && market.summary.data_quality.score <= 100);
  assert.match(market.summary.methodology.version, /^\d{4}-\d{2}-\d{2}/);
  assert.ok(Object.keys(market.summary.context.relative_strength.benchmarks).length >= 4);
  assert.ok(context.series.slice(-252).some((point) => point.sp500 && point.ndx_equal_weight && point.russell2000 && point.qqq));
  assert.equal(context.series.at(-1).date, market.latest_date);
  assert.equal(analysis.market_date, market.latest_date);
  assert.ok(analysis.error == null || typeof analysis.error === "string");
  assert.ok(analysis.evidence.length >= 3);
  assert.ok(analysis.contradictions.length >= 1);
  assert.ok(analysis.invalidation_conditions.length >= 1);
});

test("sector monitor exports eight usable core benchmarks", async () => {
  const [sectors, analysis] = await Promise.all([readJson("sectors.json"), readJson("sector_analysis.json")]);
  assert.equal(sectors.indices.length, 8);
  assert.equal(new Set(sectors.indices.map((item) => item.code)).size, 8);
  assert.ok(sectors.indices.every((item) => item.series.length > 200 && item.series.length <= 252));
  assert.ok(sectors.indices.every((item) => item.series.at(-1).date === item.latest_date));
  assert.ok(sectors.indices.every((item) => item.history_path && item.quality?.calendar));
  for (const item of sectors.indices.filter((item) => /^9/.test(item.code))) {
    const ratios = item.series.map(row => row.money_flow_ratio_pct).filter(value => value != null);
    assert.ok(ratios.length && ratios.every(value => Number.isFinite(value) && Math.abs(value) <= 100));
  }
  const histories = await Promise.all(sectors.indices.map((item) => readJson(`sectors/${item.code}.json`)));
  assert.ok(histories.every((item) => item.series.length >= 500));
  assert.ok(histories.every((item, index) => item.series.at(-1).date === sectors.indices[index].latest_date));
  assert.equal(analysis.market_date, sectors.latest_a_share_date);
  assert.deepEqual(Object.keys(analysis.sections).sort(), ["confirmation", "next", "risks", "rotation", "today"]);
  assert.ok(Array.isArray(analysis.evidence));
});

test("fund drilldown exports every user fund and disclosed stock files", async () => {
  const catalog = await readJson("funds.json");
  assert.equal(catalog.funds.length, 29);
  assert.equal(new Set(catalog.funds.map((fund) => fund.code)).size, 29);
  assert.ok(catalog.funds.every((fund) => fund.series.length > 0 && fund.path));
  const details = await Promise.all(catalog.funds.map((fund) => readJson(`funds/${fund.code}.json`)));
  assert.ok(details.every((fund) => fund.analysis?.sections && Array.isArray(fund.holdings)));
  const stockPaths = [...new Set(details.flatMap((fund) => fund.holdings.map((holding) => holding.stock_path)).filter(Boolean))];
  assert.ok(stockPaths.length > 50);
  const sample = JSON.parse(await readFile(new URL(`../public${stockPaths[0]}`, import.meta.url), "utf8"));
  assert.ok(sample.analysis?.sections);
  assert.ok(Array.isArray(sample.news));
});
