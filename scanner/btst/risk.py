"""BTST trade plan and gap-aware position sizing."""
from __future__ import annotations

import math

import numpy as np

from .costs import round_trip, slipped
from .levels import above


def plan(f, t: int, setup: dict | None, levels: list[dict], cfg: dict, entry: float | None = None,
         intraday_low: float | None = None) -> dict:
    r = f.iloc[t]
    a = float(r.atr)
    entry = float(entry if entry is not None else r.close)
    if setup is None:
        return {"valid": False, "reason": "no structural setup to anchor a stop-loss"}
    typ, L = setup["type"], setup["level"]
    if typ in ("resistance_breakout", "flag_breakout", "consolidation_breakout", "breakout_retest"):
        stop, basis = L - 0.25 * a, f"below the breakout level {L:.2f}"
    elif typ == "ema20_pullback":
        stop, basis = min(r.low, r.ema20) - 0.2 * a, "below today's low / EMA 20"
    elif typ == "vwap_reclaim":
        stop, basis = min(L, intraday_low if intraday_low else L) - 0.2 * a, "below VWAP"
    else:
        lo = min(r.low, f.low.iloc[t - 1], f.low.iloc[t - 2]) if setup["type"] == "support_bounce" else r.low
        stop, basis = lo - 0.1 * a, "below the reversal candle low"
    dist = entry - stop
    if dist < cfg["stop_atr_min"] * a:
        stop, dist = entry - cfg["stop_atr_min"] * a, cfg["stop_atr_min"] * a
        basis += f" (widened to {cfg['stop_atr_min']} ATR)"
    if dist > cfg["stop_atr_max"] * a:
        return {"valid": False, "reason": f"structural stop is {dist / a:.1f} ATR away (max {cfg['stop_atr_max']}): too much overnight risk",
                "entry": round(entry, 2)}
    res = above(levels, entry, 0.3 * a)
    cap1, cap2 = entry + cfg["target1_cap_atr"] * a, entry + cfg["target2_cap_atr"] * a
    if res and res[0]["price"] < cap1:
        t1, t1b = res[0]["price"], res[0]["name"]
    else:
        t1, t1b = cap1, f"{cfg['target1_cap_atr']}x daily ATR (realistic next-session move)"
    nxt = [x for x in res if x["price"] > t1 + 0.3 * a]
    t2, t2b = (nxt[0]["price"], nxt[0]["name"]) if nxt and nxt[0]["price"] < cap2 else (cap2, f"{cfg['target2_cap_atr']}x daily ATR")
    t2 = max(t2, t1)
    near = above(levels, entry, 0.0)               # ANY strong level overhead, however close
    blocking = near[0] if near else None
    rr = (t1 - entry) / dist
    return {"valid": True, "entry": round(entry, 2), "stop": round(stop, 2), "stop_basis": basis,
            "target1": round(t1, 2), "target1_basis": t1b, "target2": round(t2, 2), "target2_basis": t2b,
            "risk_per_unit": round(dist, 2), "rr": round(rr, 2), "rr_t2": round((t2 - entry) / dist, 2),
            "upside_pct": round((t1 / entry - 1) * 100, 2), "upside2_pct": round((t2 / entry - 1) * 100, 2),
            "downside_pct": round(dist / entry * 100, 2),
            "blocking_level": blocking, "blocking_dist_r": round((blocking["price"] - entry) / dist, 2) if blocking else None}


def size(p: dict, gap_p95: float | None, cfg: dict, open_exposure: float = 0.0) -> dict:
    """Quantity so that even a 95th-percentile gap-down through the stop stays within the risk budget."""
    cap = cfg["capital"]
    risk_amt = cap * cfg["risk_pct"] / 100
    entry, rpu = p["entry"], p["risk_per_unit"]
    gap_unit = entry * (gap_p95 or 0) / 100 * cfg["gap_stress_mult"]
    stress = max(rpu, gap_unit)
    by_risk = math.floor(risk_amt / stress) if stress > 0 else 0
    by_conc = math.floor(cap * cfg["max_position_pct"] / 100 / entry)
    room = cap * cfg["max_overnight_exposure_pct"] / 100 - open_exposure
    by_exp = max(0, math.floor(room / entry))
    qty = max(0, min(by_risk, by_conc, by_exp))
    limited = min((by_risk, "risk / gap stress"), (by_conc, "position concentration"), (by_exp, "overnight exposure"))[1]
    rt = round_trip(slipped(entry, "buy", cfg["costs"]), slipped(p["target1"], "sell", cfg["costs"]), qty, cfg["costs"]) if qty else None
    return {"qty": qty, "limited_by": limited if qty < by_risk or qty == 0 else "risk / gap stress",
            "risk_amount": round(risk_amt, 2), "loss_at_stop": round(qty * rpu, 2), "gap_stress_loss": round(qty * stress, 2),
            "gap_stress_per_unit": round(gap_unit, 2), "capital_required": round(qty * entry, 2),
            "est_costs": rt["total"] if rt else None, "net_at_t1": rt["net_pnl"] if rt else None,
            "reason": None if qty >= 1 else "capital too small for this stop / gap risk"}
