"""Intraday Trade Validation Engine.

validate() runs every check for one instrument and returns a result with:
  decision  BUY | SELL | NO TRADE
  score     0-100 setup quality (NOT a probability of profit)
  checks    list of {category, name, status PASS/FAIL/WARN/UNAVAILABLE/NA, mandatory, detail}
  plan      entry, stop, targets, R:R, quantity
  report    plain-language explanation

A mandatory check that FAILs or is UNAVAILABLE forces NO TRADE regardless of score.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time as dtime

import numpy as np
import pandas as pd

from .derivatives import analyse_chain
from .indicators import adx, atr, day_rvol, ema, macd, rsi, session_vwap, supertrend
from .levels import compute_levels, nearest
from .price_action import analyse_price_action
from .risk import account_checks, plan_trade, position_size
from .market import SECTOR_OF

WEIGHTS = {"market": 15, "technical": 20, "price_action": 20, "levels": 10, "volume": 10,
           "derivatives": 10, "risk": 15}
CATEGORY_LABEL = {"data": "Data quality", "market": "Market direction", "technical": "Technical indicators",
                  "price_action": "Price action", "levels": "Support & resistance", "volume": "Volume & liquidity",
                  "derivatives": "F&O / derivatives", "risk": "Risk management", "events": "Events"}
PTS = {"PASS": 1.0, "WARN": 0.5, "FAIL": 0.0, "UNAVAILABLE": 0.0}


@dataclass
class Instrument:
    symbol: str                       # e.g. NSE:INFY or IDX:NIFTY
    df15: pd.DataFrame                # completed 15-min candles (price)
    vdf15: pd.DataFrame | None        # completed 15-min candles with volume (stock itself, or ETF proxy)
    daily: pd.DataFrame               # completed daily candles (today excluded during market hours)
    daily_raw: pd.DataFrame           # daily incl. today's forming candle
    is_index: bool = False
    fno: bool = False
    sector: dict = field(default_factory=dict)
    events: dict = field(default_factory=lambda: {"status": "WARN", "detail": "events not checked"})
    chain: dict | None = None         # normalised option chain, if fetched
    chain_attempted: bool = False

    @property
    def ticker(self):
        return self.symbol.split(":", 1)[-1]


def _t(s: str) -> dtime:
    h, m = s.split(":")
    return dtime(int(h), int(m))


class Checks(list):
    def add(self, category, cid, name, status, detail="", mandatory=False, value=None):
        self.append({"category": category, "id": cid, "name": name, "status": status, "detail": detail,
                     "mandatory": mandatory, "value": value})
        return status

    def get(self, cid):
        return next((c for c in self if c["id"] == cid), None)


def _data_quality(inst: Instrument, now: datetime, cfg: dict, checks: Checks) -> bool:
    df = inst.df15
    if df is None or df.empty or len(df) < 60:
        checks.add("data", "data_complete", "Price data complete", "UNAVAILABLE",
                   "missing or too little 15-min history (need 60 completed candles)", True)
        return False
    last = df.index[-1]
    age = (now - (last + pd.Timedelta(minutes=15))).total_seconds() / 60
    in_session = now.weekday() < 5 and dtime(9, 15) <= now.time() <= dtime(15, 30)
    tail = df.iloc[-60:]
    bad = (tail[["open", "high", "low", "close"]].isna().any(axis=1) | (tail["high"] < tail["low"])
           | (tail["high"] < tail[["open", "close"]].max(axis=1)) | (tail["low"] > tail[["open", "close"]].min(axis=1)))
    ok_ohlc = checks.add("data", "data_consistent", "Candle data consistent", "FAIL" if bad.any() else "PASS",
                         f"{int(bad.sum())} malformed candle(s) in the last 60" if bad.any() else "OHLC values consistent",
                         True)
    fresh = not in_session or age <= cfg["max_data_age_min"]
    checks.add("data", "data_fresh", "Data fresh", "PASS" if fresh else "FAIL",
               f"last completed candle {last:%d %b %H:%M} ({max(age, 0):.0f} min old)" +
               ("" if fresh else f"; older than {cfg['max_data_age_min']} min = stale"), True)
    d_ok = len(inst.daily) >= 20
    checks.add("data", "daily_history", "Daily history", "PASS" if d_ok else "UNAVAILABLE",
               f"{len(inst.daily)} completed daily candles", True)
    return ok_ohlc == "PASS" and fresh and d_ok


def validate(inst: Instrument, market: dict, now: datetime, cfg: dict) -> dict:
    checks = Checks()
    res = {"symbol": inst.symbol, "ticker": inst.ticker, "is_index": inst.is_index, "sector": SECTOR_OF.get(inst.ticker), "evaluated_at": now.isoformat(),
           "market": {"label": market.get("label"), "score": market.get("score")}}

    # ---------------- data quality & trading window ----------------
    data_ok = _data_quality(inst, now, cfg, checks)
    w0, w1 = (_t(x) for x in cfg["entry_window"])
    in_window = now.weekday() < 5 and w0 <= now.time() <= w1
    checks.add("data", "window", "Intraday entry window", "PASS" if in_window else "FAIL",
               f"now {now:%a %H:%M} IST; new entries only {cfg['entry_window'][0]}-{cfg['entry_window'][1]} on weekdays",
               True)
    if not data_ok:
        return _finish(res, checks, None, None, {}, cfg, reason_override="missing, stale or inconsistent data")

    df, vdf = inst.df15, inst.vdf15
    has_vol = vdf is not None and not vdf.empty and vdf["volume"].iloc[-60:].sum() > 0
    price = float(df["close"].iloc[-1])
    res.update(price=round(price, 2), candle_time=df.index[-1].isoformat())
    today = df[df.index.normalize() == df.index[-1].normalize()]

    # ---------------- indicators (15-min, completed candles) ----------------
    c = df["close"]
    e20, e50 = float(ema(c, 20).iloc[-1]), float(ema(c, 50).iloc[-1])
    r = float(rsi(c).iloc[-1])
    ml, ms, mh = (float(x.iloc[-1]) for x in macd(c))
    ad, pdi, mdi = (float(x.iloc[-1]) for x in adx(df))
    a15 = float(atr(df).iloc[-1])
    _, st_dir = supertrend(df)
    st_d = int(st_dir.iloc[-1])
    vwap = None
    if has_vol:
        vtoday = vdf[vdf.index.normalize() == vdf.index[-1].normalize()]
        vw = session_vwap(vtoday)
        vwap_proxy_ratio = float(price / vtoday["close"].iloc[-1]) if inst.is_index else 1.0
        vwap = float(vw.iloc[-1]) * vwap_proxy_ratio if len(vw) else None
    daily_atr = float(atr(inst.daily).iloc[-1]) if len(inst.daily) > 15 else None
    rvol = day_rvol(vdf) if has_vol else None
    ind = {"vwap": vwap, "ema20": e20, "ema50": e50, "rsi": r, "macd": ml, "macd_signal": ms, "macd_hist": mh,
           "adx": ad, "plus_di": pdi, "minus_di": mdi, "atr15": a15, "daily_atr": daily_atr,
           "supertrend": "bullish" if st_d > 0 else "bearish", "rvol": rvol}
    res["indicators"] = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in ind.items()}

    # ---------------- candidate direction ----------------
    votes = [np.sign(price - vwap) if vwap else 0, np.sign(e20 - e50), st_d, np.sign(mh)]
    vs = int(sum(votes))
    direction = 1 if vs >= 3 else -1 if vs <= -3 else 0
    lean = direction or (1 if vs > 0 else -1 if vs < 0 else (1 if (market.get("score") or 0) >= 0 else -1))
    word = "BUY" if lean > 0 else "SELL"
    res["lean"] = word
    checks.add("technical", "direction", "Clear directional bias",
               "PASS" if direction else "FAIL",
               f"VWAP/EMA/Supertrend/MACD votes {vs:+d} of 4 (need 3 aligned)", True)

    # ---------------- 1. market direction ----------------
    ms_ = market.get("score")
    if not market.get("available"):
        checks.add("market", "market_dir", "Market direction", "UNAVAILABLE",
                   "NIFTY data unavailable, so the market direction cannot be judged", True)
        mfrac = 0.0
    else:
        aligned = ms_ >= 20 if lean > 0 else ms_ <= -20
        strong = ms_ >= 50 if lean > 0 else ms_ <= -50
        opposed = ms_ <= -20 if lean > 0 else ms_ >= 20
        st_ = "PASS" if aligned else "FAIL"
        checks.add("market", "market_dir", "Market direction", st_,
                   f"market {market['label']} ({ms_:+.0f}); a {word} needs "
                   f"{'Bullish' if lean > 0 else 'Bearish'} or stronger" +
                   ("; market and stock trends conflict" if opposed else ""), True, ms_)
        mfrac = 1.0 if strong else 0.8 if aligned else 0.3 if not opposed else 0.0
        if market.get("unavailable"):
            checks.add("market", "market_parts", "Market inputs", "WARN",
                       "unavailable: " + ", ".join(market["unavailable"]) + " (weights redistributed)")
    sec = inst.sector or {}
    if sec.get("status") == "OK":
        s_al = sec["score"] * lean
        checks.add("market", "sector", f"Sector ({sec['sector']})", "PASS" if s_al >= 0.25 else "FAIL" if s_al <= -0.25 else "WARN",
                   f"sector trend {sec['score']:+.2f}, day {sec['change_pct']:+.2f}%" if sec.get("change_pct") is not None
                   else f"sector trend {sec['score']:+.2f}")
        sfrac = 1.0 if s_al >= 0.25 else 0.0 if s_al <= -0.25 else 0.5
    elif sec.get("status") == "UNAVAILABLE":
        checks.add("market", "sector", f"Sector ({sec.get('sector')})", "UNAVAILABLE", "sector index data unavailable")
        sfrac = 0.0
    else:
        sfrac = None
    cat_frac = {"market": mfrac if sfrac is None else 0.8 * mfrac + 0.2 * sfrac}

    # ---------------- 2. technical indicators ----------------
    def dirpass(cond_bull, cond_bear):
        return "PASS" if (cond_bull if lean > 0 else cond_bear) else "FAIL"

    tech = []
    if vwap is None:
        tech.append(checks.add("technical", "vwap", "VWAP", "UNAVAILABLE", "no volume data to compute VWAP", True))
    else:
        tech.append(checks.add("technical", "vwap", "VWAP", dirpass(price > vwap, price < vwap),
                               f"price {price:.2f} {'above' if price > vwap else 'below'} VWAP {vwap:.2f}"
                               + (" (via index ETF volume)" if inst.is_index else ""), True, round(vwap, 2)))
    tech.append(checks.add("technical", "ema_trend", "EMA 20 / 50", dirpass(e20 > e50, e20 < e50),
                           f"EMA20 {e20:.2f} {'>' if e20 > e50 else '<'} EMA50 {e50:.2f}", True))
    tech.append(checks.add("technical", "ema20", "Price vs EMA 20", dirpass(price > e20, price < e20),
                           f"price {'above' if price > e20 else 'below'} EMA20"))
    if lean > 0:
        rs = "PASS" if 55 <= r <= 75 else "WARN" if 50 <= r < 55 or 75 < r <= 80 else "FAIL"
        rdesc = "momentum zone 55-75" + ("; overbought" if r > 75 else "")
    else:
        rs = "PASS" if 25 <= r <= 45 else "WARN" if 45 < r <= 50 or 20 <= r < 25 else "FAIL"
        rdesc = "momentum zone 25-45" + ("; oversold" if r < 25 else "")
    tech.append(checks.add("technical", "rsi", "RSI (14)", rs, f"RSI {r:.1f} ({rdesc})", value=round(r, 1)))
    di_ok = pdi > mdi if lean > 0 else mdi > pdi
    ads = "PASS" if ad >= 25 and di_ok else "WARN" if ad >= 20 and di_ok else "FAIL"
    tech.append(checks.add("technical", "adx", "ADX (14)", ads,
                           f"ADX {ad:.1f} (>=25 strong, <20 no trend); +DI {pdi:.1f} / -DI {mdi:.1f}", value=round(ad, 1)))
    mcs = "PASS" if ((ml > ms and mh > 0) if lean > 0 else (ml < ms and mh < 0)) else "FAIL"
    tech.append(checks.add("technical", "macd", "MACD", mcs, f"MACD {ml:.2f} vs signal {ms:.2f}, histogram {mh:+.2f}"))
    tech.append(checks.add("technical", "supertrend", "Supertrend (10,3)", dirpass(st_d > 0, st_d < 0),
                           f"Supertrend {'bullish' if st_d > 0 else 'bearish'}", True))
    atr_pct = a15 / price * 100
    med = float((atr(df) / df["close"]).iloc[-400:].median() * 100)
    vs_ = "PASS" if atr_pct <= 2 * med else "WARN"
    tech.append(checks.add("technical", "atr", "ATR (14) volatility", vs_,
                           f"15-min ATR {a15:.2f} ({atr_pct:.2f}% of price; normal ~{med:.2f}%)", value=round(a15, 2)))
    core = all(checks.get(i)["status"] == "PASS" for i in ("vwap", "ema_trend", "supertrend"))
    mom = sum(checks.get(i)["status"] == "PASS" for i in ("rsi", "adx", "macd"))
    checks.add("technical", "tech_confirm", "Technical confirmation", "PASS" if core and mom >= 2 else "FAIL",
               f"VWAP, EMA trend and Supertrend must all agree ({'yes' if core else 'no'}) and at least 2 of "
               f"RSI/ADX/MACD confirm ({mom}/3); no single indicator is enough", True)
    cat_frac["technical"] = float(np.mean([PTS[s] for s in tech]))

    # ---------------- 3. support / resistance + 4. price action ----------------
    lv = compute_levels(today, df, inst.daily)
    levels, info = lv["levels"], lv["info"]
    res["levels"] = {"info": {k: (round(v, 2) if isinstance(v, float) else v) for k, v in info.items()},
                     "list": sorted([x.to_dict() for x in levels], key=lambda d: -d["price"])}
    or_done = len(today) >= 1 and now.time() >= dtime(9, 30)
    if lean > 0:
        keys = [info.get("pdh"), info.get("pwh"), info.get("or_high") if or_done and len(today) > 1 else None]
        keys += [x.price for x in levels if x.name == "Daily swing high"]
    else:
        keys = [info.get("pdl"), info.get("pwl"), info.get("or_low") if or_done and len(today) > 1 else None]
        keys += [x.price for x in levels if x.name == "Daily swing low"]
    pa = analyse_price_action(df, vdf if has_vol else None, lean, [k for k in keys if k], a15, cfg)
    if pa["structure"].get("last_swing_high") is not None and lean > 0:
        pa = analyse_price_action(df, vdf if has_vol else None, lean,
                                  [k for k in keys if k] + [pa["structure"]["last_swing_high"]], a15, cfg)
    elif pa["structure"].get("last_swing_low") is not None and lean < 0:
        pa = analyse_price_action(df, vdf if has_vol else None, lean,
                                  [k for k in keys if k] + [pa["structure"]["last_swing_low"]], a15, cfg)
    s1 = checks.add("price_action", "structure", "Market structure", pa["structure"]["status"], pa["structure"]["detail"])
    s2 = checks.add("price_action", "setup", "Breakout / retest" if lean > 0 else "Breakdown / retest",
                    pa["setup"]["status"], pa["setup"]["detail"])
    s3 = checks.add("price_action", "candle", "Candle confirmation", pa["candle"]["status"], pa["candle"]["detail"])
    s4 = checks.add("price_action", "vol_expansion", "Volume expansion", pa["volume"]["status"], pa["volume"]["detail"],
                    value=pa["volume"].get("value"))
    checks.add("price_action", "pa_confirm", "Price-action confirmation",
               "PASS" if s1 == "PASS" and s2 == "PASS" and s3 == "PASS" else "FAIL",
               ("HH/HL structure" if lean > 0 else "LH/LL structure") + ", confirmed setup and a confirmation candle "
               "are all required", True)
    cat_frac["price_action"] = 0.3 * PTS[s1] + 0.35 * PTS[s2] + 0.15 * PTS[s3] + 0.2 * PTS[s4]

    # ---------------- 5. volume & liquidity ----------------
    if rvol is None:
        checks.add("volume", "rvol", "Relative volume (day)", "UNAVAILABLE", "no volume data")
        rv_frac = 0.0
    else:
        rvs = "PASS" if rvol >= 1.2 else "WARN" if rvol >= cfg["min_day_rvol"] else "FAIL"
        checks.add("volume", "rvol", "Relative volume (day)", rvs,
                   f"today's volume so far {rvol:.2f}x the usual for this time of day"
                   + (" (index ETF proxy)" if inst.is_index else ""), value=round(rvol, 2))
        rv_frac = 1.0 if rvol >= 1.5 else 0.6 if rvol >= 1.0 else 0.3 if rvol >= cfg["min_day_rvol"] else 0.0
    vol_gate = pa["volume"]["status"] == "PASS" and rvol is not None and rvol >= cfg["min_day_rvol"]
    checks.add("volume", "volume_confirm", "Volume confirmation", "PASS" if vol_gate else "FAIL",
               f"signal-candle volume >= {cfg['volume_expansion']}x slot average and day volume >= "
               f"{cfg['min_day_rvol']}x usual", True)
    if inst.is_index:
        checks.add("volume", "liquidity", "Liquidity", "NA", "index: trade via futures/options; option liquidity is "
                   "checked under derivatives")
        cat_frac["volume"] = rv_frac
    else:
        dd = inst.daily.iloc[-20:]
        turnover = float((dd["close"] * dd["volume"]).mean() / 1e7)
        lq = turnover >= cfg["min_turnover_cr"]
        checks.add("volume", "liquidity", "Liquidity", "PASS" if lq else "FAIL",
                   f"20-day average traded value ₹{turnover:,.0f} cr (min ₹{cfg['min_turnover_cr']} cr); "
                   "bid-ask spread not available from the free feed", True, round(turnover))
        cat_frac["volume"] = 0.5 * rv_frac + 0.5 * (1.0 if lq else 0.0)

    # ---------------- volatility & events ----------------
    vix = market.get("vix")
    if vix is None:
        checks.add("market", "vix", "India VIX", "WARN", "VIX unavailable; volatility judged from the stock only")
        vix_ok = True
    else:
        vix_ok = vix <= cfg["vix_max"]
        checks.add("market", "vix", "India VIX", "PASS" if vix <= cfg["vix_warn"] else "WARN" if vix_ok else "FAIL",
                   f"VIX {vix:.2f} (warning above {cfg['vix_warn']}, no trades above {cfg['vix_max']})", value=round(vix, 2))
    day_rng = (info.get("day_high", price) - info.get("day_low", price))
    rng_ok = daily_atr is None or day_rng <= cfg["max_day_range_atr"] * daily_atr
    checks.add("market", "volatility", "Volatility not excessive", "PASS" if vix_ok and rng_ok else "FAIL",
               (f"today's range {day_rng:.2f} = {day_rng / daily_atr:.1f}x daily ATR (max {cfg['max_day_range_atr']}x)"
                if daily_atr else "daily ATR unavailable") + ("" if vix_ok else f"; VIX above {cfg['vix_max']}"), True)
    ev = inst.events or {}
    checks.add("events", "events", "Event / news risk", ev.get("status", "WARN"), ev.get("detail", ""),
               mandatory=ev.get("status") == "FAIL")

    # ---------------- 6. derivatives ----------------
    if not inst.fno and not inst.is_index:
        checks.add("derivatives", "fno", "F&O confirmation", "NA", "not an F&O instrument; weight redistributed")
        d_frac, d_na = None, True
        res["derivatives"] = {"status": "NA"}
    else:
        if not cfg.get("derivatives_enabled"):
            dres = {"status": "UNAVAILABLE", "detail": "derivatives fetching disabled in config", "fraction": 0.0}
        elif not inst.chain_attempted:
            dres = {"status": "UNAVAILABLE", "detail": "option chain not fetched (only fetched for candidates "
                    "that pass the mandatory market and technical gates)", "fraction": 0.0}
        else:
            dres = analyse_chain(inst.chain, lean, now, cfg["max_data_age_min"])
        checks.add("derivatives", "fno", "F&O confirmation (PCR / OI)", dres["status"], dres.get("detail", ""))
        d_frac, d_na = float(dres.get("fraction", 0.0)), False
        res["derivatives"] = dres
    if d_frac is not None:
        cat_frac["derivatives"] = d_frac

    # ---------------- 7. trade plan, R:R, S/R room, sizing, account ----------------
    last = {"low": float(df["low"].iloc[-1]), "high": float(df["high"].iloc[-1])}
    plan = plan_trade(lean, price, pa["setup"], levels, a15, daily_atr, last, cfg)
    if not plan.get("valid"):
        checks.add("risk", "stop", "Predefined stop-loss", "FAIL", plan.get("reason", "invalid"), True)
        checks.add("risk", "rr", "Risk : reward >= 1:%g" % cfg["min_rr"], "FAIL", "no valid plan", True)
        checks.add("levels", "sr_room", "Room to next level", "FAIL", "no valid plan", True)
        cat_frac["risk"], cat_frac["levels"] = 0.0, 0.0
        sizing = {"qty": None}
    else:
        checks.add("risk", "stop", "Predefined stop-loss", "PASS",
                   f"stop {plan['stop']:.2f} ({plan['stop_basis']}), risk {plan['risk_per_unit']:.2f}/unit", True)
        rr = plan["rr"]
        checks.add("risk", "rr", "Risk : reward >= 1:%g" % cfg["min_rr"], "PASS" if rr >= cfg["min_rr"] else "FAIL",
                   f"R:R {rr:.2f} to Target 1 {plan['target1']:.2f} ({plan['target1_basis']})", True, rr)
        bl = plan["blocking_level"]
        blocked = bl is not None and plan["blocking_dist_r"] < 1.0
        opp = "resistance" if lean > 0 else "support"
        checks.add("levels", "sr_room", "Not entering into " + opp, "FAIL" if blocked else "PASS",
                   (f"strong {opp} {bl['name']} {bl['price']:.2f} only {plan['blocking_dist_r']:.1f}R away"
                    if blocked else f"nearest strong {opp}: " +
                    (f"{bl['name']} {bl['price']:.2f} ({plan['blocking_dist_r']:.1f}R away)" if bl else "none nearby")), True)
        mn = plan["nearest_minor"]
        if mn and not mn["strong"] and abs(mn["price"] - price) / plan["risk_per_unit"] < 1.0:
            checks.add("levels", "minor_level", "Minor level ahead", "WARN", f"{mn['name']} {mn['price']:.2f} within 1R")
        room = (plan["blocking_dist_r"] if bl else 3.0)
        cat_frac["levels"] = 1.0 if room >= 3 else 0.7 if room >= 2 else 0.3 if room >= 1 else 0.0
        if checks.get("minor_level"):
            cat_frac["levels"] = max(0.0, cat_frac["levels"] - 0.2)
        cat_frac["risk"] = (1.0 if rr >= 3 else 0.6 + 0.4 * (rr - 2) if rr >= 2 else 0.0)
        sizing = position_size(inst.symbol, inst.is_index, price, plan["risk_per_unit"], cfg)
        qok = bool(sizing.get("qty")) and sizing["qty"] >= 1
        checks.add("risk", "qty", "Position size", "PASS" if qok else "FAIL",
                   (f"{sizing['qty']} units, risking ₹{sizing['actual_risk']:,.0f} of ₹{sizing['risk_amount']:,.0f} "
                    f"allowed ({cfg['risk_pct']}% of ₹{cfg['capital']:,.0f})") if qok else sizing.get("reason", ""), True)
    for ac in account_checks(inst.symbol, cfg):
        checks.add("risk", ac["id"], ac["name"], ac["status"], ac["detail"], True)

    plan = {**plan, **({"qty": sizing.get("qty"), "sizing": sizing} if plan.get("valid") else {})}
    return _finish(res, checks, lean if direction else None, plan, cat_frac, cfg, d_na=d_na)


def _score(cat_frac: dict, d_na: bool) -> tuple[float, dict]:
    w = {k: v for k, v in WEIGHTS.items() if not (k == "derivatives" and d_na)}
    scale = 100 / sum(w.values())
    parts = {k: round(cat_frac.get(k, 0.0) * w[k] * scale, 1) for k in w}
    return round(sum(parts.values()), 1), {k: {"points": parts[k], "max": round(w[k] * scale, 1)} for k in w}


def _finish(res, checks, direction, plan, cat_frac, cfg, d_na=False, reason_override=None):
    score, breakdown = _score(cat_frac, d_na) if cat_frac else (0.0, {})
    failed = [c for c in checks if c["mandatory"] and c["status"] in ("FAIL", "UNAVAILABLE")]
    lean = res.get("lean", "BUY")
    if direction is None or failed or score < cfg["min_score"]:
        decision = "NO TRADE"
    else:
        decision = "BUY" if direction > 0 else "SELL"
    grade = ("High confidence" if score >= 85 else "Good" if score >= 75 else "Weak" if score >= 60 else "Reject")
    reasons = [f"{c['name']}: {c['detail']}" for c in failed]
    if not failed and score < cfg["min_score"]:
        reasons.append(f"score {score} is below the minimum {cfg['min_score']}")
    if reason_override and not reasons:
        reasons.append(reason_override)
    res.update(decision=decision, score=score, grade=grade, score_breakdown=breakdown, checks=list(checks),
               plan=plan or {}, reasons=reasons,
               summary={"passed": sum(c["status"] == "PASS" for c in checks),
                        "failed": sum(c["status"] == "FAIL" for c in checks),
                        "warnings": sum(c["status"] == "WARN" for c in checks),
                        "unavailable": sum(c["status"] == "UNAVAILABLE" for c in checks),
                        "mandatory_failed": len(failed)})
    res["report"] = build_report(res, lean)
    return res


def build_report(res: dict, lean: str) -> dict:
    checks, plan = res["checks"], res.get("plan") or {}
    ok = [c for c in checks if c["status"] == "PASS"]
    bad = [c for c in checks if c["status"] in ("FAIL", "UNAVAILABLE")]
    warn = [c for c in checks if c["status"] == "WARN"]
    setup = next((c for c in checks if c["id"] == "setup"), None)
    why = (f"{res['ticker']} leans {lean}: " +
           (setup["detail"] if setup and setup["status"] != "FAIL" else "indicators lean this way, but no confirmed setup yet"))
    confirms = [f"{c['name']}: {c['detail']}" for c in ok if c["category"] in ("market", "technical", "price_action",
                                                                              "volume", "derivatives")]
    risks = [f"{c['name']}: {c['detail']}" for c in warn]
    inval = []
    if plan.get("valid"):
        inval.append(f"a 15-min close beyond the stop-loss {plan['stop']:.2f}")
        if setup and setup["status"] == "PASS":
            inval.append("a candle closing back through the breakout / retest level")
        inval.append("the market direction turning against the trade (NIFTY / breadth)")
        inval.append("volume drying up while price stalls below Target 1")
    if res["decision"] == "NO TRADE":
        final = ("NO TRADE: " + (f"{len(res['reasons'])} mandatory condition(s) not met" if res["reasons"]
                                 else "conditions not met") + ". A high score never overrides a failed mandatory check.")
    else:
        final = (f"{res['decision']}: all mandatory checks passed and the setup scored {res['score']}/100 "
                 f"({res['grade']}). Score is setup quality, not a probability of profit.")
    return {"why_considered": why, "confirmations": confirms, "passed": [c["name"] for c in ok],
            "failed": [f"{c['name']}: {c['detail']}" for c in bad], "risks": risks, "invalidation": inval,
            "decision": final}
