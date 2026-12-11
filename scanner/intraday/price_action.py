"""Price-action validation: structure, breakout/breakdown with candle-close confirmation,
retests, candle patterns and volume expansion. Uses completed candles only."""
from __future__ import annotations

import pandas as pd

from ..zones import ZoneParams, detect_zones
from .indicators import slot_rvol, swings


def structure(df: pd.DataFrame, direction: int) -> dict:
    """HH+HL (bullish) or LH+LL (bearish) from the last two confirmed swings."""
    sh, sl = swings(df.iloc[-80:], 2, 2)
    if len(sh) < 2 or len(sl) < 2:
        return {"status": "UNAVAILABLE", "detail": "not enough confirmed swings"}
    hh, hl = sh[-1][1] > sh[-2][1], sl[-1][1] > sl[-2][1]
    lh, ll = sh[-1][1] < sh[-2][1], sl[-1][1] < sl[-2][1]
    if direction > 0:
        ok, half, label = hh and hl, hh or hl, "Higher high + higher low"
    else:
        ok, half, label = lh and ll, lh or ll, "Lower high + lower low"
    detail = (f"swing highs {sh[-2][1]:.2f} -> {sh[-1][1]:.2f}, swing lows {sl[-2][1]:.2f} -> {sl[-1][1]:.2f}")
    return {"status": "PASS" if ok else "WARN" if half else "FAIL",
            "detail": (label + ": " if ok else "") + detail,
            "last_swing_high": sh[-1][1], "last_swing_low": sl[-1][1]}


def find_breakout(df: pd.DataFrame, levels: list[float], direction: int, a: float, lookback: int = 8) -> dict | None:
    """Most recent candle (within `lookback`) that CLOSED beyond a level by >= 0.1 ATR after
    the previous candle closed on the other side. Confirmed only if at least one later
    candle also closed beyond the level; any later close back through it = false breakout."""
    c, lo, hi = df["close"].to_numpy(float), df["low"].to_numpy(float), df["high"].to_numpy(float)
    n = len(df)
    best = None
    for L in levels:
        for i in range(max(1, n - lookback), n):
            crossed = (c[i] > L + 0.1 * a and c[i - 1] <= L) if direction > 0 else (c[i] < L - 0.1 * a and c[i - 1] >= L)
            if not crossed:
                continue
            after = c[i + 1:]
            failed = bool(((after < L) if direction > 0 else (after > L)).any())
            retest = any((lo[j] <= L + 0.25 * a and c[j] > L) if direction > 0 else (hi[j] >= L - 0.25 * a and c[j] < L)
                         for j in range(i + 1, n))
            cand = {"level": float(L), "bar": i, "time": df.index[i], "failed": failed,
                    "follow_through": len(after) >= 1 and not failed, "retest": retest and not failed}
            if best is None or i > best["bar"] or (i == best["bar"] and abs(L - c[-1]) < abs(best["level"] - c[-1])):
                best = cand
    return best


def candle_confirmation(df: pd.DataFrame, direction: int) -> dict:
    o, h, l, c = (float(df[k].iloc[-1]) for k in ("open", "high", "low", "close"))
    po, pc = float(df["open"].iloc[-2]), float(df["close"].iloc[-2])
    rng = h - l
    if rng <= 0:
        return {"status": "FAIL", "detail": "flat candle"}
    body = abs(c - o)
    pos = (c - l) / rng
    if direction > 0:
        strong = c > o and body >= 0.5 * rng and pos >= 0.67
        engulf = c > o and pc < po and c >= po and o <= pc
        hammer = (min(o, c) - l) >= 2 * body and pos >= 0.6 and body > 0
        name = "strong bullish candle" if strong else "bullish engulfing" if engulf else "hammer" if hammer else None
    else:
        strong = c < o and body >= 0.5 * rng and pos <= 0.33
        engulf = c < o and pc > po and c <= po and o >= pc
        star = (h - max(o, c)) >= 2 * body and pos <= 0.4 and body > 0
        name = "strong bearish candle" if strong else "bearish engulfing" if engulf else "shooting star" if star else None
    return {"status": "PASS" if name else "FAIL",
            "detail": f"last candle: {name}" if name else "no confirmation candle on the last close"}


def zone_retest(df: pd.DataFrame, direction: int):
    """Fresh 15-min demand (supply) zone touched in the last 3 candles with price back on
    the right side: a successful retest of support (resistance)."""
    kind = "demand" if direction > 0 else "supply"
    n, price = len(df), float(df["close"].iloc[-1])
    for z in reversed(detect_zones(df.iloc[-400:], ZoneParams())):
        off = n - min(n, 400)
        if z.kind != kind or not z.tests or z.last_test_idx + off < n - 3:
            continue
        if (direction > 0 and price > z.proximal) or (direction < 0 and price < z.proximal):
            return z
    return None


def analyse_price_action(df: pd.DataFrame, vdf: pd.DataFrame, direction: int, key_levels: list[float],
                         a: float, cfg: dict) -> dict:
    st = structure(df, direction)
    bo = find_breakout(df, key_levels, direction, a)
    z = zone_retest(df, direction)
    word = "breakout" if direction > 0 else "breakdown"
    setup = {"status": "FAIL", "detail": f"no confirmed {word} or retest", "type": None}
    signal_ts = df.index[-1]
    if bo and bo["retest"]:
        setup = {"status": "PASS", "type": "retest", "level": bo["level"],
                 "detail": f"{word} of {bo['level']:.2f} at {bo['time']:%H:%M}, retested and held"}
    elif bo and bo["follow_through"]:
        setup = {"status": "PASS", "type": word, "level": bo["level"],
                 "detail": f"{word} of {bo['level']:.2f} at {bo['time']:%H:%M} confirmed by a second close"}
        signal_ts = bo["time"]
    elif z is not None:
        setup = {"status": "PASS", "type": "zone_retest", "level": z.proximal, "zone": (z.bottom, z.top),
                 "distal": z.distal,
                 "detail": f"retest of fresh 15m {z.kind} zone {z.bottom:.2f}-{z.top:.2f} held"}
    elif bo and bo["failed"]:
        setup = {"status": "FAIL", "type": "false", "level": bo["level"],
                 "detail": f"false {word}: closed back through {bo['level']:.2f} (rejected)"}
    elif bo:
        setup = {"status": "WARN", "type": "unconfirmed", "level": bo["level"],
                 "detail": f"{word} of {bo['level']:.2f} on the last candle, waiting for a second close"}
    cndl = candle_confirmation(df, direction)
    rv = slot_rvol(vdf, signal_ts) if vdf is not None and not vdf.empty else None
    if rv is None:
        vol = {"status": "UNAVAILABLE", "detail": "no volume data for the signal candle", "value": None}
    else:
        ok = rv >= cfg["volume_expansion"]
        vol = {"status": "PASS" if ok else "FAIL", "value": round(rv, 2),
               "detail": f"signal candle volume {rv:.1f}x its time-slot average (need {cfg['volume_expansion']}x)"}
    return {"structure": st, "setup": setup, "candle": cndl, "volume": vol}
