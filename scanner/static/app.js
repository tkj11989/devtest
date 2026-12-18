const $ = (s) => document.querySelector(s);
const TABS = ["mine", "intraday", "btst", "weekly", "monthly", "weekly_all", "daily_all"];
const ALL_STOCKS = new Set(["monthly", "weekly_all", "daily_all"]);   // "All stocks" tab: every scanned stock, not only My 20
const state = { cat: TABS.includes(localStorage.cat) ? localStorage.cat : "mine", side: "all", status: null, flags: new Set(), q: "", data: {}, meta: null };
const SECTIONS = [          // zone trades grouped by what to do now
  ["now", "Confirmed · candle closed back out of the zone", "green"],
  ["ready", "At the zone · wait for a confirming close", "amber"],
  ["watch", "Approaching a zone", "blue"],
  ["skip", "Skipped · indices against the trade, or reward too small after costs", "muted"],
];
const GROUP = (h) => ({ BUY: "now", SELL: "now", SETUP_READY: "ready", WATCH: "watch" }[h.action] || "skip");
const ACTION_LABEL = { BUY: "BUY", SELL: "SELL", SETUP_READY: "SETUP READY", WATCH: "WATCH", SKIP_FEE_DRAG: "SKIP · FEES", SKIP_REGIME: "SKIP · INDICES", NO_TRADE: "NO TRADE" };
const cap = () => Math.max(1000, +localStorage.focusCap || 10000);
const STATUS_LABEL = { in_zone: "IN", bouncing: "REACTING FROM", approaching: "APPROACHING" };
const fmt = (n, d = 2) => (n == null ? "–" : Number(n).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }));
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function getJSON(path) {
  const r = await fetch(`${path}?t=${Date.now()}`, { cache: "no-store" });
  if (!r.ok) throw new Error(r.statusText);
  return r.json();
}

function istNow() {
  return new Date(new Date().toLocaleString("en-US", { timeZone: "Asia/Kolkata" }));
}

function marketOpen() {
  const t = istNow(), m = t.getHours() * 60 + t.getMinutes();
  return t.getDay() >= 1 && t.getDay() <= 5 && m >= 555 && m <= 935;
}

async function load() {
  $("#refresh").classList.add("spin");
  try {
    const cats = ["intraday", "btst", "weekly", ...ALL_STOCKS];
    const [meta, ...res] = await Promise.all([getJSON("data/meta.json"), ...cats.map((c) => getJSON(`data/${c}.json`).catch(() => null))]);
    state.meta = meta;
    try {
      const hist = await getJSON("data/momentum_history.json").catch(() => null);
      window.Momentum.set(await getJSON("data/momentum.json"), hist);
    } catch (e) { /* published from the next scan */ }
    try {
      const bt = await getJSON("data/btst_backtest.json").catch(() => null);
      window.Btst.set(await getJSON("data/btst_signals.json"), bt);
    } catch (e) { /* published from the next scan */ }
    try { window.MyStocks.set(await getJSON("data/stocks/index.json")); } catch (e) { /* published from the next scan */ }
    $("#demo").classList.toggle("hidden", !meta.demo);
    res.forEach((r, i) => (state.data[cats[i]] = r));
    render();
  } catch (e) {
    $("#updated").textContent = state.data[state.cat] ? "Offline" : "No data yet";
    if (!state.data[state.cat]) $("#list").innerHTML = `<div class="empty">No scan results yet. The first GitHub Actions run publishes them.</div>`;
  } finally {
    $("#refresh").classList.remove("spin");
  }
}

function render() {
  const d = state.data[state.cat];
  const watch = new Set(window.Watch.list());
  const mineHits = (c) => (state.data[c]?.hits || []).filter((h) => ALL_STOCKS.has(c) || watch.has(h.symbol));
  const allTab = ALL_STOCKS.has(state.cat);
  for (const c of ["intraday", "btst", "weekly"]) {
    const n = mineHits(c).filter((h) => GROUP(h) === "now").length;     // trades at a zone right now
    $(`#n-${c}`).textContent = n ? n : "";
  }
  const nAll = [...ALL_STOCKS].reduce((t, c) => t + mineHits(c).filter((h) => GROUP(h) === "now").length, 0);
  $("#n-monthly").textContent = nAll ? nAll : "";
  $("#all-switch").classList.toggle("hidden", !allTab);
  document.querySelectorAll("[data-aview]").forEach((b) => b.classList.toggle("active", b.dataset.aview === state.cat));
  const btstValidated = (localStorage.btstView || "zones") === "validated";
  if (btstValidated) { const nb = window.Btst.count(); $("#n-btst").textContent = nb ? nb : ""; }
  $("#btst-switch").classList.toggle("hidden", state.cat !== "btst");
  document.querySelectorAll("[data-bview]").forEach((b) => b.classList.toggle("active", b.dataset.bview === (localStorage.btstView || "zones")));
  $("#n-mine").textContent = `${watch.size}/${window.Watch.MAX}`;
  document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.cat === state.cat || (!!b.dataset.all && allTab)));
  const tabs = $(".tabs"), act = $(".tabs button.active");    // keep the active tab visible when the row scrolls
  if (act && (act.offsetLeft + act.offsetWidth > tabs.scrollLeft + tabs.clientWidth || act.offsetLeft < tabs.scrollLeft)) tabs.scrollLeft = act.offsetLeft - 14;
  $(".controls").classList.toggle("hidden", state.cat === "mine" || (state.cat === "btst" && btstValidated) || (!watch.size && !allTab));
  if (state.cat === "mine") return window.MyStocks.render();
  if (state.cat === "btst" && btstValidated) return window.Btst.render();
  if (!d) return;
  $("#hint").textContent = allTab ? `${d.hint} · all ${d.scanned} stocks` : `${d.hint} · your ${watch.size} stocks`;
  const t = d.updated_at ? new Date(d.updated_at) : null;
  if (t) {
    const sameDay = t.toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata" }) === new Date().toLocaleDateString("en-IN", { timeZone: "Asia/Kolkata" });
    const opts = { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata", ...(sameDay ? {} : { day: "numeric", month: "short" }) };
    const stale = marketOpen() && Date.now() - t.getTime() > 15 * 60000;
    $("#updated").innerHTML = `${stale ? '<span style="color:var(--amber)">Delayed · </span>' : ""}Updated ${t.toLocaleString("en-IN", opts)}`;
  }

  let hits = mineHits(state.cat).filter((h) =>
    (state.side === "all" || h.kind === state.side) &&
    (!state.status || h.status === state.status) &&
    [...state.flags].every((f) => h[f]) &&
    (!state.q || h.ticker.toLowerCase().includes(state.q)));

  const momentum = state.cat === "intraday"
    ? `<div class="section"><span class="dot" style="background:var(--muted)"></span>Also: first‑hour momentum rule (not zone based)</div>` + window.Momentum.panel() : "";
  if (!watch.size && !allTab) {
    $("#list").innerHTML = `<div class="empty">Add up to ${window.Watch.MAX} stocks in <b>My 20</b>. Every tab shows only your stocks.</div>`;
    return;
  }
  let html = "";
  for (const [g, title, color] of SECTIONS) {
    const group = hits.filter((h) => GROUP(h) === g).sort((x, y) => (y.score - x.score));
    if (!group.length) continue;
    html += `<div class="section"><span class="dot" style="background:var(--${color})"></span>${title}<span class="count">${group.length}</span></div>`;
    html += group.map(card).join("");
  }
  const errs = (d.errors || []).filter((e) => allTab || watch.has(e.split(":").slice(0, 2).join(":")));
  if (errs.length) html += `<div class="empty">${errs.length} ${allTab ? "" : "of your "}stocks failed to load: ${esc(errs.slice(0, 3).join("; "))}</div>`;
  const none = allTab ? `None of the ${d.scanned} stocks is at or near a fresh / once‑tested ${{ monthly: "monthly", weekly_all: "weekly", daily_all: "daily" }[state.cat]} zone right now.`
    : `No trade: none of your ${watch.size} stocks is at or near a fresh / once‑tested zone (base ≤ 2 candles) right now.`;
  $("#list").innerHTML = (html || `<div class="empty">${none}</div>`) + momentum;
  document.querySelectorAll(".card[data-sym]").forEach((el) => el.addEventListener("click", () => openDetail(el.dataset.sym)));
  window.Momentum.bind();
}

function card(h) {
  const chg = h.change_pct >= 0 ? "up" : "down";
  return `<div class="card ${h.kind} ${h.status}" data-sym="${esc(h.symbol)}">
    <div class="row"><span class="tk">${esc(h.ticker)}</span>
      <span><span class="px">₹${fmt(h.price)}</span><span class="chg ${chg}">${h.change_pct >= 0 ? "+" : ""}${fmt(h.change_pct)}%</span></span></div>
    <div><span class="pill ${GROUP(h) === "now" ? (h.kind === "demand" ? "pass" : "fail") : GROUP(h) === "ready" ? "warn" : "na"}">${esc(ACTION_LABEL[h.action] || h.action)}</span>
      <span class="tag">${STATUS_LABEL[h.status]} ${h.kind.toUpperCase()} ZONE · ${h.pattern}</span></div>
    <div class="meta"><span>Zone <b>${fmt(h.zone_bottom)} – ${fmt(h.zone_top)}</b></span>
      <span>${h.status === "in_zone" ? "Inside" : `${fmt(Math.abs(h.distance_pct))}% away`}</span>
      <span><b>${h.prior_tests ? "Tested once" : "Fresh"}</b></span><span>Base ${h.base_count}</span>
      ${h.vwap ? `<span>VWAP <b class="${h.vwap_ok ? "up" : "down"}">${fmt(h.vwap)}</b></span>` : ""}
      ${h.leg_volume ? `<span>Leg vol <b class="${h.leg_volume >= 1.5 ? "up" : ""}">${h.leg_volume}×</b></span>` : ""}</div>
    ${h.badges.length ? `<div class="badges">${h.badges.map((b) => `<span class="badge">${esc(b)}</span>`).join("")}</div>` : ""}
    <div class="plan"><div>Entry<b>${fmt(h.entry)}</b></div><div>Stop<b>${fmt(h.stop)}</b></div>
      <div>Target<b>${fmt(h.target)}</b></div><div>Net R:R<b>${h.net_rr ?? "–"}</b></div></div>
    ${GROUP(h) === "now" && h.entry ? (() => { const m = h.size_mult ?? 1, q = Math.floor(cap() * m / h.entry);
      return `<div class="muted small">Qty ${q} for ₹${fmt(cap() * m, 0)}${m < 1 ? " (half size: indices mixed)" : ""} · max loss ₹${fmt(q * Math.abs(h.entry - h.stop), 0)}</div>`; })() : ""}
  </div>`;
}

async function openDetail(sym) {
  const h = state.data[state.cat].hits.find((x) => x.symbol === sym);
  const sheet = $("#sheet");
  const tfLabel = { 15: "15 min", 30: "30 min", 60: "1 hour", D: "Daily", W: "Weekly", M: "Monthly" };
  $("#sheet-content").innerHTML = `
    <div class="row"><h2>${esc(h.ticker)}</h2><span class="px">₹${fmt(h.price)}</span></div>
    <span class="tag" style="--c:var(--${h.kind === "demand" ? "green" : "red"});--cbg:var(--${h.kind === "demand" ? "green" : "red"}-bg)">${STATUS_LABEL[h.status]} ${h.kind.toUpperCase()} ZONE · ${h.pattern}</span>
    <canvas id="chart"></canvas>
    <div class="kv">
      <div><span>Zone</span><b>${fmt(h.zone_bottom)}–${fmt(h.zone_top)}</b></div>
      <div><span>Pattern</span><b>${h.pattern}</b></div>
      <div><span>Entry</span><b>${fmt(h.entry)}</b></div>
      <div><span>Stop-loss</span><b>${fmt(h.stop)}</b></div>
      <div><span>Target</span><b>${fmt(h.target)}</b></div>
      <div><span>Risk:Reward (gross / after costs)</span><b>${h.rr ?? "–"} / ${h.net_rr ?? "–"}</b></div>
      <div><span>Score</span><b>${h.score}/100</b></div>
      <div><span>Tests</span><b>${h.tests}</b></div>
      <div><span>Leg strength</span><b>${h.leg_strength}× ATR</b></div>
      <div><span>Base candles</span><b>${h.base_count}</b></div>
      <div><span>Trend</span><b>${h.trend}</b></div>
      <div><span>Day volume</span><b>${h.vol_ratio}× avg</b></div>
      <div><span>VWAP</span><b class="${h.vwap_ok ? "up" : "down"}">${fmt(h.vwap)}</b></div>
      <div><span>Price vs VWAP</span><b>${{ with: h.kind === "demand" ? "Above ✓" : "Below ✓", zone: "In zone ✓", against: h.kind === "demand" ? "Below ✗" : "Above ✗" }[h.vwap_rel] || "–"}</b></div>
      <div><span>Leg-out volume</span><b>${h.leg_volume ?? "–"}× avg</b></div>
      <div><span>Absorption</span><b>${h.absorption ? "Yes ✓" : "No"}</b></div>
    </div>
    <p class="muted" style="font-size:12px">Target = nearest opposite zone (else swing high/low, else 2× risk), capped at a typical move for this timeframe. Zone formed ${new Date(h.formed_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata" })} IST.</p>`;
  sheet.classList.remove("hidden");
  try {
    if (!h.chart) return;
    const c = await getJSON(h.chart);
    drawChart($("#chart"), c, h, tfLabel[c.tf] || c.tf);
  } catch (e) { /* chart optional */ }
}

function drawChart(cv, data, hit, tfLabel) {
  const dpr = window.devicePixelRatio || 1;
  const W = cv.clientWidth, H = cv.clientHeight;
  cv.width = W * dpr; cv.height = H * dpr;
  const g = cv.getContext("2d"); g.scale(dpr, dpr);
  const css = getComputedStyle(document.documentElement);
  const col = (v) => css.getPropertyValue(v).trim();
  const C = data.candles; if (!C.length) return;
  const padR = 56, padT = 10, padB = 18, plotW = W - padR - 6;
  let lo = Math.min(...C.map((c) => c[3])), hi = Math.max(...C.map((c) => c[2]));
  const near = data.zones.filter((z) => z.bottom < hi * 1.03 && z.top > lo * 0.97);
  near.forEach((z) => { lo = Math.min(lo, z.bottom); hi = Math.max(hi, z.top); });
  const pad = (hi - lo) * 0.04; lo -= pad; hi += pad;
  const y = (p) => padT + (hi - p) / (hi - lo) * (H - padT - padB);
  const step = plotW / C.length, x = (i) => 6 + i * step + step / 2;

  // parent zones (weekly for the Weekly tab, daily for Intraday): full-width dashed bands behind the zones
  const pLabel = { W: "W", D: "Daily" }[data.parent_tf] || "";
  for (const z of (data.parent_zones || []).filter((z) => z.bottom < hi && z.top > lo)) {
    const c = z.kind === "demand" ? "46,189,133" : "240,97,109";
    const yt = y(Math.min(z.top, hi)), yb = y(Math.max(z.bottom, lo));
    g.fillStyle = `rgba(${c},0.06)`; g.fillRect(6, yt, plotW, yb - yt);
    g.setLineDash([5, 4]); g.strokeStyle = `rgba(${c},0.7)`; g.lineWidth = 1;
    g.strokeRect(6, yt, plotW, yb - yt); g.setLineDash([]);
    g.fillStyle = `rgba(${c},0.9)`; g.font = "10px system-ui"; g.fillText(`${pLabel} ${z.kind}`, 9, yt + 11);
  }

  for (const z of near) {
    const isHit = Math.abs(z.top - hit.zone_top) < 1e-6 * z.top + 0.01;
    const c = z.kind === "demand" ? "46,189,133" : "240,97,109";
    g.fillStyle = `rgba(${c},${isHit ? 0.28 : 0.12})`;
    g.strokeStyle = `rgba(${c},${isHit ? 0.9 : 0.35})`;
    const x0 = x(z.start) - step / 2, yt = y(z.top), yb = y(z.bottom);
    g.fillRect(x0, yt, 6 + plotW - x0, yb - yt);
    g.lineWidth = isHit ? 1.5 : 1; g.strokeRect(x0, yt, 6 + plotW - x0, yb - yt);
  }
  const bw = Math.max(1, step * 0.65);
  C.forEach((c, i) => {
    const [, o, h, l, cl] = c, up = cl >= o;
    g.strokeStyle = g.fillStyle = up ? col("--green") : col("--red");
    g.beginPath(); g.moveTo(x(i), y(h)); g.lineTo(x(i), y(l)); g.lineWidth = 1; g.stroke();
    const top = y(Math.max(o, cl)), bh = Math.max(1, Math.abs(y(o) - y(cl)));
    g.fillRect(x(i) - bw / 2, top, bw, bh);
  });
  // VWAP line
  if (data.vwap && data.vwap.some((v) => v != null)) {
    g.strokeStyle = col("--amber"); g.lineWidth = 1.5; g.beginPath(); let started = false;
    data.vwap.forEach((v, i) => {
      const newDay = i > 0 && !["D", "W", "M"].includes(data.tf) && C[i][0].slice(0, 10) !== C[i - 1][0].slice(0, 10);
      if (v == null || v < lo || v > hi || newDay) started = false;
      if (v == null || v < lo || v > hi) return;
      started ? g.lineTo(x(i), y(v)) : g.moveTo(x(i), y(v)); started = true;
    });
    g.stroke(); g.lineWidth = 1;
  }
  // last price line
  g.setLineDash([4, 3]); g.strokeStyle = col("--blue"); g.beginPath();
  g.moveTo(6, y(data.price)); g.lineTo(6 + plotW, y(data.price)); g.stroke(); g.setLineDash([]);
  // axis
  g.fillStyle = col("--muted"); g.font = "11px -apple-system,Roboto,sans-serif"; g.textAlign = "left";
  for (let k = 0; k <= 4; k++) {
    const p = lo + (hi - lo) * k / 4;
    g.fillText(fmt(p, p > 1000 ? 0 : 1), W - padR + 4, y(p) + 4);
  }
  g.fillStyle = col("--blue"); g.fillRect(W - padR, y(data.price) - 8, padR, 16);
  g.fillStyle = "#fff"; g.fillText(fmt(data.price, data.price > 1000 ? 0 : 1), W - padR + 4, y(data.price) + 4);
  g.fillStyle = col("--muted"); g.fillText(`${tfLabel} · ${C.length} candles`, 8, H - 4);
  if (data.vwap && data.vwap.some((v) => v != null)) {
    g.fillStyle = col("--amber"); g.fillText(["D", "W", "M"].includes(data.tf) ? "— 20-day VWAP" : "— VWAP", 8, 22);
  }
}

// --- events ---
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
  state.cat = localStorage.cat = b.dataset.all ? (localStorage.allView || "monthly") : b.dataset.cat; render(); window.scrollTo(0, 0);
}));
document.querySelectorAll("[data-side]").forEach((b) => b.addEventListener("click", () => {
  state.side = b.dataset.side;
  document.querySelectorAll("[data-side]").forEach((x) => x.classList.toggle("active", x === b)); render();
}));
document.querySelectorAll("[data-flag]").forEach((b) => b.addEventListener("click", () => {
  const f = b.dataset.flag;
  state.flags.has(f) ? state.flags.delete(f) : state.flags.add(f);
  b.classList.toggle("active", state.flags.has(f)); render();
}));
document.querySelectorAll("[data-status]").forEach((b) => b.addEventListener("click", () => {
  state.status = state.status === b.dataset.status ? null : b.dataset.status;
  document.querySelectorAll("[data-status]").forEach((x) => x.classList.toggle("active", x.dataset.status === state.status)); render();
}));
document.querySelectorAll("[data-aview]").forEach((b) => b.addEventListener("click", () => {
  state.cat = localStorage.cat = localStorage.allView = b.dataset.aview; render(); window.scrollTo(0, 0);
}));
document.querySelectorAll("[data-bview]").forEach((b) => b.addEventListener("click", () => {
  localStorage.btstView = b.dataset.bview; render(); window.scrollTo(0, 0);
}));
$("#refresh").addEventListener("click", load);
document.querySelectorAll(".sheet-backdrop").forEach((b) => b.addEventListener("click", () => $("#sheet").classList.add("hidden")));
document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
setInterval(() => { if (!document.hidden) load(); }, 5 * 60000);
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
window.App = { render };
load();
