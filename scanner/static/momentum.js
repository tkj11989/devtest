// Focus-20 intraday momentum panel (top of the Intraday tab). Shows only the user's stocks (window.Watch).
(function () {
  const $ = (s) => document.querySelector(s);
  const fmt = (n, d = 2) => (n == null ? "–" : Number(n).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }));
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const sign = (n, d = 2) => (n == null ? "–" : `${n >= 0 ? "+" : ""}${fmt(n, d)}%`);
  const S = { run: null, hist: null };
  const PHASE = { pre_open: "Before the open", first_hour: "First hour forming · decision at 10:15", live: "Live · exit at 15:15", done: "Session closed" };
  const MPILL = { PASS: "pass", FAIL: "fail", WAIT: "warn", UNAVAILABLE: "na" };
  const cap = () => Math.max(1000, +localStorage.focusCap || 10000);

  const mine = () => {
    const w = new Set(window.Watch.list());
    return (S.run?.results || []).filter((r) => w.has(r.symbol));
  };

  function buyCard(r) {
    const entry = r.entry ?? r.entry_ref, qty = entry ? Math.floor(cap() / entry) : 0;
    const risk = entry && r.stop ? qty * (entry - r.stop) : null;
    const out = {
      PENDING: `<b>Enter at the 10:15 candle's open</b> (first hour closed at ₹${fmt(r.entry_ref)})`,
      OPEN: `<b>OPEN</b> · now ₹${fmt(r.last)} <b class="${r.ret_pct >= 0 ? "up" : "down"}">${sign(r.ret_pct)}</b>`,
      STOPPED: `<b class="down">STOPPED</b> at ₹${fmt(r.exit)} (${esc(r.exit_time)}) <b class="down">${sign(r.ret_pct)}</b>`,
      CLOSED: `<b>CLOSED 15:15</b> at ₹${fmt(r.exit)} <b class="${r.ret_pct >= 0 ? "up" : "down"}">${sign(r.ret_pct)}</b>`,
      BREAKEVEN: `<b>STOP AT ENTRY</b> at ₹${fmt(r.exit)} (${esc(r.exit_time)}) <b>${sign(r.ret_pct)}</b>`,
      TRAILED: `<b class="up">TRAILING STOP</b> at ₹${fmt(r.exit)} (${esc(r.exit_time)}) <b class="${r.ret_pct >= 0 ? "up" : "down"}">${sign(r.ret_pct)}</b>`,
      VWAP_EXIT: `<b>CLOSED BELOW VWAP</b> at ₹${fmt(r.exit)} (${esc(r.exit_time)}) <b class="${r.ret_pct >= 0 ? "up" : "down"}">${sign(r.ret_pct)}</b>`,
    }[r.outcome] || "";
    return `<div class="card sig buy">
      <div class="row"><span class="tk">${esc(r.ticker)}</span><span class="dec buy">BUY</span></div>
      <div class="meta"><span>First hour <b class="up">${sign(r.first_hour_pct)}</b></span><span>Close in range <b>${fmt(r.close_pos * 100, 0)}%</b></span></div>
      <div class="plan"><div>Entry<b>${r.entry ? fmt(r.entry) : "10:15 open"}</b></div><div>Stop (1st‑hr low)<b>${fmt(r.stop)}</b></div>
        <div>Risk<b>${r.risk_pct != null ? `${fmt(r.risk_pct)}%` : "–"}</b></div><div>Exit<b>15:15</b></div></div>
      <div class="qtyline">₹${fmt(cap(), 0)} per trade → <b>${qty} shares</b>${risk != null ? ` · max loss ≈ ₹${fmt(risk, 0)}` : ""}</div>
      <div class="why">${out}</div></div>`;
  }

  function record(trades, title) {
    const done = trades.filter((t) => ["STOPPED", "CLOSED", "BREAKEVEN", "TRAILED", "VWAP_EXIT"].includes(t.outcome));
    if (!done.length) return `<p class="muted small">${title}: no finished trades logged yet.</p>`;
    const wins = done.filter((t) => t.ret_pct > 0).length;
    const net = done.reduce((a, t) => a + (t.net_10k || 0), 0);
    const avg = done.reduce((a, t) => a + t.ret_pct, 0) / done.length;
    return `<div class="kv"><div><span>${title}</span><b>${done.length} trades</b></div><div><span>Win rate</span><b>${fmt(wins / done.length * 100, 0)}%</b></div>
      <div><span>Avg move</span><b class="${avg >= 0 ? "up" : "down"}">${sign(avg)}</b></div><div><span>Net per ₹10k each</span><b class="${net >= 0 ? "up" : "down"}">₹${fmt(net, 0)}</b></div></div>`;
  }

  function panel() {
    const run = S.run;
    if (!run || run.error) return `<div class="empty">Focus‑20 momentum signals are published by the next scan.</div>`;
    const w = window.Watch.list();
    const rows = mine(), m = run.market || {};
    const buys = rows.filter((r) => r.status === "BUY"), rest = rows.filter((r) => r.status !== "BUY");
    const date = new Date(run.session + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", weekday: "short" });
    let h = `<div class="section"><span class="dot" style="background:var(--blue)"></span>Focus‑20 momentum · ${date}<span class="count">${PHASE[run.phase] || ""}</span></div>
      <div class="mstrip"><span class="pill ${MPILL[m.status] || "na"}">${m.status === "PASS" ? "MARKET ✓" : m.status === "FAIL" ? "NO TRADE DAY" : m.status === "WAIT" ? "WAITING" : "N/A"}</span>
        <span>${esc(m.detail || "")}</span></div>`;
    if (!w.length) return h + `<div class="empty">Add up to ${window.Watch.MAX} stocks in <b>My 20</b> to get signals.</div>`;
    if (m.status === "FAIL") h += `<p class="muted small">Market filter failed: no long trades today (the rule only buys when NIFTY's first hour is up more than +${run.rules.nifty_min_pct}%).</p>`;
    h += buys.map(buyCard).join("") || (run.phase === "first_hour" || run.phase === "pre_open" ? "" : `<div class="empty">No BUY signal in your ${w.length} stocks this session.</div>`);
    if (rest.length) {
      h += `<details class="alerts" ${run.phase === "first_hour" ? "open" : ""}><summary>Your other stocks (${rest.length})</summary>
        <div class="tablewrap"><table class="bt"><tr><th>Stock</th><th>1st hour</th><th>Close in range</th><th>Why not</th></tr>
        ${rest.map((r) => `<tr><td>${esc(r.ticker)}</td><td class="${(r.first_hour_pct || 0) >= 0 ? "up" : "down"}">${sign(r.first_hour_pct)}</td>
          <td>${r.close_pos != null ? `${fmt(r.close_pos * 100, 0)}%` : "–"}</td><td class="muted small">${esc((r.reasons || [])[0] || r.status)}</td></tr>`).join("")}
        </table></div></details>`;
    }
    const trades = S.hist?.trades || [];
    const ws = new Set(w);
    h += `<details class="bt-res"><summary>Track record (live log, after costs)</summary>
      ${record(trades.filter((t) => ws.has(t.symbol)), "Your stocks")}${record(trades, "All stocks")}
      ${trades.filter((t) => ws.has(t.symbol)).slice(-10).reverse().map((t) => `<div class="small">${t.session} · <b>${esc(t.ticker)}</b> ${esc(t.outcome || "")}
        ${t.ret_pct != null ? `<b class="${t.ret_pct >= 0 ? "up" : "down"}">${sign(t.ret_pct)}</b>` : ""}</div>`).join("")}
      <p class="muted small">Net uses ₹10k per trade, 0.05% slippage each side and intraday charges.</p></details>
      <details class="bt-res"><summary>Rules &amp; settings</summary>
      <p class="small">1) NIFTY's first hour (09:15–10:15) must close above <b>+${run.rules.nifty_min_pct}%</b>.
        2) The stock's first hour must close above <b>+${run.rules.stock_min_pct}%</b>, in the <b>top 10%</b> of its first‑hour range.
        3) Buy at the 10:15 candle's open, stop‑loss at the first‑hour low, no fixed target, exit at 15:15. Long only.</p>
      <p class="muted small">Research 2024–26 (hourly data, 20 most volatile liquid F&amp;O stocks re‑picked monthly): 362 trades, 45% wins,
        about +₹10 per ₹10k trade after costs (profit factor 1.15). Small edge, not guaranteed; GitHub can run scans late, so check the price before entering.</p>
      <label class="field"><span>Capital per trade (₹)</span><input id="mo-cap" type="number" min="1000" step="1000" value="${cap()}"></label></details>`;
    return h;
  }

  function bind() {
    const c = $("#mo-cap");
    if (c) c.addEventListener("change", () => { localStorage.focusCap = Math.max(1000, +c.value || 10000); window.App?.render(); });
  }

  window.Momentum = {
    set(run, hist) { S.run = run; S.hist = hist; },
    panel, bind,
    count() { return mine().filter((r) => r.status === "BUY").length; },
  };
})();
