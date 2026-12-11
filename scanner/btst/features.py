"""Causal daily features for BTST. Every column at row t uses only rows <= t, so the same
frame serves live evaluation (last row = today's candle so far) and the backtest
(row t = the day of entry). Weekly / monthly values come from *completed* periods only."""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..intraday.indicators import adx, atr, ema, macd, rsi, supertrend


def _prev_period(df: pd.DataFrame, freq: str, prefix: str) -> pd.DataFrame:
    """High/low/close of the previous completed week ('W-FRI') or month ('M'), mapped onto each day."""
    key = df.index.tz_localize(None).to_period(freq) if df.index.tz is not None else df.index.to_period(freq)
    g = df.groupby(key).agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
    prev = g.shift(1)
    out = prev.reindex(key)
    out.index = df.index
    return out.add_prefix(prefix)


def weekly_trend(df: pd.DataFrame) -> pd.Series:
    """+1 / -1 / 0 from completed weeks only: last weekly close vs weekly EMA10 and EMA10 slope."""
    key = df.index.tz_localize(None).to_period("W-FRI") if df.index.tz is not None else df.index.to_period("W-FRI")
    wc = df.groupby(key)["close"].last()
    we = ema(wc, 10)
    t = np.sign((wc > we).astype(int) * 2 - 1 + np.sign(we.diff()).fillna(0))
    prev = t.shift(1)               # the current week is still forming
    out = prev.reindex(key)
    out.index = df.index
    return out


def compute(daily: pd.DataFrame) -> pd.DataFrame:
    d = daily[["open", "high", "low", "close", "volume"]].astype(float).copy()
    c, h, l, o, v = d["close"], d["high"], d["low"], d["open"], d["volume"]
    d["ema20"], d["ema50"], d["ema200"] = ema(c, 20), ema(c, 50), ema(c, 200)
    d["rsi"] = rsi(c, 14)
    d["macd"], d["macd_signal"], d["macd_hist"] = macd(c)
    d["adx"], d["pdi"], d["mdi"] = adx(d, 14)
    d["st_line"], d["st_dir"] = supertrend(d, 10, 3.0)
    d["atr"] = atr(d, 14)
    d["atr_prev"] = d["atr"].shift(1)
    mid = c.rolling(20).mean()
    sd = c.rolling(20).std(ddof=0)
    d["bb_mid"], d["bb_up"], d["bb_low"] = mid, mid + 2 * sd, mid - 2 * sd
    d["bb_width"] = (4 * sd / mid)
    d["bb_squeeze"] = d["bb_width"].shift(1) <= d["bb_width"].shift(1).rolling(120, min_periods=60).quantile(0.2)
    d["vol_ma20"] = v.rolling(20).mean().shift(1)                  # average of the 20 sessions before today
    d["rvol"] = v / d["vol_ma20"]
    d["turnover_cr20"] = (c * v).rolling(20).mean().shift(1) / 1e7
    d["prev_close"] = c.shift(1)
    d["chg_pct"] = (c / d["prev_close"] - 1) * 100
    d["gap_pct"] = (o / d["prev_close"] - 1) * 100
    rng = (h - l).replace(0, np.nan)
    d["range_atr"] = (h - l) / d["atr_prev"]
    d["body"] = (c - o).abs()
    d["close_pos"] = ((c - l) / rng).fillna(0.5)
    d["upper_wick"] = ((h - np.maximum(o, c)) / rng).fillna(0)
    d["lower_wick"] = ((np.minimum(o, c) - l) / rng).fillna(0)
    d["hh20"] = h.rolling(20).max().shift(1)                       # prior 20-session high (resistance)
    d["ll20"] = l.rolling(20).min().shift(1)
    d["hh52w"] = h.rolling(250, min_periods=120).max().shift(1)
    d["ret5"] = (c / c.shift(5) - 1) * 100
    d["ret20"] = (c / c.shift(20) - 1) * 100
    down_gap = (-d["gap_pct"]).clip(lower=0)
    d["gap_down_p95"] = down_gap.shift(1).rolling(120, min_periods=40).quantile(0.95)   # % adverse overnight gap
    d["up_vol5"] = v.where(c > d["prev_close"]).rolling(5, min_periods=1).mean()
    d["down_vol5"] = v.where(c < d["prev_close"]).rolling(5, min_periods=1).mean()
    d = d.join(_prev_period(d[["high", "low", "close"]], "W-FRI", "pw_"))
    d = d.join(_prev_period(d[["high", "low", "close"]], "M", "pm_"))
    d["wk_trend"] = weekly_trend(d)
    return d
