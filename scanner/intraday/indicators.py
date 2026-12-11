"""Causal indicators (each value uses only data up to that candle: no look-ahead)."""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..zones import atr, session_vwap  # reuse existing implementations

__all__ = ["atr", "session_vwap", "ema", "rsi", "macd", "adx", "supertrend", "day_rvol", "slot_rvol",
           "swings"]


def ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def rsi(s: pd.Series, n: int = 14) -> pd.Series:
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.where(dn != 0, 100.0)


def macd(s: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    line = ema(s, fast) - ema(s, slow)
    sig = ema(line, signal)
    return line, sig, line - sig


def adx(df: pd.DataFrame, n: int = 14):
    h, l, c = df["high"], df["low"], df["close"]
    up, dn = h.diff(), -l.diff()
    plus_dm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr_w = tr.ewm(alpha=1 / n, adjust=False).mean()
    pdi = 100 * plus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr_w
    mdi = 100 * minus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr_w
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean(), pdi, mdi


def supertrend(df: pd.DataFrame, n: int = 10, mult: float = 3.0):
    """Returns (line, direction) with direction +1 bullish / -1 bearish."""
    h, l, c = (df[k].to_numpy(float) for k in ("high", "low", "close"))
    a = atr(df, n).to_numpy()
    hl2 = (h + l) / 2
    upper, lower = hl2 + mult * a, hl2 - mult * a
    fu, fl = upper.copy(), lower.copy()
    d = np.ones(len(c), dtype=int)
    for i in range(1, len(c)):
        fu[i] = upper[i] if (upper[i] < fu[i - 1] or c[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = lower[i] if (lower[i] > fl[i - 1] or c[i - 1] < fl[i - 1]) else fl[i - 1]
        if d[i - 1] == -1 and c[i] > fu[i - 1]:
            d[i] = 1
        elif d[i - 1] == 1 and c[i] < fl[i - 1]:
            d[i] = -1
        else:
            d[i] = d[i - 1]
    line = np.where(d == 1, fl, fu)
    return pd.Series(line, index=df.index), pd.Series(d, index=df.index)


def _day_groups(df: pd.DataFrame):
    return [g for _, g in df.groupby(df.index.normalize())]


def day_rvol(vdf: pd.DataFrame, days: int = 10) -> float | None:
    """Today's cumulative volume vs the average cumulative volume at the same point
    of the session over the previous `days` sessions."""
    if vdf.empty or vdf["volume"].sum() == 0:
        return None
    groups = _day_groups(vdf)
    today, prev = groups[-1], groups[:-1][-days:]
    n = len(today)
    past = [g["volume"].iloc[:n].sum() for g in prev if len(g) >= n]
    if not past or np.mean(past) == 0:
        return None
    return float(today["volume"].sum() / np.mean(past))


def slot_rvol(vdf: pd.DataFrame, ts: pd.Timestamp, days: int = 10) -> float | None:
    """Volume of the candle at `ts` vs the average volume of the same time slot on
    previous days (intraday volume is U-shaped, so compare like with like)."""
    if ts not in vdf.index:
        return None
    v = float(vdf.loc[ts, "volume"])
    same = vdf[(vdf.index.time == ts.time()) & (vdf.index < ts.normalize())]["volume"].iloc[-days:]
    if same.empty or same.mean() == 0:
        return None
    return v / float(same.mean())


def swings(df: pd.DataFrame, left: int = 2, right: int = 2):
    """Confirmed fractal swing highs/lows as lists of (index_position, price).
    A swing is only known `right` candles later, so it never repaints."""
    h, l = df["high"].to_numpy(float), df["low"].to_numpy(float)
    highs, lows = [], []
    for i in range(left, len(df) - right):
        if h[i] == max(h[i - left:i + right + 1]) and h[i] > max(h[i - left:i]):
            highs.append((i, float(h[i])))
        if l[i] == min(l[i - left:i + right + 1]) and l[i] < min(l[i - left:i]):
            lows.append((i, float(l[i])))
    return highs, lows
