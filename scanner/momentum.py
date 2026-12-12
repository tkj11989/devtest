"""Focus-20 intraday momentum ("market-first momentum"), long only.

Rules (from the 2024-26 hourly research; see README):
  1. Market filter: NIFTY's first hour (09:15-10:15) closes more than +0.15% above the previous close.
  2. Stock: its first hour closes more than +1.34% above the previous close, in the top 10% of the
     first-hour range (close position > 0.9).
  3. First-hour volume >= 1.3 x its 20-session average; NIFTY and BANKNIFTY both in an intraday uptrend at 10:15.
  4. Entry at the 10:15 candle's open, stop-loss at the first-hour low, no fixed target,
     exit per RULES["exit"] (default: 15:15 close of the 15:00 candle). One trade per stock per day.

Uses only completed 15-minute candles. Missing data never produces a signal."""
from __future__ import annotations

import json
import logging
import urllib.request
from datetime import datetime, time, timedelta
from pathlib import Path

import pandas as pd

from .data import IST

log = logging.getLogger("scanner.momentum")

RULES = {"nifty_min_pct": 0.15, "stock_min_pct": 1.34, "close_pos_min": 0.9,
         "first_hour": ("09:15", "10:15"), "entry": "10:15", "square_off": "15:15",
         "first_hour_rvol_min": 1.3,      # first-hour volume >= 1.3 x its 20-session average (0 = off)
         "regime_gate": True,             # NIFTY and BANKNIFTY both in an intraday uptrend at 10:15
         "exit": "eod",                   # eod | be | be_trail | be_trail_vwap | vwap13 (see _track)
         "be_r": 1.0, "trail_r": 1.5, "vwap_exit_after": "13:00"}
NIFTY = "YF:^NSEI"
BANKNIFTY = "YF:^NSEBANK"
FINISHED = ("STOPPED", "CLOSED", "BREAKEVEN", "TRAILED", "VWAP_EXIT")
SLIPPAGE_PCT = 0.05            # per side, used for the after-cost track record
T_OPEN, T_ENTRY, T_SQ = time(9, 15), time(10, 15), time(15, 15)


def _day_bars(df: pd.DataFrame, d, now: datetime) -> pd.DataFrame:
    """15-min bars of date d that have closed by `now`."""
    if df is None or df.empty:
        return df.iloc[0:0] if df is not None else pd.DataFrame()
    day = df[df.index.date == d]
    return day[day.index + timedelta(minutes=15) <= now]


def _prev_close(daily: pd.DataFrame, d) -> float | None:
    prev = daily[daily.index.date < d] if daily is not None else None
    return float(prev["close"].iloc[-1]) if prev is not None and len(prev) else None


def first_hour(bars: pd.DataFrame) -> dict | None:
    """High/low/close of the 09:15-10:15 bars; complete once the 10:00 bar has closed."""
    fh = bars[(bars.index.time >= T_OPEN) & (bars.index.time < T_ENTRY)]
    if fh.empty:
        return None
    hi, lo, cl = float(fh["high"].max()), float(fh["low"].min()), float(fh["close"].iloc[-1])
    return {"high": hi, "low": lo, "close": cl, "complete": bool((fh.index.time == time(10, 0)).any()),
            "close_pos": (cl - lo) / (hi - lo) if hi > lo else 0.5}


def session_vwap_series(bars: pd.DataFrame) -> pd.Series:
    tp = (bars["high"] + bars["low"] + bars["close"]) / 3
    v = bars["volume"].cumsum().replace(0, float("nan"))
    return ((tp * bars["volume"]).cumsum() / v).ffill()


def _track(bars: pd.DataFrame, entry: float, stop: float, mode: str = "eod", rules: dict | None = None) -> dict:
    """Follow a long trade from the 10:15 bar. Exit modes:
      eod            stop at the first-hour low, else the 15:15 close
      be             + move the stop to the entry once price reaches +1R (R = entry - first-hour low)
      be_trail       + after +1.5R, trail the stop to the previous 15-min candle's low
      be_trail_vwap  + after 13:00, exit at the close of a 15-min candle that closes below VWAP
      vwap13         only the VWAP exit after 13:00 (stop stays at the first-hour low)
    A stop fills at the stop, or at the candle's open if it gaps through. Stop moves apply from the next candle."""
    R = {**RULES, **(rules or {})}
    risk = entry - stop
    be, trail, vexit = mode in ("be", "be_trail", "be_trail_vwap"), mode in ("be_trail", "be_trail_vwap"), \
        mode in ("be_trail_vwap", "vwap13")
    t_v = datetime.strptime(R["vwap_exit_after"], "%H:%M").time()
    day = bars[bars.index.time < T_SQ]
    vw = session_vwap_series(day) if vexit else None
    live = day[day.index.time >= T_ENTRY]
    cur, peak, why_stop = stop, entry, "STOPPED"
    for ts, b in live.iterrows():
        if b["low"] <= cur:
            px = min(float(b["open"]), cur) if ts.time() > T_ENTRY else cur
            return {"outcome": why_stop, "exit": round(px, 2), "exit_time": ts.strftime("%H:%M")}
        end = (ts + timedelta(minutes=15)).time()
        if vexit and end >= t_v and pd.notna(vw.loc[ts]) and b["close"] < vw.loc[ts]:
            return {"outcome": "VWAP_EXIT", "exit": round(float(b["close"]), 2), "exit_time": end.strftime("%H:%M")}
        peak = max(peak, float(b["high"]))
        if be and risk > 0 and peak >= entry + R["be_r"] * risk and cur < entry:
            cur, why_stop = entry, "BREAKEVEN"
        if trail and risk > 0 and peak >= entry + R["trail_r"] * risk and float(b["low"]) > cur:
            cur, why_stop = float(b["low"]), "TRAILED"
    if len(live) and live.index[-1].time() == time(15, 0):
        return {"outcome": "CLOSED", "exit": round(float(live["close"].iloc[-1]), 2), "exit_time": "15:15"}
    last = float(live["close"].iloc[-1]) if len(live) else entry
    return {"outcome": "OPEN", "last": round(last, 2), "stop_now": round(cur, 2)}


def first_hour_rvol(raw15: pd.DataFrame, d, lookback: int = 20) -> float | None:
    """First-hour (09:15-10:15) volume of session d / average first-hour volume of the previous `lookback` sessions."""
    fh = raw15[(raw15.index.time >= T_OPEN) & (raw15.index.time < T_ENTRY)]
    by = fh.groupby(fh.index.date)["volume"].sum()
    if d not in by.index:
        return None
    past = by[by.index < d].iloc[-lookback:]
    if len(past) < 10 or past.mean() <= 0:
        return None
    return float(by[d] / past.mean())


def index_regime_at(ctx, ts: datetime) -> str:
    """NIFTY + BANKNIFTY intraday regime from 15-min candles closed by `ts` ('up' / 'down' / 'mixed' / 'unknown')."""
    from .scan import _index_state
    states = []
    for sym in (NIFTY, BANKNIFTY):
        try:
            df = ctx.candles(sym, 15)
            df = df[df.index + timedelta(minutes=15) <= ts]
            states.append(_index_state(df, True))
        except Exception:  # noqa: BLE001
            states.append("unknown")
    if "unknown" in states:
        return "unknown"
    return states[0] if states[0] == states[1] and states[0] != "neutral" else "mixed"


def evaluate(data, ctx, symbols: list[str], now: datetime) -> dict:
    """Run the rules for every symbol. `data` serves the stocks, `ctx` serves NIFTY (YF:^NSEI)."""
    try:
        n15 = ctx.candles(NIFTY, 15)
        nd = ctx.candles(NIFTY, "D")
    except Exception as e:  # noqa: BLE001
        n15 = nd = None
        log.warning("momentum: NIFTY data unavailable: %s", e)
    days = sorted({t.date() for t in n15.index if t.date() <= now.date()}) if n15 is not None and len(n15) else []
    d = days[-1] if days else now.date()
    session_now = now if d == now.date() else datetime.combine(d, time(23, 59), tzinfo=IST)
    phase = ("pre_open" if not days or (d == now.date() and now.time() < T_OPEN) else
             "first_hour" if d == now.date() and now.time() < T_ENTRY else
             "live" if d == now.date() and now.time() < T_SQ else "done")

    market = {"status": "UNAVAILABLE", "first_hour_pct": None, "detail": "NIFTY data unavailable"}
    if n15 is not None and nd is not None:
        nb, pc = _day_bars(n15, d, session_now), _prev_close(nd, d)
        fh = first_hour(nb) if len(nb) else None
        if fh and pc:
            pct = (fh["close"] / pc - 1) * 100
            ok = pct > RULES["nifty_min_pct"]
            market = {"first_hour_pct": round(pct, 2), "complete": fh["complete"],
                      "status": ("WAIT" if not fh["complete"] else "PASS" if ok else "FAIL"),
                      "detail": (f"NIFTY first hour {pct:+.2f}% so far" if not fh["complete"] else
                                 f"NIFTY first hour {pct:+.2f}% ({'above' if ok else 'not above'} +{RULES['nifty_min_pct']}%)")}

    regime = "n/a"
    if RULES["regime_gate"] and market["status"] == "PASS":
        regime = index_regime_at(ctx, datetime.combine(d, T_ENTRY, tzinfo=IST))
    market["regime"] = regime
    rows = []
    for sym in symbols:
        r = {"symbol": sym, "ticker": sym.split(":", 1)[-1], "status": "NO DATA", "reasons": []}
        try:
            raw15 = data.candles(sym, 15)
            bars = _day_bars(raw15, d, session_now)
            started = raw15[(raw15.index.date == d) & (raw15.index <= session_now)]   # includes the forming bar
            pc = _prev_close(data.candles(sym, "D"), d)
        except Exception as e:  # noqa: BLE001
            r["reasons"] = [f"no data: {e}"[:80]]
            rows.append(r)
            continue
        fh = first_hour(bars) if len(bars) else None
        if not fh or not pc:
            r["reasons"] = ["no candles for this session yet"]
            rows.append(r)
            continue
        h1 = (fh["close"] / pc - 1) * 100
        r.update({"prev_close": round(pc, 2), "first_hour_pct": round(h1, 2), "close_pos": round(fh["close_pos"], 2),
                  "fh_high": round(fh["high"], 2), "fh_low": round(fh["low"], 2),
                  "last": round(float(bars["close"].iloc[-1]), 2), "day_pct": round((float(bars["close"].iloc[-1]) / pc - 1) * 100, 2)})
        reasons = []
        if not fh["complete"]:
            r["status"] = "WAIT"
            reasons.append("first hour still forming (decision at 10:15)")
        else:
            if market["status"] != "PASS":
                reasons.append("market filter: " + market["detail"])
            if h1 <= RULES["stock_min_pct"]:
                reasons.append(f"first hour {h1:+.2f}% (needs > +{RULES['stock_min_pct']}%)")
            if fh["close_pos"] <= RULES["close_pos_min"]:
                reasons.append(f"first-hour close at {fh['close_pos']*100:.0f}% of its range (needs top 10%)")
            if RULES["first_hour_rvol_min"]:
                rv = first_hour_rvol(raw15, d)
                r["first_hour_rvol"] = round(rv, 2) if rv is not None else None
                if rv is None:
                    reasons.append("first-hour volume history unavailable")
                elif rv < RULES["first_hour_rvol_min"]:
                    reasons.append(f"first-hour volume {rv:.2f}x average (needs {RULES['first_hour_rvol_min']}x)")
            if RULES["regime_gate"] and market["status"] == "PASS":
                if regime != "up":
                    reasons.append(f"NIFTY + BANKNIFTY not both in an intraday uptrend at 10:15 ({regime})")
            entry_bar = started[started.index.time == T_ENTRY]      # its open is fixed once the bar starts
            if not reasons and len(entry_bar):
                entry = float(entry_bar["open"].iloc[0])
                if entry <= fh["low"]:
                    reasons.append("10:15 open below the first-hour low (no valid stop)")
                else:
                    r.update({"entry": round(entry, 2), "stop": round(fh["low"], 2),
                              "risk_pct": round((entry - fh["low"]) / entry * 100, 2), **_track(bars, entry, fh["low"], RULES["exit"])})
            r["status"] = "NO TRADE" if reasons else "BUY"
            if r["status"] == "BUY" and "entry" not in r:
                r.update({"entry_ref": round(fh["close"], 2), "stop": round(fh["low"], 2), "outcome": "PENDING"})
                reasons.append("enter at the 10:15 candle's open")
        if r["status"] == "BUY" and r.get("exit") is not None:
            r["ret_pct"] = round((r["exit"] / r["entry"] - 1) * 100, 2)
        elif r["status"] == "BUY" and r.get("last") and r.get("entry"):
            r["ret_pct"] = round((r["last"] / r["entry"] - 1) * 100, 2)
        r["reasons"] = reasons
        rows.append(r)
    order = {"BUY": 0, "WAIT": 1, "NO TRADE": 2, "NO DATA": 3}
    rows.sort(key=lambda x: (order[x["status"]], -(x.get("first_hour_pct") or -99)))
    return {"updated_at": now.isoformat(timespec="seconds"), "session": d.isoformat(), "phase": phase,
            "market": market, "rules": RULES, "results": rows,
            "counts": {k: sum(1 for x in rows if x["status"] == k) for k in order}}


def net_per_10k(entry: float, exit_: float, per_trade: float = 10000.0) -> float:
    """After-cost P&L of a ₹10k long trade (0.05% slippage each side, intraday charges)."""
    from .intraday.backtest import intraday_costs
    e, x = entry * (1 + SLIPPAGE_PCT / 100), exit_ * (1 - SLIPPAGE_PCT / 100)
    q = int(per_trade // e)
    if q < 1:
        return 0.0
    return round((x - e) * q - intraday_costs(e * q, x * q), 2)


def _fetch_json(url: str):
    try:
        with urllib.request.urlopen(url, timeout=15) as r:
            return json.loads(r.read())
    except Exception:  # noqa: BLE001
        return None


def update_history(prev: dict | None, run: dict, keep_days: int = 250) -> dict:
    """Merge this run into the log: market filter per session, and every BUY with its latest outcome.
    Keyed by (session, symbol), so later runs update a trade until it is STOPPED/CLOSED."""
    hist = {"sessions": {}, "trades": {}}
    if prev:
        hist["sessions"].update(prev.get("sessions") or {})
        hist["trades"].update({f"{t['session']}|{t['symbol']}": t for t in prev.get("trades") or []})
    s = run["session"]
    if run["market"].get("status") in ("PASS", "FAIL"):
        hist["sessions"][s] = {"market": run["market"]["status"], "nifty_first_hour_pct": run["market"]["first_hour_pct"]}
    for r in run["results"]:
        if r["status"] != "BUY" or "entry" not in r:
            continue
        key = f"{s}|{r['symbol']}"
        if hist["trades"].get(key, {}).get("outcome") in FINISHED:
            continue                                   # a finished trade is never rewritten
        t = {"session": s, "symbol": r["symbol"], "ticker": r["ticker"], "entry": r["entry"], "stop": r["stop"],
             "first_hour_pct": r["first_hour_pct"], "outcome": r.get("outcome")}
        if r.get("exit") is not None:
            t.update({"exit": r["exit"], "exit_time": r.get("exit_time"), "ret_pct": r["ret_pct"],
                      "net_10k": net_per_10k(r["entry"], r["exit"])})
        hist["trades"][key] = t
    keep = sorted(hist["sessions"] | {t["session"]: 1 for t in hist["trades"].values()})[-keep_days:]
    trades = sorted((t for t in hist["trades"].values() if t["session"] in keep), key=lambda t: (t["session"], t["ticker"]))
    return {"sessions": {k: v for k, v in hist["sessions"].items() if k in keep}, "trades": trades}


def build(data, ctx, symbols: list[str], now: datetime, data_dir: Path, pages_url: str | None) -> dict:
    run = evaluate(data, ctx, symbols, now)
    prev = _fetch_json(f"{pages_url.rstrip('/')}/data/momentum_history.json") if pages_url else None
    hist = update_history(prev, run)
    (data_dir / "momentum.json").write_text(json.dumps(run, separators=(",", ":"), default=str))
    (data_dir / "momentum_history.json").write_text(json.dumps(hist, separators=(",", ":"), default=str))
    log.info("momentum: %s, market %s, %d logged trades", run["counts"], run["market"]["status"], len(hist["trades"]))
    return {**run["counts"], "market": run["market"]["status"]}
