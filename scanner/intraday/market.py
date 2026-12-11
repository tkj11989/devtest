"""Overall market direction: NIFTY, BANKNIFTY, India VIX, breadth, sector and global cues."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .indicators import ema, session_vwap, supertrend

# Yahoo tickers (free). Indices carry no volume on Yahoo, so the index ETFs are used as
# a volume / VWAP proxy for NIFTY and BANKNIFTY.
CONTEXT = {
    "nifty": "YF:^NSEI", "banknifty": "YF:^NSEBANK", "vix": "YF:^INDIAVIX",
    "niftybees": "YF:NIFTYBEES.NS", "bankbees": "YF:BANKBEES.NS",
}
GLOBAL = {"S&P 500 fut": "YF:ES=F", "Nasdaq fut": "YF:NQ=F", "Nikkei": "YF:^N225", "Hang Seng": "YF:^HSI"}
SECTOR_INDEX = {
    "Bank": "YF:^NSEBANK", "Financial": "YF:NIFTY_FIN_SERVICE.NS", "IT": "YF:^CNXIT", "Auto": "YF:^CNXAUTO",
    "Pharma": "YF:^CNXPHARMA", "FMCG": "YF:^CNXFMCG", "Metal": "YF:^CNXMETAL", "Energy": "YF:^CNXENERGY",
    "Infra": "YF:^CNXINFRA", "Consumer": "YF:^CNXCONSUM", "Realty": "YF:^CNXREALTY",
}
# Best-effort sector mapping for NIFTY 50 stocks (unknown stocks: no sector check).
SECTOR_OF = {
    **dict.fromkeys(["AXISBANK", "HDFCBANK", "ICICIBANK", "INDUSINDBK", "KOTAKBANK", "SBIN"], "Bank"),
    **dict.fromkeys(["BAJFINANCE", "BAJAJFINSV", "HDFCLIFE", "SBILIFE", "SHRIRAMFIN", "JIOFIN"], "Financial"),
    **dict.fromkeys(["HCLTECH", "INFY", "TCS", "TECHM", "WIPRO"], "IT"),
    **dict.fromkeys(["BAJAJ-AUTO", "EICHERMOT", "HEROMOTOCO", "M&M", "MARUTI", "TMPV"], "Auto"),
    **dict.fromkeys(["CIPLA", "DRREDDY", "SUNPHARMA", "APOLLOHOSP"], "Pharma"),
    **dict.fromkeys(["HINDUNILVR", "ITC", "NESTLEIND", "TATACONSUM"], "FMCG"),
    **dict.fromkeys(["HINDALCO", "JSWSTEEL", "TATASTEEL", "ADANIENT", "COALINDIA"], "Metal"),
    **dict.fromkeys(["RELIANCE", "ONGC", "NTPC", "POWERGRID"], "Energy"),
    **dict.fromkeys(["LT", "ULTRACEMCO", "GRASIM", "ADANIPORTS", "BHARTIARTL", "BEL"], "Infra"),
    **dict.fromkeys(["ASIANPAINT", "TITAN", "TRENT", "ETERNAL"], "Consumer"),
}
INDEX_INSTRUMENTS = {"IDX:NIFTY": ("nifty", "niftybees"), "IDX:BANKNIFTY": ("banknifty", "bankbees")}

LABELS = [(50, "Strong Bullish"), (20, "Bullish"), (-20, "Neutral / Sideways"), (-50, "Bearish")]


def label_for(score: float) -> str:
    for th, name in LABELS:
        if score >= th:
            return name
    return "Strong Bearish"


def day_change(daily_raw: pd.DataFrame) -> float | None:
    d = daily_raw.dropna(subset=["close"]) if daily_raw is not None else None
    if d is None or len(d) < 2:
        return None
    return float((d["close"].iloc[-1] / d["close"].iloc[-2] - 1) * 100)


def index_trend(df15: pd.DataFrame, proxy15: pd.DataFrame | None, chg: float | None) -> dict | None:
    """-1..+1 trend score for an index from its completed 15-min candles."""
    if df15 is None or len(df15) < 60:
        return None
    c = df15["close"]
    e20, e50 = ema(c, 20).iloc[-1], ema(c, 50).iloc[-1]
    _, st = supertrend(df15)
    parts = {"price vs EMA20": np.sign(c.iloc[-1] - e20), "EMA20 vs EMA50": np.sign(e20 - e50),
             "Supertrend": float(st.iloc[-1])}
    if chg is not None:
        parts["day change"] = float(np.clip(chg / 0.5, -1, 1))
    if proxy15 is not None and len(proxy15) and proxy15["volume"].sum() > 0:
        vw = session_vwap(proxy15).iloc[-1]
        parts["VWAP (ETF proxy)"] = float(np.sign(proxy15["close"].iloc[-1] - vw))
    return {"score": float(np.mean(list(parts.values()))), "parts": {k: round(float(v), 2) for k, v in parts.items()},
            "price": float(c.iloc[-1]), "change_pct": None if chg is None else round(chg, 2)}


def market_context(get, universe_changes: dict[str, float], now) -> dict:
    """`get(symbol, tf)` returns completed candles or None. Returns the overall condition.
    NIFTY is critical: without it the market direction is UNAVAILABLE."""
    comps, weights, notes = {}, {"nifty": 0.30, "banknifty": 0.20, "breadth": 0.25, "global": 0.15, "vix": 0.10}, []
    out: dict = {"components": {}, "unavailable": []}
    for key in ("nifty", "banknifty"):
        proxy = "niftybees" if key == "nifty" else "bankbees"
        t = index_trend(get(CONTEXT[key], 15), get(CONTEXT[proxy], 15), day_change(get(CONTEXT[key], "D_raw")))
        if t is None:
            out["unavailable"].append(key)
        else:
            comps[key] = t["score"]
            out["components"][key] = t
    adv = sum(1 for v in universe_changes.values() if v > 0)
    dec = sum(1 for v in universe_changes.values() if v < 0)
    if adv + dec >= 10:
        comps["breadth"] = (adv - dec) / (adv + dec)
        out["components"]["breadth"] = {"advances": adv, "declines": dec, "score": round(comps["breadth"], 2),
                                        "note": "NIFTY 50 constituents (watchlist)"}
    else:
        out["unavailable"].append("breadth")
    g = {}
    for name, sym in GLOBAL.items():
        ch = day_change(get(sym, "D_raw"))
        if ch is not None:
            g[name] = round(ch, 2)
    if g:
        comps["global"] = float(np.mean([np.clip(v / 0.75, -1, 1) for v in g.values()]))
        out["components"]["global"] = {"changes_pct": g, "score": round(comps["global"], 2)}
    else:
        out["unavailable"].append("global")
    vix_d = get(CONTEXT["vix"], "D_raw")
    vix_ch = day_change(vix_d)
    if vix_d is not None and len(vix_d) and vix_ch is not None:
        vix = float(vix_d["close"].iloc[-1])
        comps["vix"] = float(-np.clip(vix_ch / 5.0, -1, 1))       # rising VIX = risk-off
        out["components"]["vix"] = {"value": round(vix, 2), "change_pct": round(vix_ch, 2), "score": round(comps["vix"], 2)}
        out["vix"] = vix
    else:
        out["unavailable"].append("vix")
        out["vix"] = None
    if "nifty" not in comps:
        out.update(score=None, label="UNAVAILABLE", available=False)
        return out
    w = sum(weights[k] for k in comps)
    score = 100 * sum(weights[k] * comps[k] for k in comps) / w
    out.update(score=round(score, 1), label=label_for(score), available=True)
    return out


def sector_direction(get, ticker: str) -> dict:
    sec = SECTOR_OF.get(ticker)
    if not sec:
        return {"sector": None, "status": "NA"}
    sym = SECTOR_INDEX[sec]
    ch = day_change(get(sym, "D_raw"))
    t = index_trend(get(sym, 15), None, ch)
    if t is None:
        return {"sector": sec, "status": "UNAVAILABLE"}
    return {"sector": sec, "score": round(t["score"], 2), "change_pct": t["change_pct"], "status": "OK"}
