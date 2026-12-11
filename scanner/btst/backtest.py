"""Historical BTST backtest using the same validation engine as live recommendations.

Point-in-time rules
* features are causal (row t uses rows <= t); weekly/monthly levels from completed periods only
* entry = the session's close (+ slippage); the live system enters ~15:15 with the candle nearly complete
* US cash/futures cues use the previous session; Asian closes (before 13:40 IST) the same session
* earnings / ex-dividend dates are scheduled in advance, so they are known before entry
Limits that are reported with every result
* universe = today's index members (survivorship bias: past members that were dropped are missing)
* historical delivery %, FII/DII, bulk deals and option chains are not available for free, so
  those categories are excluded and decisions use the score re-scaled over the available data
* intraday VWAP is replaced by the daily typical price"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime, time as dtime, timedelta

import numpy as np
import pandas as pd

from ..data import IST
from ..intraday.market import SECTOR_INDEX, SECTOR_OF
from . import features
from . import overnight as on_mod
from .config import load_config
from .costs import round_trip, slipped
from .engine import BtstInput, validate
from .market import CTX, context
from .risk import size

log = logging.getLogger("scanner.btst")

LIMITATIONS = [
    "Survivorship bias: the universe is today's NIFTY 50 list; stocks dropped from the index in the past are not included.",
    "Historical delivery %, FII/DII flows, bulk/block deals and option chains are not available for free, so the backtest "
    "excludes those categories and ranks setups on the score re-scaled over the available data (live BUY needs delivery data).",
    "Entry is simulated at the session close plus slippage; live entries happen around 15:15 with the candle nearly complete.",
    "Intraday VWAP is approximated by the daily typical price; intraday breakout confirmation is not simulated.",
    "Exit rule: gap through stop/target fills at the open; otherwise stop first, then target, otherwise exit at the next close. "
    "Same-day stop-and-target order is unknown on daily bars, so the stop is assumed first (conservative).",
    "Exchange holidays, circuit limits and broker BTST restrictions are not modelled.",
]


def backtest_config(**kw):
    return load_config(score_basis="adjusted", require_delivery_for_buy=False, derivatives_enabled=False,
                       delivery_enabled=False, **kw)


def download(universe: list[str], years: int = 5, dl=None) -> tuple[dict, dict]:
    if dl is None:
        import yfinance as yf
        dl = yf.download
    from ..data import YahooData, _clean
    ymap = {YahooData.to_yahoo(s): s for s in universe}
    cmap = [(v[3:], k) for k, v in CTX.items()] + [(v[3:], f"sector:{k}") for k, v in SECTOR_INDEX.items()]
    raw = dl(tickers=sorted(set(ymap) | {y for y, _ in cmap}), period=f"{years + 1}y", interval="1d", group_by="ticker",
             auto_adjust=False, progress=False, threads=True)
    stocks, ctx = {}, {}
    for y, s in ymap.items():
        try:
            stocks[s] = _clean(raw[y], "D")
        except KeyError:
            pass
    for y, k in cmap:
        try:
            ctx[k] = _clean(raw[y], "D")
        except KeyError:
            pass
    return stocks, ctx


def corporate_events(universe: list[str]) -> tuple[dict, dict]:
    """Past ex-dividend dates (always) and earnings dates (when Yahoo serves them)."""
    import yfinance as yf

    from ..data import YahooData
    divs, earns = {}, {}
    for s in universe:
        t = yf.Ticker(YahooData.to_yahoo(s))
        try:
            divs[s] = [x.date() for x in t.dividends.index]
        except Exception:  # noqa: BLE001
            pass
        try:
            ed = t.get_earnings_dates(limit=40)
            if ed is not None and len(ed):
                earns[s] = sorted({x.date() for x in ed.index})
        except Exception:  # noqa: BLE001
            pass
    return divs, earns


def signals(stocks: dict, ctx: dict, start: date, end: date, cfg: dict, divs: dict | None = None,
            earns: dict | None = None, manual: list | None = None) -> list[dict]:
    divs, earns, manual = divs or {}, earns or {}, manual or []
    feats = {k: features.compute(v) for k, v in ctx.items() if len(v) > 60}
    sf = {s: features.compute(d) for s, d in stocks.items() if len(d) > 260}
    if "nifty" not in feats:
        raise RuntimeError("NIFTY history unavailable")
    days = [d for d in feats["nifty"].index.date if start <= d <= end]
    pos = {s: {d: i for i, d in enumerate(f.index.date)} for s, f in sf.items()}
    masks = {}
    for s, f in sf.items():
        trend = (f.close > f.ema50) & (f.ema20 > f.ema50) & (f.st_dir > 0)
        m = ((f.rvol >= 1.2) & (f.close_pos >= cfg["min_close_pos"]) & (f.chg_pct.abs() < cfg["max_day_move_pct"])
             & (f.turnover_cr20 >= cfg["min_turnover_cr"]) & (f.close >= cfg["min_price"]) & (trend | (f.rvol >= 1.5)))
        masks[s] = set(f.index.date[m.fillna(False).to_numpy()])
    out = []
    for d in days:
        adv = sum(1 for s, f in sf.items() if d in pos[s] and f.chg_pct.iloc[pos[s][d]] > 0)
        dec = sum(1 for s, f in sf.items() if d in pos[s] and f.chg_pct.iloc[pos[s][d]] < 0)
        cands = [s for s in sf if d in masks[s] and d in pos[s] and pos[s][d] + 1 < len(sf[s])]
        if not cands:
            continue
        mkt = context(feats, d, (adv, dec), None, live=False)
        if not mkt.get("available"):
            continue
        m_pts, m_why = on_mod.market_risk(mkt, d, manual, cfg)
        sec_vol = defaultdict(list)
        for s, f in sf.items():
            sec = SECTOR_OF.get(s.split(":")[-1])
            if sec and d in pos[s] and np.isfinite(f.rvol.iloc[pos[s][d]]):
                sec_vol[sec].append(float(f.rvol.iloc[pos[s][d]]))
        now = datetime.combine(d, dtime(15, 20), tzinfo=IST)
        for s in cands:
            f, t = sf[s], pos[s][d]
            sec = SECTOR_OF.get(s.split(":")[-1])
            inp = BtstInput(s, f, t, now, live=False, sector=sec, is_fno=False,
                            earnings=earns.get(s) if earns else None, ex_div=divs.get(s, []),
                            sector_volume=float(np.mean(sec_vol[sec])) if sec in sec_vol else None)
            r = validate(inp, mkt, feats, manual, (m_pts, m_why), cfg)
            if r["decision"] != "BUY":
                continue
            nx = f.iloc[t + 1]
            p = r["plan"]
            out.append({"date": d.isoformat(), "symbol": s, "sector": sec or "Other", "score": r["adjusted_score"],
                        "raw_score": r["score"], "market": mkt["label"], "setup": r.get("setup"), "overnight": r["overnight"]["class"],
                        "entry": p["entry"], "stop": p["stop"], "target1": p["target1"], "risk_per_unit": p["risk_per_unit"],
                        "gap_p95": r["indicators"].get("gap_down_p95"), "next_date": f.index[t + 1].date().isoformat(),
                        "next": {"open": float(nx.open), "high": float(nx.high), "low": float(nx.low), "close": float(nx.close)}})
    return out


def exit_trade(sig: dict, c: dict) -> dict:
    n, stop, t1, e = sig["next"], sig["stop"], sig["target1"], sig["entry"]
    if n["open"] <= stop:
        px, why = n["open"], "gap below stop"
    elif n["open"] >= t1:
        px, why = n["open"], "gap above target"
    elif n["low"] <= stop:
        px, why = stop, "stop"
    elif n["high"] >= t1:
        px, why = t1, "target"
    else:
        px, why = n["close"], "next-day close"
    return {"exit": slipped(px, "sell", c), "fill": slipped(e, "buy", c), "reason": why, "gap_pct": (n["open"] / e - 1) * 100}


def simulate(sigs: list[dict], cfg: dict, capital: float | None = None) -> dict:
    eq = float(capital or cfg["capital"])
    start_eq, peak, max_dd = eq, eq, 0.0
    by_day = defaultdict(list)
    for s in sigs:
        by_day[s["date"]].append(s)
    trades, curve = [], []
    for d in sorted(by_day):
        day = sorted(by_day[d], key=lambda x: -x["score"])
        taken, sectors, exposure, pnl_day = 0, defaultdict(int), 0.0, 0.0
        for s in day:
            if taken >= cfg["max_open_btst"] or sectors[s["sector"]] >= cfg["max_per_sector"]:
                continue
            c2 = {**cfg, "capital": eq}
            z = size({"entry": s["entry"], "risk_per_unit": s["risk_per_unit"], "target1": s["target1"]},
                     s.get("gap_p95"), c2, exposure)
            if z["qty"] < 1:
                continue
            x = exit_trade(s, cfg["costs"])
            rt = round_trip(x["fill"], x["exit"], z["qty"], cfg["costs"])
            trades.append({**{k: s[k] for k in ("date", "symbol", "sector", "score", "market", "setup", "overnight", "entry", "stop", "target1")},
                           "qty": z["qty"], "fill": round(x["fill"], 2), "exit": round(x["exit"], 2), "exit_reason": x["reason"],
                           "gap_pct": round(x["gap_pct"], 2), "costs": rt["total"], "gross": rt["gross_pnl"], "net": rt["net_pnl"],
                           "ret_pct": round(rt["net_pnl"] / eq * 100, 3)})
            exposure += z["capital_required"]
            sectors[s["sector"]] += 1
            taken += 1
            pnl_day += rt["net_pnl"]
        eq += pnl_day
        peak = max(peak, eq)
        max_dd = max(max_dd, (peak - eq) / peak * 100)
        curve.append([d, round(eq, 2)])
    return {"trades": trades, "curve": curve, "start_equity": start_eq, "end_equity": round(eq, 2), "max_dd_pct": round(max_dd, 2)}


def _stats(tr: list[dict]) -> dict:
    if not tr:
        return {"trades": 0}
    net = np.array([t["net"] for t in tr])
    wins, losses = net[net > 0], net[net <= 0]
    return {"trades": len(tr), "wins": int(len(wins)), "losses": int(len(losses)),
            "win_rate": round(len(wins) / len(tr) * 100, 1), "avg_profit": round(float(wins.mean()), 2) if len(wins) else 0.0,
            "avg_loss": round(float(losses.mean()), 2) if len(losses) else 0.0,
            "profit_factor": round(float(wins.sum() / -losses.sum()), 2) if losses.sum() < 0 else None,
            "net_pnl": round(float(net.sum()), 2), "costs": round(sum(t["costs"] for t in tr), 2)}


def summarise(sim: dict, label: str) -> dict:
    tr = sim["trades"]
    out = {"label": label, **_stats(tr), "max_drawdown_pct": sim["max_dd_pct"], "avg_holding_sessions": 1.0 if tr else None,
           "return_pct": round((sim["end_equity"] / sim["start_equity"] - 1) * 100, 2)}
    groups = {}
    for key, fn in (("by_sector", lambda t: t["sector"]), ("by_market", lambda t: t["market"]),
                    ("by_score", lambda t: "90+" if t["score"] >= 90 else "85-89" if t["score"] >= 85 else "80-84"),
                    ("by_gap", lambda t: "gap-up open" if t["gap_pct"] > 0.05 else "gap-down open" if t["gap_pct"] < -0.05 else "flat open"),
                    ("by_exit", lambda t: t["exit_reason"]), ("by_setup", lambda t: t["setup"] or "-")):
        g = defaultdict(list)
        for t in tr:
            g[fn(t)].append(t)
        groups[key] = {k: _stats(v) for k, v in sorted(g.items())}
    out.update(groups)
    return out


def run(stocks: dict, ctx: dict, years=(1, 3, 5), cfg: dict | None = None, divs=None, earns=None, end: date | None = None) -> dict:
    cfg = cfg or backtest_config()
    end = end or max(f.index[-1].date() for f in ctx.values()) - timedelta(days=1)
    start = end - timedelta(days=int(365.25 * max(years)))
    sigs = signals(stocks, ctx, start, end, cfg, divs, earns)
    results = []
    for y in years:
        s0 = (end - timedelta(days=int(365.25 * y))).isoformat()
        sub = [s for s in sigs if s["date"] >= s0]
        first = min((f.index[0].date() for f in stocks.values()), default=end)
        label = f"{y} year" + ("s" if y > 1 else "")
        if first.isoformat() > s0:
            label += f" (data from {first})"
        sim = simulate(sub, cfg)
        res = summarise(sim, label)
        res["curve"] = sim["curve"][::max(1, len(sim["curve"]) // 150)]
        res["recent_trades"] = sim["trades"][-25:]
        results.append(res)
    return {"generated": datetime.now(IST).isoformat(timespec="seconds"), "start": start.isoformat(), "end": end.isoformat(),
            "universe": len(stocks), "signals": len(sigs), "earnings_dates": "included" if earns else "unavailable (not in backtest)",
            "assumptions": {"capital": cfg["capital"], "risk_pct": cfg["risk_pct"], "max_open": cfg["max_open_btst"],
                            "buy_score_adjusted": cfg["buy_score"], "costs": cfg["costs"]},
            "limitations": LIMITATIONS, "windows": results}
