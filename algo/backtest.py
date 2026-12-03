"""Bar-by-bar backtester.

Signal computed on bar t's close is executed at bar t+1's OPEN (no look-ahead).
Returns are % of capital allocated per trade (position = 100% of allocation).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import time

import numpy as np
import pandas as pd

from .strategies.base import Strategy


@dataclass
class Trade:
    entry_time: pd.Timestamp
    exit_time: pd.Timestamp
    direction: int
    entry: float
    exit: float
    ret: float      # net of costs


@dataclass
class Result:
    equity: pd.Series
    trades: list[Trade]

    def stats(self) -> dict:
        eq = self.equity
        rets = eq.pct_change().dropna()
        days = max(1, len(set(eq.index.date)))
        bars_per_day = len(eq) / days
        sharpe = (rets.mean() / rets.std() * np.sqrt(252 * bars_per_day)) if rets.std() > 0 else 0.0
        dd = (eq / eq.cummax() - 1).min()
        tr = [t.ret for t in self.trades]
        wins = [r for r in tr if r > 0]
        losses = [r for r in tr if r <= 0]
        return {
            "total_return_%": round((eq.iloc[-1] - 1) * 100, 2),
            "max_drawdown_%": round(dd * 100, 2),
            "sharpe": round(float(sharpe), 2),
            "trades": len(tr),
            "win_rate_%": round(100 * len(wins) / len(tr), 1) if tr else 0.0,
            "avg_trade_%": round(100 * float(np.mean(tr)), 3) if tr else 0.0,
            "profit_factor": round(sum(wins) / -sum(losses), 2) if losses and sum(losses) < 0 else float("inf") if wins else 0.0,
            "days": days,
        }


def run_backtest(df: pd.DataFrame, strategy: Strategy, cost_bps: float = 6, intraday: bool = False,
                 trade_end: str = "15:00", square_off: str = "15:10") -> Result:
    df = df.sort_index()
    sig = strategy.signals(df).to_numpy().astype(int)
    o, c = df["open"].to_numpy(), df["close"].to_numpy()
    idx = df.index
    n = len(df)
    cost = cost_bps / 10_000

    if intraday:
        te, sq = time(*map(int, trade_end.split(":"))), time(*map(int, square_off.split(":")))
        tod = np.array([t.time() for t in idx])
        day = np.array([t.date() for t in idx])
        last_bar_of_day = np.append(day[1:] != day[:-1], True)
        # flatten at square-off and on the last bar of each day (never carry overnight)
        sig = np.where((tod >= sq) | last_bar_of_day, 0, sig)

    eq = np.ones(n)
    pos = 0
    trades: list[Trade] = []
    entry_px = entry_t = None
    for t in range(1, n):
        want = sig[t - 1]
        if intraday and tod[t] >= te and want not in (pos, 0):
            want = 0   # after trade_end: exits only, no new entries or flips
        growth = 1.0
        # gap from previous close to this open accrues to the position held overnight/between bars
        growth *= 1 + pos * (o[t] / c[t - 1] - 1)
        if want != pos:
            growth *= 1 - cost * abs(want - pos)
            if pos != 0:   # close existing
                r = pos * (o[t] / entry_px - 1) - 2 * cost
                trades.append(Trade(entry_t, idx[t], pos, entry_px, o[t], r))
            pos = want
            if pos != 0:
                entry_px, entry_t = o[t], idx[t]
        growth *= 1 + pos * (c[t] / o[t] - 1)
        eq[t] = eq[t - 1] * growth
    if pos != 0:
        trades.append(Trade(entry_t, idx[-1], pos, entry_px, c[-1], pos * (c[-1] / entry_px - 1) - 2 * cost))
    return Result(pd.Series(eq, index=idx), trades)


def load_csv(path: str) -> pd.DataFrame:
    """CSV with columns: time/date/datetime, open, high, low, close, volume."""
    df = pd.read_csv(path)
    df.columns = [c.lower().strip() for c in df.columns]
    tcol = next(c for c in ("time", "datetime", "date", "timestamp") if c in df.columns)
    t = pd.to_datetime(df[tcol])
    if t.dt.tz is None:
        t = t.dt.tz_localize("Asia/Kolkata")
    df = df.drop(columns=[tcol]).set_index(t.dt.tz_convert("Asia/Kolkata"))
    if "volume" not in df:
        df["volume"] = 0
    return df[["open", "high", "low", "close", "volume"]].astype(float)
