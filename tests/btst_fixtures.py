"""Deterministic synthetic daily data for BTST engine tests."""
from __future__ import annotations

from datetime import datetime, time as dtime

import numpy as np
import pandas as pd

from scanner.btst import features
from scanner.btst.config import load_config
from scanner.btst.engine import BtstInput
from scanner.btst.market import context
from scanner.data import IST
from scanner.intraday.market import SECTOR_INDEX

SESSION = pd.Timestamp("2026-12-09")          # a Wednesday: next session is Thursday


def trend_frame(n=320, start=1000.0, drift=0.0012, amp=0.02, vol=2_000_000, end=SESSION, last_chg=0.006, seed_phase=0.0):
    idx = pd.bdate_range(end=end, periods=n).tz_localize(IST)
    i = np.arange(n)
    close = start * np.exp(drift * i) * (1 + amp * np.sin(2 * np.pi * i / 20 + seed_phase))
    close[-1] = close[-2] * (1 + last_chg)
    opn = np.r_[close[0], close[:-1]] * 1.0005
    hi = np.maximum(opn, close) * 1.004
    lo = np.minimum(opn, close) * 0.996
    return pd.DataFrame({"open": opn, "high": hi, "low": lo, "close": close, "volume": float(vol)}, index=idx)


def breakout_stock(n=320):
    """Uptrend, 12-session tight base just below a level, then a breakout close on 2.5x volume."""
    df = trend_frame(n, start=800, drift=0.0015, amp=0.015, vol=3_000_000)
    base_top = df["high"].iloc[-14] * 1.0
    c = df["close"].to_numpy().copy()
    o, h, l, v = (df[k].to_numpy().copy() for k in ("open", "high", "low", "volume"))
    for k in range(n - 13, n - 1):           # tight base
        c[k] = base_top * (0.985 + 0.007 * ((k % 3) - 1))
        o[k] = c[k - 1]
        h[k] = min(base_top * 0.999, max(o[k], c[k]) * 1.003)
        l[k] = min(o[k], c[k]) * 0.995
    a = base_top * 0.012
    o[-1] = c[-2] * 1.001
    c[-1] = base_top + 0.35 * a
    h[-1] = c[-1] + 0.05 * a
    l[-1] = o[-1] - 0.1 * a
    v[-1] = 7_500_000
    return pd.DataFrame({"open": o, "high": h, "low": l, "close": c, "volume": v}, index=df.index)


def market_feats(bull=True, vix=13.0):
    k = 1 if bull else -1
    f = {"nifty": trend_frame(drift=0.0008 * k, last_chg=0.006 * k), "banknifty": trend_frame(start=3000, drift=0.0008 * k, last_chg=0.005 * k),
         "nikkei": trend_frame(drift=0.0005, last_chg=0.004 * k), "hangseng": trend_frame(drift=0.0005, last_chg=0.003 * k),
         "sp500": trend_frame(drift=0.0005, last_chg=0.004 * k), "es": trend_frame(drift=0.0005, last_chg=0.002 * k),
         "nq": trend_frame(drift=0.0005, last_chg=0.002 * k)}
    vx = trend_frame(start=vix, drift=0.0, amp=0.01, last_chg=-0.02 * k)
    f["vix"] = vx
    for name in SECTOR_INDEX:
        f[f"sector:{name}"] = trend_frame(drift=0.0009 * k, last_chg=0.004 * k, seed_phase=1.0)
    return {key: features.compute(v) for key, v in f.items()}


def delivery_hist(good=True, n=25):
    idx = pd.bdate_range(end=SESSION - pd.Timedelta(days=1), periods=n)
    rows, px = [], 900.0
    for i, d in enumerate(idx):
        up = i % 3 != 2
        prev, px = px, px * (1.006 if up else 0.997)
        pct = (45 + (15 if (good and i >= n - 3) else 0) + (3 if up else -3)) if good else (45 - (20 if i >= n - 3 else 0))
        q = 1_000_000 * (1.6 if (good and i >= n - 3 and up) else 1.0 if up else 0.7)
        rows.append({"date": d.date().isoformat(), "series": "EQ", "close": px, "prev_close": prev, "volume": q * 2,
                     "deliv_qty": q, "deliv_pct": float(pct)})
    return rows


def now_at(h=15, m=0):
    return datetime.combine(SESSION.date(), dtime(h, m), tzinfo=IST)


def build(stock=None, bull=True, vix=13.0, delivery=True, now=None, sector="IT", **kw):
    f = features.compute(stock if stock is not None else breakout_stock())
    feats = market_feats(bull, vix)
    d = SESSION.date()
    mkt = context(feats, d, (40, 10) if bull else (10, 40), None, live=True)
    kw.setdefault("earnings", [])
    kw.setdefault("ex_div", [])
    kw.setdefault("sector_volume", 1.3)
    inp = BtstInput("NSE:TESTCO", f, len(f) - 1, now or now_at(), live=True, sector=sector,
                    delivery_hist=delivery_hist() if delivery is True else delivery, **kw)
    return inp, mkt, feats


def cfg(**kw):
    return load_config(**kw)
