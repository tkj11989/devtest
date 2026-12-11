// BTST dashboard: validated BUY / WATCHLIST / NO TRADE, filters, table, trade lifecycle, alerts, backtest.
(function () {
  "use strict";
  const L = window.BtstLogic;
  const $ = (s) => document.querySelector(s);
  const fmt = (n, d = 2) => (n == null || !isFinite(n) ? "–" : Number(n).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }));
  const inr = (n) => (n == null || !isFinite(n) ? "–" : "₹" + Math.round(n).toLocaleString("en-IN"));
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const K = { set: "btstSettings", pos: "btstPositions", seen: "btstAlertsSeen", f: "btstFilters", view: "btstTableView" };
  const load = (k, d) => { try { return JSON.parse(localStorage[k] || "null") ?? d; } catch (e) { return d; } };
  const save = (k, v) => { localStorage[k] = JSON.stringify(v); };
  const S = { run: null, bt: null, filters: load(K.f, { dec: "actionable" }), table: load(K.view, false) };
  const CAT = { data: "Data & eligibility", market: "Market condition", technical: "Daily technicals", price_action: "Price action",
                delivery_volume: "Delivery & volume", sector: "Sector strength", levels: "Support / resistance",
                institutional: "Institutional / derivatives", overnight: "Overnight risk", risk: "Risk management", entry: "Entry timing" };
  const BD = { market: "Market", technical: "Technicals", price_action: "Price action", delivery_volume: "Delivery+vol",
               sector: "Sector RS", levels: "S/R", institutional: "Institutional", overnight: "Overnight" };
  const SETUP = { resistance_breakout: "Resistance breakout", flag_breakout: "Flag breakout", consolidation_breakout: "Base breakout",
                  breakout_retest: "Breakout retest", ema20_pullback: "EMA20 pullback", support_bounce: "Support bounce", vwap_reclaim: "VWAP reclaim" };
  const dcls = (d) => (d === "BUY" ? "buy" : d === "WATCHLIST" ? "watch" : "none");
  const pill = (st, t) => `<span class="pill ${String(st).toLowerCase()}">${esc(t)}</span>`;
  const riskCls = (c) => ({ Low: "pass", Moderate: "warn", High: "fail", Extreme: "fail" }[c] || "unavailable");

  const ctx = () => ({ config: S.run.config, evaluatedAt: S.run.evaluated_at, now: Date.now(), maxAgeMin: S.run.config.max_data_age_min || 35 });
  const positions = () => load(K.pos, []);
  const decide = (r) => L.reevaluate(r, load(K.set, {}), positions(), ctx());

  function marketStrip() {
    const m = S.run.market || {}, c = m.components || {}, on = S.run.market_overnight || {};
    const ch = (x) => (x == null ? "n/a" : `<b class="${x > 0 ? "up" : x < 0 ? "down" : ""}">${x > 0 ? "+" : ""}${fmt(x)}%</b>`);
    return `<div class="mstrip"><div class="row"><span class="mlabel ${m.score >= 20 ? "up" : m.score <= -20 ? "down" : ""}">${esc(m.label || "n/a")}</span>
      <span class="muted">overnight ${pill(riskCls(on.class), on.class || "n/a")}</span></div>
      <div class="meta"><span>NIFTY ${ch(c.nifty?.change_pct)}</span><span>BANKNIFTY ${ch(c.banknifty?.change_pct)}</span>
      <span>VIX <b>${fmt(c.vix?.value)}</b></span>${c.breadth ? `<span>A/D <b>${c.breadth.advances}/${c.breadth.declines}</b></span>` : ""}
      ${c.fii ? `<span>FII <b class="${c.fii.fii >= 0 ? "up" : "down"}">${fmt(c.fii.fii, 0)}</b> DII <b class="${c.fii.dii >= 0 ? "up" : "down"}">${fmt(c.fii.dii, 0)}</b> cr</span>` : `<span class="muted">FII/DII n/a</span>`}</div>
      ${on.reasons?.length ? `<div class="warnline">${esc(on.reasons.join(" · "))}</div>` : ""}</div>`;
  }

  function filtersBar(rows) {
    const f = S.filters;
    const uniq = (fn) => [...new Set(rows.map(fn).filter(Boolean))].sort();
    const sel = (key, label, opts) => `<label class="fsel"><span>${label}</span><select data-f="${key}">${opts.map(([v, t]) =>
      `<option value="${esc(v)}" ${String(f[key] ?? "") === String(v) ? "selected" : ""}>${esc(t)}</option>`).join("")}</select></label>`;
    return `<div class="chips">${[["actionable", "BUY + Watch"], ["BUY", "BUY"], ["all", "All"]].map(([v, t]) =>
      `<button class="chip ${f.dec === v ? "active" : ""}" data-dec="${v}">${t}</button>`).join("")}
      <span class="sep"></span><button class="chip ${S.table ? "active" : ""}" id="bt-table">Table</button></div>
      <div class="fgrid">
      ${sel("score", "Score", [["", "Any"], [60, "60+"], [70, "70+"], [80, "80+"], [90, "90+"]])}
      ${sel("sector", "Sector", [["", "All"], ...uniq((r) => r.sector).map((x) => [x, x])])}
      ${sel("category", "Category", [["", "All"], ...uniq((r) => r.category).map((x) => [x, x]), ["fno", "F&O stocks"]])}
      ${sel("deliv", "Delivery %", [["", "Any"], [40, "40%+"], [50, "50%+"], [60, "60%+"]])}
      ${sel("rvol", "Rel. volume", [["", "Any"], [1.2, "1.2x+"], [1.5, "1.5x+"], [2, "2x+"]])}
      ${sel("risk", "Overnight risk", [["", "Any"], ["Low", "Low"], ["Moderate", "≤ Moderate"], ["High", "≤ High"]])}
      ${sel("setup", "Setup", [["", "All"], ...uniq((r) => r.setup).map((x) => [x, SETUP[x] || x])])}</div>`;
  }

  function applyFilters(items) {
    const f = S.filters, rank = { Low: 0, Moderate: 1, High: 2, Extreme: 3 };
    return items.filter(([r, o]) =>
      (f.dec === "all" || (f.dec === "BUY" ? o.decision === "BUY" : o.decision !== "NO TRADE")) &&
      (!f.score || (r.score || 0) >= +f.score) && (!f.sector || r.sector === f.sector) &&
      (!f.category || (f.category === "fno" ? r.is_fno : r.category === f.category)) &&
      (!f.deliv || (r.delivery?.deliv_pct ?? -1) >= +f.deliv) && (!f.rvol || (r.indicators?.rvol ?? 0) >= +f.rvol) &&
      (!f.risk || rank[r.overnight?.class] <= rank[f.risk]) && (!f.setup || r.setup === f.setup));
  }

  const rs = (r) => r.sector_strength?.vs_nifty_5d;
  function card(r, o) {
    const p = r.plan || {}, ind = r.indicators || {};
    const top = o.decision === "NO TRADE" ? o.reasons[0] : o.decision === "WATCHLIST" ? o.pending[0] : null;
    return `<div class="card sig ${dcls(o.decision)}" data-bt="${esc(r.symbol)}">
      <div class="row"><span class="tk">${esc(r.ticker)} <small class="muted">${esc(r.sector || "")}</small></span><span class="dec ${dcls(o.decision)}">${o.decision}</span></div>
      <div class="row sub"><span class="px">₹${fmt(r.price)} <span class="chg ${r.change_pct >= 0 ? "up" : "down"}">${r.change_pct >= 0 ? "+" : ""}${fmt(r.change_pct)}%</span></span>
        <span class="muted">score <b>${fmt(r.score, 0)}</b> · ${esc(r.grade)} · data ${fmt(r.completeness, 0)}%</span></div>
      <div class="meta"><span>Trend <b>${esc((r.daily_trend || "").split(" (")[0])}</b></span><span>RSI <b>${fmt(ind.rsi, 0)}</b></span>
        <span>ADX <b>${fmt(ind.adx, 0)}</b></span><span>RVOL <b>${fmt(ind.rvol)}×</b></span>
        <span>Deliv <b>${r.delivery?.deliv_pct != null ? fmt(r.delivery.deliv_pct, 1) + "%" : "n/a"}</b></span>
        <span>RS vs NIFTY <b class="${rs(r) > 0 ? "up" : "down"}">${rs(r) != null ? (rs(r) > 0 ? "+" : "") + fmt(rs(r), 1) + "%" : "–"}</b></span>
        <span>Overnight ${pill(riskCls(r.overnight?.class), r.overnight?.class || "n/a")}</span></div>
      ${p.valid && o.decision !== "NO TRADE" ? `<div class="plan five"><div>Entry<b>${fmt(p.entry)}</b></div><div>Stop<b>${fmt(p.stop)}</b></div>
        <div>T1<b>${fmt(p.target1)}</b></div><div>T2<b>${fmt(p.target2)}</b></div><div>R:R<b>${p.rr}</b></div></div>
        <div class="qtyline">${o.sizing?.qty ? `Qty <b>${o.sizing.qty}</b> · capital ${inr(o.sizing.capital_required)} · max loss ${inr(o.sizing.loss_at_stop)} (gap stress ${inr(o.sizing.gap_stress_loss)})` : `<span class="muted">${esc(o.sizing?.reason || "")}</span>`}</div>` : ""}
      ${r.setup ? `<div class="muted small" style="margin-top:4px">${esc(SETUP[r.setup] || r.setup)}</div>` : ""}
      ${top ? `<div class="why ${o.decision === "WATCHLIST" ? "amber" : ""}">${o.decision === "WATCHLIST" ? "◷" : "✗"} ${esc(top)}</div>` : ""}</div>`;
  }

  function table(items) {
    const cols = ["Stock", "CMP", "Score", "Market", "Daily trend", "RSI", "ADX", "RVOL", "Deliv %", "Sector RS", "Entry", "SL", "T1", "T2", "R:R", "Overnight", "Decision"];
    const mk = S.run.market?.label || "";
    return `<div class="tablewrap"><table class="bt"><thead><tr>${cols.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>
      ${items.map(([r, o]) => { const p = r.plan || {}, i = r.indicators || {}; const show = p.valid && o.decision !== "NO TRADE";
        return `<tr data-bt="${esc(r.symbol)}"><td><b>${esc(r.ticker)}</b><br><small class="muted">${esc(r.sector || "")}</small></td><td>${fmt(r.price)}</td>
        <td><b>${fmt(r.score, 0)}</b></td><td>${esc(mk)}</td><td>${esc((r.daily_trend || "").split(" (")[0])}</td><td>${fmt(i.rsi, 0)}</td><td>${fmt(i.adx, 0)}</td>
        <td>${fmt(i.rvol)}</td><td>${r.delivery?.deliv_pct != null ? fmt(r.delivery.deliv_pct, 1) : "n/a"}</td><td>${rs(r) != null ? fmt(rs(r), 1) + "%" : "–"}</td>
        <td>${show ? fmt(p.entry) : "–"}</td><td>${show ? fmt(p.stop) : "–"}</td><td>${show ? fmt(p.target1) : "–"}</td><td>${show ? fmt(p.target2) : "–"}</td>
        <td>${show ? p.rr : "–"}</td><td>${pill(riskCls(r.overnight?.class), r.overnight?.class || "n/a")}</td><td><span class="dec ${dcls(o.decision)}">${o.decision}</span></td></tr>`; }).join("")}
      </tbody></table></div>`;
  }

  function positionsBlock() {
    const ps = positions();
    if (!ps.length) return "";
    const snaps = S.run.snapshots || {};
    let changed = false;
    const html = ps.map((p, i) => {
      if (p.status !== "open") return `<div class="pos closed"><div class="row"><b>${esc(p.ticker)}</b><span class="${p.net >= 0 ? "up" : "down"}">${inr(p.net)} net</span></div>
        <div class="muted small">bought ${fmt(p.entry)} × ${p.qty} on ${p.date}, sold ${fmt(p.exit)} on ${p.exitDate} (costs ${inr(p.costs)})</div>
        <button class="chip" data-pdel="${i}">Remove</button></div>`;
      const before = p.day2;
      const lc = L.lifecycle(p, snaps[p.symbol], Date.now());
      if (p.day2 !== before) changed = true;
      return `<div class="pos"><div class="row"><b>${esc(p.ticker)}</b><span class="muted">${{ day1: "Day 1 · bought", overnight: "Overnight", day2: "Day 2 · exit day", expired: "Past exit day" }[lc.phase] || lc.phase}</span></div>
        <div class="meta"><span>Entry <b>${fmt(p.entry)}</b> × ${p.qty}</span><span>SL <b>${fmt(p.stop)}</b></span><span>T1 <b>${fmt(p.target1)}</b></span>
        <span>Now <b>${fmt(lc.price)}</b></span><span>P&L <b class="${lc.pnl >= 0 ? "up" : "down"}">${inr(lc.pnl)}</b></span>${lc.gapPct != null ? `<span>Gap <b>${fmt(lc.gapPct)}%</b></span>` : ""}</div>
        ${lc.alerts.map((a) => `<div class="palert ${a.level}">${esc(a.msg)}</div>`).join("")}
        <div class="row" style="margin-top:6px;justify-content:flex-start;gap:6px"><button class="chip" data-pexit="${i}">Record exit</button><button class="chip" data-pdel="${i}">Delete</button></div></div>`;
    }).join("");
    if (changed) save(K.pos, ps);
    return `<div class="section">My BTST trades</div>${html}`;
  }

  function alertsBlock() {
    const w = new Set(window.Watch.list());
    const server = (S.run.alerts || []).filter((a) => !a.symbol || w.has(a.symbol)).slice().reverse();
    const ps = positions().filter((p) => p.status === "open");
    const posAlerts = ps.flatMap((p) => L.lifecycle(Object.assign({}, p), (S.run.snapshots || {})[p.symbol], Date.now()).alerts
      .filter((a) => a.level !== "info").map((a) => ({ key: `${p.symbol}|${a.type}|${S.run.session}`, message: `${p.ticker}: ${a.msg}` })));
    const all = posAlerts.concat(server.map((a) => ({ key: `${a.symbol}|${a.type}|${a.session}`, message: a.message, time: a.time })));
    notify(all);
    if (!all.length) return "";
    return `<details class="alerts" ${posAlerts.length ? "open" : ""}><summary>🔔 Alerts (${all.length})
      ${"Notification" in window && Notification.permission === "default" ? `<button class="chip" id="bt-notify">Enable notifications</button>` : ""}</summary>
      ${all.slice(0, 30).map((a) => `<div class="alert">${a.time ? `<span class="muted">${new Date(a.time).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" })}</span> ` : ""}${esc(a.message)}</div>`).join("")}
      <div class="muted small">Negative-news alerts aren't available (no free news feed). Notifications only work while the app is open.</div></details>`;
  }

  function notify(all) {
    const seen = new Set(load(K.seen, []));
    const fresh = all.filter((a) => !seen.has(a.key));
    if (!fresh.length) return;
    if ("Notification" in window && Notification.permission === "granted" && seen.size) {
      fresh.slice(0, 3).forEach((a) => { try { new Notification("BTST", { body: a.message, icon: "icon-192.png" }); } catch (e) { /* not supported */ } });
    }
    save(K.seen, [...seen, ...fresh.map((a) => a.key)].slice(-500));
  }

  function backtestBlock() {
    const b = S.bt;
    if (!b || !b.windows) return `<details class="bt-res"><summary>📈 Historical backtest</summary><p class="muted">No backtest published yet (it runs after market close, weekly).</p></details>`;
    const row = (w) => `<tr><td>${esc(w.label)}</td><td>${w.trades}</td><td>${w.win_rate ?? "–"}%</td><td>${inr(w.avg_profit)}</td><td>${inr(w.avg_loss)}</td>
      <td>${w.profit_factor ?? "–"}</td><td>${w.max_drawdown_pct}%</td><td class="${w.return_pct >= 0 ? "up" : "down"}">${w.return_pct}%</td><td>${inr(w.costs)}</td></tr>`;
    const grp = (w, k, title) => `<h4>${title}</h4><table class="bt small"><tr><th></th><th>Trades</th><th>Win %</th><th>Net</th></tr>${Object.entries(w[k] || {}).map(([n, s]) =>
      `<tr><td>${esc(n)}</td><td>${s.trades}</td><td>${s.win_rate ?? "–"}</td><td class="${s.net_pnl >= 0 ? "up" : "down"}">${inr(s.net_pnl)}</td></tr>`).join("")}</table>`;
    const last = b.windows[b.windows.length - 1];
    return `<details class="bt-res"><summary>📈 Historical backtest (${esc(b.start)} → ${esc(b.end)})</summary>
      <div class="tablewrap"><table class="bt"><tr><th>Period</th><th>Trades</th><th>Win</th><th>Avg win</th><th>Avg loss</th><th>PF</th><th>Max DD</th><th>Return</th><th>Costs</th></tr>${b.windows.map(row).join("")}</table></div>
      <p class="muted small">Capital ${inr(b.assumptions.capital)}, risk ${b.assumptions.risk_pct}%/trade, max ${b.assumptions.max_open} positions, net of brokerage, STT, exchange, SEBI, GST, stamp duty and ${b.assumptions.costs.slippage_pct}% slippage per side. Holding period: 1 session. Earnings dates: ${esc(b.earnings_dates)}.</p>
      ${grp(last, "by_score", "By score (re-scaled)")}${grp(last, "by_market", "By market condition")}${grp(last, "by_gap", "Next-day open")}${grp(last, "by_exit", "Exit type")}${grp(last, "by_sector", "By sector")}
      <h4>Limitations</h4><ul class="small">${b.limitations.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      <p class="muted small">Past results don't guarantee future results.</p></details>`;
  }

  function render() {
    const list = $("#list");
    if (!S.run) { list.innerHTML = `<div class="empty">No BTST validation published yet. It appears after the next scan.</div>`; return; }
    if (S.run.error) { list.innerHTML = `<div class="empty">BTST engine error in the last scan: ${esc(S.run.error)}</div>`; return; }
    if (!window.Watch.list().length) { list.innerHTML = `<div class="empty">Add up to ${window.Watch.MAX} stocks in <b>My 20</b> to see BTST validation for them.</div>`; return; }
    const items = mine().map((r) => [r, decide(r)]);
    const shown = applyFilters(items);
    const n = { BUY: 0, WATCHLIST: 0 };
    items.forEach(([, o]) => { if (n[o.decision] != null) n[o.decision]++; });
    const t = new Date(S.run.evaluated_at).toLocaleString("en-IN", { hour: "2-digit", minute: "2-digit", day: "numeric", month: "short", timeZone: "Asia/Kolkata" });
    list.innerHTML = `${marketStrip()}
      <div class="sigbar"><span>Validated ${esc(t)} IST · ${n.BUY} BUY · ${n.WATCHLIST} watch</span><button id="bt-settings" class="chip">⚙ Account</button></div>
      ${alertsBlock()}${positionsBlock()}${filtersBar(mine())}
      ${shown.length ? (S.table ? table(shown) : shown.map(([r, o]) => card(r, o)).join("")) :
        `<div class="empty">Nothing matches. NO TRADE is the default: a BTST needs every mandatory condition, delivery data and the 14:30–15:20 window.<br><button class="chip" data-dec="all" style="margin-top:10px">Show all with reasons</button></div>`}
      ${backtestBlock()}
      <p class="disclaimer">Sources: ${esc(S.run.sources?.delivery || "")}; ${esc(S.run.sources?.nse || "")}. Scores grade setup quality, not the probability of profit. Not investment advice.</p>`;
    list.querySelectorAll("[data-dec]").forEach((b) => b.addEventListener("click", () => { S.filters.dec = b.dataset.dec; save(K.f, S.filters); render(); }));
    list.querySelectorAll("[data-f]").forEach((s) => s.addEventListener("change", () => { S.filters[s.dataset.f] = s.value; save(K.f, S.filters); render(); }));
    list.querySelectorAll("[data-bt]").forEach((el) => el.addEventListener("click", () => openDetail(el.dataset.bt)));
    list.querySelectorAll("[data-pexit]").forEach((b) => b.addEventListener("click", () => recordExit(+b.dataset.pexit)));
    list.querySelectorAll("[data-pdel]").forEach((b) => b.addEventListener("click", () => { const ps = positions(); ps.splice(+b.dataset.pdel, 1); save(K.pos, ps); render(); }));
    $("#bt-table").addEventListener("click", () => { S.table = !S.table; save(K.view, S.table); render(); });
    $("#bt-settings").addEventListener("click", openSettings);
    const nb = $("#bt-notify");
    if (nb) nb.addEventListener("click", (e) => { e.preventDefault(); Notification.requestPermission().then(render); });
  }

  function openDetail(sym) {
    const r = S.run.results.find((x) => x.symbol === sym);
    const o = decide(r), p = r.plan || {}, rep = r.report || {}, z = o.sizing || {};
    const groups = {};
    o.checks.forEach((c) => (groups[c.category] = groups[c.category] || []).push(c));
    const li = (a) => (a && a.length ? `<ul>${a.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : `<p class="muted">None</p>`);
    const bd = r.score_breakdown || {};
    $("#sheet-content").innerHTML = `
      <div class="row"><h2>${esc(r.ticker)}</h2><span class="dec big ${dcls(o.decision)}">${o.decision}</span></div>
      <div class="row sub"><span class="px">₹${fmt(r.price)}</span><span class="muted">${esc(r.sector || "")} · ${esc(r.category || "")}${r.is_fno ? " · F&O" : ""}</span></div>
      <div class="scorebox"><div class="row"><b>${fmt(r.score, 1)}/100 · ${esc(r.grade)}</b><span class="muted">data ${fmt(r.completeness, 0)}% · confidence ${esc(r.confidence)}</span></div>
        <div class="bars">${Object.entries(bd).map(([k, v]) => `<div><span>${BD[k] || k}</span><i><em style="width:${v.max ? v.points / v.max * 100 : 0}%"></em><u style="width:${v.max ? (v.max - v.available) / v.max * 100 : 0}%"></u></i><b>${fmt(v.points, 1)}/${v.max}</b></div>`).join("")}</div>
        <div class="muted small">Hatched = data unavailable (no points awarded). Score on available data: ${fmt(r.adjusted_score, 1)}.</div></div>
      ${p.valid && o.decision === "NO TRADE" ? `<div class="warnline">Levels below are hypothetical, for study only. This is NOT a trade.</div>` : ""}
      ${p.valid ? `<div class="kv">
        <div><span>Entry</span><b>${fmt(p.entry)}</b></div><div><span>Stop-loss</span><b>${fmt(p.stop)}</b></div>
        <div><span>Target 1</span><b>${fmt(p.target1)}</b></div><div><span>Target 2</span><b>${fmt(p.target2)}</b></div>
        <div><span>Upside (T1/T2)</span><b>${fmt(p.upside_pct)}% / ${fmt(p.upside2_pct)}%</b></div><div><span>Downside</span><b>${fmt(p.downside_pct)}%</b></div>
        <div><span>R:R (T1/T2)</span><b>${p.rr} / ${p.rr_t2}</b></div><div><span>Quantity</span><b>${z.qty ?? "–"}</b></div>
        <div><span>Capital needed</span><b>${inr(z.capital_required)}</b></div><div><span>Max loss (at SL)</span><b>${inr(z.loss_at_stop)}</b></div>
        <div><span>Gap-stress loss</span><b>${inr(z.gap_stress_loss)}</b></div><div><span>Permitted loss</span><b>${inr(z.risk_amount)}</b></div>
        <div><span>Est. costs</span><b>${inr(z.est_costs)}</b></div><div><span>Net at T1</span><b>${inr(z.net_at_t1)}</b></div></div>
        <p class="muted small">Stop: ${esc(p.stop_basis)}. T1: ${esc(p.target1_basis)}. T2: ${esc(p.target2_basis)}. Size covers a 95th-percentile historical gap-down (${fmt(r.indicators?.gap_down_p95)}%); a gap can still be larger.</p>` : ""}
      ${o.decision === "BUY" && z.qty ? `<button id="bt-record" class="primary">Record this BTST trade (${z.qty} @ ${fmt(p.entry)})</button>` : ""}
      <h3>Validation checklist</h3>
      ${Object.keys(CAT).filter((k) => groups[k]).map((k) => `<div class="cgroup"><div class="ctitle">${CAT[k]}</div>${groups[k].map((c) => `<div class="check">${pill(c.status, c.status === "UNAVAILABLE" ? "N/A DATA" : c.status)}
        <div><b>${esc(c.name)}</b>${c.gate ? ` <span class="mand">${c.gate === "hard" ? "mandatory" : "confirmation"}</span>` : ""}${c.client ? ' <span class="mand">your account</span>' : ""}<div class="muted">${esc(c.detail)}</div></div></div>`).join("")}</div>`).join("")}
      <h3>Validation report</h3><div class="report">
        <h4>Why it was considered</h4><p>${esc(rep.why_considered)}</p><h4>What confirms it</h4>${li(rep.confirmations)}
        <h4>Rejected because</h4>${li(o.reasons)}<h4>Still needs confirmation</h4>${li(o.pending)}
        <h4>Risks</h4>${li(rep.risks)}<h4>What would invalidate it</h4>${li(rep.invalidation)}
        <h4>Final decision</h4><p><b>${esc(o.decision)}</b>: ${esc(o.decision === r.decision ? rep.decision : "re-checked with your account settings / signal age")}</p>
        <h4>BTST settlement & broker rules</h4><p class="small">${esc(rep.settlement)}</p></div>`;
    $("#sheet").classList.remove("hidden");
    const rb = $("#bt-record");
    if (rb) rb.addEventListener("click", () => {
      const ps = positions();
      ps.push({ symbol: r.symbol, ticker: r.ticker, sector: r.sector, entry: p.entry, qty: z.qty, stop: p.stop, target1: p.target1, target2: p.target2,
                date: S.run.session, recorded_at: new Date().toISOString(), status: "open", overnight: r.overnight?.class, score: r.score,
                report: { decision: o.decision, score: r.score, grade: r.grade, setup: r.setup, checks: o.checks.map((c) => [c.id, c.status]), why: rep.why_considered, invalidation: rep.invalidation } });
      save(K.pos, ps);
      $("#sheet").classList.add("hidden");
      render();
    });
  }

  function recordExit(i) {
    const ps = positions(), p = ps[i];
    const v = prompt(`Exit price for ${p.ticker} (bought ${p.entry} × ${p.qty})`, (S.run.snapshots?.[p.symbol]?.price ?? p.entry).toString());
    if (v == null || !isFinite(+v) || +v <= 0) return;
    const s = L.settings(load(K.set, {}), S.run.config);
    ps[i] = L.closePosition(p, +v, new Date().toISOString().slice(0, 10), S.run.config.costs, s.brokerage_per_order);
    save(K.pos, ps);
    render();
  }

  function openSettings() {
    const s = L.settings(load(K.set, {}), S.run.config);
    const f = (id, label, val) => `<label class="field"><span>${label}</span><input id="${id}" value="${esc(val)}" inputmode="decimal"></label>`;
    $("#sheet-content").innerHTML = `<h2>BTST account settings</h2><p class="muted small">Stored on this phone only. Every BTST signal is re-sized and re-checked with these values.</p>
      <div class="form">${f("b-cap", "Capital (₹)", s.capital)}${f("b-risk", "Risk per trade % (0.5–1)", s.risk_pct)}
      ${f("b-pos", "Max one position, % of capital", s.max_position_pct)}${f("b-exp", "Max overnight exposure, % of capital", s.max_overnight_exposure_pct)}
      ${f("b-open", "Max open BTST positions", s.max_open_btst)}${f("b-sec", "Max positions per sector", s.max_per_sector)}
      ${f("b-gap", "Gap-stress multiplier", s.gap_stress_mult)}${f("b-brk", "Brokerage per order (₹)", s.brokerage_per_order)}</div>
      <button id="b-save" class="primary">Save</button>`;
    $("#sheet").classList.remove("hidden");
    $("#b-save").addEventListener("click", () => {
      const v = (id) => $(id).value;
      save(K.set, L.settings({ capital: v("#b-cap"), risk_pct: v("#b-risk"), max_position_pct: v("#b-pos"), max_overnight_exposure_pct: v("#b-exp"),
        max_open_btst: v("#b-open"), max_per_sector: v("#b-sec"), gap_stress_mult: v("#b-gap"), brokerage_per_order: v("#b-brk") }, S.run.config));
      $("#sheet").classList.add("hidden");
      render();
    });
  }

  function mine() {                       // only the user's stocks (My 20)
    const w = new Set(window.Watch.list());
    return (S.run?.results || []).filter((r) => w.has(r.symbol));
  }

  function count() {
    if (!S.run || !S.run.results) return 0;
    return mine().filter((r) => decide(r).decision === "BUY").length;
  }
  window.Btst = { set(run, bt) { S.run = run; S.bt = bt; }, render, count };
})();
