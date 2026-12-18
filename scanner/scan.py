"""Category scans: Intraday (15m zones), BTST (60m zones + strong close), Weekly (daily zones)."""
from __future__ import annotations

import logging

import pandas as pd

from .data import completed, weekly
from .zones import (Zone, ZoneParams, absorption, atr, detect_zones, prior_tests, rolling_vwap, score_zone,
                    session_vwap, trend, vwap_relation)

log = logging.getLogger("scanner")

CATEGORIES = {
    "intraday": {"label": "Intraday", "tf": 15, "htf": "D", "sides": ("demand", "supply"),
                 "approach_atr": 1.0, "vwap": "session", "target_cap": 1.0,
                 "parent": "D", "child_tfs": (60, 30, 15), "best_only": True,
                 "hint": "1h / 30m / 15m zones inside daily zones, best zone per stock, daily trend, today's VWAP"},
    "btst": {"label": "BTST", "tf": 60, "htf": "D", "sides": ("demand",), "approach_atr": 0.6,
             "min_close_pos": 0.6, "vwap": "session", "require_vwap": True, "target_cap": 1.5,
             "hint": "60-min demand zones, strong close above VWAP. Check after 2:45 PM"},
    "weekly": {"label": "Weekly", "tf": "D", "htf": "W", "sides": ("demand", "supply"),
               "approach_atr": 1.0, "vwap": "rolling", "target_cap": 4.0, "parent": "W",
               # the weekly zone sets the direction, so the weekly-trend filter is off here (backtest: 0 trades with it)
               # and the NIFTY + BANKNIFTY gate is off (pullbacks into weekly demand happen while the indices are weak)
               "settings": {"require_htf_trend": False, "regime_mode": "off"},
               "hint": "Daily zones inside weekly zones, 20-day VWAP (swing 1-2 weeks)"},
    # "All stocks" tab: plain zones on one timeframe for every scanned stock (same rules for M / W / D)
    "monthly": {"label": "Monthly", "tf": "M", "htf": "self", "sides": ("demand", "supply"),
                "approach_atr": 0.5, "vwap": "rolling", "target_cap": None, "target_cap_tf_atr": 3.0, "all_stocks": True,
                "settings": {"require_htf_trend": False, "regime_mode": "off"},   # no trend / index filters
                "hint": "Monthly zones, all stocks (positional; supply = avoid / exit longs)"},
    "weekly_all": {"label": "Weekly zones", "tf": "W", "htf": "self", "sides": ("demand", "supply"),
                   "approach_atr": 0.5, "vwap": "rolling", "target_cap": None, "target_cap_tf_atr": 3.0,
                   "all_stocks": True, "map": False,
                   "settings": {"require_htf_trend": False, "regime_mode": "off"},
                   "hint": "Weekly zones, all stocks (swing; supply = avoid / exit longs)"},
    "daily_all": {"label": "Daily zones", "tf": "D", "htf": "self", "sides": ("demand", "supply"),
                  "approach_atr": 0.5, "vwap": "rolling", "target_cap": None, "target_cap_tf_atr": 3.0,
                  "all_stocks": True, "map": False,
                  "settings": {"require_htf_trend": False, "regime_mode": "off"},
                  "hint": "Daily zones, all stocks (short swing; supply = avoid / exit longs)"},
}
STATUS_ORDER = {"in_zone": 0, "bouncing": 1, "approaching": 2}
MAX_PRIOR_TESTS = 1      # trade only fresh zones (0) or zones tested once before (1)

# Trade rules (change here; tests and the backtest read the same values)
SETTINGS = {
    "require_htf_trend": True,   # demand only in a higher-timeframe uptrend, supply only in a downtrend
    "confirm_lookback": 3,       # the zone must have been touched within the last N closed candles
    "invalid_atr": 0.25,         # a close beyond distal -/+ this x ATR inside the window cancels the setup
    "wick_min": 0.35,            # rejection candle: lower (demand) / upper (supply) wick >= 35% of its range
    "break_bars": 2,             # alternative trigger: close beyond the high / low of the prior 2 candles
    "stop_atr": 0.35,            # stop = distal -/+ 0.35 x ATR of the zone's timeframe
    "min_stop_atr": 0.75,        # ...but never closer than 0.75 x ATR to the entry (normal noise)
    "min_net_rr": 1.8,           # reward:risk after round-trip costs and slippage
    "cost_capital": 10000,       # trade size used to estimate costs (Rs)
    "slippage_pct": 0.05,        # per side
    "confirm_vol_mult": 1.1,     # confirming candle volume >= 1.1 x its 20-candle average (0 = off)
    "allow_tier_b": False,       # V-turn zones (no true small base candle) are not traded
    "regime_mode": "hard",       # NIFTY + BANKNIFTY alignment: "hard" (aligned only), "size" (1 / 0.5 / 0), "off"
    "parent_zone_mode": "inside",  # Weekly tab: daily zone must lie "inside" a weekly zone of the same kind,
                                   # or just "overlap" it; "off" = no weekly check
}
INDICES = ("YF:^NSEI", "YF:^NSEBANK")
_regime_cache: dict = {}


def _index_state(df: pd.DataFrame, intraday: bool) -> str:
    """'up' / 'down' / 'neutral' for one index. Intraday (15m): close vs EMA20, EMA slope over 5 candles and close
    vs the session's average price (VWAP stand-in: index data has no volume). Daily: close vs EMA20 and its slope."""
    if df is None or len(df) < 26:
        return "unknown"
    e = df["close"].ewm(span=20, adjust=False).mean()
    last, slope = float(df["close"].iloc[-1]), float(e.iloc[-1] - e.iloc[-6])
    up, down = last > e.iloc[-1] and slope > 0, last < e.iloc[-1] and slope < 0
    if intraday:
        day = df[df.index.date == df.index[-1].date()]
        avg = float(((day["high"] + day["low"] + day["close"]) / 3).mean())
        up, down = up and last > avg, down and last < avg
    return "up" if up else "down" if down else "neutral"


def index_regime(data, category: str) -> str:
    """'up' when NIFTY and BANKNIFTY are both up, 'down' when both down, 'mixed' otherwise, 'unknown' if missing."""
    now = data.now()
    key = (id(data), now, category)
    if key in _regime_cache:
        return _regime_cache[key]
    tf = CATEGORIES[category]["tf"]
    intraday = category == "intraday"
    states = []
    for sym in INDICES:
        try:
            raw = data.candles(sym, tf if intraday else "D")
            df = completed(raw, tf, now) if intraday else raw
            states.append(_index_state(df, intraday))
        except Exception:                      # noqa: BLE001 - missing index data -> unknown
            states.append("unknown")
    res = "unknown" if "unknown" in states else states[0] if states[0] == states[1] and states[0] != "neutral" else "mixed"
    if len(_regime_cache) > 5000:
        _regime_cache.clear()
    _regime_cache[key] = res
    return res


def regime_size(regime: str, kind: str, mode: str) -> float:
    """Position-size multiplier for a setup given the index regime: 1 aligned, 0.5 mixed (size mode only), else 0."""
    if mode == "off":
        return 1.0
    if regime == ("up" if kind == "demand" else "down"):
        return 1.0
    return 0.5 if mode == "size" and regime == "mixed" else 0.0


def confirm_volume_ok(df: pd.DataFrame, mult: float, lookback: int = 20) -> bool:
    """Last closed candle volume >= mult x average of the previous `lookback` candles."""
    if not mult:
        return True
    if len(df) < lookback + 1:
        return False
    avg = float(df["volume"].iloc[-lookback - 1:-1].mean())
    return avg > 0 and float(df["volume"].iloc[-1]) >= mult * avg
ACTIONS_TRADE = ("BUY", "SELL")


def confirmation(df: pd.DataFrame, z: Zone, a: float, st: dict | None = None) -> str | None:
    """Has the last CLOSED candle confirmed a reversal from the zone? Returns the trigger name or None.
    Demand: the zone was touched within the last N candles with no close below distal - 0.25 ATR, and either
      'reclaim'  - the last candle closes back above the proximal line (it, or the candle before, was at/below it), or
      'breakout' - the last candle closes above the high of the prior 2 candles, after a touch candle whose lower
                   wick is >= 35% of its range.
    Supply is the mirror."""
    st = {**SETTINGS, **(st or {})}
    n = st["confirm_lookback"]
    if len(df) < max(n, st["break_bars"]) + 1:
        return None
    w = df.iloc[-n:]
    last, prev = df.iloc[-1], df.iloc[-2]
    rng = (w["high"] - w["low"]).replace(0, float("nan"))
    if z.kind == "demand":
        touched = w["low"] <= z.proximal
        if not touched.any() or (w["close"] < z.distal - st["invalid_atr"] * a).any():
            return None
        if last["close"] > z.proximal and (last["low"] <= z.proximal or prev["close"] <= z.proximal):
            return "reclaim"
        wick = (w[["open", "close"]].min(axis=1) - w["low"]) / rng
        prior_high = df["high"].iloc[-1 - st["break_bars"]:-1].max()
        if (touched & (wick >= st["wick_min"])).any() and last["close"] > prior_high and last["close"] > z.proximal:
            return "breakout"
    else:
        touched = w["high"] >= z.proximal
        if not touched.any() or (w["close"] > z.distal + st["invalid_atr"] * a).any():
            return None
        if last["close"] < z.proximal and (last["high"] >= z.proximal or prev["close"] >= z.proximal):
            return "reclaim"
        wick = (w["high"] - w[["open", "close"]].max(axis=1)) / rng
        prior_low = df["low"].iloc[-1 - st["break_bars"]:-1].min()
        if (touched & (wick >= st["wick_min"])).any() and last["close"] < prior_low and last["close"] < z.proximal:
            return "breakout"
    return None


def round_trip_cost(entry: float, exit_: float, side: int, category: str, st: dict | None = None) -> float:
    """Estimated round-trip cost in Rs for a trade of SETTINGS['cost_capital']: charges + slippage both sides.
    Intraday is billed as intraday; BTST and Weekly as delivery."""
    st = {**SETTINGS, **(st or {})}
    if entry <= 0:
        return 0.0
    q = st["cost_capital"] / entry
    buy, sell = (entry, exit_) if side == 1 else (exit_, entry)
    if category == "intraday":
        from .intraday.backtest import intraday_costs
        fees = intraday_costs(buy * q, sell * q)
    else:
        from .btst.config import DEFAULTS
        from .btst.costs import round_trip
        fees = round_trip(buy, sell, q, DEFAULTS["costs"])["total"]
    return fees + (entry + exit_) * q * st["slippage_pct"] / 100


def net_rr(entry: float, stop: float, target: float | None, side: int, category: str,
           st: dict | None = None) -> float | None:
    """(reward - costs) / (risk + costs) for one trade of cost_capital rupees."""
    if not target or entry <= 0 or entry == stop:
        return None
    q = {**SETTINGS, **(st or {})}["cost_capital"] / entry
    reward = abs(target - entry) * q - round_trip_cost(entry, target, side, category, st)
    risk = abs(entry - stop) * q + round_trip_cost(entry, stop, side, category, st)
    return round(reward / risk, 2) if risk > 0 else None


def _status(z: Zone, price: float, a: float, n: int, approach_atr: float) -> str | None:
    if z.bottom <= price <= z.top:
        return "in_zone"
    away = price - z.top if z.kind == "demand" else z.bottom - price   # >0 = on the right side
    if away <= 0:
        return None
    if z.tests and z.last_test_idx >= n - 3 and away <= 1.5 * a:
        return "bouncing"            # touched the zone in the last 3 candles and reacting
    if away <= approach_atr * a:
        return "approaching"
    return None


def _day_stats(daily_raw: pd.DataFrame) -> dict:
    if len(daily_raw) < 12:
        return {"change_pct": 0.0, "close_pos": 0.5, "vol_ratio": 1.0}
    d, prev = daily_raw.iloc[-1], daily_raw.iloc[-2]
    rng = d["high"] - d["low"]
    avg_vol = daily_raw["volume"].iloc[-11:-1].mean()
    return {
        "change_pct": round((d["close"] / prev["close"] - 1) * 100, 2),
        "close_pos": round(float((d["close"] - d["low"]) / rng) if rng > 0 else 0.5, 2),
        "vol_ratio": round(float(d["volume"] / avg_vol) if avg_vol else 1.0, 2),
    }


def drop_breached(zones: list[Zone], bars: pd.DataFrame) -> list[Zone]:
    """Remove zones that candles after the zone scan (the candle still forming) have wicked through:
    below the distal line for demand, above it for supply."""
    if bars is None or not len(bars):
        return zones
    lo, hi = float(bars["low"].min()), float(bars["high"].max())
    return [z for z in zones if not ((z.kind == "demand" and lo < z.distal) or (z.kind == "supply" and hi > z.distal))]


def weekly_zones(daily: pd.DataFrame, now, params: ZoneParams | None = None) -> list[Zone]:
    """Demand / supply zones on completed weekly candles (the week still in progress is left out,
    but its days can still break a zone)."""
    wk = weekly(daily)
    if len(wk) and len(daily) and daily.index[-1].date() < wk.index[-1].date():
        wk = wk.iloc[:-1]                      # this week's Friday has not closed yet
    if len(wk) < 30:
        return []
    this_week = daily[daily.index.normalize() > wk.index[-1].normalize()]
    return drop_breached(detect_zones(wk, params), this_week)


def daily_zones(daily: pd.DataFrame, params: ZoneParams | None = None) -> list[Zone]:
    """Demand / supply zones on completed daily candles (the parent levels for the Intraday tab)."""
    return detect_zones(daily, params) if len(daily) >= 40 else []


PARENT_NAME = {"W": "weekly", "D": "daily"}
TF_NAME = {15: "15m", 30: "30m", 60: "1h", "D": "Daily", "W": "Weekly", "M": "Monthly"}
ACTION_RANK = {"BUY": 0, "SELL": 0, "SETUP_READY": 1, "WATCH": 2, "SKIP_REGIME": 3, "SKIP_FEE_DRAG": 4, "NO_TRADE": 5}


def parent_zone(z: Zone, parents: list[Zone], mode: str) -> Zone | None:
    """The weekly zone of the same kind that contains (mode 'inside') or overlaps (mode 'overlap') daily zone z."""
    for pz in parents:
        if pz.kind != z.kind:
            continue
        if mode == "inside" and pz.bottom <= z.bottom and z.top <= pz.top:
            return pz
        if mode == "overlap" and z.bottom <= pz.top and pz.bottom <= z.top:
            return pz
    return None


def _overlaps(z: Zone, lo: float, hi: float) -> bool:
    return z.bottom <= hi and lo <= z.top


def probability_key(h: dict):
    """Lower sorts first: tradable setups, then zone quality (score + timeframe confluence), then nearest status."""
    return (ACTION_RANK.get(h["action"], 9) > 2, -(h["score"] + 10 * h.get("tf_confluence", 0)),
            ACTION_RANK.get(h["action"], 9), STATUS_ORDER[h["status"]])


def analyse(data, symbol: str, category: str, params: ZoneParams | None = None, settings: dict | None = None,
            tf=None):
    """Returns (hits, context) where context has candles+zones for charting.
    Tabs with child_tfs (Intraday) run every child timeframe inside the parent zones and keep the best zone."""
    cfg = CATEGORIES[category]
    st_ = {**SETTINGS, **cfg.get("settings", {}), **(settings or {})}   # tab overrides, then caller
    tfs = (tf,) if tf is not None else tuple(cfg.get("child_tfs") or (cfg["tf"],))
    shared: dict = {}
    runs, errs = [], []
    for t in tfs:
        try:
            runs.append((t, *_analyse_tf(data, symbol, category, cfg, st_, t, params, shared)))
        except LookupError as e:
            errs.append(e)                      # one missing timeframe must not hide the others
            log.warning("%s %s %s: %s", category, symbol, t, e)
    if errs and len(errs) == len(tfs):
        raise errs[-1]                          # every timeframe failed: report the stock as failed
    runs = [r for r in runs if r[2] is not None]
    if not runs:
        return [], None
    if len(runs) == 1:
        return runs[0][1], runs[0][2]
    hits = []
    for t, hs, _ in runs:                       # confluence: the same area is also a zone on another child timeframe
        for h in hs:
            also = [TF_NAME[t2] for t2, _, c2 in runs if t2 != t and any(
                z.kind == h["kind"] and _overlaps(z, h["zone_bottom"], h["zone_top"]) for z in c2["all_zones"])]
            h["tf_confluence"] = len(also)
            if also:
                h["badges"].append("Also a zone on " + " + ".join(also))
            hits.append(h)
    hits.sort(key=probability_key)
    if cfg.get("best_only"):
        hits = hits[:1]                         # only the highest-probability zone per stock
    pick = hits[0]["tf"] if hits else tfs[-1]
    ctx = next(c for t, _, c in runs if t == pick)
    return hits, ctx


def _analyse_tf(data, symbol: str, category: str, cfg: dict, st_: dict, tf, params, shared: dict):
    now = data.now()
    raw = data.candles(symbol, tf)
    daily_raw = raw if tf == "D" else data.candles(symbol, "D")
    df = completed(raw, tf, now)
    if len(df) < 40:
        return [], None
    price = float(raw["close"].iloc[-1])
    daily = completed(daily_raw, "D", now)
    htf = weekly(daily) if cfg["htf"] == "W" else df if cfg["htf"] == "self" else daily
    htf_trend = trend(htf, 10 if cfg["htf"] in ("W", "self") else 20)
    a = float(atr(df).iloc[-1])
    daily_atr = float(atr(daily).iloc[-1]) if len(daily) > 15 else None
    max_move = cfg["target_cap"] * daily_atr if daily_atr and cfg["target_cap"] else None   # realistic move for this horizon
    if cfg.get("target_cap_tf_atr"):
        max_move = cfg["target_cap_tf_atr"] * a          # Monthly: at most 3 monthly ATRs
    vw_series = session_vwap(raw) if cfg["vwap"] == "session" else rolling_vwap(daily_raw, 20)
    vw = float(vw_series.iloc[-1]) if len(vw_series) and pd.notna(vw_series.iloc[-1]) else None
    zones = drop_breached(detect_zones(df, params), raw[raw.index > df.index[-1]])   # forming candle can break too
    parents: list[Zone] = []
    pmode = st_["parent_zone_mode"] if cfg.get("parent") else "off"
    parent_of: dict[int, Zone] = {}
    ptf = cfg.get("parent")
    if pmode != "off":
        if "parents" not in shared:                           # 1) mark the higher-timeframe demand / supply zones
            shared["parents"] = weekly_zones(daily, now, params) if ptf == "W" else daily_zones(daily, params)
            shared["parents"] = drop_breached(shared["parents"], daily_raw[daily_raw.index > daily.index[-1]])
        parents = shared["parents"]
        for z in zones:                                       # 2) lower-timeframe zones inside them
            pz = parent_zone(z, parents, pmode)
            if pz is not None:
                parent_of[id(z)] = pz
    for z in zones:
        z.score = score_zone(z, htf_trend, vwap_relation(z, price, vw), prior_tests(z, len(df)))
    day = _day_stats(daily_raw)
    regime = index_regime(data, category) if st_["regime_mode"] != "off" else "off"
    vol_ok = confirm_volume_ok(df, st_["confirm_vol_mult"])

    best: dict[str, dict] = {}
    for z in zones:
        if z.kind not in cfg["sides"]:
            continue
        st = _status(z, price, a, len(df), cfg["approach_atr"])
        if not st:
            continue
        prior = prior_tests(z, len(df))
        if prior > MAX_PRIOR_TESTS:
            continue
        aligned = (z.kind == "demand" and htf_trend == "up") or (z.kind == "supply" and htf_trend == "down")
        if st_["require_htf_trend"] and not aligned:
            continue                            # hard filter: no counter-trend (or neutral-trend) setups
        if z.tier == "B" and not st_["allow_tier_b"]:
            continue                            # V-turn zone: lower quality, not traded
        pz = parent_of.get(id(z))
        if pmode != "off" and pz is None:
            continue                            # must sit inside a parent (weekly / daily) zone
        vrel = vwap_relation(z, price, vw)
        if cfg.get("require_vwap") and vrel == "against":
            continue                            # BTST: must hold above VWAP
        badges = []
        if cfg.get("min_close_pos") is not None:
            if day["close_pos"] < cfg["min_close_pos"]:
                continue
            badges.append("Strong close")
        if vrel == "zone":
            badges.append("VWAP in zone")
        elif vrel == "with":
            badges.append("Above VWAP" if z.kind == "demand" else "Below VWAP")
        absorbed = st != "approaching" and absorption(df, z, a)
        if absorbed:
            badges.append("Absorption")
        if day["vol_ratio"] >= 1.5:
            badges.append(f"Day vol {day['vol_ratio']:.1f}x")
        badges.append("Fresh" if prior == 0 else "Tested once")
        if aligned:
            badges.append("With trend")

        trigger = confirmation(df, z, a, st_) if st != "approaching" else None
        sgn = 1 if z.kind == "demand" else -1
        entry = price if st != "approaching" else z.proximal      # approaching: the plan if the zone is reached
        stop = z.distal - sgn * st_["stop_atr"] * a                # volatility-scaled stop beyond the zone
        if abs(entry - stop) < st_["min_stop_atr"] * a:
            stop = entry - sgn * st_["min_stop_atr"] * a
        if z.kind == "demand":
            opp = [x.proximal for x in zones if x.kind == "supply" and x.proximal > entry]
            target = min(opp) if opp else None
        else:
            opp = [x.proximal for x in zones if x.kind == "demand" and x.proximal < entry]
            target = max(opp) if opp else None
        risk = abs(entry - stop)
        if target is None and risk > 0:      # no opposite zone: recent swing extreme, else 2R
            recent = df.iloc[-60:]
            if z.kind == "demand":
                swing = float(recent["high"].max())
                target = swing if swing > entry + risk else entry + 2 * risk
            else:
                swing = float(recent["low"].min())
                target = swing if swing < entry - risk else entry - 2 * risk
        if target is not None and max_move and abs(target - entry) > max_move:
            target = entry + max_move if z.kind == "demand" else entry - max_move
        rr = round(abs(target - entry) / risk, 2) if target and risk > 0 else None
        nrr = net_rr(entry, stop, target, sgn, category, st_)
        size = regime_size(regime, z.kind, st_["regime_mode"])
        if nrr is None or nrr < st_["min_net_rr"]:
            action = "SKIP_FEE_DRAG" if rr and rr >= st_["min_net_rr"] else "NO_TRADE"
        elif size == 0:
            action = "SKIP_REGIME"             # NIFTY / BANKNIFTY not aligned with this trade
        elif trigger and vol_ok:
            action = "BUY" if z.kind == "demand" else "SELL"       # confirmed reversal from the zone
        elif st == "approaching":
            action = "WATCH"                   # not at the zone yet
        else:
            action = "SETUP_READY"             # at the zone, waiting for a confirming close
        if trigger and not vol_ok:
            badges.append("Confirming candle volume low")
        if z.tier == "B":
            badges.append("Tier B (V-turn)")
        if pz is not None:
            badges.append(f"Inside {PARENT_NAME[ptf]} {pz.kind} {pz.bottom:,.2f}–{pz.top:,.2f}")
        if regime not in ("off",):
            badges.append({"up": "Indices up", "down": "Indices down", "mixed": "Indices mixed"}.get(regime, "Index data n/a"))
        if trigger and vol_ok:
            badges.append("Confirmed: " + ("close back above zone" if trigger == "reclaim" and sgn == 1 else
                                          "close back below zone" if trigger == "reclaim" else "wick + breakout"))

        hit = {
            "symbol": symbol, "ticker": symbol.split(":", 1)[1], "price": round(price, 2),
            **day, "kind": z.kind, "status": st, "pattern": z.pattern,
            "zone_top": round(z.top, 2), "zone_bottom": round(z.bottom, 2),
            "distance_pct": round((price - z.proximal) / price * 100, 2),
            "tests": z.tests, "prior_tests": prior, "freshness": "fresh" if prior == 0 else "single",
            "action": action, "base_count": z.base_count, "leg_strength": round(z.leg_strength, 2),
            "leg_count": z.leg_count, "bos_level": round(z.bos_level, 2) if z.bos_level is not None else None,
            "score": z.score, "trend": htf_trend, "formed_at": z.formed_at.isoformat(),
            "entry": round(entry, 2), "stop": round(stop, 2),
            "target": round(target, 2) if target else None, "rr": rr, "net_rr": nrr,
            "trigger": trigger if vol_ok else None, "tier": z.tier, "regime": regime, "size_mult": size,
            "tf": tf, "tf_label": TF_NAME[tf],
            "parent_zone": ({"tf": ptf, "kind": pz.kind, "top": round(pz.top, 2), "bottom": round(pz.bottom, 2),
                             "pattern": pz.pattern, "tests": pz.tests} if pz is not None else None),
            "badges": badges,
            "vwap": round(vw, 2) if vw else None, "vwap_rel": vrel,
            "leg_volume": round(z.leg_volume, 2) if z.leg_volume is not None else None,
            "absorption": absorbed,
            "vwap_ok": vrel in ("with", "zone"),
            "volume_ok": (z.leg_volume or 0) >= 1.5 or absorbed,
        }
        prev = best.get(z.kind)        # one zone per side per stock: the nearest / best status
        if prev is None or (STATUS_ORDER[st], -z.score) < (STATUS_ORDER[prev["status"]], -prev["score"]):
            best[z.kind] = hit

    tradable = [z for z in zones if prior_tests(z, len(df)) <= MAX_PRIOR_TESTS
                and (pmode == "off" or id(z) in parent_of)]
    ctx = {"df": df.iloc[-150:], "zones": [z for z in tradable if z.formed_idx >= len(df) - 400],
           "price": price, "trend": htf_trend, "tf": tf, "offset": max(0, len(df) - 150),
           "vwap": vw_series.reindex(df.index[-150:]), "atr": a, "n": len(df), "day": day,
           "approach_atr": cfg["approach_atr"],
           "all_zones": zones if pmode == "off" else [z for z in zones if id(z) in parent_of],
           "parent_zones": parents, "parent_tf": ptf}
    return list(best.values()), ctx


def _zone_row(z: Zone, price: float, a: float, n: int, approach_atr: float) -> dict:
    st = _status(z, price, a, n, approach_atr) or "far"
    return {"kind": z.kind, "pattern": z.pattern, "top": round(z.top, 2), "bottom": round(z.bottom, 2),
            "status": st, "distance_pct": round((price - z.proximal) / price * 100, 2),
            "tests": z.tests, "prior_tests": prior_tests(z, n), "score": z.score, "base_count": z.base_count,
            "leg_strength": round(z.leg_strength, 2), "tier": z.tier, "formed_at": z.formed_at.isoformat()}


def zone_map(data, symbol: str, category: str, params: ZoneParams | None = None) -> dict | None:
    """All valid zones of one stock on one timeframe, independent of the scan filters: the nearest demand zone
    at/below price and nearest supply zone at/above price, every zone sorted by distance, any actionable setup
    (with entry/stop/target) the category scan found, and chart data."""
    hits, ctx = analyse(data, symbol, category, params)
    if ctx is None:
        return None
    price, a, n = ctx["price"], ctx["atr"], ctx["n"]
    valid = [z for z in ctx["all_zones"] if prior_tests(z, n) <= MAX_PRIOR_TESTS]   # fresh or tested once
    rows = [_zone_row(z, price, a, n, ctx["approach_atr"]) for z in valid]
    rows = [r for r in rows if (r["kind"] == "demand" and r["bottom"] <= price) or (r["kind"] == "supply" and r["top"] >= price)]
    rows.sort(key=lambda r: abs(r["distance_pct"]) if r["status"] != "in_zone" else -1)
    dem = [r for r in rows if r["kind"] == "demand"]
    sup = [r for r in rows if r["kind"] == "supply"]
    return {"tf": ctx["tf"], "price": round(price, 2), "trend": ctx["trend"],
            "demand": dem[0] if dem else None, "supply": sup[0] if sup else None,
            "zones": rows[:8], "setups": hits, "chart": _chart(symbol, ctx, valid)}


def _chart(symbol: str, ctx: dict, zones: list | None = None) -> dict:
    df, off = ctx["df"], ctx["offset"]
    zones = ctx["zones"] if zones is None else zones
    return {
        "symbol": symbol, "tf": ctx["tf"], "price": ctx["price"], "trend": ctx["trend"],
        "candles": [[t.isoformat(), *(round(float(v), 2) for v in (r.open, r.high, r.low, r.close))]
                    for t, r in df.iterrows()],
        "vwap": [None if pd.isna(v) else round(float(v), 2) for v in ctx["vwap"]],
        "zones": [{"kind": z.kind, "pattern": z.pattern, "top": round(z.top, 2), "bottom": round(z.bottom, 2),
                   "start": max(0, z.formed_idx - z.leg_count + 1 - z.base_count - off), "tests": z.tests,
                   "score": z.score} for z in zones],
        "parent_tf": ctx.get("parent_tf"),
        "parent_zones": [{"kind": z.kind, "top": round(z.top, 2), "bottom": round(z.bottom, 2), "pattern": z.pattern}
                         for z in ctx.get("parent_zones") or []],
    }


class Scanner:
    def __init__(self, data, universe: list[str], params: ZoneParams | None = None):
        self.data, self.universe, self.params = data, universe, params
        self.last_errors: dict[str, int] = {}

    def scan(self, category: str) -> dict:
        hits, errors = [], []
        for sym in self.universe:
            try:
                h, _ = analyse(self.data, sym, category, self.params)
                hits.extend(h)
            except Exception as e:  # noqa: BLE001 - one bad symbol must not kill the scan
                log.warning("%s %s: %s", category, sym, e)
                errors.append(f"{sym}: {e}")
        hits.sort(key=lambda x: (STATUS_ORDER[x["status"]], -x["score"]))
        self.last_errors[category] = len(errors)
        res = {"category": category, **{k: CATEGORIES[category][k] for k in ("label", "hint")},
               "all_stocks": CATEGORIES[category].get("all_stocks", False),
               "updated_at": self.data.now().isoformat(timespec="seconds"),
               "scanned": len(self.universe), "hits": hits, "errors": errors[:20]}
        return res

    def chart(self, symbol: str, category: str) -> dict:
        _, ctx = analyse(self.data, symbol, category, self.params)
        if ctx is None:
            return {"candles": [], "zones": []}
        return _chart(symbol, ctx)

