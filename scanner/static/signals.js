// "Signals" tab: intraday BUY / SELL / NO TRADE from the mandatory validation engine.
(function () {
  "use strict";
  const V = window.Validation;
  const $ = (s) => document.querySelector(s);
  const fmt = (n, d = 2) => (n == null || !isFinite(n) ? "–" : Number(n).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }));
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const KEY = "intradaySettings";
  const CAT = { data: "Data quality", market: "Market direction", technical: "Technical indicators",
                price_action: "Price action", levels: "Support / resistance", volume: "Volume & liquidity",
                events: "Events", derivatives: "F&O (confirmation only)", risk: "Risk management" };
  const BD = { market: "Market", technical: "Technical", price_action: "Price action", levels: "S/R",
               volume: "Volume", derivatives: "F&O", risk: "R:R" };
  const S = { run: null, filter: "trades", q: "" };

  const loadSettings = () => { try { return JSON.parse(localStorage[KEY] || "{}"); } catch (e) { return {}; } };
  const saveSettings = (s) => { localStorage[KEY] = JSON.stringify(s); };

  function decide(r) {
    const run = S.run;
    return V.reevaluate(r, loadSettings(), {
      minScore: run.config.min_score, maxAgeMin: run.config.max_data_age_min ?? 35,
      evaluatedAt: run.evaluated_at, now: Date.now(), sectors: run.sectors || {},
    });
  }

  const pill = (status, text) => `<span class="pill ${status.toLowerCase()}">${esc(text)}</span>`;
  const dcls = (d) => (d === "BUY" ? "buy" : d === "SELL" ? "sell" : "none");

  function marketStrip(m) {
    if (!m) return "";
    const c = m.components || {}, cls = m.score >= 20 ? "up" : m.score <= -20 ? "down" : "";
    const part = (k, label) => {
      const x = c[k];
      if (!x) return `<span>${label} <b class="muted">n/a</b></span>`;
      const v = x.change_pct ?? x.value;
      return `<span>${label} <b class="${x.score > 0.15 ? "up" : x.score < -0.15 ? "down" : ""}">${k === "vix" ? fmt(x.value) : (v >= 0 ? "+" : "") + fmt(v) + "%"}</b></span>`;
    };
    return `<div class="mstrip"><div class="row"><span class="mlabel ${cls}">${esc(m.label)}</span>
      <span class="muted">market score ${m.score == null ? "n/a" : (m.score >= 0 ? "+" : "") + fmt(m.score, 0)}</span></div>
      <div class="meta">${part("nifty", "NIFTY")}${part("banknifty", "BANKNIFTY")}${part("vix", "VIX")}
      ${c.breadth ? `<span>Breadth <b>${c.breadth.advances}↑ ${c.breadth.declines}↓</b></span>` : ""}
      ${c.global ? `<span>Global <b class="${c.global.score > 0.15 ? "up" : c.global.score < -0.15 ? "down" : ""}">${c.global.score > 0.15 ? "positive" : c.global.score < -0.15 ? "negative" : "mixed"}</b></span>` : ""}</div>
      ${m.unavailable?.length ? `<div class="warnline">Unavailable: ${esc(m.unavailable.join(", "))} (weight redistributed)</div>` : ""}</div>`;
  }

  function indicatorPills(r, checks) {
    const ids = [["vwap", "VWAP"], ["ema_trend", "EMA 20/50"], ["rsi", "RSI"], ["adx", "ADX"], ["macd", "MACD"],
                 ["supertrend", "ST"], ["rvol", "RVOL"], ["setup", "Setup"], ["rr", "R:R"], ["fno", "F&O"], ["events", "Events"]];
    return `<div class="pills">${ids.map(([id, label]) => {
      const c = checks.find((x) => x.id === id);
      return c ? pill(c.status, label) : "";
    }).join("")}</div>`;
  }

  function card(r) {
    const out = decide(r);
    const p = r.plan || {};
    const sideCls = dcls(out.decision);
    const top = out.reasons[0];
    return `<div class="card sig ${sideCls}" data-sig="${esc(r.symbol)}">
      <div class="row"><span class="tk">${esc(r.ticker)}${r.is_index ? ' <small class="muted">index</small>' : ""}</span>
        <span class="dec ${sideCls}">${out.decision}</span></div>
      <div class="row sub"><span class="px">₹${fmt(r.price)}</span>
        <span class="muted">${r.score != null ? `score <b>${fmt(r.score, 0)}</b>/100 · ${esc(r.grade || "")}` : ""}${out.decision === "NO TRADE" && r.lean ? ` · leans ${esc(r.lean)}` : ""}</span></div>
      ${indicatorPills(r, out.checks)}
      ${p.valid && out.decision !== "NO TRADE" ? `<div class="plan five"><div>Entry<b>${fmt(p.entry)}</b></div><div>Stop<b>${fmt(p.stop)}</b></div>
        <div>T1<b>${fmt(p.target1)}</b></div><div>T2<b>${fmt(p.target2)}</b></div>
        <div>R:R<b>${p.rr ?? "–"}</b></div></div>
        <div class="qtyline">${out.qty ? `Qty <b>${out.qty}</b> · risk ₹${fmt(out.sizing.actual_risk, 0)}` : `<span class="muted">Qty: ${esc(out.sizing?.reason || "n/a")}</span>`}</div>` : ""}
      ${top && out.decision === "NO TRADE" ? `<div class="why">✗ ${esc(top)}${out.reasons.length > 1 ? ` <span class="muted">+${out.reasons.length - 1} more</span>` : ""}</div>` : ""}
    </div>`;
  }

  function render() {
    const run = S.run, list = $("#list");
    if (!run) { list.innerHTML = `<div class="empty">No validation results yet. They are published by the next scan.</div>`; return; }
    if (run.error) { list.innerHTML = `<div class="empty">Validation engine error in the last scan: ${esc(run.error)}</div>`; return; }
    const decided = run.results.map((r) => [r, decide(r)]);
    const trades = decided.filter(([, o]) => o.decision !== "NO TRADE");
    const n = { BUY: 0, SELL: 0 };
    trades.forEach(([, o]) => n[o.decision]++);
    const age = (Date.now() - Date.parse(run.evaluated_at)) / 60000;
    const t = new Date(run.evaluated_at).toLocaleString("en-IN", { hour: "2-digit", minute: "2-digit", day: "numeric", month: "short", timeZone: "Asia/Kolkata" });
    let shown = S.filter === "trades" ? trades : decided;
    if (S.q) shown = shown.filter(([r]) => r.ticker.toLowerCase().includes(S.q));
    const idx = shown.filter(([r]) => r.is_index), stk = shown.filter(([r]) => !r.is_index);
    list.innerHTML = `
      ${marketStrip(run.market)}
      <div class="sigbar"><span>Validated ${esc(t)} IST${age > (run.config.max_data_age_min ?? 35) ? ' · <b class="amber">stale</b>' : ""}</span>
        <button id="sig-settings" class="chip">⚙ Account</button></div>
      <div class="chips"><button class="chip ${S.filter === "trades" ? "active" : ""}" data-sf="trades">Trades (${trades.length})</button>
        <button class="chip ${S.filter === "all" ? "active" : ""}" data-sf="all">All checked (${run.results.length})</button>
        <span class="muted small">${n.BUY} BUY · ${n.SELL} SELL</span></div>
      ${!trades.length && S.filter === "trades" ? `<div class="empty">No trade passes every mandatory check right now. That is the system working: NO TRADE is the default.
        <br><button class="chip" data-sf="all" style="margin-top:10px">See why each was rejected</button></div>` : ""}
      ${idx.length ? `<div class="section">Indices</div>${idx.map(([r]) => card(r)).join("")}` : ""}
      ${stk.length ? `<div class="section">Stocks</div>${stk.map(([r]) => card(r)).join("")}` : ""}
      <p class="disclaimer">Scores grade setup quality only; they are not a probability of profit. F&O data is confirmation only and
        marked UNAVAILABLE when NSE can't be reached. Live news is not checked. Data: Yahoo Finance, may be delayed.</p>`;
    list.querySelectorAll("[data-sf]").forEach((b) => b.addEventListener("click", () => { S.filter = b.dataset.sf; render(); }));
    list.querySelectorAll("[data-sig]").forEach((el) => el.addEventListener("click", () => openDetail(el.dataset.sig)));
    $("#sig-settings").addEventListener("click", openSettings);
  }

  function openDetail(sym) {
    const r = S.run.results.find((x) => x.symbol === sym);
    const out = decide(r), p = r.plan || {}, rep = r.report || {}, ind = r.indicators || {};
    const groups = {};
    out.checks.forEach((c) => (groups[c.category] = groups[c.category] || []).push(c));
    const li = (arr) => (arr && arr.length ? `<ul>${arr.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : `<p class="muted">None</p>`);
    const bd = r.score_breakdown || {};
    const finalWhy = out.decision === "NO TRADE"
      ? `NO TRADE: ${out.reasons.length} reason(s). A high score never overrides a failed mandatory check.`
      : `${out.decision}: every mandatory check passed (including your account limits) and the setup scored ${fmt(r.score, 0)}/100 (${esc(r.grade)}).`;
    $("#sheet-content").innerHTML = `
      <div class="row"><h2>${esc(r.ticker)}</h2><span class="dec big ${dcls(out.decision)}">${out.decision}</span></div>
      <div class="row sub"><span class="px">₹${fmt(r.price)}</span><span class="muted">candle ${new Date(r.candle_time || r.evaluated_at).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" })} IST</span></div>
      <div class="scorebox"><div class="row"><b>${fmt(r.score, 0)}/100</b><span class="muted">${esc(r.grade)}</span></div>
        <div class="bars">${Object.entries(bd).map(([k, v]) => `<div><span>${BD[k] || k}</span><i><em style="width:${v.max ? (v.points / v.max) * 100 : 0}%"></em></i><b>${fmt(v.points, 1)}/${fmt(v.max, 0)}</b></div>`).join("")}</div></div>
      ${p.valid && out.decision === "NO TRADE" ? `<div class="warnline">Levels below are hypothetical, for study only. This is NOT a trade.</div>` : ""}
      ${p.valid ? `<div class="kv">
        <div><span>Entry</span><b>${fmt(p.entry)}</b></div><div><span>Stop-loss</span><b>${fmt(p.stop)}</b></div>
        <div><span>Target 1</span><b>${fmt(p.target1)}</b></div><div><span>Target 2</span><b>${fmt(p.target2)}</b></div>
        <div><span>R:R (T1)</span><b>${p.rr}</b></div><div><span>R:R (T2)</span><b>${p.rr_t2}</b></div>
        <div><span>Quantity</span><b>${out.qty ?? "–"}</b></div><div><span>Risk</span><b>${out.sizing?.actual_risk != null ? "₹" + fmt(out.sizing.actual_risk, 0) : "–"}</b></div></div>
        <p class="muted small">Stop: ${esc(p.stop_basis)}. T1: ${esc(p.target1_basis)}. Never move the stop further away and never average down.</p>` : ""}
      <div class="kv small">
        <div><span>VWAP</span><b>${fmt(ind.vwap)}</b></div><div><span>EMA 20 / 50</span><b>${fmt(ind.ema20)} / ${fmt(ind.ema50)}</b></div>
        <div><span>RSI 14</span><b>${fmt(ind.rsi, 1)}</b></div><div><span>ADX 14</span><b>${fmt(ind.adx, 1)}</b></div>
        <div><span>MACD hist</span><b>${fmt(ind.macd_hist)}</b></div><div><span>Supertrend</span><b>${esc(ind.supertrend || "–")}</b></div>
        <div><span>ATR 15m / daily</span><b>${fmt(ind.atr15)} / ${fmt(ind.daily_atr)}</b></div><div><span>RVOL (day)</span><b>${fmt(ind.rvol)}×</b></div></div>
      <h3>Validation checklist</h3>
      ${Object.keys(CAT).filter((k) => groups[k]).map((k) => `<div class="cgroup"><div class="ctitle">${CAT[k]}</div>
        ${groups[k].map((c) => `<div class="check">${pill(c.status, c.status === "UNAVAILABLE" ? "N/A DATA" : c.status)}
          <div><b>${esc(c.name)}</b>${c.mandatory ? ' <span class="mand">mandatory</span>' : ""}${c.client ? ' <span class="mand">your account</span>' : ""}
          <div class="muted">${esc(c.detail)}</div></div></div>`).join("")}</div>`).join("")}
      <h3>Validation report</h3>
      <div class="report">
        <h4>Why it was considered</h4><p>${esc(rep.why_considered)}</p>
        <h4>What confirms it</h4>${li(rep.confirmations)}
        <h4>What failed</h4>${li(out.reasons)}
        <h4>Risks / warnings</h4>${li(rep.risks)}
        <h4>What would invalidate it</h4>${li(rep.invalidation)}
        <h4>Final decision</h4><p><b>${esc(finalWhy)}</b></p>
      </div>`;
    $("#sheet").classList.remove("hidden");
  }

  function openSettings() {
    const s = V.settings(loadSettings());
    const f = (id, label, val, attrs = "") => `<label class="field"><span>${label}</span><input id="${id}" value="${esc(val ?? "")}" ${attrs}></label>`;
    $("#sheet-content").innerHTML = `<h2>Account & risk settings</h2>
      <p class="muted small">Stored only on this phone. Every signal is re-checked against these: position size, daily loss limit,
      open positions, no averaging, correlated sector exposure.</p>
      <div class="form">
        ${f("s-capital", "Capital (₹)", s.capital, 'inputmode="numeric"')}
        ${f("s-risk", "Risk per trade % (0.5–1)", s.risk_pct, 'inputmode="decimal"')}
        ${f("s-lev", "Max leverage (position ÷ capital)", s.max_leverage, 'inputmode="decimal"')}
        ${f("s-dll", "Daily loss limit %", s.daily_loss_limit_pct, 'inputmode="decimal"')}
        ${f("s-pnl", "Today's realised P&L (₹, loss negative)", s.realised_pnl_today, 'inputmode="decimal"')}
        ${f("s-maxpos", "Max open positions", s.max_open_positions, 'inputmode="numeric"')}
        ${f("s-sector", "Max positions per sector", s.max_positions_per_sector, 'inputmode="numeric"')}
        ${f("s-open", "Open positions (comma separated)", s.open_positions.map((x) => x.split(":")[1]).join(", "), 'autocapitalize="characters" placeholder="e.g. INFY, TCS"')}
        ${f("s-nifty", "NIFTY lot size", s.lot_sizes["IDX:NIFTY"], 'inputmode="numeric" placeholder="check current NSE lot size"')}
        ${f("s-bank", "BANKNIFTY lot size", s.lot_sizes["IDX:BANKNIFTY"], 'inputmode="numeric" placeholder="check current NSE lot size"')}
      </div>
      <button id="s-save" class="primary">Save</button>`;
    $("#sheet").classList.remove("hidden");
    $("#s-save").addEventListener("click", () => {
      const v = (id) => $(id).value;
      saveSettings(V.settings({
        capital: v("#s-capital"), risk_pct: v("#s-risk"), max_leverage: v("#s-lev"), daily_loss_limit_pct: v("#s-dll"),
        realised_pnl_today: v("#s-pnl"), max_open_positions: v("#s-maxpos"), max_positions_per_sector: v("#s-sector"),
        open_positions: v("#s-open"), lot_sizes: { "IDX:NIFTY": v("#s-nifty"), "IDX:BANKNIFTY": v("#s-bank") },
      }));
      $("#sheet").classList.add("hidden");
      const n = count(), b = document.querySelector("#n-signals");
      if (b) b.textContent = n ? n : "";
      render();
    });
  }

  function count() {
    if (!S.run || !S.run.results) return 0;
    return S.run.results.filter((r) => decide(r).decision !== "NO TRADE").length;
  }

  window.Signals = { set(run) { S.run = run; }, render, count, search(q) { S.q = q; } };
})();
