"""BTST validation engine: BUY / WATCHLIST / NO TRADE scenarios, gates, sizing, costs, data sources, backtest."""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from btst_fixtures import SESSION, breakout_stock, build, cfg, delivery_hist, market_feats, now_at, trend_frame  # noqa: E402

from scanner.btst import backtest as bt  # noqa: E402
from scanner.btst import delivery, features, institutional, overnight, runner  # noqa: E402
from scanner.btst.costs import round_trip  # noqa: E402
from scanner.btst.engine import validate  # noqa: E402
from scanner.btst.market import context  # noqa: E402
from scanner.btst.risk import size  # noqa: E402

D = SESSION.date()


def run(inp, mkt, feats, c=None, manual=None):
    c = c or cfg()
    manual = manual or []
    return validate(inp, mkt, feats, manual, overnight.market_risk(mkt, D, manual, c), c)


def chk(r, cid):
    return next(x for x in r["checks"] if x["id"] == cid)


def failed(r, gate):
    return [x["id"] for x in r["checks"] if x["gate"] == gate and x["status"] in ("FAIL", "UNAVAILABLE")]


# ------------------------------------------------------------------ BUY

def test_buy():
    r = run(*build())
    assert r["decision"] == "BUY", (r["reasons"], r["pending"])
    assert r["score"] >= 80 and not failed(r, "hard") and not failed(r, "confirm")
    p = r["plan"]
    assert p["stop"] < p["entry"] < p["target1"] <= p["target2"]
    assert p["rr"] >= 2 and p["rr"] == pytest.approx((p["target1"] - p["entry"]) / (p["entry"] - p["stop"]), abs=0.01)
    assert p["upside_pct"] == pytest.approx((p["target1"] / p["entry"] - 1) * 100, abs=0.01)
    assert p["downside_pct"] == pytest.approx((p["entry"] - p["stop"]) / p["entry"] * 100, abs=0.01)
    assert r["setup"] == "resistance_breakout" and r["overnight"]["class"] == "Low"
    z = p["sizing"]
    assert z["qty"] >= 1 and z["loss_at_stop"] <= z["risk_amount"] and z["capital_required"] <= 25000 + 1e-6
    rep = r["report"]
    assert {"why_considered", "confirmations", "failed", "pending", "risks", "invalidation", "decision", "settlement"} <= set(rep)
    # missing institutional data is shown and earns nothing
    assert r["score_breakdown"]["institutional"] == {"points": 0.0, "max": 5, "available": 0.0}
    assert r["completeness"] < 100


# ------------------------------------------------------------------ WATCHLIST

def test_watchlist_outside_window():
    r = run(*build(now=now_at(11, 0)))
    assert r["decision"] == "WATCHLIST" and failed(r, "confirm") == ["window"]


def test_watchlist_without_delivery_data():
    r = run(*build(delivery=None))
    assert r["decision"] == "WATCHLIST"
    assert chk(r, "delivery")["status"] == "UNAVAILABLE" and "delivery" in failed(r, "confirm")
    assert r["score_breakdown"]["delivery_volume"]["available"] == 8.0      # 12 delivery points not awarded


def test_watchlist_speculative_delivery():
    r = run(*build(delivery=delivery_hist(good=False)))
    assert chk(r, "delivery")["status"] == "FAIL" and r["decision"] == "WATCHLIST"


def test_watchlist_unconfirmed_breakout():
    inp, mkt, feats = build(intraday={"price": None, "closes_above": lambda lvl: False, "fresh": True})
    r = run(inp, mkt, feats)
    assert chk(r, "setup")["status"] == "FAIL" and r["decision"] == "WATCHLIST"


def test_watchlist_bearish_market():
    inp, mkt, feats = build()
    r = run(inp, {**mkt, "label": "Bearish", "score": -30.0}, feats)
    assert r["decision"] == "WATCHLIST" and "market" in failed(r, "confirm")


def test_watchlist_high_overnight_risk():
    inp, mkt, feats = build(vix=29.0)
    r = run(inp, mkt, feats)
    assert r["overnight"]["class"] == "High" and r["decision"] == "WATCHLIST"


def test_watchlist_score_between_thresholds():
    r = run(*build(), c=cfg(buy_score=97))
    assert r["decision"] == "WATCHLIST" and any("BUY threshold" in x for x in r["pending"])


# ------------------------------------------------------------------ NO TRADE

def test_high_score_overridden_by_results_tomorrow():
    inp, mkt, feats = build(earnings=[D + timedelta(days=1)])
    r = run(inp, mkt, feats)
    assert r["score"] >= 75                                     # still a high-quality chart ...
    assert r["overnight"]["class"] == "Extreme" and r["decision"] == "NO TRADE"   # ... rejected on overnight risk


def test_strong_bearish_market_blocks():
    inp, mkt, feats = build()
    r = run(inp, {**mkt, "label": "Strong Bearish", "score": -70.0}, feats)
    assert r["decision"] == "NO TRADE" and "market" in failed(r, "hard")


def test_market_event_tomorrow_plus_vix():
    inp, mkt, feats = build(vix=23.0)
    r = run(inp, mkt, feats, manual=[{"date": (D + timedelta(days=1)).isoformat(), "title": "RBI policy"}])
    assert r["overnight"]["class"] == "Extreme" and r["decision"] == "NO TRADE"


def test_illiquid_and_penny():
    s = breakout_stock()
    s["volume"] = s["volume"] / 1000
    assert "liquidity" in failed(run(*build(stock=s)), "hard")
    p = breakout_stock()
    p[["open", "high", "low", "close"]] = p[["open", "high", "low", "close"]] / 40      # ~Rs 30 stock
    p["volume"] *= 40
    assert "penny" in failed(run(*build(stock=p)), "hard")


def test_non_eq_series_blocks():
    h = delivery_hist()
    h[-1]["series"] = "BE"
    r = run(*build(delivery=h))
    assert r["decision"] == "NO TRADE" and "series" in failed(r, "hard")


def _last(s, **kv):
    s = s.copy()
    for k, v in kv.items():
        s.iloc[-1, s.columns.get_loc(k)] = v
    return s


def test_upper_wick_rejection():
    s = breakout_stock()
    c, o = s["close"].iloc[-1], s["open"].iloc[-1]
    s = _last(s, high=c * 1.03)                                  # long upper wick, close low in the range
    r = run(*build(stock=s))
    assert "wick" in failed(r, "hard") and r["decision"] == "NO TRADE"


def test_abnormal_gap_up():
    s = breakout_stock()
    c = s["close"].iloc[-1]
    s = _last(s, open=c * 0.999, low=c * 0.998)
    s.iloc[-2, s.columns.get_loc("close")] = c * 0.95              # opened ~5% above yesterday's close
    r = run(*build(stock=s))
    assert "gap" in failed(r, "hard")


def test_extended_stock():
    s = trend_frame(320, start=500, drift=0.006, amp=0.0, vol=5_000_000, last_chg=0.03)
    r = run(*build(stock=s))
    assert "extended" in failed(r, "hard") and r["decision"] == "NO TRADE"


def test_directly_below_resistance():
    s = breakout_stock()
    s.iloc[-30, s.columns.get_loc("high")] = s["close"].iloc[-1] * 1.004       # old swing high just above today's close
    r = run(*build(stock=s))
    assert r["decision"] == "NO TRADE"
    assert "sr_room" in failed(r, "hard") or "rr" in failed(r, "hard")


def test_stale_intraday_data_blocks():
    inp, mkt, feats = build(intraday={"price": None, "fresh": False, "fresh_detail": "last candle 80 min old"})
    r = run(inp, mkt, feats)
    assert r["decision"] == "NO TRADE" and "fresh" in failed(r, "hard")


def test_short_history():
    inp, mkt, feats = build(stock=breakout_stock(n=50))
    r = run(inp, mkt, feats)
    assert r["decision"] == "NO TRADE" and "history" in failed(r, "hard")


def test_big_rise_in_downtrend_rejected():
    """A stock that merely jumped today (no uptrend, no validated reversal) is not a BTST."""
    s = trend_frame(320, start=1500, drift=-0.002, amp=0.004, vol=3_000_000, last_chg=0.025)
    r = run(*build(stock=s))
    assert r["decision"] == "NO TRADE" and "trend_gate" in failed(r, "hard")


def test_missing_nifty():
    inp, mkt, feats = build()
    r = run(inp, {"available": False, "label": "UNAVAILABLE", "score": None, "unavailable": ["nifty"], "components": {}}, feats)
    assert r["decision"] == "NO TRADE" and "market" in failed(r, "hard")


# ------------------------------------------------------------------ risk, costs

def test_size_gap_stress_and_caps():
    c = cfg(capital=1_000_000, risk_pct=1.0, max_position_pct=100, max_overnight_exposure_pct=100)
    p = {"entry": 1000.0, "risk_per_unit": 10.0, "target1": 1030.0}
    assert size(p, 0.5, c)["qty"] == 1000                          # stop distance (1%) dominates
    z = size(p, 2.0, c)                                            # 2% historical gap-down > 1% stop
    assert z["qty"] == 500 and z["gap_stress_loss"] == 10000 and z["loss_at_stop"] == 5000
    c2 = cfg(capital=1_000_000, max_position_pct=25)
    assert size(p, 0.5, c2)["qty"] == 250 and size(p, 0.5, c2)["limited_by"] == "position concentration"
    c3 = cfg(capital=1_000_000, max_position_pct=100, max_overnight_exposure_pct=60)
    assert size(p, 0.5, c3, open_exposure=500_000)["qty"] == 100   # only Rs1L of the 6L exposure left


def test_costs_breakdown():
    c = cfg()["costs"]
    rt = round_trip(1000, 1020, 100, c)
    bv, sv = 100_000, 102_000
    assert rt["stt"] == pytest.approx((bv + sv) * 0.001, abs=0.01)
    assert rt["stamp"] == pytest.approx(bv * 0.00015, abs=0.01)
    assert rt["brokerage"] == 40
    exch, sebi = (bv + sv) * 0.0000297, (bv + sv) * 0.000001
    assert rt["gst"] == pytest.approx((40 + exch + sebi) * 0.18, abs=0.01)
    assert rt["net_pnl"] == pytest.approx(2000 - rt["total"], abs=0.01)


def test_risk_pct_clamped():
    assert cfg(risk_pct=2)["risk_pct"] == 1.0 and cfg(risk_pct=0.2)["risk_pct"] == 0.5


# ------------------------------------------------------------------ delivery

BHAV = """SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER
INFY, EQ, 08-Dec-2026, 1500.00, 1501.00, 1520.00, 1495.00, 1515.00, 1514.50, 1510.00, 5000000, 75500.00, 100000, 3000000, 60.00
INFY, BL, 08-Dec-2026, 1500.00, 1501.00, 1520.00, 1495.00, 1515.00, 1514.50, 1510.00, 1000, 15.00, 2, -, -
XYZ, BE, 08-Dec-2026, 10.00, 10.00, 10.50, 9.90, 10.20, 10.20, 10.10, 100, 0.01, 5, 100, 100.00
"""


def test_parse_bhavcopy():
    rows = delivery.parse_bhavcopy(BHAV, {"INFY", "XYZ"})
    assert rows["INFY"]["series"] == "EQ" and rows["INFY"]["deliv_pct"] == 60.0 and rows["INFY"]["deliv_qty"] == 3_000_000
    assert rows["XYZ"]["series"] == "BE"


def test_delivery_store_point_in_time_and_holidays():
    days = {}

    def fake(d):
        if d.isoformat() == "2026-12-07":
            return ""                                           # holiday: no file
        days[d] = True
        return BHAV
    st = delivery.DeliveryStore().update({"INFY"}, date(2026, 12, 9), sessions=5, fetch=fake)
    assert "2026-12-07" not in st.fetched_days and len(st.fetched_days) == 5
    assert all(h["date"] < "2026-12-09" for h in st.history("INFY", date(2026, 12, 9)))
    assert all(h["date"] < "2026-12-04" for h in st.history("INFY", date(2026, 12, 4)))


def test_delivery_store_unreachable():
    def boom(d):
        raise OSError("403 Forbidden")
    st = delivery.DeliveryStore().update({"INFY"}, date(2026, 12, 9), fetch=boom)
    assert st.error and delivery.analyse(st.history("INFY", date(2026, 12, 9)))["status"] == "UNAVAILABLE"


def test_delivery_analysis():
    good = delivery.analyse(delivery_hist(True))
    assert good["status"] == "PASS" and good["accumulation"] and "does not prove" in good["detail"]
    assert delivery.analyse(delivery_hist(False))["status"] == "FAIL"
    assert delivery.analyse(delivery_hist(True)[:4])["status"] == "UNAVAILABLE"


# ------------------------------------------------------------------ institutional

def test_fii_dii_and_deals():
    fii = institutional.parse_fii_dii([{"category": "DII **", "date": "08-Dec-2026", "buyValue": "1", "sellValue": "1", "netValue": "1,200.5"},
                                       {"category": "FII/FPI **", "date": "08-Dec-2026", "netValue": "-300"}])
    assert fii == {"dii": 1200.5, "fii": -300.0, "date": "2026-12-08"}
    deals = institutional.deals_for({"BULK_DEALS_DATA": [{"symbol": "TESTCO", "buySell": "BUY", "qty": 1}]}, "TESTCO", D)
    a = institutional.analyse(fii, deals, None, False, False, now_at(), True, 35)
    assert a["parts"]["deals"]["status"] == "PASS" and a["available_share"] == 1.0
    assert a["parts"]["futures_oi"]["status"] == "UNAVAILABLE"
    same_day = {**fii, "date": D.isoformat()}                     # today's provisional flows aren't known at 15:00
    assert institutional.analyse(same_day, None, None, False, False, now_at(), True, 35)["status"] == "UNAVAILABLE"


# ------------------------------------------------------------------ overnight, market, look-ahead

def test_overnight_classes_and_weekend():
    assert [overnight.classify(x) for x in (0, 30, 55, 80)] == ["Low", "Moderate", "High", "Extreme"]
    fri = date(2026, 12, 11)
    pts, why = overnight.market_risk({"components": {"vix": {"value": 12, "change_pct": 0}, "global": {"changes_pct": {"Nikkei": 0.2}}}},
                                     fri, [], cfg())
    assert pts == 10 and "weekend" in why[0]
    pts, why, _ = overnight.stock_risk("NSE:X", D, [], [D + timedelta(days=1)], [], 3.0, 1.0)
    assert pts == 55 and any("ex-dividend" in w for w in why) and any("gap-down" in w for w in why)


def test_features_no_look_ahead():
    s = breakout_stock()
    full, cut = features.compute(s), features.compute(s.iloc[:250])
    for col in full.columns:
        a = full[col].iloc[:250].astype(float).to_numpy()
        b = cut[col].astype(float).to_numpy()
        assert np.allclose(np.nan_to_num(a, nan=-9), np.nan_to_num(b, nan=-9)), col


def test_market_uses_previous_us_session():
    feats = market_feats(True)
    sp = feats["sp500"].copy()
    sp.iloc[-1, sp.columns.get_loc("chg_pct")] = -9.0             # same-day US close happens after the Indian session
    feats["sp500"] = sp
    m = context(feats, D, (30, 20), None, live=True)
    assert m["components"]["global"]["changes_pct"]["S&P 500 (last session)"] != -9.0
    hist = context(feats, D, (30, 20), None, live=False)
    assert "S&P fut" in hist["components"]["global"]["changes_pct"]


# ------------------------------------------------------------------ backtest

def _sig(o, h, l, c, entry=100.0, stop=98.0, t1=104.0):
    return {"entry": entry, "stop": stop, "target1": t1, "next": {"open": o, "high": h, "low": l, "close": c}}


def test_exit_rules():
    c = {**cfg()["costs"], "slippage_pct": 0.0}
    assert bt.exit_trade(_sig(97, 99, 96, 98), c)["reason"] == "gap below stop"
    assert bt.exit_trade(_sig(97, 99, 96, 98), c)["exit"] == 97            # fills at the open, not the stop
    assert bt.exit_trade(_sig(105, 106, 104, 105), c)["reason"] == "gap above target"
    assert bt.exit_trade(_sig(100, 105, 97, 104), c)["reason"] == "stop"    # both touched: stop assumed first
    assert bt.exit_trade(_sig(100, 105, 99, 104), c)["exit"] == 104
    x = bt.exit_trade(_sig(100.5, 101, 99, 100.8), c)
    assert x["reason"] == "next-day close" and x["exit"] == 100.8 and x["gap_pct"] == pytest.approx(0.5)


def test_simulate_limits_and_metrics():
    c = bt.backtest_config(max_open_btst=2, max_per_sector=1)
    base = {"entry": 100.0, "stop": 98.0, "target1": 104.0, "risk_per_unit": 2.0, "gap_p95": 0.5, "market": "Bullish",
            "setup": "resistance_breakout", "overnight": "Low"}
    sigs = [{**base, "date": "2026-01-05", "symbol": "A", "sector": "IT", "score": 95, "next": {"open": 101, "high": 105, "low": 100.5, "close": 104}},
            {**base, "date": "2026-01-05", "symbol": "B", "sector": "IT", "score": 90, "next": {"open": 101, "high": 105, "low": 100.5, "close": 104}},
            {**base, "date": "2026-01-05", "symbol": "C", "sector": "Bank", "score": 85, "next": {"open": 97, "high": 99, "low": 96, "close": 98}},
            {**base, "date": "2026-01-05", "symbol": "D", "sector": "Auto", "score": 80, "next": {"open": 101, "high": 105, "low": 100, "close": 104}}]
    sim = bt.simulate(sigs, c)
    assert [t["symbol"] for t in sim["trades"]] == ["A", "C"]                # B: same sector, D: max 2 positions
    s = bt.summarise(sim, "x")
    assert s["trades"] == 2 and s["wins"] == 1 and s["losses"] == 1
    w, l = (t["net"] for t in sim["trades"])
    assert s["profit_factor"] == pytest.approx(w / -l, abs=0.01) and s["max_drawdown_pct"] >= 0
    assert all(t["costs"] > 0 for t in sim["trades"])
    assert set(s["by_gap"]) == {"gap-up open", "gap-down open"}


def test_backtest_signals_only_use_past_and_next_day():
    s = breakout_stock()
    nxt = s.index[-1] + pd.offsets.BDay(1)
    s.loc[nxt] = [s.close.iloc[-1], s.close.iloc[-1] * 1.02, s.close.iloc[-1] * 0.995, s.close.iloc[-1] * 1.01, 3e6]
    ctx = {k: v for k, v in _ctx_frames(nxt).items()}
    sigs = bt.signals({"NSE:INFY": s}, ctx, D, D, bt.backtest_config())
    assert sigs and sigs[0]["date"] == D.isoformat() and sigs[0]["next_date"] == nxt.date().isoformat()
    # changing the NEXT day must not change the signal itself
    s2 = s.copy()
    s2.iloc[-1] = [1, 1, 1, 1, 1]
    sig2 = bt.signals({"NSE:INFY": s2}, ctx, D, D, bt.backtest_config())
    assert sig2[0]["entry"] == sigs[0]["entry"] and sig2[0]["stop"] == sigs[0]["stop"] and sig2[0]["score"] == sigs[0]["score"]


def _ctx_frames(nxt):
    from scanner.intraday.market import SECTOR_INDEX
    out = {"nifty": trend_frame(drift=0.0008, last_chg=0.006), "banknifty": trend_frame(start=3000, drift=0.0008, last_chg=0.005),
           "vix": trend_frame(start=13, drift=0, amp=0.01, last_chg=-0.02)}
    for n in SECTOR_INDEX:
        out[f"sector:{n}"] = trend_frame(drift=0.0009, last_chg=0.004, seed_phase=1.0)
    for k, f in out.items():
        f.loc[nxt] = f.iloc[-1]
    return out


# ------------------------------------------------------------------ runner

def test_alerts_diff():
    prev = {"session": "2026-12-09", "alerts": [], "results": [
        {"symbol": "NSE:A", "ticker": "A", "decision": "NO TRADE", "score": 50, "checks": [], "plan": {}, "overnight": {"class": "Low"}}]}
    cur = {"session": "2026-12-09", "evaluated_at": "2026-12-09T15:00:00+05:30", "results": [
        {"symbol": "NSE:A", "ticker": "A", "decision": "BUY", "score": 85, "price": 100, "plan": {"stop": 98},
         "checks": [{"id": "setup", "status": "PASS", "value": "resistance_breakout", "detail": "close above X"},
                    {"id": "delivery", "status": "PASS", "detail": "ok"}], "overnight": {"class": "Moderate"}}]}
    types = {a["type"] for a in runner.alerts(prev, cur)}
    assert {"new_candidate", "entry", "score_up", "breakout", "delivery", "overnight_up"} <= types
    again = runner.alerts({**cur, "alerts": runner.alerts(prev, cur)}, cur)
    assert len(again) == len(runner.alerts(prev, cur))                       # no duplicates within a session


def test_run_btst_demo_end_to_end():
    from scanner.data import DemoData
    from scanner.universe import NIFTY50
    d = DemoData()
    u = [f"NSE:{s}" for s in NIFTY50[:10]]
    r = runner.run_btst(d, d, u, cfg(derivatives_enabled=False, delivery_enabled=False), calendar_fn=None, manual_events=[])
    assert len(r["results"]) == 10 and set(r["snapshots"]) == set(u)
    for x in r["results"]:
        assert x["decision"] in ("BUY", "WATCHLIST", "NO TRADE")
        assert x["decision"] != "BUY"                       # no delivery data -> never BUY
    json.dumps(r, default=str)
