"""Support / resistance levels for intraday validation."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from ..zones import ZoneParams, detect_zones
from .indicators import atr, swings


@dataclass
class Level:
    name: str
    price: float
    strong: bool        # strong levels block entries / cap targets; minor ones only warn

    def to_dict(self):
        return {"name": self.name, "price": round(self.price, 2), "strong": self.strong}


def compute_levels(today: pd.DataFrame, hist15: pd.DataFrame, daily: pd.DataFrame) -> dict:
    """today: today's completed 15-min candles; hist15: all completed 15-min candles;
    daily: completed daily candles (yesterday is the last row)."""
    out: dict = {"levels": [], "info": {}}
    L = out["levels"]
    info = out["info"]
    if len(daily) >= 2:
        y = daily.iloc[-1]
        pdh, pdl, pdc = float(y["high"]), float(y["low"]), float(y["close"])
        info.update(pdh=pdh, pdl=pdl, pdc=pdc)
        L += [Level("PDH", pdh, True), Level("PDL", pdl, True), Level("PDC", pdc, False)]
        p = (pdh + pdl + pdc) / 3
        piv = {"Pivot": p, "R1": 2 * p - pdl, "S1": 2 * p - pdh, "R2": p + (pdh - pdl), "S2": p - (pdh - pdl)}
        info["pivots"] = {k: round(v, 2) for k, v in piv.items()}
        L += [Level(k, v, False) for k, v in piv.items()]
        # previous week high/low (the last complete week before today's week)
        naive = daily.index.tz_localize(None)
        ref_ts = (today.index[-1] if len(today) else daily.index[-1]).tz_localize(None)
        prev_wk_rows = daily[naive.to_period("W-FRI") == (ref_ts.to_period("W-FRI") - 1)]
        if len(prev_wk_rows):
            info.update(pwh=float(prev_wk_rows["high"].max()), pwl=float(prev_wk_rows["low"].min()))
            L += [Level("Prev week high", info["pwh"], True), Level("Prev week low", info["pwl"], True)]
        # daily swing highs / lows over the last ~60 sessions
        d60 = daily.iloc[-60:]
        sh, sl = swings(d60, 3, 3)
        datr = float(atr(daily).iloc[-1]) if len(daily) > 15 else None
        info["daily_atr"] = datr
        ref = float(today["close"].iloc[-1]) if len(today) else pdc
        for _, v in sh[-4:]:
            if datr is None or abs(v - ref) <= 4 * datr:
                L.append(Level("Daily swing high", v, True))
        for _, v in sl[-4:]:
            if datr is None or abs(v - ref) <= 4 * datr:
                L.append(Level("Daily swing low", v, True))
        for z in detect_zones(daily, ZoneParams()):
            if datr is None or abs(z.proximal - ref) <= 4 * datr:
                L.append(Level(f"Daily {z.kind} zone", z.proximal, True))
    if len(today):
        info["or_high"] = float(today["high"].iloc[0])
        info["or_low"] = float(today["low"].iloc[0])
        L += [Level("Opening range high", info["or_high"], True), Level("Opening range low", info["or_low"], True)]
        info["day_high"], info["day_low"] = float(today["high"].max()), float(today["low"].min())
        # today's extremes only count once they are established (made > 3 candles ago)
        hi_pos, lo_pos = int(today["high"].values.argmax()), int(today["low"].values.argmin())
        if len(today) - 1 - hi_pos > 3:
            L.append(Level("Day high", info["day_high"], True))
        if len(today) - 1 - lo_pos > 3:
            L.append(Level("Day low", info["day_low"], True))
    for z in detect_zones(hist15.iloc[-400:], ZoneParams()) if len(hist15) > 30 else []:
        L.append(Level(f"15m {z.kind} zone", z.proximal, False))
    return out


def nearest(levels: list[Level], price: float, side: str, strong_only: bool = True, min_gap: float = 0.0):
    """Nearest level above (side='above') or below price, ignoring levels closer than min_gap."""
    cands = [lv for lv in levels if (lv.strong or not strong_only)]
    if side == "above":
        cands = [lv for lv in cands if lv.price > price + min_gap]
        return min(cands, key=lambda lv: lv.price) if cands else None
    cands = [lv for lv in cands if lv.price < price - min_gap]
    return max(cands, key=lambda lv: lv.price) if cands else None
