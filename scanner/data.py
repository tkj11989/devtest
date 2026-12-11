"""Candle providers: live (Fyers/Zerodha via algo.brokers) with caching + throttling,
and a deterministic synthetic provider for demo mode."""
from __future__ import annotations

import hashlib
import threading
import time
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from algo.models import IST, now_ist

TTL_MIN = {15: 5, 60: 15, "D": 60}            # cache lifetime (minutes) per timeframe
SPAN_DAYS = {15: 20, 60: 70, "D": 420}         # history to fetch per timeframe
CHUNK_DAYS = {15: 90, 60: 90, "D": 360}        # Fyers: <=100 days intraday, <=366 daily per call


class LiveData:
    def __init__(self, broker, min_interval: float = 0.35):
        self.b = broker
        self.min_interval = min_interval        # ~3 req/s, within Fyers' 10/s & 200/min limits
        self._last_call = 0.0
        self._lock = threading.Lock()
        self._cache: dict[tuple, tuple[float, pd.DataFrame]] = {}

    def now(self) -> datetime:
        return now_ist()

    def _throttled(self, fn, *a):
        with self._lock:
            wait = self.min_interval - (time.monotonic() - self._last_call)
            if wait > 0:
                time.sleep(wait)
            try:
                return fn(*a)
            finally:
                self._last_call = time.monotonic()

    def candles(self, symbol: str, tf) -> pd.DataFrame:
        key = (symbol, tf)
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < TTL_MIN[tf] * 60:
            return hit[1]
        end = self.now()
        start = end - timedelta(days=SPAN_DAYS[tf])
        parts, cur = [], start
        while cur <= end:
            nxt = min(cur + timedelta(days=CHUNK_DAYS[tf]), end)
            parts.append(self._throttled(self.b.history, symbol, cur, nxt, tf))
            cur = nxt + timedelta(days=1)
        parts = [p for p in parts if not p.empty]
        df = pd.concat(parts) if parts else pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
        df = df[~df.index.duplicated(keep="last")].sort_index()
        self._cache[key] = (time.time(), df)
        return df


class DemoData:
    """Synthetic but realistic-looking NSE candles (volatility regimes + impulse moves),
    deterministic per symbol. 15m bars are generated and resampled so all timeframes agree."""

    def __init__(self, days: int = 420, end: datetime | None = None):
        self.days = days
        self.end = end or datetime(2026, 12, 11, 15, 30, tzinfo=IST)
        self._cache: dict[str, pd.DataFrame] = {}

    def now(self) -> datetime:
        return self.end

    def _base(self, symbol: str) -> pd.DataFrame:
        if symbol in self._cache:
            return self._cache[symbol]
        seed = int(hashlib.md5(symbol.encode()).hexdigest()[:8], 16)
        rng = np.random.default_rng(seed)
        days = pd.bdate_range(end=self.end.date(), periods=self.days)
        idx = pd.DatetimeIndex(np.concatenate([
            pd.date_range(f"{d.date()} 09:15", periods=25, freq="15min").values for d in days
        ])).tz_localize(IST)
        n = len(idx)
        regime = np.repeat(rng.choice([0.6, 1.0, 1.8], size=n // 40 + 1, p=[.4, .4, .2]), 40)[:n]
        rets = rng.standard_t(4, n) * 0.0022 * regime
        impulses = rng.random(n) < 0.004
        rets[impulses] += rng.choice([-1, 1], impulses.sum()) * rng.uniform(0.012, 0.03, impulses.sum())
        drift = rng.normal(0, 0.00005)
        close = (200 + seed % 3000) * np.exp(np.cumsum(rets + drift))
        open_ = np.r_[close[0], close[:-1]]
        wick = np.abs(rng.normal(0, 0.0015, (2, n))) * close
        df = pd.DataFrame({
            "open": open_, "close": close,
            "high": np.maximum(open_, close) + wick[0], "low": np.minimum(open_, close) - wick[1],
            "volume": (rng.lognormal(10, 0.5, n) * (1 + 6 * np.abs(rets) / 0.01)).round(),
        }, index=idx)
        self._cache[symbol] = df
        return df

    def candles(self, symbol: str, tf) -> pd.DataFrame:
        df = self._base(symbol)
        if tf == 15:
            return df.iloc[-SPAN_DAYS[15] * 25:]
        agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
        if tf == 60:
            out = df.iloc[-SPAN_DAYS[60] * 25:].resample("60min", offset="15min").agg(agg)
        else:
            out = df.groupby(df.index.normalize()).agg(agg)
        return out.dropna()


def completed(df: pd.DataFrame, tf, now: datetime) -> pd.DataFrame:
    """Drop the still-forming candle (zones must be built from closed candles)."""
    if df.empty:
        return df
    last = df.index[-1]
    if tf == "D":
        done = now.date() > last.date() or now.time() >= datetime.strptime("15:30", "%H:%M").time()
    else:
        done = last + timedelta(minutes=tf) <= now
    return df if done else df.iloc[:-1]


def weekly(daily: pd.DataFrame) -> pd.DataFrame:
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return daily.resample("W-FRI").agg(agg).dropna()
