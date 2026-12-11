// Run via tests/test_btst_js.py (writes a real BTST engine BUY result to $FIXTURE).
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const L = require(path.join(__dirname, "../../scanner/static/btst_logic.js"));

const fx = JSON.parse(fs.readFileSync(process.env.FIXTURE, "utf8"));
const buy = fx.buy, cfg = fx.config;
const T0 = Date.parse(fx.evaluated_at);
const ctx = (mins = 5) => ({ config: cfg, evaluatedAt: fx.evaluated_at, now: T0 + mins * 60000, maxAgeMin: 35 });
const hardFails = (o) => o.checks.filter((c) => c.gate === "hard" && c.status === "FAIL").map((c) => c.id);

test("server BUY stays BUY with default settings and the same quantity as Python", () => {
  const o = L.reevaluate(buy, {}, [], ctx());
  assert.equal(o.decision, "BUY");
  assert.equal(o.sizing.qty, buy.plan.qty);
  assert.equal(Math.round(o.sizing.gap_stress_loss), Math.round(buy.plan.sizing.gap_stress_loss));
});

test("sizing uses your capital and caps concentration", () => {
  const o = L.reevaluate(buy, { capital: 1000000, risk_pct: 0.5, max_position_pct: 100, max_overnight_exposure_pct: 100 }, [], ctx());
  const stress = Math.max(buy.plan.risk_per_unit, buy.plan.entry * (buy.indicators.gap_down_p95 || 0) / 100);
  assert.equal(o.sizing.qty, Math.floor(5000 / stress));
  const c = L.reevaluate(buy, { capital: 1000000, max_position_pct: 5 }, [], ctx());
  assert.equal(c.sizing.qty, Math.floor(50000 / buy.plan.entry));
  assert.equal(c.sizing.limited_by, "position concentration");
});

test("account limits: open positions, sector, averaging, exposure", () => {
  const pos = (sym, sector, entry = 100, qty = 10) => ({ symbol: sym, sector, entry, qty, status: "open" });
  assert.ok(hardFails(L.reevaluate(buy, {}, [pos("NSE:A", "X"), pos("NSE:B", "Y"), pos("NSE:C", "Z")], ctx())).includes("acct_open"));
  assert.ok(hardFails(L.reevaluate(buy, {}, [pos("NSE:A", buy.sector)], ctx())).includes("acct_sector"));
  assert.ok(hardFails(L.reevaluate(buy, {}, [pos(buy.symbol, "Other")], ctx())).includes("acct_dup"));
  const big = L.reevaluate(buy, {}, [pos("NSE:A", "X", 1000, 60)], ctx());
  assert.ok(hardFails(big).includes("acct_exposure"));
  assert.equal(big.decision, "NO TRADE");
});

test("stale signal is downgraded to WATCHLIST", () => {
  const o = L.reevaluate(buy, {}, [], ctx(90));
  assert.equal(o.decision, "WATCHLIST");
  assert.ok(/old/.test(o.pending[0]));
});

test("client can never upgrade a server rejection", () => {
  const r = JSON.parse(JSON.stringify(buy));
  r.checks.find((c) => c.id === "wick").status = "FAIL";
  assert.equal(L.reevaluate(r, { capital: 1e7 }, [], ctx()).decision, "NO TRADE");
  const w = JSON.parse(JSON.stringify(buy));
  w.checks.find((c) => c.id === "delivery").status = "UNAVAILABLE";
  assert.equal(L.reevaluate(w, {}, [], ctx()).decision, "WATCHLIST");
});

test("costs match the Python cost model", () => {
  const c = L.costs(1000, 1020, 100, cfg.costs);
  assert.equal(Math.round(c.total * 100) / 100, fx.costs.total);
  assert.equal(Math.round(c.net * 100) / 100, fx.costs.net_pnl);
});

// ---- lifecycle ----
const IST = (d, hm) => Date.parse(`${d}T${hm}:00+05:30`);
const P = () => ({ symbol: "NSE:X", ticker: "X", entry: 100, qty: 50, stop: 98, target1: 104, target2: 106, date: "2026-12-09", status: "open", overnight: "Low" });
const snap = (o) => Object.assign({ price: 101, open: 100.5, prev_close: 100.2, high: 101.5, low: 100, session: "2026-12-10", vwap: 100.8, overnight: "Low" }, o);
const types = (lc) => lc.alerts.map((a) => a.type);

test("day 1 and overnight phases; overnight risk increase", () => {
  assert.equal(L.lifecycle(P(), snap({ session: "2026-12-09" }), IST("2026-12-09", "15:10")).phase, "day1");
  const lc = L.lifecycle(P(), snap({ session: "2026-12-09", overnight: "High" }), IST("2026-12-09", "20:00"));
  assert.equal(lc.phase, "overnight");
  assert.ok(types(lc).includes("overnight_up"));
});

test("day 2: gap-down through the stop says exit at the open, not hold", () => {
  const lc = L.lifecycle(P(), snap({ open: 97, price: 97.5, prev_close: 100.2 }), IST("2026-12-10", "09:20"));
  assert.equal(lc.phase, "day2");
  assert.ok(types(lc).includes("gap_down_stop"));
  assert.ok(types(lc).includes("stop_hit"));
});

test("day 2: gap-up is not automatic profit booking", () => {
  const lc = L.lifecycle(P(), snap({ open: 101.5, price: 101.6 }), IST("2026-12-10", "09:20"));
  assert.ok(types(lc).includes("gap_up"));
  assert.ok(/Don't assume/.test(lc.alerts.find((a) => a.type === "gap_up").msg));
  const t = L.lifecycle(P(), snap({ open: 104.5, price: 104.6 }), IST("2026-12-10", "09:20"));
  assert.ok(types(t).includes("gap_up_target") && types(t).includes("t1"));
});

test("day 2: stop approaching, below VWAP, exit time, targets", () => {
  assert.ok(types(L.lifecycle(P(), snap({ price: 98.4 }), IST("2026-12-10", "11:00"))).includes("stop_near"));
  assert.ok(types(L.lifecycle(P(), snap({ price: 100.3, open: 100.6, vwap: 100.9 }), IST("2026-12-10", "11:00"))).includes("below_vwap"));
  assert.ok(types(L.lifecycle(P(), snap({ price: 102 }), IST("2026-12-10", "15:05"))).includes("exit_time"));
  assert.ok(types(L.lifecycle(P(), snap({ price: 106.2 }), IST("2026-12-10", "12:00"))).includes("t2"));
});

test("record exit computes net P&L after costs", () => {
  const c = L.closePosition(P(), 103, "2026-12-10", cfg.costs, 20);
  assert.equal(c.status, "closed");
  assert.equal(c.gross, 150);
  assert.ok(c.net < c.gross && c.costs > 40);
});
