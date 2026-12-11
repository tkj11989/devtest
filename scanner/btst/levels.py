"""Daily support / resistance map for BTST: PDH/PDL/PDC, today's H/L, previous week & month,
52-week high, confirmed swing levels, daily supply/demand zones, pivots and Fibonacci."""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..zones import detect_zones


def compute(f: pd.DataFrame, t: int, st: dict, with_zones: bool = True) -> list[dict]:
    r, p = f.iloc[t], f.iloc[t - 1]
    a = float(r.atr)
    lv = []

    def add(name, price, strong):
        if price is not None and np.isfinite(price):
            lv.append({"name": name, "price": round(float(price), 2), "strong": bool(strong)})

    add("PDH", p.high, True); add("PDL", p.low, True); add("PDC", p.close, False)
    add("Day high", r.high, False); add("Day low", r.low, False)
    add("Prev week high", r.pw_high, True); add("Prev week low", r.pw_low, True)
    add("Prev month high", r.pm_high, True); add("Prev month low", r.pm_low, True)
    add("52-week high", r.hh52w, True)
    for _, price in st["all_highs"][-6:]:
        if abs(price - r.close) <= 5 * a:
            add("Daily swing high", price, True)
    for _, price in st["all_lows"][-6:]:
        if abs(price - r.close) <= 5 * a:
            add("Daily swing low", price, True)
    piv = (p.high + p.low + p.close) / 3
    add("Pivot", piv, False); add("R1", 2 * piv - p.low, False); add("S1", 2 * piv - p.high, False)
    add("R2", piv + (p.high - p.low), False); add("S2", piv - (p.high - p.low), False)
    # Fibonacci retracements of the last 60-session swing
    sub = f.iloc[max(0, t - 60):t + 1]
    hi_i, lo_i = int(sub.high.values.argmax()), int(sub.low.values.argmin())
    hi, lo = float(sub.high.max()), float(sub.low.min())
    if lo_i < hi_i and hi - lo > 3 * a:
        for k in (0.382, 0.5, 0.618):
            add(f"Fib {k:.3f}", hi - k * (hi - lo), False)
    if with_zones:
        for z in detect_zones(f.iloc[max(0, t - 250):t + 1][["open", "high", "low", "close", "volume"]]):
            if z.kind == "supply" and z.bottom > r.close:
                add(f"Daily supply zone {z.bottom:.0f}-{z.top:.0f}", z.bottom, True)
            elif z.kind == "demand" and z.top < r.close:
                add(f"Daily demand zone {z.bottom:.0f}-{z.top:.0f}", z.top, True)
    return sorted(lv, key=lambda x: -x["price"])


def above(levels, price, gap, strong_only=True):
    c = [x for x in levels if x["price"] > price + gap and (x["strong"] or not strong_only)]
    return sorted(c, key=lambda x: x["price"])
