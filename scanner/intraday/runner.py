"""Collects data, runs the validation engine for NIFTY, BANKNIFTY and every stock in the
universe, and maintains the historical validation log."""
from __future__ import annotations

import json
import logging
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from ..data import YahooData, completed
from ..universe import NIFTY50
from .config import load_config
from .derivatives import NseOptionChain
from .engine import Instrument, validate
from .events import event_check, load_manual_events, yahoo_earnings
from .market import CONTEXT, GLOBAL, INDEX_INSTRUMENTS, SECTOR_INDEX, SECTOR_OF, day_change, market_context, sector_direction

log = logging.getLogger("scanner.intraday")
CONTEXT_SYMBOLS = sorted(set(CONTEXT.values()) | set(GLOBAL.values()) | set(SECTOR_INDEX.values()))
FNO = {f"NSE:{s}" for s in NIFTY50}


class _Getter:
    """get(symbol, tf) -> completed candles (15 / 'D') or raw daily ('D_raw'); None if missing."""

    def __init__(self, stock_data, ctx_data, now):
        self.s, self.c, self.now = stock_data, ctx_data, now

    def __call__(self, symbol, tf):
        src = self.c if symbol.startswith("YF:") else self.s
        try:
            if tf == "D_raw":
                return src.candles(symbol, "D")
            return completed(src.candles(symbol, tf), tf, self.now)
        except Exception:  # noqa: BLE001
            return None


def _instrument(get, symbol: str, cfg: dict) -> Instrument | None:
    if symbol in INDEX_INSTRUMENTS:
        key, proxy = INDEX_INSTRUMENTS[symbol]
        px, vol = get(CONTEXT[key], 15), get(CONTEXT[proxy], 15)
        d, draw = get(CONTEXT[key], "D"), get(CONTEXT[key], "D_raw")
        if px is None or d is None:
            return Instrument(symbol, px if px is not None else _empty(), None, _empty(), _empty(), is_index=True, fno=True)
        return Instrument(symbol, px, vol, d, draw, is_index=True, fno=True)
    px, d, draw = get(symbol, 15), get(symbol, "D"), get(symbol, "D_raw")
    if px is None or d is None:
        return Instrument(symbol, px if px is not None else _empty(), None, _empty(), _empty(), fno=symbol in FNO)
    return Instrument(symbol, px, px, d, draw, fno=symbol in FNO, sector=sector_direction(get, symbol.split(":")[-1]))


def _empty():
    import pandas as pd
    return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])


EVENT_OR_DERIV = {"events"}


def run_validation(stock_data, ctx_data, universe: list[str], cfg: dict | None = None, now: datetime | None = None,
                   chain_provider=None, earnings_fn=yahoo_earnings, manual_events: list | None = None) -> dict:
    cfg = cfg or load_config()
    now = now or stock_data.now()
    get = _Getter(stock_data, ctx_data, now)
    changes = {}
    for s in universe:
        ch = day_change(get(s, "D_raw"))
        if ch is not None:
            changes[s] = ch
    market = market_context(get, changes, now)
    manual = load_manual_events() if manual_events is None else manual_events
    if chain_provider is None and cfg.get("derivatives_enabled"):
        chain_provider = NseOptionChain()
    symbols = list(INDEX_INSTRUMENTS) + list(universe)
    results = []
    for sym in symbols:
        inst = _instrument(get, sym, cfg)
        try:
            first = validate(inst, market, now, cfg)
            # Events and derivatives are only looked up for real candidates (keeps the run fast
            # and avoids hammering NSE); everything else is already NO TRADE on mandatory gates.
            blocking = [c for c in first["checks"] if c["mandatory"] and c["status"] in ("FAIL", "UNAVAILABLE")
                        and c["category"] not in EVENT_OR_DERIV]
            is_candidate = not blocking
            if is_candidate or inst.is_index:
                today = now.date()
                earn = None if inst.is_index else (earnings_fn(YahooData.to_yahoo(sym)) if earnings_fn else None)
                inst.events = event_check(sym, today, manual, earn, inst.is_index)
                if chain_provider is not None and (inst.fno or inst.is_index):
                    inst.chain = chain_provider.fetch(sym.split(":")[-1], inst.is_index)
                    inst.chain_attempted = True
                first = validate(inst, market, now, cfg)
            results.append(first)
        except Exception as e:  # noqa: BLE001 - one bad instrument must never break the run
            log.exception("validation failed for %s", sym)
            results.append({"symbol": sym, "ticker": sym.split(":")[-1], "decision": "NO TRADE", "score": 0,
                            "checks": [], "reasons": [f"engine error: {e}"], "plan": {}, "report": {}})
    order = {"BUY": 0, "SELL": 0, "NO TRADE": 1}
    results.sort(key=lambda r: (order[r["decision"]], -r.get("score", 0)))
    deriv_note = getattr(chain_provider, "failed", None)
    return {"evaluated_at": now.isoformat(timespec="seconds"), "market": market, "config": _public_cfg(cfg),
            "derivatives_source": ("NSE option chain" + (f" (unavailable this run: {deriv_note})" if deriv_note else ""))
            if cfg.get("derivatives_enabled") else "disabled",
            "counts": {k: sum(r["decision"] == k for r in results) for k in ("BUY", "SELL", "NO TRADE")},
            "sectors": SECTOR_OF,
            "results": results}


def _public_cfg(cfg):
    keep = ("capital", "risk_pct", "max_leverage", "daily_loss_limit_pct", "max_open_positions",
            "max_positions_per_sector", "lot_sizes", "min_score", "min_rr", "entry_window", "min_turnover_cr",
            "vix_max", "volume_expansion", "min_day_rvol", "max_data_age_min")
    return {k: cfg[k] for k in keep}


# ---------------- historical validation log ----------------
def update_history(data_dir: Path, run: dict, pages_url: str | None, keep_days: int = 30) -> int:
    """Append this run's decisions to data/history/<date>.json. GitHub Pages is rebuilt from
    scratch every run, so earlier logs are first downloaded from the live site.
    Entries are keyed by (symbol, candle time), so a re-run never rewrites a past signal."""
    hist = data_dir / "history"
    hist.mkdir(parents=True, exist_ok=True)
    index: list[str] = []
    if pages_url:
        index = _fetch_json(f"{pages_url.rstrip('/')}/data/history/index.json") or []
        for day in index[-keep_days:]:
            prev = _fetch_json(f"{pages_url.rstrip('/')}/data/history/{day}.json")
            if prev is not None:
                (hist / f"{day}.json").write_text(json.dumps(prev, separators=(",", ":")))
    day = run["evaluated_at"][:10]
    path = hist / f"{day}.json"
    rows = json.loads(path.read_text()) if path.exists() else []
    seen = {(r["symbol"], r.get("candle_time")) for r in rows}
    added = 0
    for r in run["results"]:
        key = (r["symbol"], r.get("candle_time"))
        if key in seen or not r.get("candle_time"):
            continue
        rows.append({"evaluated_at": run["evaluated_at"], "symbol": r["symbol"], "candle_time": r.get("candle_time"),
                     "decision": r["decision"], "score": r.get("score"), "price": r.get("price"),
                     "plan": {k: r["plan"].get(k) for k in ("entry", "stop", "target1", "target2", "rr", "qty")}
                     if r.get("plan", {}).get("valid") else None,
                     "failed": [c["id"] for c in r.get("checks", []) if c["mandatory"] and c["status"] in ("FAIL", "UNAVAILABLE")]})
        added += 1
    path.write_text(json.dumps(rows, separators=(",", ":")))
    days = sorted({*index, day, *(p.stem for p in hist.glob("????-??-??.json"))})[-keep_days:]
    for p in hist.glob("????-??-??.json"):
        if p.stem not in days:
            p.unlink()
    (hist / "index.json").write_text(json.dumps(days))
    return added


def _fetch_json(url: str):
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return json.loads(r.read())
    except Exception:  # noqa: BLE001 - first run / offline: start a fresh log
        return None
