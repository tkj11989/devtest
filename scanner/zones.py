"""Demand & supply zone detection.

A zone is a *base* (1-3 small-bodied candles where price paused) followed by an
*explosive leg-out* (big-bodied candle, range >= k*ATR) that breaks out of the base.

  leg-out up   -> DEMAND zone   (DBR = drop-base-rally, RBR = rally-base-rally)
  leg-out down -> SUPPLY zone   (RBD = rally-base-drop, DBD = drop-base-drop)

Demand: proximal = highest base body, distal = lowest low of base + leg-out.
Supply: proximal = lowest base body,  distal = highest high of base + leg-out.

After formation we walk forward: each re-entry into the zone is a "test";
a close beyond the distal line invalidates (breaks) the zone. Zones tested
more than `max_tests` times (default 2) are dropped as exhausted.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd


@dataclass
class ZoneParams:
    base_body_ratio: float = 0.5    # base candle: body <= 50% of its range
    leg_body_ratio: float = 0.6     # leg candle: body >= 60% of range
    leg_atr_mult: float = 1.2       # leg candle: range >= 1.2 x ATR
    max_base: int = 3               # max base candles; longer consolidations are rejected
    max_height_atr: float = 1.8     # skip zones taller than this (too vague)
    max_tests: int = 2              # drop zones price has returned to more than this many times
    atr_period: int = 14


@dataclass
class Zone:
    kind: str                # "demand" | "supply"
    pattern: str             # DBR | RBR | RBD | DBD
    proximal: float
    distal: float
    formed_at: pd.Timestamp  # time of leg-out candle
    formed_idx: int
    base_count: int
    leg_strength: float      # leg-out range / ATR
    tests: int = 0
    last_test_idx: int = -1
    broken: bool = False
    score: float = 0.0
    extra: dict = field(default_factory=dict)

    @property
    def top(self) -> float:
        return max(self.proximal, self.distal)

    @property
    def bottom(self) -> float:
        return min(self.proximal, self.distal)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["formed_at"] = self.formed_at.isoformat()
        return d


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift()
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def detect_zones(df: pd.DataFrame, p: ZoneParams | None = None) -> list[Zone]:
    """Return all zones that are still valid (not broken) at the last bar."""
    p = p or ZoneParams()
    if len(df) < p.atr_period + 5:
        return []
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    a = atr(df, p.atr_period).to_numpy()
    rng = h - l
    body = np.abs(c - o)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(rng > 0, body / rng, 0)
    is_base = (ratio <= p.base_body_ratio) & (rng > 0)
    is_leg = (ratio >= p.leg_body_ratio) & (rng >= p.leg_atr_mult * a)

    zones: list[Zone] = []
    n = len(df)
    for k in range(p.atr_period, n):
        if not is_leg[k]:
            continue
        j = k - 1
        while j >= 0 and is_base[j] and (k - j) <= p.max_base:
            j -= 1
        nb = k - 1 - j
        if nb < 1 or j < 0 or is_base[j]:   # no base, or base longer than max_base
            continue
        b0, b1 = j + 1, k                       # base = [b0, b1)
        bull = c[k] > o[k]
        leg_in_up = c[j] > o[j]
        if bull:
            if c[k] <= h[b0:b1].max():          # must break out of the base
                continue
            prox = np.maximum(o[b0:b1], c[b0:b1]).max()
            dist = min(l[b0:b1].min(), l[k])
            kind, pattern = "demand", ("RBR" if leg_in_up else "DBR")
        else:
            if c[k] >= l[b0:b1].min():
                continue
            prox = np.minimum(o[b0:b1], c[b0:b1]).min()
            dist = max(h[b0:b1].max(), h[k])
            kind, pattern = "supply", ("RBD" if leg_in_up else "DBD")
        height = abs(prox - dist)
        if height <= 0 or height > p.max_height_atr * a[k]:
            continue
        z = Zone(kind, pattern, float(prox), float(dist), df.index[k], k, nb, float(rng[k] / a[k]))
        _walk_forward(z, h, l, c)
        if not z.broken and z.tests <= p.max_tests:   # filter before dedupe so a worn-out
            zones.append(z)                             # zone can't hide a valid older one
    return _dedupe(zones)


def _walk_forward(z: Zone, h, l, c) -> None:
    inside = False
    for i in range(z.formed_idx + 1, len(c)):
        if z.kind == "demand":
            touched = l[i] <= z.proximal
            if c[i] < z.distal:
                z.broken = True
                return
        else:
            touched = h[i] >= z.proximal
            if c[i] > z.distal:
                z.broken = True
                return
        if touched and not inside:
            z.tests += 1
            z.last_test_idx = i
        elif touched:
            z.last_test_idx = i
        inside = touched


def _dedupe(zones: list[Zone]) -> list[Zone]:
    """For overlapping zones of the same kind keep the most recent one."""
    kept: list[Zone] = []
    for z in sorted(zones, key=lambda z: z.formed_idx, reverse=True):
        if any(k.kind == z.kind and z.bottom <= k.top and k.bottom <= z.top for k in kept):
            continue
        kept.append(z)
    return sorted(kept, key=lambda z: z.formed_idx)


def trend(df: pd.DataFrame, span: int = 20) -> str:
    """'up' | 'down' | 'neutral' from close vs EMA and EMA slope."""
    if len(df) < span + 5:
        return "neutral"
    e = df["close"].ewm(span=span, adjust=False).mean()
    last, slope = df["close"].iloc[-1], e.iloc[-1] - e.iloc[-6]
    if last > e.iloc[-1] and slope > 0:
        return "up"
    if last < e.iloc[-1] and slope < 0:
        return "down"
    return "neutral"


def score_zone(z: Zone, htf_trend: str) -> float:
    s = min(z.leg_strength, 3.0) / 3.0 * 30                       # explosiveness  (30)
    s += {0: 25, 1: 12}.get(z.tests, 0)                           # freshness      (25)
    s += {1: 15, 2: 12}.get(z.base_count, 8)                      # less time at level = stronger (15)
    s += 10 if z.pattern in ("DBR", "RBD") else 7                 # reversal > continuation (10)
    aligned = (z.kind == "demand" and htf_trend == "up") or (z.kind == "supply" and htf_trend == "down")
    against = (z.kind == "demand" and htf_trend == "down") or (z.kind == "supply" and htf_trend == "up")
    s += 20 if aligned else 0 if against else 10                  # trend alignment (20)
    return round(s, 1)
