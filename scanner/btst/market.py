"""Daily market condition for BTST at a given session (live or historical).
Point-in-time rules: Asian closes (Nikkei 11:30, Hang Seng 13:40 IST) are known by the BTST
window; US cash markets only up to the previous session; US futures live only."""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from ..intraday.market import SECTOR_INDEX, label_for

CTX = {"nifty": "YF:^NSEI", "banknifty": "YF:^NSEBANK", "vix": "YF:^INDIAVIX", "sp500": "YF:^GSPC",
       "es": "YF:ES=F", "nq": "YF:NQ=F", "nikkei": "YF:^N225", "hangseng": "YF:^HSI"}
WEIGHTS = {"nifty": 0.25, "banknifty": 0.15, "position": 0.15, "global": 0.15, "vix": 0.10, "breadth": 0.10,
           "sectors": 0.05, "fii": 0.05}


def _row(f: pd.DataFrame | None, d: date, strict_before: bool = False):
    if f is None or f.empty:
        return None, None
    idx = f.index.date
    m = idx < d if strict_before else idx <= d
    if not m.any():
        return None, None
    i = int(np.nonzero(m)[0][-1])
    if not strict_before and idx[i] != d:
        return None, None                           # no bar for that session
    return f.iloc[i], i


def trend_score(r) -> float:
    if r is None or not np.isfinite(r.ema50):
        return np.nan
    parts = [1 if r.close > r.ema20 else -1, 1 if r.ema20 > r.ema50 else -1, int(r.st_dir),
             1 if r.close > r.ema200 else -1 if np.isfinite(r.ema200) else 0,
             r.wk_trend if np.isfinite(r.wk_trend) else 0]
    return float(np.mean(parts))


def context(feats: dict, d: date, breadth: tuple[int, int] | None, fii: dict | None, live: bool) -> dict:
    """feats: {key: feature frame} for CTX keys + 'sector:<name>' keys."""
    comps, info, unavailable = {}, {}, []
    n, ni = _row(feats.get("nifty"), d)
    if n is None:
        return {"available": False, "label": "UNAVAILABLE", "score": None, "unavailable": ["nifty"], "components": {}}
    comps["nifty"] = trend_score(n)
    info["nifty"] = {"close": round(n.close, 2), "change_pct": round(n.chg_pct, 2), "trend": round(comps["nifty"], 2),
                     "above_ema200": bool(n.close > n.ema200)}
    b, _ = _row(feats.get("banknifty"), d)
    if b is not None:
        comps["banknifty"] = trend_score(b)
        info["banknifty"] = {"close": round(b.close, 2), "change_pct": round(b.chg_pct, 2), "trend": round(comps["banknifty"], 2)}
    else:
        unavailable.append("banknifty")
    prev = feats["nifty"].iloc[ni - 1]
    pos = [np.clip(n.chg_pct / 1.0, -1, 1), 1 if n.close_pos >= 0.6 else -1 if n.close_pos <= 0.4 else 0,
           1 if n.close > prev.high else -1 if n.close < prev.low else 0]
    comps["position"] = float(np.mean(pos))
    info["position"] = {"close_pos": round(n.close_pos, 2), "vs_pdh": "above" if n.close > prev.high else
                        "below PDL" if n.close < prev.low else "inside yesterday's range"}
    g = {}
    for k, label in (("nikkei", "Nikkei"), ("hangseng", "Hang Seng")):
        r, _ = _row(feats.get(k), d)
        if r is not None:
            g[label] = round(r.chg_pct, 2)
    r, _ = _row(feats.get("sp500"), d, strict_before=True)
    if r is not None:
        g["S&P 500 (last session)"] = round(r.chg_pct, 2)
    for k, label in (("es", "S&P fut"), ("nq", "Nasdaq fut")):
        r, _ = _row(feats.get(k), d, strict_before=not live)   # historical futures daily bar closes after the Indian session
        if r is not None:
            g[label] = round(r.chg_pct, 2)
    if g:
        comps["global"] = float(np.mean([np.clip(v / 0.75, -1, 1) for v in g.values()]))
        info["global"] = {"changes_pct": g, "score": round(comps["global"], 2)}
    else:
        unavailable.append("global")
    v, _ = _row(feats.get("vix"), d)
    if v is not None:
        comps["vix"] = float(np.clip(-v.chg_pct / 5, -1, 1) * 0.5 + (0.5 if v.close < 15 else 0 if v.close < 20 else -0.5))
        info["vix"] = {"value": round(v.close, 2), "change_pct": round(v.chg_pct, 2)}
    else:
        unavailable.append("vix")
    if breadth and sum(breadth):
        adv, dec = breadth
        comps["breadth"] = (adv - dec) / (adv + dec)
        info["breadth"] = {"advances": adv, "declines": dec, "ratio": round(adv / max(dec, 1), 2)}
    else:
        unavailable.append("breadth")
    sec = {}
    for name in SECTOR_INDEX:
        r, _ = _row(feats.get(f"sector:{name}"), d)
        if r is not None:
            sec[name] = {"change_pct": round(r.chg_pct, 2), "trend": round(trend_score(r), 2)}
    if sec:
        comps["sectors"] = float(np.mean([np.sign(x["change_pct"]) * 0.5 + x["trend"] * 0.5 for x in sec.values()]))
        info["sectors"] = sec
    else:
        unavailable.append("sectors")
    if fii is not None and fii.get("date", "9999") < d.isoformat():
        comps["fii"] = float(np.clip((fii["fii"] + fii["dii"]) / 3000, -1, 1))
        info["fii"] = fii
    else:
        unavailable.append("fii")
    comps = {k: v for k, v in comps.items() if np.isfinite(v)}
    w = {k: WEIGHTS[k] for k in comps}
    score = 100 * sum(comps[k] * w[k] for k in comps) / sum(w.values())
    return {"available": True, "score": round(float(score), 1), "label": label_for(score),
            "components": info, "unavailable": unavailable, "date": d.isoformat()}


def sector_row(feats: dict, sector: str | None, d: date):
    if not sector:
        return None
    r, i = _row(feats.get(f"sector:{sector}"), d)
    return r
