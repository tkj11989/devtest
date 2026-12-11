"""Category scans: Intraday (15m zones), BTST (60m zones + strong close), Weekly (daily zones)."""
from __future__ import annotations

import logging

import pandas as pd

from .data import completed, weekly
from .zones import Zone, ZoneParams, atr, detect_zones, score_zone, trend

log = logging.getLogger("scanner")

CATEGORIES = {
    "intraday": {"label": "Intraday", "tf": 15, "htf": "D", "sides": ("demand", "supply"),
                 "approach_atr": 1.0, "hint": "15-min zones, daily trend filter"},
    "btst": {"label": "BTST", "tf": 60, "htf": "D", "sides": ("demand",), "approach_atr": 0.6,
             "min_close_pos": 0.6, "hint": "60-min demand zones + strong close. Check after 2:45 PM"},
    "weekly": {"label": "Weekly", "tf": "D", "htf": "W", "sides": ("demand", "supply"),
               "approach_atr": 1.0, "hint": "Daily zones, weekly trend filter (swing 1-2 weeks)"},
}
STATUS_ORDER = {"in_zone": 0, "bouncing": 1, "approaching": 2}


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
    zones = detect_zones(df, params)
    for z in zones:
        z.score = score_zone(z, htf_trend)
    day = _day_stats(daily_raw)

    best: dict[str, dict] = {}
    for z in zones:
        if z.kind not in cfg["sides"]:
            continue
        st = _status(z, price, a, len(df), cfg["approach_atr"])
        if not st:
            continue
        badges = []
        if cfg.get("min_close_pos") is not None:
            if day["close_pos"] < cfg["min_close_pos"]:
                continue
            badges.append("Strong close")
        if day["vol_ratio"] >= 1.5:
            badges.append(f"Volume {day['vol_ratio']:.1f}x")
        if z.tests == 0:
            badges.append("Fresh")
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
        risk = abs(entry - stop)
        if target is None and risk > 0:      # no opposite zone: recent swing extreme, else 2R
            recent = df.iloc[-60:]
            if z.kind == "demand":
                swing = float(recent["high"].max())
                target = swing if swing > entry + risk else entry + 2 * risk
            else:
                swing = float(recent["low"].min())
                target = swing if swing < entry - risk else entry - 2 * risk
        rr = round(abs(target - entry) / risk, 2) if target and risk > 0 else None

        hit = {
            "symbol": symbol, "ticker": symbol.split(":", 1)[1], "price": round(price, 2),
            **day, "kind": z.kind, "status": st, "pattern": z.pattern,
            "zone_top": round(z.top, 2), "zone_bottom": round(z.bottom, 2),
            "distance_pct": round((price - z.proximal) / price * 100, 2),
            "tests": z.tests, "base_count": z.base_count, "leg_strength": round(z.leg_strength, 2),
            "score": z.score, "trend": htf_trend, "formed_at": z.formed_at.isoformat(),
            "entry": round(entry, 2), "stop": round(stop, 2),
            "target": round(target, 2) if target else None, "rr": rr, "badges": badges,
        }
        prev = best.get(z.kind)        # one zone per side per stock: the nearest / best status
        if prev is None or (STATUS_ORDER[st], -z.score) < (STATUS_ORDER[prev["status"]], -prev["score"]):
            best[z.kind] = hit

    ctx = {"df": df.iloc[-150:], "zones": [z for z in zones if z.formed_idx >= len(df) - 400],
           "price": price, "trend": htf_trend, "tf": tf, "offset": max(0, len(df) - 150)}
    return list(best.values()), ctx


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
        df, off = ctx["df"], ctx["offset"]
        return {
            "symbol": symbol, "tf": ctx["tf"], "price": ctx["price"], "trend": ctx["trend"],
            "candles": [[t.isoformat(), *(round(float(v), 2) for v in (r.open, r.high, r.low, r.close))]
                        for t, r in df.iterrows()],
            "zones": [{"kind": z.kind, "pattern": z.pattern, "top": round(z.top, 2), "bottom": round(z.bottom, 2),
                       "start": max(0, z.formed_idx - z.base_count - off), "tests": z.tests,
                       "score": z.score} for z in ctx["zones"]],
        }

