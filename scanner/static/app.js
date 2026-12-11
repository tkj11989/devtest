const $ = (s) => document.querySelector(s);
const state = { cat: localStorage.cat || "intraday", side: "all", status: null, q: "", data: {}, meta: null };
const SECTIONS = [
  ["in_zone", "demand", "In Demand Zone"],
  ["in_zone", "supply", "In Supply Zone"],
  ["bouncing", "demand", "Reacting from Demand"],
  ["bouncing", "supply", "Reacting from Supply"],
  ["approaching", "demand", "Approaching Demand"],
  ["approaching", "supply", "Approaching Supply"],
];
const STATUS_LABEL = { in_zone: "IN", bouncing: "REACTING FROM", approaching: "APPROACHING" };
const fmt = (n, d = 2) => (n == null ? "–" : Number(n).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }));
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (localStorage.token) headers["X-Token"] = localStorage.token;
  const r = await fetch(path, { ...opts, headers });
  if (r.status === 401) { $("#login").classList.remove("hidden"); throw new Error("auth"); }
  if (!r.ok) throw new Error(r.statusText);
  return r.json();
}

async function load(cat = state.cat) {
  try {
    if (!state.meta) {
      state.meta = await api("/api/meta");
      $("#demo").classList.toggle("hidden", !state.meta.demo);
    }
    const cats = ["intraday", "btst", "weekly"];
    const res = await Promise.all(cats.map((c) => api(`/api/scan/${c}`)));
    res.forEach((r, i) => (state.data[cats[i]] = r));
    const running = res.some((r) => r.running || r.pending);
    $("#refresh").classList.toggle("spin", running);
    render();
    if (running) setTimeout(load, 3000);
  } catch (e) {
    if (e.message !== "auth") $("#updated").textContent = "Offline";
  }
}

function render() {
  const d = state.data[state.cat];
  for (const c of ["intraday", "btst", "weekly"]) {
    const n = state.data[c]?.hits?.length;
    $(`#n-${c}`).textContent = n ? n : "";
  }
  document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.cat === state.cat));
  if (!d || d.pending) { $("#list").innerHTML = `<div class="empty">Scanning stocks…</div>`; return; }
  $("#hint").textContent = `${d.hint} · ${d.scanned} stocks scanned`;
  const t = d.updated_at ? new Date(d.updated_at) : null;
  $("#updated").textContent = t ? `Updated ${t.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" })}` : "";

  let hits = d.hits.filter((h) =>
    (state.side === "all" || h.kind === state.side) &&
    (!state.status || h.status === state.status) &&
    (!state.q || h.ticker.toLowerCase().includes(state.q)));

  let html = "";
  for (const [st, kind, title] of SECTIONS) {
    const group = hits.filter((h) => h.status === st && h.kind === kind);
    if (!group.length) continue;
    html += `<div class="section"><span class="dot" style="background:var(--${kind === "demand" ? "green" : "red"});opacity:${st === "approaching" ? .5 : 1}"></span>${title}<span class="count">${group.length}</span></div>`;
    html += group.map(card).join("");
  }
  if (d.errors?.length) html += `<div class="empty">${d.errors.length} stocks failed to load: ${esc(d.errors.slice(0, 3).join("; "))}</div>`;
  $("#list").innerHTML = html || `<div class="empty">No stocks in or near a zone right now.</div>`;
  document.querySelectorAll(".card").forEach((el) => el.addEventListener("click", () => openDetail(el.dataset.sym)));
}

function card(h) {
  const chg = h.change_pct >= 0 ? "up" : "down";
  return `<div class="card ${h.kind} ${h.status}" data-sym="${esc(h.symbol)}">
    <div class="row"><span class="tk">${esc(h.ticker)}</span>
      <span><span class="px">₹${fmt(h.price)}</span><span class="chg ${chg}">${h.change_pct >= 0 ? "+" : ""}${fmt(h.change_pct)}%</span></span></div>
    <span class="tag">${STATUS_LABEL[h.status]} ${h.kind.toUpperCase()} ZONE · ${h.pattern}</span>
    <div class="meta"><span>Zone <b>${fmt(h.zone_bottom)} – ${fmt(h.zone_top)}</b></span>
      <span>${h.status === "in_zone" ? "Inside" : `${fmt(Math.abs(h.distance_pct))}% away`}</span>
      <span>${h.tests === 0 ? "Untested" : `Tested ${h.tests}x`}</span></div>
    ${h.badges.length ? `<div class="badges">${h.badges.map((b) => `<span class="badge">${esc(b)}</span>`).join("")}</div>` : ""}
    <div class="plan"><div>Entry<b>${fmt(h.entry)}</b></div><div>Stop<b>${fmt(h.stop)}</b></div>
      <div>Target<b>${fmt(h.target)}</b></div><div>R:R<b>${h.rr ?? "–"}</b></div></div>
  </div>`;
}

async function openDetail(sym) {
  const h = state.data[state.cat].hits.find((x) => x.symbol === sym);
  const sheet = $("#sheet");
  const tfLabel = { 15: "15 min", 60: "1 hour", D: "Daily" };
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
      <div><span>Risk:Reward</span><b>${h.rr ?? "–"}</b></div>
      <div><span>Score</span><b>${h.score}/100</b></div>
      <div><span>Tests</span><b>${h.tests}</b></div>
      <div><span>Leg strength</span><b>${h.leg_strength}× ATR</b></div>
      <div><span>Base candles</span><b>${h.base_count}</b></div>
      <div><span>Trend</span><b>${h.trend}</b></div>
      <div><span>Day volume</span><b>${h.vol_ratio}× avg</b></div>
    </div>
    <p class="muted" style="font-size:12px">Target = nearest opposite zone. Zone formed ${new Date(h.formed_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata" })} IST.</p>`;
  sheet.classList.remove("hidden");
  try {
    const c = await api(`/api/chart?symbol=${encodeURIComponent(sym)}&category=${state.cat}`);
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
}

// --- events ---
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
  state.cat = localStorage.cat = b.dataset.cat; render(); window.scrollTo(0, 0);
}));
document.querySelectorAll("[data-side]").forEach((b) => b.addEventListener("click", () => {
  state.side = b.dataset.side;
  document.querySelectorAll("[data-side]").forEach((x) => x.classList.toggle("active", x === b)); render();
}));
document.querySelectorAll("[data-status]").forEach((b) => b.addEventListener("click", () => {
  state.status = state.status === b.dataset.status ? null : b.dataset.status;
  document.querySelectorAll("[data-status]").forEach((x) => x.classList.toggle("active", x.dataset.status === state.status)); render();
}));
$("#search").addEventListener("input", (e) => { state.q = e.target.value.trim().toLowerCase(); render(); });
$("#refresh").addEventListener("click", async () => { $("#refresh").classList.add("spin"); await api("/api/refresh", { method: "POST" }).catch(() => {}); setTimeout(load, 1500); });
document.querySelectorAll(".sheet-backdrop").forEach((b) => b.addEventListener("click", () => $("#sheet").classList.add("hidden")));
$("#token-save").addEventListener("click", () => { localStorage.token = $("#token-input").value.trim(); $("#login").classList.add("hidden"); state.meta = null; load(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
setInterval(() => { if (!document.hidden) load(); }, 60000);
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
load();
