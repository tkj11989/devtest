"""Stop-loss, targets, risk/reward, position size and account-level limits.
Every trade has a predefined stop. Adding to an open position (averaging) is never allowed."""
from __future__ import annotations

import math

from .levels import Level, nearest
from .market import SECTOR_OF


def plan_trade(direction: int, entry: float, setup: dict, levels: list[Level], a15: float,
               daily_atr: float | None, last_candle: dict, cfg: dict) -> dict:
    """Structural stop beyond the broken level / retest low / zone, kept between
    stop_atr_min and stop_atr_max 15-min ATRs. Target 1 = nearest strong opposing level,
    capped at a realistic intraday move; Target 2 = the next level (capped further)."""
    t = setup.get("type")
    if t in ("breakout", "breakdown", "retest") and setup.get("level") is not None:
        L = setup["level"]
        stop = (min(L - 0.25 * a15, last_candle["low"] - 0.1 * a15) if direction > 0
                else max(L + 0.25 * a15, last_candle["high"] + 0.1 * a15))
        basis = f"beyond the {'broken' if t != 'retest' else 'retested'} level {L:.2f}"
    elif t == "zone_retest":
        stop = setup["distal"] - 0.25 * a15 if direction > 0 else setup["distal"] + 0.25 * a15
        basis = "beyond the zone's distal line"
    else:
        return {"valid": False, "reason": "no confirmed setup, so no structural stop-loss can be defined"}
    dist = (entry - stop) * direction
    if dist <= 0:
        return {"valid": False, "reason": "stop-loss would be on the wrong side of the entry"}
    if dist < cfg["stop_atr_min"] * a15:
        stop = entry - direction * cfg["stop_atr_min"] * a15
        basis += f", widened to the {cfg['stop_atr_min']} ATR minimum"
    risk = abs(entry - stop)
    if risk > cfg["stop_atr_max"] * a15:
        return {"valid": False, "stop": round(stop, 2), "risk": risk,
                "reason": f"structural stop is {risk / a15:.1f} ATR away (max {cfg['stop_atr_max']})"}
    side = "above" if direction > 0 else "below"
    lv1 = nearest(levels, entry, side, strong_only=True, min_gap=0.25 * a15)
    cap1 = entry + direction * cfg["target_cap_datr"] * daily_atr if daily_atr else None
    cands = [x for x in (lv1.price if lv1 else None, cap1) if x is not None]
    if not cands:
        return {"valid": False, "reason": "no target: no opposing level and no daily ATR"}
    t1 = min(cands) if direction > 0 else max(cands)
    t1_src = lv1.name if lv1 and t1 == lv1.price else f"{cfg['target_cap_datr']}x daily ATR cap"
    lv2 = nearest(levels, t1, side, strong_only=True, min_gap=0.25 * a15)
    cap2 = entry + direction * cfg["target2_cap_datr"] * daily_atr if daily_atr else t1
    c2 = [x for x in (lv2.price if lv2 else None, cap2) if x is not None]
    t2 = min(c2) if direction > 0 else max(c2)
    t2 = max(t2, t1) if direction > 0 else min(t2, t1)
    rr = abs(t1 - entry) / risk
    blocking = nearest(levels, entry, side, strong_only=True, min_gap=0.0)
    block_dist_r = abs(blocking.price - entry) / risk if blocking else None
    minor = nearest(levels, entry, side, strong_only=False, min_gap=0.0)
    return {"valid": True, "entry": round(entry, 2), "stop": round(stop, 2), "risk_per_unit": round(risk, 2),
            "target1": round(t1, 2), "target1_basis": t1_src, "target2": round(t2, 2), "rr": round(rr, 2),
            "rr_t2": round(abs(t2 - entry) / risk, 2), "stop_basis": basis,
            "blocking_level": blocking.to_dict() if blocking else None,
            "blocking_dist_r": None if block_dist_r is None else round(block_dist_r, 2),
            "nearest_minor": minor.to_dict() if minor else None}


def position_size(symbol: str, is_index: bool, entry: float, risk_per_unit: float, cfg: dict) -> dict:
    risk_amt = cfg["capital"] * cfg["risk_pct"] / 100
    if risk_per_unit <= 0:
        return {"qty": 0, "reason": "zero stop distance"}
    if is_index:
        lot = (cfg.get("lot_sizes") or {}).get(symbol)
        if not lot:
            return {"qty": None, "reason": f"set the {symbol.split(':')[1]} lot size to size this trade",
                    "risk_amount": round(risk_amt, 2)}
        lots = math.floor(risk_amt / (risk_per_unit * lot))
        return {"qty": lots * lot, "lots": lots, "lot_size": lot, "risk_amount": round(risk_amt, 2),
                "actual_risk": round(lots * lot * risk_per_unit, 2),
                "reason": None if lots >= 1 else "one lot risks more than the per-trade limit"}
    by_risk = math.floor(risk_amt / risk_per_unit)
    by_capital = math.floor(cfg["capital"] * cfg["max_leverage"] / entry)
    qty = max(0, min(by_risk, by_capital))
    return {"qty": qty, "risk_amount": round(risk_amt, 2), "actual_risk": round(qty * risk_per_unit, 2),
            "position_value": round(qty * entry, 2), "limited_by": "capital" if by_capital < by_risk else "risk",
            "reason": None if qty >= 1 else "capital too small for this stop distance"}


def account_checks(symbol: str, cfg: dict) -> list[dict]:
    """Daily loss limit, duplicate / averaging, max open positions, correlated (sector) exposure."""
    out = []
    limit = cfg["capital"] * cfg["daily_loss_limit_pct"] / 100
    pnl = float(cfg.get("realised_pnl_today") or 0)
    out.append({"id": "daily_loss", "name": "Daily loss limit", "status": "FAIL" if pnl <= -limit else "PASS",
                "detail": f"today's P&L {pnl:,.0f} vs limit -{limit:,.0f}"})
    opens = [s if ":" in s else f"NSE:{s}" for s in (cfg.get("open_positions") or [])]
    dup = symbol in opens
    out.append({"id": "no_averaging", "name": "No adding / averaging", "status": "FAIL" if dup else "PASS",
                "detail": "already have an open position here; never add to or average a position" if dup
                else "no existing position in this instrument"})
    full = len(opens) >= cfg["max_open_positions"]
    out.append({"id": "max_positions", "name": "Open positions limit", "status": "FAIL" if full else "PASS",
                "detail": f"{len(opens)} open / max {cfg['max_open_positions']}"})
    sec = SECTOR_OF.get(symbol.split(":", 1)[-1])
    same = [s for s in opens if sec and SECTOR_OF.get(s.split(":", 1)[-1]) == sec]
    corr = sec is not None and len(same) >= cfg["max_positions_per_sector"]
    out.append({"id": "correlation", "name": "Correlated exposure", "status": "FAIL" if corr else "PASS",
                "detail": (f"already {len(same)} open in {sec}: {', '.join(same)}" if corr
                           else f"sector {sec or 'n/a'}: no correlated open positions")})
    return out
