// Account-level gates, re-checked on the phone with YOUR settings (capital, risk %, open
// positions, today's P&L). The server publishes every market / technical / price-action /
// risk check; this file only replaces the account checks and can only make a decision
// stricter: anything the server failed stays failed. Pure functions, unit-tested in node.
(function (root) {
  "use strict";
  const ACCOUNT = ["qty", "daily_loss", "no_averaging", "max_positions", "correlation"];
  const DEFAULTS = {
    capital: 100000, risk_pct: 1.0, max_leverage: 1.0, daily_loss_limit_pct: 2.0, realised_pnl_today: 0,
    max_open_positions: 3, max_positions_per_sector: 1, open_positions: [],
    lot_sizes: { "IDX:NIFTY": null, "IDX:BANKNIFTY": null },
  };

  const num = (v, d) => (v === "" || v == null || !isFinite(Number(v)) ? d : Number(v));
  const normSym = (s) => {
    s = String(s || "").trim().toUpperCase();
    if (!s) return null;
    if (s === "NIFTY" || s === "BANKNIFTY") return `IDX:${s}`;
    return s.includes(":") ? s : `NSE:${s}`;
  };

  function settings(raw) {
    const s = Object.assign({}, DEFAULTS, raw || {});
    s.capital = Math.max(0, num(s.capital, DEFAULTS.capital));
    s.risk_pct = Math.min(1, Math.max(0.5, num(s.risk_pct, 1)));          // spec: 0.5-1% per trade
    s.max_leverage = Math.max(0, num(s.max_leverage, 1));
    s.daily_loss_limit_pct = Math.max(0, num(s.daily_loss_limit_pct, 2));
    s.realised_pnl_today = num(s.realised_pnl_today, 0);
    s.max_open_positions = Math.max(0, Math.floor(num(s.max_open_positions, 3)));
    s.max_positions_per_sector = Math.max(0, Math.floor(num(s.max_positions_per_sector, 1)));
    const op = typeof s.open_positions === "string" ? s.open_positions.split(/[\s,]+/) : s.open_positions || [];
    s.open_positions = [...new Set(op.map(normSym).filter(Boolean))];
    s.lot_sizes = Object.assign({}, DEFAULTS.lot_sizes, s.lot_sizes || {});
    for (const k of Object.keys(s.lot_sizes)) {
      const v = Math.floor(num(s.lot_sizes[k], 0));
      s.lot_sizes[k] = v > 0 ? v : null;
    }
    return s;
  }

  function positionSize(symbol, isIndex, entry, riskPerUnit, s) {
    const riskAmt = s.capital * s.risk_pct / 100;
    if (!(riskPerUnit > 0)) return { qty: 0, reason: "zero stop distance", risk_amount: riskAmt };
    if (isIndex) {
      const lot = s.lot_sizes[symbol];
      if (!lot) return { qty: null, reason: `set the ${symbol.split(":")[1]} lot size in Settings to size this trade`, risk_amount: riskAmt };
      const lots = Math.floor(riskAmt / (riskPerUnit * lot) + 1e-9);
      return { qty: lots * lot, lots, lot_size: lot, risk_amount: riskAmt, actual_risk: lots * lot * riskPerUnit,
               reason: lots >= 1 ? null : "one lot risks more than your per-trade limit" };
    }
    const byRisk = Math.floor(riskAmt / riskPerUnit + 1e-9);
    const byCap = Math.floor(s.capital * s.max_leverage / entry + 1e-9);
    const qty = Math.max(0, Math.min(byRisk, byCap));
    return { qty, risk_amount: riskAmt, actual_risk: qty * riskPerUnit, position_value: qty * entry,
             limited_by: byCap < byRisk ? "capital" : "risk",
             reason: qty >= 1 ? null : "capital too small for this stop distance" };
  }

  const inr = (n) => "₹" + Math.round(n).toLocaleString("en-IN");

  function accountChecks(r, s, sectors) {
    const out = [];
    const p = r.plan || {};
    const mk = (id, name, status, detail) => ({ category: "risk", id, name, status, detail, mandatory: true, client: true });
    if (p.valid) {
      const z = positionSize(r.symbol, r.is_index, p.entry, p.risk_per_unit, s);
      const ok = z.qty != null && z.qty >= 1;
      out.push(Object.assign(mk("qty", "Position size", ok ? "PASS" : "FAIL",
        ok ? `${z.qty} units, risking ${inr(z.actual_risk)} of ${inr(z.risk_amount)} allowed (${s.risk_pct}% of ${inr(s.capital)})`
           : z.reason), { sizing: z }));
    }
    const limit = s.capital * s.daily_loss_limit_pct / 100;
    out.push(mk("daily_loss", "Daily loss limit", s.realised_pnl_today <= -limit ? "FAIL" : "PASS",
      `today's P&L ${inr(s.realised_pnl_today)} vs limit -${inr(limit)}` +
      (s.realised_pnl_today <= -limit ? ": stop trading for today" : "")));
    const dup = s.open_positions.includes(r.symbol);
    out.push(mk("no_averaging", "No adding / averaging", dup ? "FAIL" : "PASS",
      dup ? "you already hold this; never add to or average a position" : "no existing position in this instrument"));
    const full = s.open_positions.length >= s.max_open_positions;
    out.push(mk("max_positions", "Open positions limit", full ? "FAIL" : "PASS",
      `${s.open_positions.length} open / max ${s.max_open_positions}`));
    const sec = (sectors || {})[r.symbol.split(":")[1]] || r.sector || null;
    const same = sec ? s.open_positions.filter((x) => (sectors || {})[x.split(":")[1]] === sec) : [];
    const corr = sec != null && same.length >= s.max_positions_per_sector;
    out.push(mk("correlation", "Correlated exposure", corr ? "FAIL" : "PASS",
      corr ? `already ${same.length} open in ${sec}: ${same.map((x) => x.split(":")[1]).join(", ")}`
           : `sector ${sec || "n/a"}: no correlated open positions`));
    return out;
  }

  /** Re-decide one server result with the user's settings.
   * ctx = { minScore, maxAgeMin, evaluatedAt (ISO), now (ms), sectors } */
  function reevaluate(r, rawSettings, ctx) {
    const s = settings(rawSettings);
    const serverChecks = (r.checks || []).filter((c) => !ACCOUNT.includes(c.id));
    const acc = accountChecks(r, s, ctx.sectors);
    const checks = serverChecks.concat(acc);
    const failed = checks.filter((c) => c.mandatory && (c.status === "FAIL" || c.status === "UNAVAILABLE"));
    const reasons = failed.map((c) => `${c.name}: ${c.detail}`);
    const ageMin = (ctx.now - Date.parse(ctx.evaluatedAt)) / 60000;
    const stale = !(ageMin <= ctx.maxAgeMin);
    const directional = (r.checks || []).some((c) => c.id === "direction" && c.status === "PASS");
    let decision = "NO TRADE";
    if (!directional && !reasons.length) reasons.push("no clear direction");
    if ((r.score || 0) < ctx.minScore && !failed.length) reasons.push(`score ${r.score} is below the minimum ${ctx.minScore}`);
    if (stale) reasons.unshift(`signal is ${isFinite(ageMin) ? Math.round(ageMin) + " min" : "of unknown"} old (max ${ctx.maxAgeMin}); wait for a fresh scan`);
    if (directional && !failed.length && (r.score || 0) >= ctx.minScore && !stale && r.plan && r.plan.valid) {
      decision = r.lean === "SELL" ? "SELL" : "BUY";
    }
    const q = acc.find((c) => c.id === "qty");
    return { decision, checks, reasons, stale, sizing: q ? q.sizing : null, qty: q && q.status === "PASS" ? q.sizing.qty : null,
             mandatoryFailed: failed.length };
  }

  const api = { ACCOUNT, DEFAULTS, settings, positionSize, accountChecks, reevaluate, normSym };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.Validation = api;
})(typeof window !== "undefined" ? window : globalThis);
