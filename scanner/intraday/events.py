"""Event risk: company results dates (Yahoo, free) and an optional hand-maintained list of
market-moving events in scanner/events.json, e.g.
  [{"date": "2026-12-05", "title": "RBI policy", "scope": "market"},
   {"date": "2026-12-12", "title": "AGM", "scope": "NSE:RELIANCE"}]
Live news is not available from a free source, so it is reported as not checked."""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from pathlib import Path

log = logging.getLogger("scanner.events")
EVENTS_FILE = Path(__file__).resolve().parent.parent / "events.json"


def load_manual_events(path: Path = EVENTS_FILE) -> list[dict]:
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text())
    except Exception as e:  # noqa: BLE001
        log.warning("events.json unreadable: %s", e)
        return []


def yahoo_earnings(yahoo_symbol: str) -> list[date] | None:
    try:
        import yfinance as yf
        cal = yf.Ticker(yahoo_symbol).calendar or {}
        ds = cal.get("Earnings Date") or []
        return [d for d in ds if isinstance(d, date)]
    except Exception as e:  # noqa: BLE001
        log.info("earnings lookup failed for %s: %s", yahoo_symbol, e)
        return None


def event_check(symbol: str, today: date, manual: list[dict], earnings: list[date] | None,
                is_index: bool) -> dict:
    """FAIL = major event today (setup cannot be validated safely); WARN = event in the
    next 3 days or data unavailable; PASS = nothing found."""
    hits_today, soon = [], []
    for e in manual:
        try:
            d = date.fromisoformat(e["date"])
        except Exception:  # noqa: BLE001
            continue
        if e.get("scope", "market") not in ("market", symbol):
            continue
        if d == today:
            hits_today.append(e.get("title", "event"))
        elif today < d <= today + timedelta(days=3):
            soon.append(f"{e.get('title', 'event')} on {d}")
    if not is_index:
        if earnings is None:
            note = "results date unavailable"
        else:
            for d in earnings:
                if d == today:
                    hits_today.append("quarterly results today")
                elif today < d <= today + timedelta(days=3):
                    soon.append(f"results on {d}")
            note = None
    else:
        note = None
    if hits_today:
        return {"status": "FAIL", "detail": "event risk today: " + ", ".join(hits_today)}
    if soon:
        return {"status": "WARN", "detail": "upcoming: " + ", ".join(soon) + "; live news not checked"}
    if note:
        return {"status": "WARN", "detail": note + "; live news not checked"}
    return {"status": "PASS", "detail": "no listed events or results in the next 3 days; live news not checked"}
