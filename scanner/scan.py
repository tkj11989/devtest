"""Category scans: Intraday (15m zones), BTST (60m zones + strong close), Weekly (daily zones)."""
from __future__ import annotations

import logging

import pandas as pd

from .data import completed, weekly
from .zones import (Zone, ZoneParams, absorption, atr, detect_zones, prior_tests, rolling_vwap, score_zone,
                    session_vwap, trend, vwap_relation)

log = logging.getLogger("scanner")

CATEGORIES = {
    "intraday": {"label": "Intraday", "tf": 15, "htf": "D", "sides": ("demand", "supply"),
                 "approach_atr": 1.0, "vwap": "session", "target_cap": 1.0,
                 "hint": "15-min zones, daily trend, today's VWAP"},
    "btst": {"label": "BTST", "tf": 60, "htf": "D", "sides": ("demand",), "approach_atr": 0.6,
             "min_close_pos": 0.6, "vwap": "session", "require_vwap": True, "target_cap": 1.5,
             "hint": "60-min demand zones, strong close above VWAP. Check after 2:45 PM"},
    "weekly": {"label": "Weekly", "tf": "D", "htf": "W", "sides": ("demand", "supply"),
               "approach_atr": 1.0, "vwap": "rolling", "target_cap": 4.0,
               "hint": "Daily zones, weekly trend, 20-day VWAP (swing 1-2 weeks)"},
}
STATUS_ORDER = {"in_zone": 0, "bouncing": 1, "approaching": 2}
MAX_PRIOR_TESTS = 1      # trade only fresh zones (0) or zones tested once before (1)
MIN_RR = 1.5             # below this the setup is shown as WATCH, not a trade


def _status(z: Zone, price: float, a: float, n: int, approach_atr: float) -> str | None:
    if z.bottom <= price <= z.top:
        return "in_zone"
    away = price - z.top if z.kind == "demand" else z.bottom - price   # >0 = on the right side
    if away <= 0:
        return None
    if z.tests and z.last_test_idx >= n - 3 and away <= 1.5 * a:
        return "bouncing"            # touched the zone in the last 3 candles and reacting
    if away <= approach_atr * a:
        return "approaching"
    return None


def _day_stats(daily_raw: pd.DataFrame) -> dict:
    if len(daily_raw) < 12:
        return {"change_pct": 0.0, "close_pos": 0.5, "vol_ratio": 1.0}
    d, prev = daily_raw.iloc[-1], daily_raw.iloc[-2]
    rng = d["high"] - d["low"]
    avg_vol = daily_raw["volume"].iloc[-11:-1].mean()
    return {
        "change_pct": round((d["close"] / prev["close"] - 1) * 100, 2),
        "close_pos": round(float((d["close"] - d["low"]) / rng) if rng > 0 else 0.5, 2),
        "vol_ratio": round(float(d["volume"] / avg_vol) if avg_vol else 1.0, 2),
    }


def analyse(data, symbol: str, category: str, params: ZoneParams | None = None):
    """Returns (hits, context) where context has candles+zones for charting."""
    cfg = CATEGORIES[category]
    tf, now = cfg["tf"], data.now()
    raw = data.candles(symbol, tf)
    daily_raw = raw if tf == "D" else data.candles(symbol, "D")
    df = completed(raw, tf, now)
    if len(df) < 40:
        return [], None
    price = float(raw["close"].iloc[-1])
    daily = completed(daily_raw, "D", now)
    htf = weekly(daily) if cfg["htf"] == "W" else daily
    htf_trend = trend(htf, 10 if cfg["htf"] == "W" else 20)
    a = float(atr(df).iloc[-1])
    daily_atr = float(atr(daily).iloc[-1]) if len(daily) > 15 else None
    max_move = cfg["target_cap"] * daily_atr if daily_atr else None   # realistic move for this horizon
    vw_series = session_vwap(raw) if cfg["vwap"] == "session" else rolling_vwap(daily_raw, 20)
    vw = float(vw_series.iloc[-1]) if len(vw_series) and pd.notna(vw_series.iloc[-1]) else None
    zones = detect_zones(df, params)
    for z in zones:
        z.score = score_zone(z, htf_trend, vwap_relation(z, price, vw), prior_tests(z, len(df)))
    day = _day_stats(daily_raw)

    best: dict[str, dict] = {}
    for z in zones:
        if z.kind not in cfg["sides"]:
            continue
        st = _status(z, price, a, len(df), cfg["approach_atr"])
        if not st:
            continue
        prior = prior_tests(z, len(df))
        if prior > MAX_PRIOR_TESTS:
            continue
        vrel = vwap_relation(z, price, vw)
        if cfg.get("require_vwap") and vrel == "against":
            continue                            # BTST: must hold above VWAP
        badges = []
        if cfg.get("min_close_pos") is not None:
            if day["close_pos"] < cfg["min_close_pos"]:
                continue
            badges.append("Strong close")
        if vrel == "zone":
            badges.append("VWAP in zone")
        elif vrel == "with":
            badges.append("Above VWAP" if z.kind == "demand" else "Below VWAP")
        absorbed = st != "approaching" and absorption(df, z, a)
        if absorbed:
            badges.append("Absorption")
        if day["vol_ratio"] >= 1.5:
            badges.append(f"Day vol {day['vol_ratio']:.1f}x")
        badges.append("Fresh" if prior == 0 else "Tested once")
        if (z.kind == "demand" and htf_trend == "up") or (z.kind == "supply" and htf_trend == "down"):
            badges.append("With trend")

        buf = 0.25 * a              # stop buffer beyond the distal line
        if z.kind == "demand":
            entry = price if st != "approaching" else z.proximal
            stop = z.distal - buf
            opp = [x.proximal for x in zones if x.kind == "supply" and x.proximal > entry]
            target = min(opp) if opp else None
        else:
            entry = price if st != "approaching" else z.proximal
            stop = z.distal + buf
            opp = [x.proximal for x in zones if x.kind == "demand" and x.proximal < entry]
            target = max(opp) if opp else None
        min_risk = 0.5 * a                   # never quote a stop tighter than half an ATR
        if abs(entry - stop) < min_risk:
            stop = entry - min_risk if z.kind == "demand" else entry + min_risk
        risk = abs(entry - stop)
        if target is None and risk > 0:      # no opposite zone: recent swing extreme, else 2R
            recent = df.iloc[-60:]
            if z.kind == "demand":
                swing = float(recent["high"].max())
                target = swing if swing > entry + risk else entry + 2 * risk
            else:
                swing = float(recent["low"].min())
                target = swing if swing < entry - risk else entry - 2 * risk
        if target is not None and max_move and abs(target - entry) > max_move:
            target = entry + max_move if z.kind == "demand" else entry - max_move
        rr = round(abs(target - entry) / risk, 2) if target and risk > 0 else None
        side = "BUY" if z.kind == "demand" else "SELL"
        if rr is None or rr < MIN_RR:
            action = "WATCH"
        elif st == "approaching":
            action = f"{side} LIMIT"           # wait for price to come to the zone
        else:
            action = side                      # price is at the zone now

        hit = {
            "symbol": symbol, "ticker": symbol.split(":", 1)[1], "price": round(price, 2),
            **day, "kind": z.kind, "status": st, "pattern": z.pattern,
            "zone_top": round(z.top, 2), "zone_bottom": round(z.bottom, 2),
            "distance_pct": round((price - z.proximal) / price * 100, 2),
            "tests": z.tests, "prior_tests": prior, "freshness": "fresh" if prior == 0 else "single",
            "action": action, "base_count": z.base_count, "leg_strength": round(z.leg_strength, 2),
            "leg_count": z.leg_count, "bos_level": round(z.bos_level, 2) if z.bos_level is not None else None,
            "score": z.score, "trend": htf_trend, "formed_at": z.formed_at.isoformat(),
            "entry": round(entry, 2), "stop": round(stop, 2),
            "target": round(target, 2) if target else None, "rr": rr, "badges": badges,
            "vwap": round(vw, 2) if vw else None, "vwap_rel": vrel,
            "leg_volume": round(z.leg_volume, 2) if z.leg_volume is not None else None,
            "absorption": absorbed,
            "vwap_ok": vrel in ("with", "zone"),
            "volume_ok": (z.leg_volume or 0) >= 1.5 or absorbed,
        }
        prev = best.get(z.kind)        # one zone per side per stock: the nearest / best status
        if prev is None or (STATUS_ORDER[st], -z.score) < (STATUS_ORDER[prev["status"]], -prev["score"]):
            best[z.kind] = hit

    tradable = [z for z in zones if prior_tests(z, len(df)) <= MAX_PRIOR_TESTS]
    ctx = {"df": df.iloc[-150:], "zones": [z for z in tradable if z.formed_idx >= len(df) - 400],
           "price": price, "trend": htf_trend, "tf": tf, "offset": max(0, len(df) - 150),
           "vwap": vw_series.reindex(df.index[-150:]), "atr": a, "n": len(df), "day": day,
           "approach_atr": cfg["approach_atr"], "all_zones": zones}
    return list(best.values()), ctx


def _zone_row(z: Zone, price: float, a: float, n: int, approach_atr: float) -> dict:
    st = _status(z, price, a, n, approach_atr) or "far"
    return {"kind": z.kind, "pattern": z.pattern, "top": round(z.top, 2), "bottom": round(z.bottom, 2),
            "status": st, "distance_pct": round((price - z.proximal) / price * 100, 2),
            "tests": z.tests, "prior_tests": prior_tests(z, n), "score": z.score, "base_count": z.base_count,
            "leg_strength": round(z.leg_strength, 2), "formed_at": z.formed_at.isoformat()}


def zone_map(data, symbol: str, category: str, params: ZoneParams | None = None) -> dict | None:
    """All valid zones of one stock on one timeframe, independent of the scan filters: the nearest demand zone
    at/below price and nearest supply zone at/above price, every zone sorted by distance, any actionable setup
    (with entry/stop/target) the category scan found, and chart data."""
    hits, ctx = analyse(data, symbol, category, params)
    if ctx is None:
        return None
    price, a, n = ctx["price"], ctx["atr"], ctx["n"]
    valid = [z for z in ctx["all_zones"] if prior_tests(z, n) <= MAX_PRIOR_TESTS]   # fresh or tested once
    rows = [_zone_row(z, price, a, n, ctx["approach_atr"]) for z in valid]
    rows = [r for r in rows if (r["kind"] == "demand" and r["bottom"] <= price) or (r["kind"] == "supply" and r["top"] >= price)]
    rows.sort(key=lambda r: abs(r["distance_pct"]) if r["status"] != "in_zone" else -1)
    dem = [r for r in rows if r["kind"] == "demand"]
    sup = [r for r in rows if r["kind"] == "supply"]
    return {"tf": ctx["tf"], "price": round(price, 2), "trend": ctx["trend"],
            "demand": dem[0] if dem else None, "supply": sup[0] if sup else None,
            "zones": rows[:8], "setups": hits, "chart": _chart(symbol, ctx, valid)}


def _chart(symbol: str, ctx: dict, zones: list | None = None) -> dict:
    df, off = ctx["df"], ctx["offset"]
    zones = ctx["zones"] if zones is None else zones
    return {
        "symbol": symbol, "tf": ctx["tf"], "price": ctx["price"], "trend": ctx["trend"],
        "candles": [[t.isoformat(), *(round(float(v), 2) for v in (r.open, r.high, r.low, r.close))]
                    for t, r in df.iterrows()],
        "vwap": [None if pd.isna(v) else round(float(v), 2) for v in ctx["vwap"]],
        "zones": [{"kind": z.kind, "pattern": z.pattern, "top": round(z.top, 2), "bottom": round(z.bottom, 2),
                   "start": max(0, z.formed_idx - z.leg_count + 1 - z.base_count - off), "tests": z.tests,
                   "score": z.score} for z in zones],
    }


class Scanner:
    def __init__(self, data, universe: list[str], params: ZoneParams | None = None):
        self.data, self.universe, self.params = data, universe, params
        self.last_errors: dict[str, int] = {}

    def scan(self, category: str) -> dict:
        hits, errors = [], []
        for sym in self.universe:
            try:
                h, _ = analyse(self.data, sym, category, self.params)
                hits.extend(h)
            except Exception as e:  # noqa: BLE001 - one bad symbol must not kill the scan
                log.warning("%s %s: %s", category, sym, e)
                errors.append(f"{sym}: {e}")
        hits.sort(key=lambda x: (STATUS_ORDER[x["status"]], -x["score"]))
        self.last_errors[category] = len(errors)
        res = {"category": category, **{k: CATEGORIES[category][k] for k in ("label", "hint")},
               "updated_at": self.data.now().isoformat(timespec="seconds"),
               "scanned": len(self.universe), "hits": hits, "errors": errors[:20]}
        return res

    def chart(self, symbol: str, category: str) -> dict:
        _, ctx = analyse(self.data, symbol, category, self.params)
        if ctx is None:
            return {"candles": [], "zones": []}
        return _chart(symbol, ctx)

