// BTST logic that runs on the phone: account gates with YOUR settings, trade lifecycle
// monitoring (Day 1 -> overnight -> Day 2 exit) and transaction costs. Pure functions,
// unit-tested in node. Client checks can only make a server decision stricter.
(function (root) {
  "use strict";
  const ACCOUNT = ["qty", "acct_open", "acct_sector", "acct_dup", "acct_exposure"];
  const DEFAULTS = { capital: 100000, risk_pct: 1, max_position_pct: 25, max_overnight_exposure_pct: 60,
                     max_open_btst: 3, max_per_sector: 1, gap_stress_mult: 1, brokerage_per_order: 20 };
  const num = (v, d) => (v === "" || v == null || !isFinite(Number(v)) ? d : Number(v));

  function settings(raw, serverCfg) {
    const base = Object.assign({}, DEFAULTS, serverCfg ? {
      capital: serverCfg.capital, risk_pct: serverCfg.risk_pct, max_position_pct: serverCfg.max_position_pct,
      max_overnight_exposure_pct: serverCfg.max_overnight_exposure_pct, max_open_btst: serverCfg.max_open_btst,
      max_per_sector: serverCfg.max_per_sector, gap_stress_mult: serverCfg.gap_stress_mult,
      brokerage_per_order: serverCfg.costs ? serverCfg.costs.brokerage_per_order : 20 } : {});
    const s = Object.assign({}, base, raw || {});
    s.capital = Math.max(0, num(s.capital, base.capital));
    s.risk_pct = Math.min(1, Math.max(0.5, num(s.risk_pct, 1)));
    for (const k of ["max_position_pct", "max_overnight_exposure_pct", "gap_stress_mult", "brokerage_per_order"]) s[k] = Math.max(0, num(s[k], base[k]));
    for (const k of ["max_open_btst", "max_per_sector"]) s[k] = Math.max(0, Math.floor(num(s[k], base[k])));
    return s;
  }

  function costs(buy, sell, qty, c, brokeragePerOrder) {
    const bv = buy * qty, sv = sell * qty;
    const flat = brokeragePerOrder != null ? brokeragePerOrder : c.brokerage_per_order;
    const brk = (v) => (c.brokerage_pct ? Math.min(flat, v * c.brokerage_pct / 100) : flat);
    const brokerage = qty ? brk(bv) + brk(sv) : 0;
    const stt = (bv + sv) * c.stt_pct / 100, exch = (bv + sv) * c.exchange_pct / 100, sebi = (bv + sv) * c.sebi_pct / 100;
    const stamp = bv * c.stamp_pct / 100, gst = (brokerage + exch + sebi) * c.gst_pct / 100, dp = qty ? (c.dp_per_sell || 0) : 0;
    const total = brokerage + stt + exch + sebi + stamp + gst + dp;
    return { total, gross: sv - bv, net: sv - bv - total, brokerage, stt, exch, sebi, stamp, gst, dp };
  }

  function size(plan, gapP95, s, c, openExposure) {
    const riskAmt = s.capital * s.risk_pct / 100;
    const gapUnit = plan.entry * (gapP95 || 0) / 100 * s.gap_stress_mult;
    const stress = Math.max(plan.risk_per_unit, gapUnit);
    const byRisk = stress > 0 ? Math.floor(riskAmt / stress + 1e-9) : 0;
    const byConc = Math.floor(s.capital * s.max_position_pct / 100 / plan.entry + 1e-9);
    const byExp = Math.max(0, Math.floor((s.capital * s.max_overnight_exposure_pct / 100 - (openExposure || 0)) / plan.entry + 1e-9));
    const qty = Math.max(0, Math.min(byRisk, byConc, byExp));
    const lim = [[byRisk, "risk / gap stress"], [byConc, "position concentration"], [byExp, "overnight exposure"]].sort((a, b) => a[0] - b[0])[0][1];
    const slip = c.slippage_pct / 100;
    const rt = qty ? costs(plan.entry * (1 + slip), plan.target1 * (1 - slip), qty, c, s.brokerage_per_order) : null;
    return { qty, limited_by: qty < byRisk ? lim : "risk / gap stress", risk_amount: riskAmt, loss_at_stop: qty * plan.risk_per_unit,
             gap_stress_loss: qty * stress, capital_required: qty * plan.entry, est_costs: rt ? rt.total : null,
             net_at_t1: rt ? rt.net : null, reason: qty >= 1 ? null : "capital too small for this stop / gap risk" };
  }

  const openPos = (positions) => (positions || []).filter((p) => p.status === "open");

  function reevaluate(r, rawSettings, positions, ctx) {
    const s = settings(rawSettings, ctx.config);
    const checks = (r.checks || []).filter((c) => !ACCOUNT.includes(c.id));
    const open = openPos(positions);
    const exposure = open.reduce((a, p) => a + p.entry * p.qty, 0);
    const mk = (id, name, status, detail) => ({ category: "risk", id, name, status, detail, gate: "hard", mandatory: true, client: true });
    let sizing = null;
    if (r.plan && r.plan.valid) {
      sizing = size(r.plan, r.indicators ? r.indicators.gap_down_p95 : null, s, ctx.config.costs, exposure);
      checks.push(mk("qty", "Position size (gap-aware, your capital)", sizing.qty >= 1 ? "PASS" : "FAIL",
        sizing.qty >= 1 ? `${sizing.qty} shares, ₹${Math.round(sizing.capital_required).toLocaleString("en-IN")} capital, loss at stop ₹${Math.round(sizing.loss_at_stop)}, gap-stress loss ₹${Math.round(sizing.gap_stress_loss)} (limit ₹${Math.round(sizing.risk_amount)}); limited by ${sizing.limited_by}` : sizing.reason));
    }
    const dup = open.some((p) => p.symbol === r.symbol);
    checks.push(mk("acct_dup", "No adding / averaging", dup ? "FAIL" : "PASS", dup ? "you already hold this BTST position" : "no open position here"));
    checks.push(mk("acct_open", "Open BTST positions limit", open.length >= s.max_open_btst ? "FAIL" : "PASS", `${open.length} open / max ${s.max_open_btst}`));
    const same = open.filter((p) => p.sector && p.sector === r.sector);
    checks.push(mk("acct_sector", "Sector concentration", r.sector && same.length >= s.max_per_sector ? "FAIL" : "PASS",
      r.sector ? `${same.length} open in ${r.sector} / max ${s.max_per_sector}` : "sector unknown"));
    const cap = s.capital * s.max_overnight_exposure_pct / 100;
    checks.push(mk("acct_exposure", "Overnight exposure limit", exposure >= cap ? "FAIL" : "PASS",
      `₹${Math.round(exposure).toLocaleString("en-IN")} held overnight / max ₹${Math.round(cap).toLocaleString("en-IN")}`));
    const bad = (c) => c.status === "FAIL" || c.status === "UNAVAILABLE";
    const hard = checks.filter((c) => c.gate === "hard" && bad(c));
    const confirm = checks.filter((c) => c.gate === "confirm" && bad(c));
    const ageMin = (ctx.now - Date.parse(ctx.evaluatedAt)) / 60000;
    const stale = !(ageMin <= ctx.maxAgeMin);
    const score = r.score || 0, cfg = ctx.config;
    let decision = "BUY";
    if (!r.checks || !r.checks.length || hard.length || score < cfg.watch_score) decision = "NO TRADE";
    else if (confirm.length || score < cfg.buy_score || stale) decision = "WATCHLIST";
    const reasons = hard.map((c) => `${c.name}: ${c.detail}`);
    const pending = confirm.map((c) => `${c.name}: ${c.detail}`);
    if (stale && decision === "WATCHLIST" && !confirm.length) pending.unshift(`signal is ${isFinite(ageMin) ? Math.round(ageMin) + " min" : "of unknown age"} old; wait for a fresh scan`);
    if (!hard.length && score < cfg.watch_score) reasons.push(`score ${score} below ${cfg.watch_score}`);
    if (!hard.length && !confirm.length && score >= cfg.watch_score && score < cfg.buy_score) pending.push(`score ${score} below the BUY threshold ${cfg.buy_score}`);
    return { decision, checks, reasons, pending, sizing, stale };
  }

  // ---- lifecycle ----
  function istParts(ms) {
    const d = new Date(new Date(ms).toLocaleString("en-US", { timeZone: "Asia/Kolkata" }));
    const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    return { date: iso, mins: d.getHours() * 60 + d.getMinutes(), dow: d.getDay() };
  }

  function lifecycle(pos, snap, nowMs, latestOvernight) {
    const al = [];
    const add = (type, level, msg) => al.push({ type, level, msg });
    const R = pos.entry - pos.stop;
    const now = istParts(nowMs);
    const out = { phase: "day1", alerts: al, price: null, pnl: null, gapPct: null };
    if (pos.status !== "open") { out.phase = "closed"; return out; }
    if (!snap) { add("data", "warn", "No fresh price for this stock in the latest scan"); return out; }
    const px = snap.price;
    out.price = px;
    out.pnl = (px - pos.entry) * pos.qty;
    const sess = snap.session;
    if (sess === pos.date) {
      out.phase = now.date === pos.date && now.mins < 930 ? "day1" : "overnight";
    } else if (sess > pos.date) {
      out.phase = pos.day2 && sess > pos.day2 ? "expired" : "day2";
      if (!pos.day2) pos.day2 = sess;
    }
    if (out.phase === "overnight") {
      const rank = { Low: 0, Moderate: 1, High: 2, Extreme: 3 };
      const cur = latestOvernight || snap.overnight;
      if (cur && pos.overnight && rank[cur] > rank[pos.overnight]) add("overnight_up", "warn", `Overnight risk rose ${pos.overnight} → ${cur}`);
      add("news", "info", "Company news is not monitored automatically. Check announcements before tomorrow's open");
    }
    if (out.phase === "day2" || out.phase === "expired") {
      const gap = (snap.open / snap.prev_close - 1) * 100;
      out.gapPct = gap;
      if (snap.open <= pos.stop) add("gap_down_stop", "danger", `Gapped below the stop (open ${snap.open.toFixed(2)} vs SL ${pos.stop.toFixed(2)}, ${gap.toFixed(2)}%). The stop could not fill at its price. Exit near the open; don't wait for recovery`);
      else if (gap <= -0.3) add("gap_down", "warn", `Gap-down ${gap.toFixed(2)}%. Still above the stop: hold only if price reclaims VWAP; exit on a break of ${pos.stop.toFixed(2)}`);
      if (snap.open >= pos.target1) add("gap_up_target", "good", `Opened at/above Target 1 (${gap.toFixed(2)}% gap-up). Consider booking at least part and trailing the stop to entry`);
      else if (gap >= 0.3) add("gap_up", "good", `Gap-up +${gap.toFixed(2)}%. Don't assume instant profit: watch the first 15-30 min; if it holds above VWAP move the stop to entry`);
    }
    if (out.phase !== "closed") {
      if (px <= pos.stop) add("stop_hit", "danger", `Price ${px.toFixed(2)} is at/below the stop ${pos.stop.toFixed(2)}: exit`);
      else if (R > 0 && px - pos.stop <= 0.3 * R) add("stop_near", "warn", `Stop-loss approaching (${(px - pos.stop).toFixed(2)} away)`);
      if (pos.target2 && px >= pos.target2) add("t2", "good", `Target 2 ${pos.target2.toFixed(2)} achieved: exit recommended`);
      else if (px >= pos.target1) add("t1", "good", `Target 1 ${pos.target1.toFixed(2)} achieved: book profits or trail the stop to entry`);
    }
    if (out.phase === "day2") {
      if (snap.vwap && now.mins >= 600 && px < snap.vwap && px < snap.open) add("below_vwap", "warn", `Below VWAP ${snap.vwap.toFixed(2)} and the open: momentum fading, consider exiting`);
      if (now.date === sess && now.mins >= 900) add("exit_time", "warn", "BTST exit time: exit before the close (holding longer turns it into a swing trade with new risks)");
      const rew = pos.target1 - px, risk = px - pos.stop;
      if (risk > 0 && rew > 0) out.rrNow = rew / risk;
      if (out.rrNow != null && out.rrNow < 1 && px < pos.target1) add("rr_low", "info", `Remaining reward:risk only ${out.rrNow.toFixed(2)}; consider exiting`);
    }
    if (out.phase === "expired") add("expired", "warn", "Past the BTST exit day: record your exit");
    return out;
  }

  function closePosition(pos, exitPrice, date, c, brokeragePerOrder) {
    const rt = costs(pos.entry, exitPrice, pos.qty, c, brokeragePerOrder);
    return Object.assign({}, pos, { status: "closed", exit: exitPrice, exitDate: date, gross: rt.gross, costs: rt.total, net: rt.net });
  }

  const api = { ACCOUNT, DEFAULTS, settings, costs, size, reevaluate, lifecycle, closePosition, istParts };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.BtstLogic = api;
})(typeof window !== "undefined" ? window : globalThis);
