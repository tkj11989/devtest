"""BTST validation engine: one evaluation of one stock at one session (live or historical).

Gates
  hard    FAIL / UNAVAILABLE -> NO TRADE, whatever the score (liquidity, market crash, extended,
          wick rejection, abnormal gap, R:R, room to resistance, extreme overnight risk, sizing ...)
  confirm FAIL / UNAVAILABLE -> at most WATCHLIST (setup not confirmed yet, delivery missing,
          weak volume, outside the entry window, high overnight risk, Bearish market ...)
Decision: hard fail or score < watch_score -> NO TRADE; confirm fail or score < buy_score ->
WATCHLIST; otherwise BUY. Missing data is never awarded points."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime

import numpy as np
import pandas as pd

from . import delivery as deliv_mod
from . import institutional as inst_mod
from . import levels as levels_mod
from . import overnight as on_mod
from . import patterns
from . import risk as risk_mod
from .market import sector_row, trend_score

WEIGHTS = {"market": 10, "technical": 15, "price_action": 15, "delivery_volume": 20, "sector": 10,
           "levels": 10, "institutional": 5, "overnight": 15}
CAT_NAMES = {"data": "Data & eligibility", "market": "Market condition", "technical": "Daily technicals",
             "price_action": "Price action", "delivery_volume": "Delivery & volume", "sector": "Sector strength",
             "levels": "Support / resistance", "institutional": "Institutional / derivatives",
             "overnight": "Overnight risk", "risk": "Risk management", "entry": "Entry timing"}
PTS = {"PASS": 1.0, "WARN": 0.5, "FAIL": 0.0, "UNAVAILABLE": 0.0}
MARKET_FRAC = {"Strong Bullish": 1.0, "Bullish": 0.8, "Neutral / Sideways": 0.4, "Bearish": 0.1, "Strong Bearish": 0.0}


@dataclass
class BtstInput:
    symbol: str
    f: pd.DataFrame                       # features.compute(daily) - last row may be today's forming candle
    t: int                                # row being evaluated
    now: datetime
    live: bool = True
    sector: str | None = None
    category: str = "NIFTY 50"
    is_fno: bool = False
    intraday: dict | None = None          # live only: vwap, reclaim, closes_above, rvol, fresh, candle_time, low
    delivery_hist: list | None = None     # None = delivery disabled / not fetched
    fii: dict | None = None
    deals: dict | None = None
    chain: dict | None = None
    chain_attempted: bool = False
    earnings: list | None = None          # None = unknown
    ex_div: list | None = None
    sector_volume: float | None = None    # aggregate RVOL of sector members (proxy for sector volume)
    open_exposure: float = 0.0

    @property
    def ticker(self):
        return self.symbol.split(":", 1)[-1]


class Checks(list):
    def add(self, cat, cid, name, status, detail="", gate=None, value=None):
        c = {"category": cat, "id": cid, "name": name, "status": status, "detail": detail, "gate": gate,
             "mandatory": gate is not None, "value": value}
        self.append(c)
        return c

    def get(self, cid):
        return next((c for c in self if c["id"] == cid), None)


def _frac(checks):
    v = [PTS[c["status"]] for c in checks if c["status"] in PTS]
    return float(np.mean(v)) if v else 0.0


def _t(s):
    return datetime.strptime(s, "%H:%M").time()


def validate(inp: BtstInput, mkt: dict, feats: dict, manual: list, market_risk: tuple, cfg: dict) -> dict:
    f, t, now = inp.f, inp.t, inp.now
    d = f.index[min(t, len(f) - 1)].date()          # the session being evaluated
    C = Checks()
    frac, avail = {}, {}
    res = {"symbol": inp.symbol, "ticker": inp.ticker, "sector": inp.sector, "category": inp.category,
           "is_fno": inp.is_fno, "evaluated_at": now.isoformat(timespec="seconds"),
           "market": {"label": mkt.get("label"), "score": mkt.get("score")}}

    # ---------------- data & eligibility ----------------
    if t < 60 or t >= len(f):
        C.add("data", "history", "Enough daily history", "UNAVAILABLE", f"{t + 1} sessions (need 60+)", "hard")
        return _finish(res, C, {}, {}, {}, cfg)
    r = f.iloc[t]
    if inp.live and d != now.date():
        C.add("data", "session", "Session evaluated", "WARN", f"market closed: showing the {d} session for study only")
    if inp.live and inp.intraday is not None and not inp.intraday.get("fresh", True):
        C.add("data", "fresh", "Data freshness", "FAIL", inp.intraday.get("fresh_detail", "intraday data is stale"), "hard")
    elif inp.live:
        C.add("data", "fresh", "Data freshness", "PASS", inp.intraday.get("fresh_detail", "") if inp.intraday else
              "daily data (no intraday feed)")
    if not np.isfinite([r.close, r.open, r.high, r.low]).all() or r.high < r.low:
        C.add("data", "consistent", "Candle data consistent", "FAIL", "invalid OHLC", "hard")
        return _finish(res, C, {}, {}, {}, cfg)
    price = float(inp.intraday["price"]) if inp.intraday and inp.intraday.get("price") else float(r.close)
    a = float(r.atr)
    res.update(price=round(price, 2), candle_time=(inp.intraday or {}).get("candle_time") or f.index[t].isoformat(),
               change_pct=round(float(r.chg_pct), 2), prev_close=round(float(r.prev_close), 2),
               open=round(float(r.open), 2), day_high=round(float(r.high), 2), day_low=round(float(r.low), 2))
    C.add("data", "penny", f"Price >= Rs{cfg['min_price']:.0f} (no penny stocks)", "PASS" if price >= cfg["min_price"] else "FAIL",
          f"price {price:.2f}", "hard")
    to = float(r.turnover_cr20) if np.isfinite(r.turnover_cr20) else 0
    C.add("data", "liquidity", "Liquidity", "PASS" if to >= cfg["min_turnover_cr"] else "FAIL",
          f"20-day average turnover Rs{to:,.0f} cr (min {cfg['min_turnover_cr']:.0f}); bid-ask spread not available from the free feed",
          "hard", round(to))
    C.add("data", "abnormal_move", "No abnormal price move", "FAIL" if abs(r.chg_pct) >= cfg["max_day_move_pct"] else "PASS",
          f"today {r.chg_pct:+.2f}% (max {cfg['max_day_move_pct']}%; near-circuit moves carry gap risk)", "hard")
    dres = deliv_mod.analyse(inp.delivery_hist) if inp.delivery_hist is not None else {
        "status": "UNAVAILABLE", "fraction": 0.0, "detail": "delivery data not fetched"}
    series = dres.get("series")
    if series:
        C.add("data", "series", "Normal (EQ) series, BTST allowed", "PASS" if series == "EQ" else "FAIL",
              f"series {series}" + ("" if series == "EQ" else ": trade-to-trade / restricted, no BTST"), "hard")
    else:
        C.add("data", "series", "Trading series / restrictions", "UNAVAILABLE",
              "series unknown (from NSE bhavcopy); ASM/GSM surveillance lists are not checked automatically")

    # ---------------- market ----------------
    if not mkt.get("available"):
        C.add("market", "market", "Market condition", "UNAVAILABLE", "NIFTY data unavailable", "hard")
        frac["market"], avail["market"] = 0.0, 0.0
    else:
        lab = mkt["label"]
        st = "PASS" if lab in ("Strong Bullish", "Bullish") else "WARN" if lab.startswith("Neutral") else "FAIL"
        gate = "hard" if lab == "Strong Bearish" else "confirm"
        C.add("market", "market", "Market condition", st if lab != "Bearish" else "FAIL",
              f"{lab} ({mkt['score']:+.0f})" + (": no BTST in a strongly bearish market" if lab == "Strong Bearish" else
                                               ": watch only in a bearish market" if lab == "Bearish" else ""), gate)
        frac["market"] = MARKET_FRAC.get(lab, 0.0)
        miss = sum({"banknifty": .15, "global": .15, "vix": .10, "breadth": .10, "sectors": .05, "fii": .05}.get(k, 0)
                   for k in mkt.get("unavailable", []))
        avail["market"] = 1 - miss
        frac["market"] *= avail["market"]

    # ---------------- daily technicals ----------------
    tech = []
    ok20, ok50 = r.close > r.ema20, r.close > r.ema50
    tech.append(C.add("technical", "ema20", "Above EMA 20", "PASS" if ok20 else "FAIL", f"close {r.close:.2f} vs EMA20 {r.ema20:.2f}"))
    tech.append(C.add("technical", "ema50", "Above EMA 50", "PASS" if ok50 else "FAIL", f"EMA50 {r.ema50:.2f}"))
    if t >= 200:
        tech.append(C.add("technical", "ema200", "Above EMA 200 (preferred)", "PASS" if r.close > r.ema200 else "WARN",
                          f"EMA200 {r.ema200:.2f}"))
    else:
        tech.append(C.add("technical", "ema200", "Above EMA 200 (preferred)", "UNAVAILABLE", "fewer than 200 sessions"))
    if inp.intraday and inp.intraday.get("vwap"):
        vw = inp.intraday["vwap"]
        tech.append(C.add("technical", "vwap", "Above intraday VWAP", "PASS" if price > vw else "FAIL", f"VWAP {vw:.2f}"))
    else:
        vw = (r.high + r.low + r.close) / 3
        tech.append(C.add("technical", "vwap", "Above VWAP (daily typical-price proxy)", "PASS" if r.close > vw else "FAIL",
                          f"proxy {vw:.2f}; intraday VWAP not available for this evaluation"))
    rs = "PASS" if 55 <= r.rsi <= 75 else "WARN" if 50 <= r.rsi < 55 or 75 < r.rsi <= 80 else "FAIL"
    tech.append(C.add("technical", "rsi", "RSI (14) 55-75", rs, f"RSI {r.rsi:.1f}", value=round(float(r.rsi), 1)))
    prev_h = f.macd_hist.iloc[t - 1]
    ms = "PASS" if r.macd_hist > 0 and r.macd_hist >= prev_h else "WARN" if r.macd_hist > 0 or r.macd_hist > prev_h else "FAIL"
    tech.append(C.add("technical", "macd", "MACD momentum", ms, f"MACD {r.macd:.2f} / signal {r.macd_signal:.2f}, histogram {r.macd_hist:+.2f}"))
    ads = "PASS" if r.adx >= 20 and r.pdi > r.mdi else "WARN" if r.adx >= 15 and r.pdi > r.mdi else "FAIL"
    tech.append(C.add("technical", "adx", "ADX (14) trend strength", ads, f"ADX {r.adx:.1f}, +DI {r.pdi:.1f} / -DI {r.mdi:.1f}",
                      value=round(float(r.adx), 1)))
    tech.append(C.add("technical", "supertrend", "Supertrend (10,3)", "PASS" if r.st_dir > 0 else "FAIL",
                      "bullish" if r.st_dir > 0 else "bearish"))
    if r.close > r.bb_up:
        bs, bd = ("PASS", "closing above the upper band after a squeeze (volatility expansion)") if r.bb_squeeze else (
            "WARN", "closing above the upper Bollinger band (stretched)")
    elif r.close >= r.bb_mid:
        bs, bd = "PASS", "between the middle and upper band"
    else:
        bs, bd = "FAIL", "below the 20-day mean"
    tech.append(C.add("technical", "bollinger", "Bollinger Bands (20,2)", bs, bd))
    wk = r.wk_trend
    tech.append(C.add("technical", "weekly", "Weekly trend", "PASS" if wk > 0 else "WARN" if wk == 0 else "FAIL" if wk < 0 else "UNAVAILABLE",
                      {1: "up (completed weeks)", 0: "flat", -1: "down"}.get(int(wk) if np.isfinite(wk) else 9, "unknown")))
    C.add("technical", "atr", "ATR (14)", "PASS", f"daily ATR {a:.2f} ({a / price * 100:.2f}% of price)", value=round(a, 2))
    frac["technical"], avail["technical"] = _frac(tech), 1.0

    pa = patterns.detect(f, t, inp.intraday)
    trend_ok = bool(ok50 and r.ema20 > r.ema50 and r.st_dir > 0)
    exception = (not trend_ok) and pa["reversal_at_support"] and r.rvol >= 1.5
    C.add("technical", "trend_gate", "Daily uptrend (or validated reversal)", "PASS" if trend_ok or exception else "FAIL",
          ("price > EMA50, EMA20 > EMA50, Supertrend bullish" if trend_ok else
           f"EXCEPTION: reversal at {pa['near_support'][0][0]} on {r.rvol:.1f}x volume" if exception else
           "not in a daily uptrend and no validated reversal at support"), "hard")
    C.add("technical", "tech_confirm", "Technical confirmation", "PASS" if frac["technical"] >= 0.6 else "FAIL",
          f"{frac['technical'] * 100:.0f}% of daily indicator checks favour a long (need 60%)", "confirm")

    # ---------------- price action ----------------
    av = patterns.avoid_flags(f, t, cfg)
    C.add("price_action", "extended", "Not over-extended", "FAIL" if av["extended"] else "PASS",
          f"{av['extension_atr']:.1f} ATR above EMA20 (max {cfg['max_extension_atr']}), RSI {r.rsi:.0f} (max {cfg['max_rsi']:.0f})", "hard")
    C.add("price_action", "wick", "No upper-wick rejection", "FAIL" if av["wick_rejection"] else "PASS",
          f"upper wick {r.upper_wick * 100:.0f}% of range, close at {r.close_pos * 100:.0f}% of range", "hard")
    C.add("price_action", "gap", "No abnormal gap-up", "FAIL" if av["abnormal_gap"] else "PASS",
          f"opened {r.gap_pct:+.2f}% (max {cfg['max_gap_up_atr']} ATR)", "hard")
    C.add("price_action", "exhaustion", "No exhaustion candle", "FAIL" if av["exhaustion"] else "PASS",
          f"range {r.range_atr:.1f} ATR on {r.rvol:.1f}x volume after a {r.ret20:+.1f}% month", "hard")
    best = pa["best"]
    pa_checks = []
    if best:
        s = "PASS" if best["confirmed"] else "FAIL"
        pa_checks.append(C.add("price_action", "setup", "BTST setup", s, best["detail"], "confirm", best["type"]))
    else:
        pa_checks.append(C.add("price_action", "setup", "BTST setup", "FAIL",
                               "no breakout, retest, pullback or support-bounce setup; a rise alone is not a reason", "confirm"))
    names = {"bullish_engulfing": "Bullish engulfing", "strong_bull_candle": "Strong bullish candle",
             "hammer_at_support": "Hammer at support", "morning_star": "Morning star", "close_near_high": "Close near high"}
    pats = pa["patterns"]
    pa_checks.append(C.add("price_action", "candle", "Bullish candle pattern", "PASS" if set(pats) - {"close_near_high"} else
                           "WARN" if pats else "FAIL", ", ".join(names[k] for k in pats) or "none"))
    ss = pa["structure"]["state"]
    pa_checks.append(C.add("price_action", "structure", "Higher highs / higher lows", "PASS" if ss == "HH/HL" else
                           "WARN" if ss in ("mixed", "unknown") else "FAIL", ss))
    cp = r.close_pos
    pa_checks.append(C.add("price_action", "close_strength", "Holding near the day's high", "PASS" if cp >= 0.75 else
                           "WARN" if cp >= cfg["min_close_pos"] else "FAIL", f"price at {cp * 100:.0f}% of today's range",
                           "confirm" if cp < cfg["min_close_pos"] else None))
    if pa_checks[-1]["status"] == "FAIL":
        pa_checks[-1]["gate"], pa_checks[-1]["mandatory"] = "confirm", True
    frac["price_action"], avail["price_action"] = _frac(pa_checks), 1.0

    # ---------------- delivery & volume ----------------
    rvol = (inp.intraday or {}).get("rvol")
    rvol_src = "time-of-day adjusted" if rvol else "full day"
    rvol = float(rvol if rvol else r.rvol) if (rvol or np.isfinite(r.rvol)) else None
    vol = []
    if rvol is None:
        vol.append(C.add("delivery_volume", "rvol", "Relative volume", "UNAVAILABLE", "no volume data"))
    else:
        vol.append(C.add("delivery_volume", "rvol", "Relative volume", "PASS" if rvol >= 1.5 else "WARN" if rvol >= 1.0 else "FAIL",
                         f"{rvol:.2f}x the 20-day average ({rvol_src})", value=round(rvol, 2)))
    upv, dnv = r.up_vol5, r.down_vol5
    vol.append(C.add("delivery_volume", "vol_up_days", "Volume expands on up-days",
                     "PASS" if np.isfinite(upv) and (not np.isfinite(dnv) or upv > dnv) else "WARN",
                     "5-day average volume on up-days vs down-days"))
    contracting = r.chg_pct > 0 and rvol is not None and rvol < 0.8
    vol.append(C.add("delivery_volume", "contraction", "Price rise backed by volume", "WARN" if contracting else "PASS",
                     "price up on contracting volume" if contracting else "volume supports the move"))
    C.add("delivery_volume", "vol_confirm", "Volume confirmation", "PASS" if rvol and rvol >= 1.2 else "FAIL",
          f"relative volume {rvol:.2f}x (need 1.2x)" if rvol else "no volume", "confirm")
    C.add("delivery_volume", "delivery", "Delivery analysis (previous sessions)", dres["status"], dres["detail"],
          "confirm" if (cfg["require_delivery_for_buy"] or dres["status"] == "FAIL") else None, dres.get("deliv_pct"))
    vf = _frac(vol)
    frac["delivery_volume"] = 0.4 * vf + 0.6 * dres["fraction"]
    avail["delivery_volume"] = 0.4 + (0.6 if dres["status"] != "UNAVAILABLE" else 0.0)
    res["delivery"] = dres

    # ---------------- sector relative strength ----------------
    n, _ = _nrow(feats.get("nifty"), d)
    sr = sector_row(feats, inp.sector, d)
    sec_checks = []
    if n is not None:
        sec_checks.append(C.add("sector", "rs_nifty", "Outperforming NIFTY", "PASS" if r.chg_pct > n.chg_pct and r.ret5 > n.ret5 else
                                "WARN" if r.chg_pct > n.chg_pct or r.ret5 > n.ret5 else "FAIL",
                                f"today {r.chg_pct:+.2f}% vs {n.chg_pct:+.2f}%, 5 days {r.ret5:+.1f}% vs {n.ret5:+.1f}%, "
                                f"20 days {r.ret20:+.1f}% vs {n.ret20:+.1f}%"))
    if sr is not None:
        sec_checks.append(C.add("sector", "rs_sector", f"Outperforming the {inp.sector} index",
                                "PASS" if r.chg_pct > sr.chg_pct and r.ret5 > sr.ret5 else
                                "WARN" if r.chg_pct > sr.chg_pct or r.ret5 > sr.ret5 else "FAIL",
                                f"today {r.chg_pct:+.2f}% vs {sr.chg_pct:+.2f}%, 5 days {r.ret5:+.1f}% vs {sr.ret5:+.1f}%"))
        ts = trend_score(sr)
        sec_checks.append(C.add("sector", "sector_trend", f"{inp.sector} sector trend", "PASS" if ts > 0.2 else "WARN" if ts > -0.2 else "FAIL",
                                f"trend score {ts:+.2f}, today {sr.chg_pct:+.2f}%, 5-day momentum {sr.ret5:+.1f}%"))
        sv = inp.sector_volume
        sec_checks.append(C.add("sector", "sector_volume", "Sector volume (members' RVOL)", "UNAVAILABLE" if sv is None else
                                "PASS" if sv >= 1.1 else "WARN" if sv >= 0.8 else "FAIL",
                                "no member data" if sv is None else f"{sv:.2f}x average across sector stocks in the universe"))
        weak_sector = ts < 0 and sr.ret5 < 0
    else:
        sec_checks.append(C.add("sector", "rs_sector", "Sector comparison", "UNAVAILABLE", "no sector index mapped / loaded"))
        weak_sector = False
    weak_stock = n is not None and r.ret5 < n.ret5 and (sr is None or r.ret5 < sr.ret5)
    rev_ok = pa["reversal_at_support"] and (rvol or 0) >= 1.5
    C.add("sector", "weak_weak", "Not a weak stock in a weak sector", "FAIL" if weak_stock and weak_sector and not rev_ok else "PASS",
          ("lagging NIFTY and its sector while the sector is falling" if weak_stock and weak_sector and not rev_ok else
           "exception: validated reversal at support" if weak_stock and weak_sector else "ok"), "hard")
    frac["sector"] = _frac(sec_checks)
    avail["sector"] = 1.0 if sr is not None else 0.4

    # ---------------- levels, plan, sizing ----------------
    lv = levels_mod.compute(f, t, pa["structure"], with_zones=True)
    res["levels"] = lv
    p = risk_mod.plan(f, t, best, lv, cfg, entry=price, intraday_low=(inp.intraday or {}).get("low"))
    if not p.get("valid"):
        C.add("risk", "stop", "Stop-loss defined before entry", "FAIL", p.get("reason", ""), "hard")
        C.add("risk", "rr", f"Risk:reward >= 1:{cfg['min_rr']:g}", "FAIL", "no valid plan", "hard")
        C.add("levels", "sr_room", "Room below resistance", "FAIL", "no valid plan", "hard")
        frac["levels"], sizing = 0.0, None
    else:
        C.add("risk", "stop", "Stop-loss defined before entry", "PASS", f"{p['stop']:.2f} ({p['stop_basis']}), {p['downside_pct']:.2f}% below entry", "hard")
        C.add("risk", "rr", f"Risk:reward >= 1:{cfg['min_rr']:g}", "PASS" if p["rr"] >= cfg["min_rr"] else "FAIL",
              f"R:R {p['rr']:.2f} to T1 {p['target1']:.2f} ({p['target1_basis']}), +{p['upside_pct']:.2f}%", "hard", p["rr"])
        bl = p["blocking_level"]
        blocked = bl is not None and p["blocking_dist_r"] < 1.0
        C.add("levels", "sr_room", "Not directly below major resistance", "FAIL" if blocked else "PASS",
              (f"{bl['name']} {bl['price']:.2f} only {p['blocking_dist_r']:.1f}R above" if blocked else
               f"nearest major resistance: {bl['name']} {bl['price']:.2f} ({p['blocking_dist_r']:.1f}R)" if bl else "no major resistance nearby"),
              "hard")
        room = p["blocking_dist_r"] if bl else 3.0
        frac["levels"] = 1.0 if room >= 3 else 0.7 if room >= 2 else 0.3 if room >= 1 else 0.0
        sizing = risk_mod.size(p, float(r.gap_down_p95) if np.isfinite(r.gap_down_p95) else None, cfg, inp.open_exposure)
        C.add("risk", "qty", "Position size (gap-aware)", "PASS" if sizing["qty"] >= 1 else "FAIL",
              (f"{sizing['qty']} shares, Rs{sizing['capital_required']:,.0f} capital; loss at stop Rs{sizing['loss_at_stop']:,.0f}, "
               f"95th-pct gap-down loss Rs{sizing['gap_stress_loss']:,.0f} (limit Rs{sizing['risk_amount']:,.0f}); limited by {sizing['limited_by']}")
              if sizing["qty"] >= 1 else sizing["reason"], "hard")
        p = {**p, "qty": sizing["qty"], "sizing": sizing}
    avail["levels"] = 1.0

    # ---------------- institutional / derivatives ----------------
    ins = inst_mod.analyse(inp.fii, inp.deals, inp.chain, inp.chain_attempted, inp.is_fno, now,
                           market_open=inp.live and dtime(9, 15) <= now.time() <= dtime(15, 30), max_age=cfg["max_data_age_min"])
    C.add("institutional", "institutional", "Institutional / derivatives confirmation", ins["status"], ins["detail"])
    frac["institutional"], avail["institutional"] = ins["fraction"], ins["available_share"]
    res["institutional"] = ins

    # ---------------- overnight risk ----------------
    stop_pct = p.get("downside_pct") if p.get("valid") else None
    s_pts, s_why, notes = on_mod.stock_risk(inp.symbol, d, inp.earnings, inp.ex_div, manual,
                                            float(r.gap_down_p95) if np.isfinite(r.gap_down_p95) else None, stop_pct)
    on = on_mod.assess(market_risk[0], market_risk[1], s_pts, s_why, notes)
    C.add("overnight", "overnight", "Overnight risk", {"Low": "PASS", "Moderate": "WARN", "High": "FAIL", "Extreme": "FAIL"}[on["class"]],
          f"{on['class']} ({on['score']:.0f}/100)" + (": " + "; ".join(on["reasons"]) if on["reasons"] else ""),
          "hard" if on["class"] == "Extreme" else "confirm" if on["class"] == "High" else None)
    frac["overnight"] = on["fraction"]
    avail["overnight"] = 0.85 if inp.earnings is None else 1.0
    res["overnight"] = on

    # ---------------- entry timing ----------------
    if inp.live:
        w0, w1 = (_t(x) for x in cfg["entry_window"])
        inside = now.weekday() < 5 and w0 <= now.time() <= w1
        C.add("entry", "window", "BTST entry window", "PASS" if inside else "FAIL",
              f"now {now:%a %H:%M} IST; BTST entries {cfg['entry_window'][0]}-{cfg['entry_window'][1]} so the close is nearly known", "confirm")

    res["indicators"] = {k: (round(float(r[k]), 2) if np.isfinite(r[k]) else None) for k in
                         ("ema20", "ema50", "ema200", "rsi", "macd_hist", "adx", "atr", "bb_up", "bb_mid", "rvol", "ret5", "ret20", "gap_down_p95")}
    res["indicators"].update(vwap=round(float(vw), 2), rvol=round(rvol, 2) if rvol else None, supertrend="bullish" if r.st_dir > 0 else "bearish")
    res["daily_trend"] = ("Uptrend" if trend_ok else "Reversal setup" if exception else "Not trending up") + f" (weekly {'up' if wk > 0 else 'down' if wk < 0 else 'flat'})"
    res["sector_strength"] = {"vs_nifty_5d": round(float(r.ret5 - n.ret5), 2) if n is not None else None,
                              "vs_sector_5d": round(float(r.ret5 - sr.ret5), 2) if sr is not None else None}
    res["setup"] = best["type"] if best else None
    res["patterns"] = list(pats)
    return _finish(res, C, frac, avail, p, cfg)


def _nrow(fr, d):
    if fr is None:
        return None, None
    m = fr.index.date == d
    if not m.any():
        return None, None
    i = int(np.nonzero(m)[0][-1])
    return fr.iloc[i], i


def _finish(res, C, frac, avail, plan, cfg):
    parts = {k: round(frac.get(k, 0.0) * w, 1) for k, w in WEIGHTS.items()}
    raw = round(sum(parts.values()), 1)
    completeness = round(sum(avail.get(k, 0.0) * w for k, w in WEIGHTS.items()), 1)
    adjusted = round(raw / completeness * 100, 1) if completeness else 0.0
    basis = adjusted if cfg.get("score_basis") == "adjusted" else raw
    hard = [c for c in C if c["gate"] == "hard" and c["status"] in ("FAIL", "UNAVAILABLE")]
    confirm = [c for c in C if c["gate"] == "confirm" and c["status"] in ("FAIL", "UNAVAILABLE")]
    if hard or basis < cfg["watch_score"] or not frac:
        decision = "NO TRADE"
    elif confirm or basis < cfg["buy_score"]:
        decision = "WATCHLIST"
    else:
        decision = "BUY"
    grade = ("Excellent" if basis >= 90 else "Strong" if basis >= 80 else "Moderate" if basis >= 70 else
             "Weak" if basis >= 60 else "Reject")
    conf = "High" if completeness >= 90 else "Medium" if completeness >= 75 else "Low"
    reasons = [f"{c['name']}: {c['detail']}" for c in hard]
    pending = [f"{c['name']}: {c['detail']}" for c in confirm]
    if not hard and basis < cfg["watch_score"] and frac:
        reasons.append(f"score {basis} is below {cfg['watch_score']}")
    if not hard and not confirm and cfg["watch_score"] <= basis < cfg["buy_score"]:
        pending.append(f"score {basis} is below the BUY threshold {cfg['buy_score']}")
    res.update(decision=decision, score=raw, adjusted_score=adjusted, score_basis=cfg.get("score_basis", "raw"),
               grade=grade, completeness=completeness, confidence=conf,
               score_breakdown={k: {"points": parts[k], "max": w, "available": round(avail.get(k, 0.0) * w, 1)} for k, w in WEIGHTS.items()},
               checks=list(C), plan=plan or {}, reasons=reasons, pending=pending,
               summary={s.lower(): sum(c["status"] == s for c in C) for s in ("PASS", "FAIL", "WARN", "UNAVAILABLE")})
    res["report"] = report(res)
    return res


def report(res):
    C, p = res["checks"], res.get("plan") or {}
    setup = next((c for c in C if c["id"] == "setup"), None)
    why = (f"{res['ticker']}: " + (setup["detail"] if setup and setup["status"] != "FAIL" and setup.get("value") else
                                   "screened, but no confirmed BTST setup"))
    conf = [f"{c['name']}: {c['detail']}" for c in C if c["status"] == "PASS" and c["category"] in
            ("market", "technical", "price_action", "delivery_volume", "sector", "institutional")]
    warn = [f"{c['name']}: {c['detail']}" for c in C if c["status"] == "WARN"]
    on = res.get("overnight") or {}
    risks = warn + [f"Overnight: {x}" for x in on.get("reasons", [])] + on.get("notes", [])
    inval = []
    if p.get("valid"):
        inval = [f"a daily close below {p['stop']:.2f} (stop-loss)",
                 f"next-day open below {p['stop']:.2f}: the stop gapped, so exit near the open rather than hoping for recovery "
                 "(a stop order cannot fill at its price during a gap)",
                 "the market turning Bearish before the close / a sharp fall in US futures overnight",
                 "a negative company announcement after market hours"]
        if setup and setup.get("value") in ("resistance_breakout", "flag_breakout", "consolidation_breakout", "breakout_retest"):
            inval.insert(1, "price falling back below the breakout level before the close")
    d = res["decision"]
    if d == "BUY":
        final = (f"BUY: every mandatory condition passed; score {res['score']}/100 ({res['grade']}), data completeness "
                 f"{res['completeness']:.0f}%. The score is setup quality, not a probability of profit.")
    elif d == "WATCHLIST":
        final = f"WATCHLIST: no hard rejection, but {len(res['pending'])} confirmation(s) pending."
    else:
        final = (f"NO TRADE: {len(res['reasons'])} mandatory condition(s) failed. A high score never overrides a mandatory risk check."
                 if res["reasons"] else "NO TRADE: rejected.")
    return {"why_considered": why, "confirmations": conf, "passed": [c["name"] for c in C if c["status"] == "PASS"],
            "failed": res["reasons"], "pending": res["pending"], "risks": risks, "invalidation": inval, "decision": final,
            "settlement": SETTLEMENT}


SETTLEMENT = ("BTST = selling on T+1 shares bought on T, before they reach your demat (NSE T+1 settlement). Exchange rules allow it, "
              "but brokers' RMS decides per stock: trade-to-trade / ASM / GSM stocks are usually blocked, some brokers block "
              "BTST on illiquid or circuit-bound stocks, and if the shares you bought are short-delivered to you, the sale "
              "you made can go to auction at a penalty. Check your broker's BTST policy before relying on it.")
