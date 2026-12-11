// Run via tests/test_validation_js.py (it writes a real engine BUY result to $FIXTURE).
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const V = require(path.join(__dirname, "../../scanner/static/validation.js"));

const fx = JSON.parse(fs.readFileSync(process.env.FIXTURE, "utf8"));
const buy = fx.buy, nifty = fx.nifty;
const NOW = Date.parse(fx.evaluated_at) + 5 * 60000;
const ctx = { minScore: 75, maxAgeMin: 35, evaluatedAt: fx.evaluated_at, now: NOW, sectors: fx.sectors };
const failedIds = (out) => out.checks.filter((c) => c.mandatory && c.status !== "PASS" && c.status !== "NA" && c.status !== "WARN").map((c) => c.id);

test("server BUY stays BUY with default settings and same qty as Python", () => {
  const out = V.reevaluate(buy, {}, ctx);
  assert.equal(out.decision, "BUY");
  assert.equal(out.qty, buy.plan.qty);
});

test("sizing follows the user's capital and risk %", () => {
  const out = V.reevaluate(buy, { capital: 1000000, risk_pct: 0.5 }, ctx);
  const rpu = buy.plan.risk_per_unit;
  assert.equal(out.qty, Math.floor(5000 / rpu));
  assert.ok(out.sizing.actual_risk <= 5000);
  assert.equal(out.decision, "BUY");
});

test("risk % is clamped to 0.5-1", () => {
  assert.equal(V.settings({ risk_pct: 5 }).risk_pct, 1);
  assert.equal(V.settings({ risk_pct: 0.1 }).risk_pct, 0.5);
});

test("daily loss limit turns BUY into NO TRADE", () => {
  const out = V.reevaluate(buy, { realised_pnl_today: -2000 }, ctx);
  assert.equal(out.decision, "NO TRADE");
  assert.deepEqual(failedIds(out), ["daily_loss"]);
});

test("never averages: an open position in the same stock blocks", () => {
  const out = V.reevaluate(buy, { open_positions: buy.ticker.toLowerCase() }, ctx);
  assert.equal(out.decision, "NO TRADE");
  assert.ok(failedIds(out).includes("no_averaging"));
});

test("max open positions", () => {
  const out = V.reevaluate(buy, { open_positions: "A, B, C" }, ctx);
  assert.ok(failedIds(out).includes("max_positions"));
  assert.equal(out.decision, "NO TRADE");
});

test("correlated sector exposure", () => {
  const r = Object.assign({}, buy, { symbol: "NSE:INFY", ticker: "INFY" });
  const out = V.reevaluate(r, { open_positions: ["TCS"] }, ctx);
  assert.ok(failedIds(out).includes("correlation"));
});

test("stale signal is never actionable", () => {
  const out = V.reevaluate(buy, {}, Object.assign({}, ctx, { now: Date.parse(fx.evaluated_at) + 90 * 60000 }));
  assert.equal(out.decision, "NO TRADE");
  assert.ok(out.stale && /old/.test(out.reasons[0]));
});

test("client can never override a server mandatory failure", () => {
  const r = JSON.parse(JSON.stringify(buy));
  r.checks.find((c) => c.id === "vwap").status = "FAIL";
  assert.equal(V.reevaluate(r, {}, ctx).decision, "NO TRADE");
  const low = Object.assign({}, buy, { score: 70 });
  assert.equal(V.reevaluate(low, {}, ctx).decision, "NO TRADE");
});

test("index needs a lot size; with it the trade sizes in whole lots", () => {
  const without = V.reevaluate(nifty, {}, ctx);
  assert.equal(without.decision, "NO TRADE");
  assert.ok(failedIds(without).includes("qty"));
  const withLot = V.reevaluate(nifty, { lot_sizes: { "IDX:NIFTY": 1 } }, ctx);
  assert.equal(withLot.decision, "BUY");
  assert.equal(withLot.sizing.qty % 1, 0);
  assert.ok(withLot.sizing.actual_risk <= 1000 + 1e-6);
});
