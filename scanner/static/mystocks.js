// "My Stocks" tab: demand & supply zones (all timeframes) for stocks the user picks.
// Selection lives in localStorage.myStocks; zone data comes from data/stocks/index.json (+ one file per stock).
(function () {
  const $ = (s) => document.querySelector(s);
  const fmt = (n, d = 2) => (n == null ? "–" : Number(n).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }));
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const TF = [["intraday", "Intraday", "15m"], ["btst", "BTST", "60m"], ["weekly", "Weekly", "Daily"]];
  const ST = { in_zone: "IN ZONE", bouncing: "REACTING", approaching: "NEAR" };
  const S = { index: null, files: {}, tf: "intraday" };

  const selected = () => { try { return JSON.parse(localStorage.myStocks || "[]"); } catch (e) { return []; } };
  const save = (list) => { localStorage.myStocks = JSON.stringify(list); };
  const bySym = () => Object.fromEntries((S.index?.stocks || []).map((s) => [s.symbol, s]));

  function editUrl() {
    const h = location.hostname, seg = location.pathname.split("/").filter(Boolean)[0];
    if (!h.endsWith(".github.io") || !seg) return null;
    return `https://github.com/${h.split(".")[0]}/${seg}/edit/master/scanner/my_stocks.txt`;
  }

  function zoneCell(z, kind) {
    if (!z) return `<div class="mz none">No ${kind} zone</div>`;
    const st = ST[z.status];
    const where = z.status === "in_zone" ? "inside" : `${fmt(Math.abs(z.distance_pct))}% ${kind === "demand" ? "below" : "above"}`;
    return `<div class="mz ${kind} ${z.status}"><span class="mzs">${st || where}</span>
      <b>${fmt(z.bottom)}–${fmt(z.top)}</b>${st ? `<span class="muted"> · ${where}</span>` : ""}${z.tests ? `<span class="muted"> · tested ${z.tests}×</span>` : ""}</div>`;
  }

  function inZone(s) {
    return TF.some(([k]) => ["demand", "supply"].some((side) => s.tf[k]?.[side]?.status === "in_zone"));
  }
  function heat(s) {   // for sorting: 0 = inside a zone, 1 = reacting/near, 2 = far
    let best = 2;
    for (const [k] of TF) for (const side of ["demand", "supply"]) {
      const st = s.tf[k]?.[side]?.status;
      if (st === "in_zone") best = 0; else if ((st === "bouncing" || st === "approaching") && best > 1) best = 1;
    }
    return best;
  }

  function card(s) {
    const kinds = new Set();
    TF.forEach(([k]) => ["demand", "supply"].forEach((side) => { if (s.tf[k]?.[side]?.status === "in_zone") kinds.add(side); }));
    const cls = kinds.size === 1 ? [...kinds][0] : "";
    const chg = s.change_pct == null ? "" : `<span class="chg ${s.change_pct >= 0 ? "up" : "down"}">${s.change_pct >= 0 ? "+" : ""}${fmt(s.change_pct)}%</span>`;
    return `<div class="card ms ${cls} ${heat(s) === 0 ? "" : "approaching"}" data-ms="${esc(s.symbol)}">
      <div class="row"><span class="tk">${esc(s.ticker)}</span><span><span class="px">₹${fmt(s.price)}</span>${chg}</span></div>
      <div class="msgrid">${TF.map(([k, label, tf]) => {
        const t = s.tf[k];
        if (!t) return `<div class="mtf">${label}<small>${tf}</small></div><div class="mz none" style="grid-column:span 2">No data</div>`;
        return `<div class="mtf">${label}<small>${tf} · ${t.trend}${t.setup ? " · setup" : ""}</small></div>${zoneCell(t.demand, "demand")}${zoneCell(t.supply, "supply")}`;
      }).join("")}</div></div>`;
  }

  function render() {
    const list = selected(), map = bySym();
    const url = editUrl();
    if (S.index?.updated_at) {
      const t = new Date(S.index.updated_at);
      $("#updated").textContent = `Updated ${t.toLocaleString("en-IN", { hour: "2-digit", minute: "2-digit", day: "numeric", month: "short", timeZone: "Asia/Kolkata" })}`;
    }
    let html = `<div class="msbar"><span>${list.length ? `${list.length} selected` : "No stocks selected"}</span>
      <button id="ms-edit" class="chip active">+ Add / remove stocks</button></div>`;
    if (!S.index) html += `<div class="empty">Zone data for My Stocks is published by the next scan.</div>`;
    else if (!list.length) html += `<div class="empty">Pick stocks to see their demand and supply zones on the 15‑min, 60‑min and daily charts.</div>`;
    else {
      const rows = list.map((sym) => map[sym]).filter(Boolean).sort((a, b) => heat(a) - heat(b) || a.ticker.localeCompare(b.ticker));
      html += rows.map(card).join("");
      const missing = list.filter((sym) => !map[sym]);
      if (missing.length) html += `<div class="empty">No data this scan: ${esc(missing.map((m) => m.split(":")[1]).join(", "))}</div>`;
    }
    html += `<p class="muted small" style="padding:4px 2px">Nearest valid demand zone at/below price and supply zone at/above price on each timeframe.
      Stock not in the list? Add its NSE symbol to <code>scanner/my_stocks.txt</code>${url ? ` (<a href="${url}" target="_blank" rel="noopener">edit on GitHub</a>)` : ""}; the next scan includes it.</p>`;
    $("#list").innerHTML = html;
    $("#ms-edit").addEventListener("click", openPicker);
    document.querySelectorAll("[data-ms]").forEach((el) => el.addEventListener("click", () => openDetail(el.dataset.ms)));
  }

  function openPicker() {
    const all = (S.index?.stocks || []).slice().sort((a, b) => a.ticker.localeCompare(b.ticker));
    const sel = new Set(selected());
    $("#sheet-content").innerHTML = `<div class="row"><h2>My Stocks</h2><button id="ms-done" class="chip active">Done</button></div>
      <input id="ms-q" type="search" placeholder="Search ${all.length} stocks" autocomplete="off">
      <div class="row" style="margin:8px 0"><span class="muted small" id="ms-n">${sel.size} selected</span>
        <button id="ms-clear" class="chip">Clear all</button></div>
      <div id="ms-list" class="mslist">${all.map((s) => `<label class="mspick" data-t="${esc(s.ticker.toLowerCase())}">
        <input type="checkbox" value="${esc(s.symbol)}" ${sel.has(s.symbol) ? "checked" : ""}>
        <span class="tk">${esc(s.ticker)}</span><span class="muted">₹${fmt(s.price)}</span>
        ${inZone(s) ? `<span class="pill pass">in a zone</span>` : ""}</label>`).join("")}</div>`;
    $("#sheet").classList.remove("hidden");
    const sync = () => {
      const keep = selected().filter((x) => sel.has(x));            // keep the user's order, append new picks
      sel.forEach((x) => { if (!keep.includes(x)) keep.push(x); });
      save(keep); $("#ms-n").textContent = `${sel.size} selected`;
    };
    $("#ms-list").addEventListener("change", (e) => { e.target.checked ? sel.add(e.target.value) : sel.delete(e.target.value); sync(); });
    $("#ms-q").addEventListener("input", (e) => {
      const q = e.target.value.trim().toLowerCase();
      document.querySelectorAll(".mspick").forEach((el) => el.classList.toggle("hidden", !!q && !el.dataset.t.includes(q)));
    });
    $("#ms-clear").addEventListener("click", () => { sel.clear(); document.querySelectorAll(".mspick input").forEach((i) => (i.checked = false)); sync(); });
    $("#ms-done").addEventListener("click", () => { $("#sheet").classList.add("hidden"); window.App?.render(); });
  }

  async function openDetail(sym) {
    const s = bySym()[sym]; if (!s) return;
    $("#sheet").classList.remove("hidden");
    $("#sheet-content").innerHTML = `<div class="row"><h2>${esc(s.ticker)}</h2><span class="px">₹${fmt(s.price)}</span></div><p class="muted">Loading zones…</p>`;
    let f = S.files[sym];
    try {
      if (!f) { const r = await fetch(`${s.file}?t=${Date.now()}`, { cache: "no-store" }); f = S.files[sym] = await r.json(); }
    } catch (e) { $("#sheet-content").innerHTML += `<div class="empty">Could not load zones.</div>`; return; }
    if (!f.tf[S.tf]) S.tf = Object.keys(f.tf)[0];
    drawDetail(f);
  }

  function drawDetail(f) {
    const t = f.tf[S.tf];
    const near = t.demand && t.supply ? (Math.abs(t.demand.distance_pct) <= Math.abs(t.supply.distance_pct) ? t.demand : t.supply) : (t.demand || t.supply);
    const zrow = (z) => `<tr class="${z.kind}"><td>${z.kind === "demand" ? "Demand" : "Supply"}</td><td>${fmt(z.bottom)}–${fmt(z.top)}</td>
      <td>${ST[z.status] || `${fmt(Math.abs(z.distance_pct))}%`}</td><td>${z.pattern}</td><td>${z.tests}</td><td>${Math.round(z.score)}</td></tr>`;
    const setups = (t.setups || []).map((h) => `<div class="plan"><div>${h.kind === "demand" ? "Buy" : "Sell"} entry<b>${fmt(h.entry)}</b></div>
      <div>Stop<b>${fmt(h.stop)}</b></div><div>Target<b>${fmt(h.target)}</b></div><div>R:R<b>${h.rr ?? "–"}</b></div></div>`).join("");
    $("#sheet-content").innerHTML = `
      <div class="row"><h2>${esc(f.ticker)}</h2><span class="px">₹${fmt(t.price)}</span></div>
      <div class="seg">${TF.map(([k, label, tf]) => `<button data-mtf="${k}" class="${k === S.tf ? "active" : ""}" ${f.tf[k] ? "" : "disabled"}>${label} · ${tf}</button>`).join("")}</div>
      <canvas id="chart"></canvas>
      <div class="kv">
        <div><span>Trend</span><b>${t.trend}</b></div>
        <div><span>Nearest demand</span><b class="up">${t.demand ? `${fmt(t.demand.bottom)}–${fmt(t.demand.top)}` : "–"}</b></div>
        <div><span>Demand status</span><b>${t.demand ? ST[t.demand.status] || `${fmt(Math.abs(t.demand.distance_pct))}% below` : "–"}</b></div>
        <div><span>Nearest supply</span><b class="down">${t.supply ? `${fmt(t.supply.bottom)}–${fmt(t.supply.top)}` : "–"}</b></div>
        <div><span>Supply status</span><b>${t.supply ? ST[t.supply.status] || `${fmt(Math.abs(t.supply.distance_pct))}% above` : "–"}</b></div>
      </div>
      ${setups ? `<h3>Zone setup (scanner rules)</h3>${setups}` : ""}
      ${t.zones.length ? `<h3>All valid zones</h3><div class="tablewrap"><table class="bt mzt"><tr><th>Side</th><th>Zone</th><th>Status</th><th>Type</th><th>Tests</th><th>Score</th></tr>${t.zones.map(zrow).join("")}</table></div>` : `<div class="empty">No valid zones on this timeframe.</div>`}
      <p class="muted small">Zones = base of max 3 candles before a strong move, tested at most twice, not broken. A screening aid, not advice.</p>`;
    document.querySelectorAll("[data-mtf]").forEach((b) => b.addEventListener("click", () => { S.tf = b.dataset.mtf; drawDetail(f); }));
    try {
      const label = { 15: "15 min", 60: "1 hour", D: "Daily" }[t.chart.tf] || t.chart.tf;
      if (t.chart.candles.length) window.drawChart($("#chart"), t.chart, { zone_top: near ? near.top : NaN }, label);
    } catch (e) { /* chart optional */ }
  }

  window.MyStocks = {
    set(ix) { S.index = ix; S.files = {}; },
    count() { const map = bySym(); return selected().filter((s) => map[s] && inZone(map[s])).length; },
    render,
  };
})();
