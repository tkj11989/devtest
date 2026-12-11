"""Overnight risk score (0 = calm, 100 = extreme) for holding a BTST position into the next session."""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np

CLASSES = [(70, "Extreme"), (50, "High"), (25, "Moderate"), (0, "Low")]
FRACTION = {"Low": 1.0, "Moderate": 0.6, "High": 0.25, "Extreme": 0.0}


def next_session(d: date) -> date:
    n = d + timedelta(days=1)
    while n.weekday() >= 5:
        n += timedelta(days=1)
    return n


def classify(points: float) -> str:
    for th, name in CLASSES:
        if points >= th:
            return name
    return "Low"


def market_risk(mkt: dict, d: date, manual: list[dict], cfg: dict) -> tuple[float, list[str]]:
    """Risk shared by every stock: VIX, global cues, scheduled market events, weekend gap."""
    pts, why = 0.0, []
    c = mkt.get("components", {})
    vix = c.get("vix")
    if vix:
        v = vix["value"]
        add = 50 if v >= cfg["vix_extreme"] else 30 if v >= cfg["vix_high"] else 15 if v >= cfg["vix_moderate"] else 0
        if add:
            pts += add; why.append(f"India VIX {v:.1f}")
        if vix["change_pct"] >= 8:
            pts += 10; why.append(f"VIX up {vix['change_pct']:.1f}% today")
    else:
        pts += 10; why.append("VIX unavailable")
    g = (c.get("global") or {}).get("changes_pct", {})
    fut = [v for k, v in g.items() if "fut" in k]
    if fut:
        m = float(np.mean(fut))
        if m <= -1.5:
            pts += 25; why.append(f"US futures {m:+.1f}%")
        elif m <= -0.75:
            pts += 15; why.append(f"US futures {m:+.1f}%")
    asia = [g[k] for k in ("Nikkei", "Hang Seng") if k in g]
    if asia and np.mean(asia) <= -1.0:
        pts += 10; why.append(f"Asian markets {np.mean(asia):+.1f}%")
    us = g.get("S&P 500 (last session)")
    if us is not None and us <= -1.5:
        pts += 10; why.append(f"S&P 500 last session {us:+.1f}%")
    if not g:
        pts += 10; why.append("global cues unavailable")
    nxt = next_session(d)
    for e in manual:
        try:
            ed = date.fromisoformat(e["date"])
        except Exception:  # noqa: BLE001
            continue
        if e.get("scope", "market") != "market":
            continue
        if d <= ed <= nxt:
            pts += 40; why.append(f"{e.get('title', 'event')} on {ed}")
        elif nxt < ed <= nxt + timedelta(days=1):
            pts += 15; why.append(f"{e.get('title', 'event')} on {ed}")
    if (nxt - d).days > 1:
        pts += 10; why.append(f"{(nxt - d).days} nights until the next session (weekend)")
    return pts, why


def stock_risk(symbol: str, d: date, earnings: list[date] | None, ex_div: list[date] | None, manual: list[dict],
               gap_p95: float | None, stop_pct: float | None) -> tuple[float, list[str], list[str]]:
    pts, why, notes = 0.0, [], []
    nxt = next_session(d)
    if earnings is None:
        pts += 10; why.append("results date unknown")
    else:
        for e in earnings:
            if d <= e <= nxt:
                pts += 70; why.append(f"quarterly results on {e} (event gap risk)")
            elif nxt < e <= d + timedelta(days=4):
                pts += 20; why.append(f"results on {e}")
    for x in ex_div or []:
        if d < x <= nxt:
            pts += 40; why.append(f"ex-dividend on {x}: price adjusts down and BTST entitlement is unclear")
    for e in manual:
        if e.get("scope") == symbol:
            try:
                ed = date.fromisoformat(e["date"])
            except Exception:  # noqa: BLE001
                continue
            if d <= ed <= nxt:
                pts += 60; why.append(f"{e.get('title', 'corporate event')} on {ed}")
    if gap_p95 is not None and np.isfinite(gap_p95) and stop_pct:
        if gap_p95 > stop_pct:
            pts += 15; why.append(f"95th-percentile gap-down {gap_p95:.1f}% is larger than the {stop_pct:.1f}% stop")
        notes.append(f"historical 95th-percentile overnight gap-down: {gap_p95:.1f}%")
    notes.append("company news and regulatory developments are not checked automatically")
    return pts, why, notes


def assess(market_pts: float, market_why: list[str], stock_pts: float, stock_why: list[str], notes: list[str]) -> dict:
    total = min(100.0, market_pts + stock_pts)
    cls = classify(total)
    return {"score": round(total, 1), "class": cls, "fraction": FRACTION[cls], "reasons": market_why + stock_why,
            "notes": notes}
