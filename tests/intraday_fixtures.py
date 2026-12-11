"""Deterministic synthetic market data for the intraday validation engine tests."""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd

from scanner.data import IST
from scanner.intraday.engine import Instrument

SLOTS = pd.date_range("2000-01-01 09:15", periods=25, freq="15min").time
BASE_VOL = 100_000.0


def _bars(day, start_px, moves, vols=None, wick=0.0006):
    rows, px = [], start_px
    for k, m in enumerate(moves):
        o = px
        c = o * (1 + m)
        w = o * wick
        rows.append((datetime.combine(day, SLOTS[k]).replace(tzinfo=IST), o, max(o, c) + w, min(o, c) - w, c,
                     (vols[k] if vols else BASE_VOL)))
        px = c
    return rows, px


def bullish_breakout(days: int = 30, today=pd.Timestamp("2026-12-09").date(), prev_wick: float = 0.003):
    """Steady uptrend, gap-up open, 2-bar pullback, then an opening-range breakout on 3x
    volume confirmed by a second strong close. Returns (df15, now)."""
    rows, px = [], 1000.0
    prev = pd.bdate_range(end=pd.Timestamp(today) - pd.Timedelta(days=1), periods=days).date
    cycle = [0.0016, 0.0016, 0.0016, -0.0013, -0.0013]
    for d in prev:
        r, px = _bars(d, px, (cycle * 5)[:25], wick=prev_wick)
        rows += r
    px *= 1.004                                           # gap up above yesterday's high
    moves = [0.0030, -0.0012, -0.0010, 0.0015, 0.0040, 0.0035]   # OR, pullback x2, up, breakout, follow-through
    vols = [BASE_VOL, BASE_VOL, BASE_VOL, BASE_VOL, 3 * BASE_VOL, 2 * BASE_VOL]
    r, px = _bars(today, px, moves, vols)
    rows += r
    df = pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "volume"]).set_index("time")
    now = df.index[-1] + pd.Timedelta(minutes=17)        # 2 min after the last candle closed
    return df, now.to_pydatetime()


def mirror(df: pd.DataFrame, base: float = 2000.0) -> pd.DataFrame:
    """Reflect prices (p -> 2*base - p...) as a ratio so a bullish set-up becomes bearish."""
    out = df.copy()
    out["open"], out["close"] = base ** 2 / df["open"], base ** 2 / df["close"]
    out["high"], out["low"] = base ** 2 / df["low"], base ** 2 / df["high"]
    return out


def daily_from(df15: pd.DataFrame) -> pd.DataFrame:
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return df15.groupby(df15.index.normalize()).agg(agg)


def instrument(df15: pd.DataFrame, now, symbol="NSE:TEST", **kw) -> Instrument:
    d_raw = daily_from(df15)
    d = d_raw[d_raw.index.date < now.date()]
    kw.setdefault("events", {"status": "PASS", "detail": "none"})
    return Instrument(symbol, df15, df15, d, d_raw, **kw)


def market(score=60.0, vix=14.0):
    from scanner.intraday.market import label_for
    return {"available": True, "score": score, "label": label_for(score), "vix": vix, "unavailable": [],
            "components": {}}
