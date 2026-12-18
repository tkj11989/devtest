"""Demand & supply zone detection.

A zone is a *base* (max 2 small-bodied candles right where the rally / drop starts; any earlier
small candles are ignored; with no small candle, the last opposite-colour candle) followed by a
*leg-out*: a run of 1-5 consecutive same-colour candles each with body >= 60% of range that shows clear
displacement: at least one explosive candle (range >= 1.2 ATR) or a move >= 1.5 ATR from the first open to the
last close. Tier A = 1-2 true small base candles; tier B = V-turn (last opposite-colour candle as the base). The leg-out must also
break structure: close beyond the previous swing high (demand) / swing low (supply).
Only then is the zone marked.

  leg-out up   -> DEMAND zone   (DBR = drop-base-rally, RBR = rally-base-rally)
  leg-out down -> SUPPLY zone   (RBD = rally-base-drop, DBD = drop-base-drop)

Demand: proximal = highest base body, distal = lowest low of base + leg-out.
Supply: proximal = lowest base body,  distal = highest high of base + leg-out.

After formation we walk forward: each re-entry into the zone is a "test";
a close beyond the distal line invalidates (breaks) the zone. Zones tested
more than `max_tests` times (default 2) are dropped as exhausted. Trades use only
zones that are fresh or tested once before the current visit (see `prior_tests`).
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
    max_base: int = 2               # base = last 1-2 small candles before the leg-out
    max_height_atr: float = 1.8     # skip zones taller than this (too vague)
    max_tests: int = 2              # drop zones price has returned to more than this many times
    min_leg_volume: float = 1.2     # leg-out volume >= 1.2 x avg of prior 20 candles (0 = off)
    max_leg: int = 5                # a run of strong candles may take up to this many candles to break structure
    max_pause: int = 2              # small pause candles allowed inside the rally (they must hold above the base)
    swing_lookback: int = 100       # how far back to look for the previous swing high / low
    swing_strength: int = 2         # swing high = highest of 2 candles each side (confirmed before the base)
    min_displacement_atr: float = 1.5   # a leg-out without an explosive candle must move >= 1.5 ATR (open to close)
    volume_lookback: int = 20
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
    leg_strength: float      # leg-out move / ATR
    leg_volume: float | None = None   # leg-out volume / avg volume (None if no volume data)
    tests: int = 0
    last_test_idx: int = -1
    broken: bool = False
    leg_count: int = 1       # candles in the leg-out
    bos_level: float | None = None   # previous swing high / low the leg-out broke
    tier: str = "A"          # A = 1-2 true small base candles; B = V-turn (last opposite candle used as base)
    displacement: float = 0.0        # leg-out move, open of first to close of last candle, in ATR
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
    vol = df["volume"].to_numpy(float)
    avg_vol = df["volume"].rolling(p.volume_lookback, min_periods=5).mean().shift(1).to_numpy()

    strong = (ratio >= p.leg_body_ratio) & (rng > 0)
    green, red = c > o, c < o
    zones: list[Zone] = []
    rallies: list[Zone] = []                     # every leg-out found (valid or not), to skip pauses inside them
    n = len(df)
    for k in range(p.atr_period, n):             # k = first leg-out candle
        if not strong[k]:
            continue
        bull = bool(green[k])
        if not bull and not red[k]:
            continue
        j = k - 1
        while j >= 0 and is_base[j] and (k - j) <= p.max_base:
            j -= 1
        nb = k - 1 - j
        tier = "A"                              # A: compressed base of 1-2 true small candles
        if nb < 1:                              # no small candle where the rally starts: the last opposite-colour
            if k < 1 or not (red[k - 1] if bull else green[k - 1]):   # candle (red before a rally) is the base
                continue
            nb, j, tier = 1, k - 2, "B"         # B: V-turn, lower quality
        b0, b1 = j + 1, k                       # base = max 2 small candles (or the last red) where the rally starts;
        jj = j                                  # earlier small candles are ignored
        while jj > 0 and is_base[jj]:
            jj -= 1                             # leg-in = last big candle before the quiet area
        if jj < 0 or b0 == k - 1 and not is_base[b0]:
            jj = b0                             # no-base case: the red candle itself is the drop into the zone
        same = green if bull else red
        level = _prev_swing(h, l, b0, b1, bull, p)  # previous swing high (demand) / low (supply)
        # extend the leg over strong candles of the same colour until structure breaks. Small pause candles
        # (body < 60%) may sit inside the rally if they close beyond the base: the zone stays at the rally start
        end, bos, pauses = None, False, 0
        base_edge = h[b0:b1].max() if bull else l[b0:b1].min()
        for e in range(k, min(n, k + p.max_leg)):
            if not (strong[e] and same[e]):
                held = (c[e] > base_edge) if bull else (c[e] < base_edge)
                if e == k or strong[e] or not held or pauses >= p.max_pause:
                    break                       # opposite strong candle, or the rally gave back the base
                pauses += 1
                continue                        # a pause candle cannot be the break itself
            if (c[e] > level) if bull else (c[e] < level):
                end, bos = e, True
                break
        if not bos:
            continue
        legn = end - k + 1
        disp = abs(c[end] - o[k]) / a[k] if a[k] > 0 else 0.0
        if not is_leg[k:end + 1].any() and disp < p.min_displacement_atr:
            continue                            # no clear displacement: needs one explosive candle or >= 1.5 ATR move
        if bull:
            if c[end] <= h[b0:b1].max():
                continue
            prox = np.maximum(o[b0:b1], c[b0:b1]).max()
            dist = min(l[b0:b1].min(), l[k])
            kind, pattern = "demand", ("RBR" if c[jj] > o[jj] else "DBR")
        else:
            if c[end] >= l[b0:b1].min():
                continue
            prox = np.minimum(o[b0:b1], c[b0:b1]).min()
            dist = max(h[b0:b1].max(), h[k])
            kind, pattern = "supply", ("RBD" if c[jj] > o[jj] else "DBD")
        height = abs(prox - dist)
        if height <= 0 or height > p.max_height_atr * a[k]:
            continue
        lv = float(vol[k:end + 1].max() / avg_vol[k]) if avg_vol[k] and avg_vol[k] > 0 else None
        if p.min_leg_volume and lv is not None and lv < p.min_leg_volume:
            continue                            # breakout without volume: not institutional
        move = (h[k:end + 1].max() - l[k:end + 1].min())
        z = Zone(kind, pattern, float(prox), float(dist), df.index[end], end, nb, float(move / a[k]), lv,
                 leg_count=legn, bos_level=float(level), tier=tier, displacement=round(float(disp), 2))
        z.extra = {"base_start": b0, "leg_start": k}
        if any(r.kind == kind and r.extra["base_start"] < b0 <= r.formed_idx for r in rallies):
            continue                            # a pause inside an earlier rally: the zone is where that rally started
        rallies.append(z)
        _walk_forward(z, h, l, c)
        if not z.broken and z.tests <= p.max_tests:   # filter before dedupe so a worn-out
            zones.append(z)                             # zone can't hide a valid older one
    return _dedupe(zones)


def _prev_swing(h, l, b0: int, b1: int, bull: bool, p: ZoneParams) -> float:
    """Most recent confirmed swing high above the base (demand) / swing low below it (supply), before the base.
    If there is none in the lookback, the extreme of the lookback window (the leg must make a new high / low)."""
    w = p.swing_strength
    lo_i = max(0, b0 - p.swing_lookback)
    base_hi, base_lo = h[b0:b1].max(), l[b0:b1].min()
    for i in range(b0 - 1 - w, lo_i + w - 1, -1):          # pivot must be confirmed before the base starts
        if bull:
            if h[i] > base_hi and h[i] == h[i - w:i + w + 1].max():
                return float(h[i])
        elif l[i] < base_lo and l[i] == l[i - w:i + w + 1].min():
            return float(l[i])
    seg = slice(lo_i, b0)
    if b0 - lo_i < 1:
        return float("inf") if bull else float("-inf")
    return float(h[seg].max()) if bull else float(l[seg].min())


def prior_tests(z: Zone, n: int, recent: int = 3) -> int:
    """Tests before the current visit. A touch within the last `recent` candles is the visit being traded
    now, so it does not count against the zone. 0 = fresh, 1 = single (tested once before)."""
    return max(0, z.tests - 1) if z.tests and z.last_test_idx >= n - recent else z.tests


def _walk_forward(z: Zone, h, l, c) -> None:
    inside = False
    for i in range(z.formed_idx + 1, len(c)):
        if z.kind == "demand":                   # a wick through the far edge uses up the zone
            touched = l[i] <= z.proximal
            if l[i] < z.distal:
                z.broken = True
                return
        else:
            touched = h[i] >= z.proximal
            if h[i] > z.distal:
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


def session_vwap(df: pd.DataFrame) -> pd.Series:
    """Intraday VWAP that resets every trading day."""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    day = df.index.normalize()
    pv = (tp * df["volume"]).groupby(day).cumsum()
    v = df["volume"].groupby(day).cumsum()
    return (pv / v.replace(0, np.nan)).ffill()


def rolling_vwap(df: pd.DataFrame, n: int = 20) -> pd.Series:
    """VWAP over the last n candles (used on daily candles for swing trades)."""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    pv = (tp * df["volume"]).rolling(n, min_periods=1).sum()
    v = df["volume"].rolling(n, min_periods=1).sum()
    return (pv / v.replace(0, np.nan)).ffill()


def vwap_relation(z: Zone, price: float, vwap: float | None) -> str | None:
    """'with' = VWAP supports the trade, 'zone' = VWAP inside the zone, 'against', or None."""
    if vwap is None or not np.isfinite(vwap):
        return None
    if z.bottom <= vwap <= z.top:
        return "zone"
    if z.kind == "demand":
        return "with" if price >= vwap else "against"
    return "with" if price <= vwap else "against"


def absorption(df: pd.DataFrame, z: Zone, a: float, bars: int = 3, lookback: int = 20) -> bool:
    """Heavy volume (>= 2x avg) on a small candle (<= 0.7 ATR) inside the zone in the last
    few candles: big orders soaking up the opposite side."""
    if len(df) < lookback + bars or df["volume"].iloc[-lookback:].sum() == 0:
        return False
    avg = df["volume"].iloc[-(lookback + bars):-bars].mean()
    for _, r in df.iloc[-bars:].iterrows():
        inside = r["low"] <= z.top and r["high"] >= z.bottom
        if inside and avg > 0 and r["volume"] >= 2 * avg and (r["high"] - r["low"]) <= 0.7 * a:
            return True
    return False


def score_zone(z: Zone, htf_trend: str, vwap_rel: str | None = None, prior: int | None = None) -> float:
    s = min(z.leg_strength, 3.0) / 3.0 * 20                       # explosiveness      (20)
    s += {0: 20, 1: 10}.get(z.tests if prior is None else prior, 0)   # freshness      (20)
    s += {1: 10, 2: 8}.get(z.base_count, 0)                       # time at level      (10)
    s += 5 if z.pattern in ("DBR", "RBD") else 3                  # reversal pattern   (5)
    aligned = (z.kind == "demand" and htf_trend == "up") or (z.kind == "supply" and htf_trend == "down")
    against = (z.kind == "demand" and htf_trend == "down") or (z.kind == "supply" and htf_trend == "up")
    s += 15 if aligned else 0 if against else 7                   # HTF trend          (15)
    s += 7 if z.leg_volume is None else min(z.leg_volume, 3.0) / 3.0 * 15   # leg-out volume (15)
    s += {"with": 15, "zone": 15, "against": 0}.get(vwap_rel, 7)  # VWAP               (15)
    return round(s, 1)
