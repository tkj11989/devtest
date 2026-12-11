"""Live BTST run: collect data, validate every stock, build alerts and position snapshots."""
from __future__ import annotations

import json
import logging
import urllib.request
from datetime import date, datetime, time as dtime, timedelta

import numpy as np
import pandas as pd

from ..data import completed
from ..intraday.events import load_manual_events
from ..intraday.indicators import day_rvol, session_vwap, slot_rvol
from ..intraday.market import SECTOR_INDEX, SECTOR_OF
from ..universe import NIFTY50
from . import features
from . import overnight as on_mod
from .config import load_config
from .engine import BtstInput, validate
from .market import CTX, context

log = logging.getLogger("scanner.btst")
CONTEXT_SYMBOLS = sorted(set(CTX.values()) | set(SECTOR_INDEX.values()))
NIFTY50_SET = {f"NSE:{s}" for s in NIFTY50}
FNO = NIFTY50_SET


def yahoo_calendar(yahoo_symbol: str):
    """(earnings dates, ex-dividend dates) from Yahoo; (None, None) if unavailable."""
    try:
        import yfinance as yf
        cal = yf.Ticker(yahoo_symbol).calendar or {}
        e = cal.get("Earnings Date")
        earnings = [x for x in (e if isinstance(e, list) else [e]) if isinstance(x, date)]
        x = cal.get("Ex-Dividend Date")
        return earnings, ([x] if isinstance(x, date) else [])
    except Exception:  # noqa: BLE001
        return None, None


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception:  # noqa: BLE001
        return None


def context_features(ctx, now) -> dict:
    out = {}
    for key, sym in CTX.items():
        d = _safe(ctx.candles, sym, "D")
        if d is not None and len(d) > 60:
            out[key] = features.compute(d)
    for name, sym in SECTOR_INDEX.items():
        d = _safe(ctx.candles, sym, "D")
        if d is not None and len(d) > 60:
            out[f"sector:{name}"] = features.compute(d)
    return out


def intraday_info(df15_raw: pd.DataFrame | None, now: datetime, cfg: dict) -> dict | None:
    if df15_raw is None or df15_raw.empty:
        return None
    df = completed(df15_raw, 15, now)
    if df.empty:
        return None
    today = df[df.index.date == df.index[-1].date()]
    if today.empty:
        return None
    vw = session_vwap(df)
    vwap = float(vw.iloc[-1]) if len(vw) and np.isfinite(vw.iloc[-1]) else None
    last = df.index[-1]
    age = (now - (last + timedelta(minutes=15))).total_seconds() / 60
    in_session = now.weekday() < 5 and dtime(9, 30) <= now.time() <= dtime(15, 30) and last.date() == now.date()
    fresh = not (now.weekday() < 5 and dtime(9, 45) <= now.time() <= dtime(15, 30)) or (in_session and age <= cfg["max_data_age_min"])
    closes = today["close"].to_numpy()

    def closes_above(level):
        return len(closes) >= 2 and closes[-1] > level and closes[-2] > level

    reclaim = False
    if vwap and len(today) >= 4:
        tv = vw.loc[today.index].to_numpy()
        was_below = (closes[:-2] < tv[:-2]).any()
        sr = slot_rvol(df, last)
        reclaim = bool(was_below and closes[-1] > tv[-1] and closes[-2] > tv[-2] and (sr or 0) >= 1.2)
    return {"price": float(closes[-1]), "vwap": vwap, "candle_time": (last + timedelta(minutes=15)).isoformat(),
            "rvol": day_rvol(df), "closes_above": closes_above, "reclaim": reclaim, "low": float(today["low"].min()),
            "fresh": fresh, "fresh_detail": f"last completed 15-min candle closed {age:.0f} min ago" if in_session else
            "outside market hours"}


def run_btst(stock_data, ctx, universe: list[str], cfg: dict | None = None, now: datetime | None = None,
             delivery_store=None, nse=None, calendar_fn=yahoo_calendar, manual_events: list | None = None,
             prev_run: dict | None = None) -> dict:
    cfg = cfg or load_config()
    now = now or stock_data.now()
    manual = load_manual_events() if manual_events is None else manual_events
    feats = context_features(ctx, now)

    stocks = {}
    for sym in universe:
        d = _safe(stock_data.candles, sym, "D")
        if d is None or len(d) < 61:
            continue
        f = features.compute(d)
        i15 = intraday_info(_safe(stock_data.candles, sym, 15), now, cfg)
        stocks[sym] = (f, i15)
    nifty = feats.get("nifty")
    session = nifty.index[-1].date() if nifty is not None else now.date()
    adv = sum(1 for f, _ in stocks.values() if f.index[-1].date() == session and f.chg_pct.iloc[-1] > 0)
    dec = sum(1 for f, _ in stocks.values() if f.index[-1].date() == session and f.chg_pct.iloc[-1] < 0)
    sec_vol: dict[str, list] = {}
    for sym, (f, i15) in stocks.items():
        sec = SECTOR_OF.get(sym.split(":")[-1])
        rv = (i15 or {}).get("rvol") or f.rvol.iloc[-1]
        if sec and rv is not None and np.isfinite(rv):
            sec_vol.setdefault(sec, []).append(float(rv))

    fii = deals = None
    if nse is not None and cfg.get("derivatives_enabled"):
        fii = nse.fii_dii()
        deals = nse.large_deals()
    mkt = context(feats, session, (adv, dec), fii, live=True)
    m_pts, m_why = on_mod.market_risk(mkt, session, manual, cfg) if mkt.get("available") else (0.0, [])

    if delivery_store is not None and cfg.get("delivery_enabled"):
        delivery_store.update({s.split(":")[-1] for s in stocks}, now.date())

    def make(sym, f, i15, **extra):
        tk = sym.split(":")[-1]
        sec = SECTOR_OF.get(tk)
        return BtstInput(sym, f, len(f) - 1, now, live=True, sector=sec,
                         category="NIFTY 50" if sym in NIFTY50_SET else "Watchlist", is_fno=sym in FNO, intraday=i15,
                         delivery_hist=delivery_store.history(tk, f.index[-1].date()) if delivery_store is not None and cfg.get("delivery_enabled") else None,
                         fii=fii, deals=_deals(deals, tk, f.index[-1].date()),
                         sector_volume=float(np.mean(sec_vol[sec])) if sec in sec_vol else None, **extra)

    results, snaps = [], {}
    for sym, (f, i15) in stocks.items():
        try:
            r = validate(make(sym, f, i15), mkt, feats, manual, (m_pts, m_why), cfg)
            hard = [c for c in r["checks"] if c["gate"] == "hard" and c["status"] in ("FAIL", "UNAVAILABLE") and c["id"] != "overnight"]
            if not hard:
                earn, exd = calendar_fn(_yahoo(sym)) if calendar_fn else (None, None)
                chain = nse.fetch(sym.split(":")[-1], False) if (nse is not None and cfg.get("derivatives_enabled") and sym in FNO) else None
                r = validate(make(sym, f, i15, earnings=earn, ex_div=exd, chain=chain,
                                  chain_attempted=nse is not None and cfg.get("derivatives_enabled") and sym in FNO),
                             mkt, feats, manual, (m_pts, m_why), cfg)
            results.append(r)
        except Exception as e:  # noqa: BLE001
            log.exception("btst validation failed for %s", sym)
            results.append({"symbol": sym, "ticker": sym.split(":")[-1], "decision": "NO TRADE", "score": 0, "checks": [],
                            "reasons": [f"engine error: {e}"], "pending": [], "plan": {}, "report": {}})
            continue
        last = f.iloc[-1]
        snaps[sym] = {"price": r.get("price"), "open": round(float(last.open), 2), "prev_close": round(float(last.prev_close), 2),
                      "high": round(float(last.high), 2), "low": round(float(last.low), 2), "session": f.index[-1].date().isoformat(),
                      "vwap": (i15 or {}).get("vwap") and round(i15["vwap"], 2), "candle_time": r.get("candle_time"),
                      "overnight": (r.get("overnight") or {}).get("class")}
    order = {"BUY": 0, "WATCHLIST": 1, "NO TRADE": 2}
    results.sort(key=lambda x: (order[x["decision"]], -(x.get("score") or 0)))
    run = {"evaluated_at": now.isoformat(timespec="seconds"), "session": session.isoformat(), "market": mkt,
           "market_overnight": {"points": m_pts, "reasons": m_why, "class": on_mod.classify(m_pts)},
           "config": {k: cfg[k] for k in ("capital", "risk_pct", "max_position_pct", "max_overnight_exposure_pct", "max_open_btst",
                                          "max_per_sector", "gap_stress_mult", "buy_score", "watch_score", "min_rr", "entry_window",
                                          "max_data_age_min", "costs")},
           "sources": {"delivery": ("NSE bhavcopy" + (f" (error: {delivery_store.error})" if delivery_store and delivery_store.error else ""))
                       if delivery_store is not None and cfg.get("delivery_enabled") else "disabled",
                       "nse": ("NSE" + (f" (unavailable: {nse.failed})" if nse and nse.failed else "")) if nse else "disabled"},
           "counts": {k: sum(x["decision"] == k for x in results) for k in order},
           "sectors": SECTOR_OF, "snapshots": snaps, "results": results}
    run["alerts"] = alerts(prev_run, run)
    return run


def _yahoo(sym):
    from ..data import YahooData
    return YahooData.to_yahoo(sym)


def _deals(payload, ticker, d):
    from .institutional import deals_for
    return deals_for(payload, ticker, d)


RANK = {"NO TRADE": 0, "WATCHLIST": 1, "BUY": 2}
ON_RANK = {"Low": 0, "Moderate": 1, "High": 2, "Extreme": 3}


def alerts(prev: dict | None, run: dict) -> list[dict]:
    """Market-wide alerts from comparing this run with the previous one (same session only).
    Position alerts (stop / target / gaps / exit) are generated on the phone from snapshots."""
    out = []
    same = prev and prev.get("session") == run["session"]
    old = {r["symbol"]: r for r in (prev or {}).get("results", [])} if same else {}
    if same:
        out.extend(a for a in prev.get("alerts", []) if a.get("session") == run["session"])
    seen = {(a["symbol"], a["type"]) for a in out}
    ts = run["evaluated_at"]

    def add(sym, typ, msg):
        if (sym, typ) not in seen:
            out.append({"time": ts, "session": run["session"], "symbol": sym, "type": typ, "message": msg})
            seen.add((sym, typ))

    for r in run["results"]:
        sym, o = r["symbol"], old.get(r["symbol"])
        tk = r["ticker"]
        if r["decision"] in ("BUY", "WATCHLIST") and (o is None or o["decision"] == "NO TRADE"):
            add(sym, "new_candidate", f"{tk}: new BTST {r['decision'].lower()} candidate (score {r['score']})")
        if r["decision"] == "BUY" and (o is None or o["decision"] != "BUY"):
            add(sym, "entry", f"{tk}: entry opportunity - BUY near {r.get('price')} (SL {r['plan'].get('stop')})")
        if o and r["decision"] != "NO TRADE" and (r.get("score") or 0) >= (o.get("score") or 0) + 5:
            add(sym, "score_up", f"{tk}: BTST score improved {o.get('score')} -> {r['score']}")
        st = next((c for c in r["checks"] if c["id"] == "setup"), None)
        ost = next((c for c in (o or {}).get("checks", []) if c["id"] == "setup"), None)
        if st and st["status"] == "PASS" and st.get("value") and "breakout" in st["value"] and (not ost or ost["status"] != "PASS"):
            add(sym, "breakout", f"{tk}: breakout confirmed - {st['detail']}")
        dl = next((c for c in r["checks"] if c["id"] == "delivery"), None)
        if dl and dl["status"] == "PASS" and r["decision"] != "NO TRADE":
            add(sym, "delivery", f"{tk}: delivery confirmation - {dl['detail'][:120]}")
        on, oon = (r.get("overnight") or {}).get("class"), ((o or {}).get("overnight") or {}).get("class")
        if on and oon and ON_RANK[on] > ON_RANK[oon] and r["decision"] != "NO TRADE":
            add(sym, "overnight_up", f"{tk}: overnight risk rose {oon} -> {on}")
    return out[-200:]


def fetch_json(url: str):
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            return json.loads(r.read())
    except Exception:  # noqa: BLE001
        return None
