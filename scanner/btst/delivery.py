"""Security-wise delivery data from NSE's public bhavcopy archive (sec_bhavdata_full_DDMMYYYY.csv).

NSE publishes it in the evening, so during a trading day only the PREVIOUS sessions'
delivery is known. Analysis therefore only ever uses rows dated before the evaluation
date (point-in-time). If the archive can't be reached the status is UNAVAILABLE; no value
is ever assumed. Delivery % alone is not proof of institutional accumulation."""
from __future__ import annotations

import csv
import io
import json
import logging
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import numpy as np

log = logging.getLogger("scanner.btst")
URL = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{:%d%m%Y}.csv"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
           "Accept": "text/csv,*/*", "Referer": "https://www.nseindia.com/"}


def _f(x):
    try:
        return float(str(x).replace(",", "").strip())
    except ValueError:
        return None


def parse_bhavcopy(text: str, symbols: set[str] | None = None) -> dict[str, dict]:
    rows = {}
    rd = csv.DictReader(io.StringIO(text))
    rd.fieldnames = [h.strip().upper() for h in rd.fieldnames or []]
    for raw in rd:
        r = {k: (v.strip() if isinstance(v, str) else v) for k, v in raw.items()}
        sym, series = r.get("SYMBOL"), r.get("SERIES")
        if not sym or (symbols and sym not in symbols):
            continue
        if sym in rows and rows[sym]["series"] == "EQ":
            continue                                # keep the EQ line when a symbol has several series
        rows[sym] = {"series": series, "close": _f(r.get("CLOSE_PRICE")), "prev_close": _f(r.get("PREV_CLOSE")),
                     "volume": _f(r.get("TTL_TRD_QNTY")), "deliv_qty": _f(r.get("DELIV_QTY")),
                     "deliv_pct": _f(r.get("DELIV_PER"))}
    return rows


class DeliveryStore:
    """{symbol: {iso_date: row}}; persisted as JSON so each run only downloads missing days."""

    def __init__(self, data: dict | None = None):
        self.data: dict[str, dict[str, dict]] = data or {}
        self.fetched_days: set[str] = {d for rows in self.data.values() for d in rows}
        self.error: str | None = None

    @classmethod
    def load(cls, path: Path | None = None, url: str | None = None):
        raw = None
        if url:
            try:
                with urllib.request.urlopen(url, timeout=15) as r:
                    raw = json.loads(r.read())
            except Exception:  # noqa: BLE001 - first run
                raw = None
        elif path and Path(path).exists():
            raw = json.loads(Path(path).read_text())
        return cls((raw or {}).get("data"))

    def save(self, path: Path, keep: int = 30):
        days = sorted(self.fetched_days)[-keep:]
        slim = {s: {d: v for d, v in rows.items() if d in days} for s, rows in self.data.items()}
        Path(path).write_text(json.dumps({"days": days, "data": slim}, separators=(",", ":")))

    def update(self, symbols: set[str], today: date, sessions: int = 25, fetch=None, max_fail: int = 3):
        """Fetch missing trading days before `today` (newest first) until `sessions` days are held."""
        fetch = fetch or _download
        d, fails, tried = today - timedelta(days=1), 0, 0
        while len(self.fetched_days) < sessions and tried < sessions * 2 and fails < max_fail:
            if d.weekday() < 5 and d.isoformat() not in self.fetched_days:
                tried += 1
                try:
                    text = fetch(d)
                except Exception as e:  # noqa: BLE001
                    fails += 1
                    self.error = str(e)
                    text = None
                if text == "":
                    pass                             # holiday: no file
                elif text:
                    for s, row in parse_bhavcopy(text, symbols).items():
                        self.data.setdefault(s, {})[d.isoformat()] = row
                    self.fetched_days.add(d.isoformat())
            d -= timedelta(days=1)
            if (today - d).days > sessions * 2 + 10:
                break
        return self

    def history(self, symbol: str, before: date) -> list[dict]:
        rows = self.data.get(symbol, {})
        return [{"date": k, **v} for k, v in sorted(rows.items()) if k < before.isoformat()]


def _download(d: date) -> str:
    req = urllib.request.Request(URL.format(d), headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return ""
        raise


def analyse(hist: list[dict]) -> dict:
    """hist = sessions before the evaluation date (oldest first)."""
    rows = [h for h in hist if h.get("deliv_pct") is not None and h.get("deliv_qty") is not None]
    if len(rows) < 6:
        return {"status": "UNAVAILABLE", "fraction": 0.0,
                "detail": "delivery data unavailable (NSE archive not reachable or too little history)"}
    last = rows[-1]
    p = [r["deliv_pct"] for r in rows]
    q = [r["deliv_qty"] for r in rows]
    avg5 = float(np.mean(p[-6:-1]))
    avg20 = float(np.mean(p[-21:-1]))
    q20 = float(np.mean(q[-21:-1]))
    tail = rows[-5:]
    ups = [r for r in tail if r["close"] and r["prev_close"] and r["close"] > r["prev_close"]]
    dns = [r for r in tail if r["close"] and r["prev_close"] and r["close"] < r["prev_close"]]
    up_q = np.mean([r["deliv_qty"] for r in ups]) if ups else 0.0
    dn_q = np.mean([r["deliv_qty"] for r in dns]) if dns else 0.0
    price_up = tail[-1]["close"] > tail[0]["prev_close"] if tail[0]["prev_close"] else False
    q_rising = np.mean([r["deliv_qty"] for r in tail[-3:]]) > q20
    accumulation = bool(price_up and q_rising and (not dns or up_q > dn_q))
    speculative = bool(price_up and last["deliv_pct"] < 0.8 * avg20)
    strong = last["deliv_pct"] >= 1.1 * avg20 and last["deliv_pct"] >= avg5
    if speculative:
        status, frac = "FAIL", 0.0
    elif strong and accumulation:
        status, frac = "PASS", 1.0
    elif strong or accumulation:
        status, frac = "WARN", 0.6
    else:
        status, frac = "WARN", 0.3
    detail = (f"{last['date']}: delivery {last['deliv_pct']:.1f}% (5-day avg {avg5:.1f}%, 20-day avg {avg20:.1f}%), "
              f"delivered qty {last['deliv_qty']:,.0f} vs 20-day avg {q20:,.0f}; "
              + ("rising price with rising delivery (possible accumulation)" if accumulation else
                 "price rise on falling delivery (speculative)" if speculative else "no clear accumulation")
              + ". Delivery alone does not prove institutional buying.")
    return {"status": status, "fraction": frac, "detail": detail, "series": last.get("series"),
            "deliv_pct": round(last["deliv_pct"], 2), "deliv_qty": last["deliv_qty"], "avg5": round(avg5, 2),
            "avg20": round(avg20, 2), "qty_avg20": round(q20), "accumulation": accumulation, "as_of": last["date"]}
