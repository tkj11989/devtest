"""Candle providers: Yahoo Finance (free, no API key) and a synthetic demo provider."""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
SPAN_DAYS = {15: 20, 30: 20, 60: 70, "D": 420, "M": 420}         # history used by the demo provider


def now_ist() -> datetime:
    return datetime.now(IST)


class YahooData:
    """Free, keyless data from Yahoo Finance via the open-source `yfinance` library.
    Downloads every symbol in one batch request per timeframe."""

    INTERVAL = {15: "15m", 30: "30m", 60: "60m", "D": "1d", "M": "1mo"}
    PERIOD = {15: "1mo", 30: "1mo", 60: "3mo", "D": "5y", "M": "max"}      # Yahoo caps 15m history at 60 days; 5y daily = ~260 weekly candles

    def __init__(self, universe: list[str], download=None):
        self.universe = universe
        self._download = download                    # injectable for tests
        self._cache: dict[tuple, pd.DataFrame] = {}
        self._loaded: set = set()

    def now(self) -> datetime:
        return now_ist()

    @staticmethod
    def to_yahoo(symbol: str) -> str:
        if symbol.startswith("YF:"):              # raw Yahoo ticker, e.g. YF:^NSEI
            return symbol[3:]
        exch, s = symbol.split(":", 1) if ":" in symbol else ("NSE", symbol)
        return f"{s}.{'BO' if exch == 'BSE' else 'NS'}"

    def _fetch(self, tf) -> None:
        dl = self._download
        if dl is None:
            import yfinance as yf
            dl = yf.download
        ymap = {self.to_yahoo(s): s for s in self.universe}
        raw = dl(tickers=list(ymap), period=self.PERIOD[tf], interval=self.INTERVAL[tf],
                 group_by="ticker", auto_adjust=False, progress=False, threads=True)
        for ysym, sym in ymap.items():
            try:
                sub = raw[ysym] if isinstance(raw.columns, pd.MultiIndex) else raw
            except KeyError:
                continue
            self._cache[(sym, tf)] = _clean(sub, tf)
        self._loaded.add(tf)

    def candles(self, symbol: str, tf) -> pd.DataFrame:
        if tf == "W":                                # weekly candles built from the daily history (Mon-Fri)
            return weekly(self.candles(symbol, "D"))
        if tf == 30:                                 # Yahoo's 30m bars start at 09:00 / 09:30 (clock half-hours);
            if (symbol, 30) not in self._cache:      # NSE charts use 09:15, 09:45, ... so build them from 15m
                try:
                    self._cache[(symbol, 30)] = resample_intraday(self.candles(symbol, 15), 30)
                except LookupError:
                    self._cache[(symbol, 30)] = pd.DataFrame()
            df = self._cache[(symbol, 30)]
            if df.empty:
                raise LookupError("no 30 data from Yahoo (check the symbol)")
            return df
        if tf not in self._loaded:
            self._fetch(tf)
        df = self._cache.get((symbol, tf))
        if df is None or df.empty:
            raise LookupError(f"no {tf} data from Yahoo (check the symbol)")
        return df


def _clean(sub: pd.DataFrame, tf) -> pd.DataFrame:
    df = sub.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna(
        subset=["open", "high", "low", "close"]).astype(float)
    idx = pd.DatetimeIndex(df.index)
    idx = idx.tz_localize(IST) if idx.tz is None else idx.tz_convert(IST)
    df.index = idx
    if tf == "M":                                    # one bar per month, dated the 1st (drop stray mid-month rows)
        df.index = df.index.normalize()
        df = monthly(df)
    elif tf != "D":
        # keep only bars on the NSE grid (09:15 + k*tf); Yahoo sometimes adds a stray "live" row
        mins = idx.hour * 60 + idx.minute - (9 * 60 + 15)
        df = df[(mins >= 0) & (mins % tf == 0)]
    else:
        df.index = df.index.normalize()
    return df[~df.index.duplicated(keep="last")].sort_index()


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

    def _monthly(self, symbol: str, df: pd.DataFrame) -> pd.DataFrame:
        """15 years of synthetic monthly candles (the 15-min base is too short), joined to the real recent months."""
        recent = monthly(df)
        seed = int(hashlib.md5((symbol + "M").encode()).hexdigest()[:8], 16)
        rng = np.random.default_rng(seed)
        n = 180 - len(recent)
        if n <= 0:
            return recent
        rets = rng.standard_t(4, n) * 0.06 + rng.normal(0.008, 0.002)
        impulses = rng.random(n) < 0.08
        rets[impulses] += rng.choice([-1, 1], impulses.sum()) * rng.uniform(0.12, 0.25, impulses.sum())
        close = recent["open"].iloc[0] / np.exp(np.cumsum(rets[::-1]))[::-1] * np.exp(rets)   # ends at the first real open
        open_ = np.r_[close[0] / np.exp(rets[0]), close[:-1]]
        wick = np.abs(rng.normal(0, 0.025, (2, n))) * close
        start = recent.index[0].tz_localize(None).to_period("M") - n
        idx = pd.period_range(start, periods=n, freq="M").to_timestamp().tz_localize(IST)
        old = pd.DataFrame({"open": open_, "close": close, "high": np.maximum(open_, close) + wick[0],
                            "low": np.minimum(open_, close) - wick[1],
                            "volume": (rng.lognormal(16, 0.4, n) * (1 + 4 * np.abs(rets))).round()}, index=idx)
        return pd.concat([old, recent])

    def candles(self, symbol: str, tf) -> pd.DataFrame:
        if tf == "W":
            return weekly(self.candles(symbol, "D"))
        df = self._base(symbol)
        if tf == 15:
            return df.iloc[-SPAN_DAYS[15] * 25:]
        agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
        if tf == "M":
            return self._monthly(symbol, df)
        elif tf in (30, 60):
            out = df.iloc[-SPAN_DAYS[tf] * 25:].resample(f"{tf}min", offset="15min").agg(agg)
        else:
            out = df.groupby(df.index.normalize()).agg(agg)
        return out.dropna()


def completed(df: pd.DataFrame, tf, now: datetime) -> pd.DataFrame:
    """Drop the still-forming candle (zones must be built from closed candles)."""
    if df.empty:
        return df
    last = df.index[-1]
    if tf == "M":
        return df if (now.year, now.month) > (last.year, last.month) else df.iloc[:-1]
    if tf == "W":                                    # weekly candles are labelled with their Friday
        done = now.date() > last.date() or (now.date() == last.date() and now.time() >= datetime.strptime("15:30", "%H:%M").time())
        return df if done else df.iloc[:-1]
    if tf == "D":
        done = now.date() > last.date() or now.time() >= datetime.strptime("15:30", "%H:%M").time()
    else:
        done = last + timedelta(minutes=tf) <= now
    return df if done else df.iloc[:-1]


def resample_intraday(df: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """Combine 15-min NSE candles into `minutes` candles on the 09:15 grid (09:15, 09:45, ...)."""
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return df.resample(f"{minutes}min", origin="start_day", offset="15min").agg(agg).dropna(subset=["close"])


def monthly(df: pd.DataFrame) -> pd.DataFrame:
    """Calendar-month candles dated the 1st of the month (IST)."""
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    out = df.groupby(df.index.tz_localize(None).to_period("M")).agg(agg).dropna(subset=["close"])
    out.index = out.index.to_timestamp().tz_localize(IST)
    return out


def weekly(daily: pd.DataFrame) -> pd.DataFrame:
    agg = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return daily.resample("W-FRI").agg(agg).dropna()
