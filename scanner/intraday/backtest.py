"""Intraday replay backtest: re-runs the live validation engine candle by candle on stored
15-min data, so every decision only sees candles that had closed at that moment.

Yahoo serves 15-min history for the last ~60 days only, so this backtest can't go further back."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, time as dtime, timedelta

import numpy as np
import pandas as pd

from ..data import IST
from .config import load_config
from .runner import run_validation


class ReplayData:
    """Serves candles as they existed at `self.now`: 15-min bars that had closed, daily bars
    before today, and today's daily candle rebuilt from those 15-min bars."""

    def __init__(self, store: dict):
        self.store = store                          # {(symbol, tf): DataFrame}
        self.now_ts: datetime | None = None
        self._day_cache: dict = {}

    def now(self):
        return self.now_ts

    def candles(self, symbol, tf):
        df = self.store.get((symbol, tf))
        if df is None or df.empty:
            raise LookupError(symbol)
        now = self.now_ts
        if tf == 15:
            return df[df.index + timedelta(minutes=15) <= now]
        if tf == "D":
            prev = df[df.index.date < now.date()]
            i15 = self.store.get((symbol, 15))
            if i15 is None:
                return prev
            today = i15[(i15.index.date == now.date()) & (i15.index + timedelta(minutes=15) <= now)]
            if today.empty:
                return prev
            row = pd.DataFrame({"open": [today.open.iloc[0]], "high": [today.high.max()], "low": [today.low.min()],
                                "close": [today.close.iloc[-1]], "volume": [today.volume.sum()]},
                               index=pd.DatetimeIndex([pd.Timestamp(now.date()).tz_localize(IST)]))
            return pd.concat([prev, row])
        raise LookupError(tf)


def intraday_costs(buy_value: float, sell_value: float, brokerage_flat: float = 20.0, brokerage_pct: float = 0.03) -> float:
    """NSE equity intraday: brokerage min(flat, pct) per order, STT 0.025% sell, exchange 0.00297%,
    SEBI 0.0001%, stamp 0.003% buy, GST 18% on brokerage + exchange + SEBI."""
    brk = sum(min(brokerage_flat, v * brokerage_pct / 100) if brokerage_pct else brokerage_flat for v in (buy_value, sell_value))
    exch = (buy_value + sell_value) * 0.00297 / 100
    sebi = (buy_value + sell_value) * 0.0001 / 100
    return brk + sell_value * 0.025 / 100 + exch + sebi + buy_value * 0.003 / 100 + (brk + exch + sebi) * 0.18


def signals(store: dict, universe: list[str], days: list, cfg: dict | None = None, progress=None) -> list[dict]:
    cfg = cfg or load_config(derivatives_enabled=False)
    data = ReplayData(store)
    out, taken = [], set()
    w0 = datetime.strptime(cfg["entry_window"][0], "%H:%M").time()
    w1 = datetime.strptime(cfg["entry_window"][1], "%H:%M").time()
    for di, d in enumerate(days):
        t = datetime.combine(d, w0, tzinfo=IST)
        while t.time() <= w1:
            data.now_ts = t + timedelta(seconds=30)          # 30 s after the candle closed
            run = run_validation(data, data, universe, cfg=cfg, now=data.now_ts, chain_provider=None,
                                 earnings_fn=None, manual_events=[])
            for r in run["results"]:
                if r["decision"] in ("BUY", "SELL") and (r["symbol"], d) not in taken:
                    taken.add((r["symbol"], d))
                    out.append({"date": d.isoformat(), "time": t.strftime("%H:%M"), "symbol": r["symbol"], "side": r["decision"],
                                "score": r["score"], "price": r["price"], "stop": r["plan"]["stop"], "target1": r["plan"]["target1"],
                                "market": run["market"].get("label"), "sector": r.get("sector")})
            t += timedelta(minutes=15)
        if progress:
            progress(di + 1, len(days), len(out))
    return out


def simulate(sigs: list[dict], store: dict, per_trade: float = 10000.0, slippage_pct: float = 0.05,
             brokerage_flat: float = 20.0, brokerage_pct: float = 0.03, square_off: str = "15:15",
             sl_pct: float | None = None, target_pct: float | None = None) -> list[dict]:
    """Enter at the next candle's open (+slippage); exit at stop / Target 1 / square-off candle close.
    sl_pct / target_pct replace the engine's stop / Target 1 with a fixed % from the fill price."""
    trades = []
    sq = datetime.strptime(square_off, "%H:%M").time()
    for s in sigs:
        df = store.get((s["symbol"], 15))
        if df is None and s["symbol"].startswith("IDX:"):
            continue                                     # index signals need F&O sizing; not part of the cash test
        d = pd.Timestamp(s["date"]).date()
        day = df[df.index.date == d]
        sig_t = datetime.combine(d, datetime.strptime(s["time"], "%H:%M").time(), tzinfo=IST)
        after = day[day.index >= sig_t]                 # signal at t+30s (bar before t closed) -> fill at bar t open
        if after.empty:
            continue
        long = s["side"] == "BUY"
        slip = slippage_pct / 100
        entry = after.open.iloc[0] * (1 + slip if long else 1 - slip)
        qty = int(per_trade // entry)
        if qty < 1:
            continue
        sgn = 1 if long else -1
        if sl_pct:
            s = {**s, "stop": entry * (1 - sgn * sl_pct / 100)}
        if target_pct:
            s = {**s, "target1": entry * (1 + sgn * target_pct / 100)}
        exit_px, why, exit_t = None, None, None
        for ts, b in after.iterrows():
            hit_stop = b.low <= s["stop"] if long else b.high >= s["stop"]
            hit_tgt = b.high >= s["target1"] if long else b.low <= s["target1"]
            if hit_stop:
                gap = (b.open <= s["stop"]) if long else (b.open >= s["stop"])
                exit_px, why = (b.open if gap else s["stop"]), "stop"
            elif hit_tgt:
                exit_px, why = s["target1"], "target"
            elif ts.time() >= sq:
                exit_px, why = b.close, "square-off"
            if exit_px is not None:
                exit_t = ts
                break
        if exit_px is None:
            exit_px, why, exit_t = after.close.iloc[-1], "square-off", after.index[-1]
        exit_px = exit_px * (1 - slip if long else 1 + slip)
        buy_v, sell_v = (entry * qty, exit_px * qty) if long else (exit_px * qty, entry * qty)
        gross = sell_v - buy_v
        cost = intraday_costs(buy_v, sell_v, brokerage_flat, brokerage_pct)
        trades.append({**s, "entry": round(entry, 2), "exit": round(exit_px, 2), "qty": qty, "exit_reason": why,
                       "exit_time": exit_t.strftime("%H:%M"), "gross": round(gross, 2), "costs": round(cost, 2),
                       "net": round(gross - cost, 2)})
    return trades


def stats(trades: list[dict]) -> dict:
    if not trades:
        return {"trades": 0}
    net = np.array([t["net"] for t in trades])
    w, l = net[net > 0], net[net <= 0]
    by_day = defaultdict(float)
    for t in trades:
        by_day[t["date"]] += t["net"]
    eq = np.cumsum([by_day[k] for k in sorted(by_day)])
    dd = float(np.max(np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]))
    return {"trades": len(trades), "wins": int(len(w)), "losses": int(len(l)), "win_rate": round(len(w) / len(trades) * 100, 1),
            "gross": round(sum(t["gross"] for t in trades), 2), "costs": round(sum(t["costs"] for t in trades), 2),
            "net": round(float(net.sum()), 2), "avg_win": round(float(w.mean()), 2) if len(w) else 0.0,
            "avg_loss": round(float(l.mean()), 2) if len(l) else 0.0,
            "profit_factor": round(float(w.sum() / -l.sum()), 2) if l.sum() < 0 else None, "max_drawdown": round(dd, 2)}
