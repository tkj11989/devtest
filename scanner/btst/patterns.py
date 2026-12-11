"""BTST price-action setups and candlestick patterns on the daily chart at row t."""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..intraday.indicators import swings


def _row(f, i):
    return f.iloc[i]


def structure(f: pd.DataFrame, t: int, window: int = 120) -> dict:
    """HH/HL from confirmed daily fractal swings (2 bars each side, never repaints)."""
    lo = max(0, t - window + 1)
    sub = f.iloc[lo:t + 1]
    hs, ls = swings(sub, 2, 2)
    out = {"swing_highs": [p for _, p in hs[-3:]], "swing_lows": [p for _, p in ls[-3:]],
           "all_highs": [(lo + i, p) for i, p in hs], "all_lows": [(lo + i, p) for i, p in ls]}
    if len(hs) >= 2 and len(ls) >= 2:
        hh, hl = hs[-1][1] > hs[-2][1], ls[-1][1] > ls[-2][1]
        out["state"] = "HH/HL" if hh and hl else "LH/LL" if not hh and not hl else "mixed"
    else:
        out["state"] = "unknown"
    return out


def supports(f: pd.DataFrame, t: int, st: dict) -> list[tuple[str, float]]:
    r = f.iloc[t]
    lv = [("EMA 20", r.ema20), ("EMA 50", r.ema50), ("EMA 200", r.ema200), ("previous day low", f.low.iloc[t - 1]),
          ("previous week low", r.pw_low), ("20-day low", r.ll20)]
    lv += [("swing low", p) for _, p in st["all_lows"][-4:]]
    lv += [("previous week high", r.pw_high), ("20-day high", f.hh20.iloc[max(0, t - 5)])]   # old resistance as support
    return [(n, float(p)) for n, p in lv if p is not None and np.isfinite(p)]


def detect(f: pd.DataFrame, t: int, intraday: dict | None = None) -> dict:
    """Return the patterns present today and the best setup. `intraday` (live only) may hold
    {'vwap', 'reclaim': bool, 'closes_above': callable(level)->bool}."""
    r, p1, p2 = f.iloc[t], f.iloc[t - 1], f.iloc[t - 2]
    a = float(r.atr_prev) if np.isfinite(r.atr_prev) else float(r.atr)
    green = r.close > r.open
    st = structure(f, t)
    sup = supports(f, t, st)
    near_sup = [(n, p) for n, p in sup if abs(r.low - p) <= 0.5 * a and r.close > p]
    pats: dict[str, str] = {}

    if green and p1.close < p1.open and r.close >= p1.open and r.open <= p1.close and r.body > p1.body:
        pats["bullish_engulfing"] = "today's body engulfs yesterday's red body"
    if green and r.body >= 0.6 * (r.high - r.low) and r.close_pos >= 0.75 and r.range_atr >= 1.0:
        pats["strong_bull_candle"] = f"wide-range bullish candle ({r.range_atr:.1f}x ATR), closing near the high"
    if r.lower_wick >= 0.55 and r.upper_wick <= 0.2 and r.close_pos >= 0.6 and near_sup:
        pats["hammer_at_support"] = f"hammer at {near_sup[0][0]} {near_sup[0][1]:.2f}"
    if (p2.close < p2.open and p2.body >= 0.6 * a and p1.body <= 0.5 * p2.body and green
            and r.close > (p2.open + p2.close) / 2):
        pats["morning_star"] = "3-candle morning star"
    if r.close_pos >= 0.8:
        pats["close_near_high"] = f"closing in the top {100 - r.close_pos * 100:.0f}% of the day's range"

    setups: list[dict] = []
    # resistance breakout with close confirmation
    lvl = r.hh20
    if np.isfinite(lvl) and r.close > lvl + 0.1 * a and p1.close <= lvl:
        conf = intraday["closes_above"](lvl) if intraday and "closes_above" in intraday else True
        setups.append({"type": "resistance_breakout", "level": float(lvl), "confirmed": bool(conf),
                       "detail": f"close above the 20-day high {lvl:.2f}" + ("" if conf else " (15-min closes not yet holding above)")})
    # flag breakout: pole then a tight 4-bar flag
    if t >= 13:
        pole = f.close.iloc[t - 5] - f.close.iloc[t - 12]
        fl = f.iloc[t - 4:t]
        if (pole >= 2.5 * a and fl.high.max() - fl.low.min() <= 1.5 * a and fl.low.min() >= f.close.iloc[t - 5] - 1.0 * a
                and r.close > fl.high.max()):
            setups.append({"type": "flag_breakout", "level": float(fl.high.max()), "confirmed": True,
                           "detail": f"bull flag breakout above {fl.high.max():.2f}"})
    # consolidation (base) breakout
    if t >= 11:
        base = f.iloc[t - 10:t]
        top = base.high.max()
        if top - base.low.min() <= 2.5 * a and r.close > top + 0.1 * a:
            setups.append({"type": "consolidation_breakout", "level": float(top), "confirmed": True,
                           "detail": f"breakout from a 10-day base (top {top:.2f})"})
    # breakout retest: broke a level in the last 2-6 sessions, came back to it, held
    for k in range(2, 7):
        if t - k < 1:
            break
        b = f.iloc[t - k]
        L = b.hh20
        if np.isfinite(L) and b.close > L and f.close.iloc[t - k - 1] <= L:
            since = f.iloc[t - k + 1:t + 1]
            if since.low.min() <= L + 0.3 * a and since.close.min() > L - 0.2 * a and r.close > L and green:
                setups.append({"type": "breakout_retest", "level": float(L), "confirmed": True,
                               "detail": f"retest of the {L:.2f} breakout held"})
            break
    # pullback to EMA 20 in an uptrend
    if r.ema20 > r.ema50 and r.close > r.ema50 and r.low <= r.ema20 + 0.25 * a and r.close > r.ema20 and green and r.close_pos >= 0.6:
        setups.append({"type": "ema20_pullback", "level": float(r.ema20), "confirmed": True,
                       "detail": f"pullback to EMA 20 ({r.ema20:.2f}) bought"})
    # support bounce with a reversal candle
    if near_sup and green and r.close_pos >= 0.65 and any(k in pats for k in ("hammer_at_support", "bullish_engulfing", "morning_star")):
        n, pval = near_sup[0]
        setups.append({"type": "support_bounce", "level": float(pval), "confirmed": True,
                       "detail": f"bounce from {n} {pval:.2f} with a reversal candle"})
    # VWAP reclaim (live only)
    if intraday and intraday.get("reclaim"):
        setups.append({"type": "vwap_reclaim", "level": float(intraday["vwap"]), "confirmed": True,
                       "detail": f"reclaimed VWAP {intraday['vwap']:.2f} on rising volume"})

    order = ["breakout_retest", "resistance_breakout", "flag_breakout", "consolidation_breakout",
             "ema20_pullback", "support_bounce", "vwap_reclaim"]
    setups.sort(key=lambda s: order.index(s["type"]))
    best = setups[0] if setups else None

    reversal = any(k in pats for k in ("hammer_at_support", "bullish_engulfing", "morning_star")) and bool(near_sup)
    return {"patterns": pats, "setups": setups, "best": best, "structure": st, "near_support": near_sup[:2],
            "reversal_at_support": reversal}


def avoid_flags(f: pd.DataFrame, t: int, cfg: dict) -> dict:
    """Conditions under which a BTST buy must be avoided."""
    r = f.iloc[t]
    a = float(r.atr_prev) if np.isfinite(r.atr_prev) else float(r.atr)
    ext = (r.close - r.ema20) / a if a else 0
    return {
        "extended": bool(ext > cfg["max_extension_atr"] or r.rsi > cfg["max_rsi"]),
        "extension_atr": round(float(ext), 2),
        "wick_rejection": bool(r.upper_wick > cfg["max_upper_wick"] and r.close_pos < cfg["min_close_pos"]),
        "abnormal_gap": bool(r.gap_pct > 0 and (r.open - r.prev_close) > cfg["max_gap_up_atr"] * a),
        "exhaustion": bool(r.range_atr > 2.5 and r.rvol > 3 and r.ret20 > 15),
        "abnormal_move": bool(abs(r.chg_pct) >= cfg["max_day_move_pct"]),
    }
