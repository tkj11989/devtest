"""Scenario tests for the mandatory intraday trade validation engine."""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from intraday_fixtures import bullish_breakout, instrument, market, mirror  # noqa: E402

from scanner.data import IST  # noqa: E402
from scanner.intraday import runner  # noqa: E402
from scanner.intraday.config import load_config  # noqa: E402
from scanner.intraday.derivatives import analyse_chain, max_pain, parse_nse_chain  # noqa: E402
from scanner.intraday.engine import validate  # noqa: E402
from scanner.intraday.events import event_check  # noqa: E402
from scanner.intraday.indicators import rsi, supertrend, swings  # noqa: E402
from scanner.intraday.market import label_for  # noqa: E402
from scanner.intraday.risk import account_checks, position_size  # noqa: E402


@pytest.fixture
def cfg():
    return load_config(path=Path("/nonexistent"))


@pytest.fixture
def bull():
    return bullish_breakout()


def check(res, cid):
    return next(c for c in res["checks"] if c["id"] == cid)


def mandatory_failures(res):
    return [c["id"] for c in res["checks"] if c["mandatory"] and c["status"] in ("FAIL", "UNAVAILABLE")]


# ---------------------------------------------------------------- decisions

def test_valid_buy(bull, cfg):
    df, now = bull
    r = validate(instrument(df, now), market(60), now, cfg)
    assert r["decision"] == "BUY", r["reasons"]
    assert r["score"] >= cfg["min_score"] and not mandatory_failures(r)
    p = r["plan"]
    assert p["stop"] < p["entry"] < p["target1"] < p["target2"]
    assert p["rr"] >= 2.0
    # R:R is computed from the plan, not asserted
    assert p["rr"] == pytest.approx((p["target1"] - p["entry"]) / (p["entry"] - p["stop"]), abs=0.01)
    assert check(r, "setup")["status"] == "PASS"
    assert check(r, "vol_expansion")["status"] == "PASS"
    assert set(r["report"]) >= {"why_considered", "confirmations", "passed", "failed", "risks", "invalidation", "decision"}


def test_valid_sell_is_mirror(bull, cfg):
    df, now = bull
    r = validate(instrument(mirror(df), now), market(-60), now, cfg)
    assert r["decision"] == "SELL", r["reasons"]
    p = r["plan"]
    assert p["target2"] < p["target1"] < p["entry"] < p["stop"]
    assert p["rr"] >= 2.0


def test_buy_rejected_when_market_bearish(bull, cfg):
    df, now = bull
    r = validate(instrument(df, now), market(-40), now, cfg)
    assert r["decision"] == "NO TRADE"
    assert "market_dir" in mandatory_failures(r)


def test_sell_rejected_when_market_neutral(bull, cfg):
    df, now = bull
    r = validate(instrument(mirror(df), now), market(0), now, cfg)
    assert r["decision"] == "NO TRADE" and "market_dir" in mandatory_failures(r)


def test_high_score_overridden_by_daily_loss_limit(bull, cfg):
    df, now = bull
    cfg["realised_pnl_today"] = -2500                        # limit is 2% of 1,00,000
    r = validate(instrument(df, now), market(60), now, cfg)
    assert r["score"] >= 85                                   # still a "high confidence" setup ...
    assert r["decision"] == "NO TRADE"                        # ... but the mandatory gate wins
    assert mandatory_failures(r) == ["daily_loss"]


@pytest.mark.parametrize("opens,cid", [(["TEST"], "no_averaging"), (["A", "B", "C"], "max_positions")])
def test_account_gates(bull, cfg, opens, cid):
    df, now = bull
    cfg["open_positions"] = opens
    r = validate(instrument(df, now), market(60), now, cfg)
    assert r["decision"] == "NO TRADE" and cid in mandatory_failures(r)


def test_event_today_blocks(bull, cfg):
    df, now = bull
    inst = instrument(df, now, events={"status": "FAIL", "detail": "event risk today: RBI policy"})
    r = validate(inst, market(60), now, cfg)
    assert r["decision"] == "NO TRADE" and "events" in mandatory_failures(r)


def test_outside_entry_window(bull, cfg):
    df, now = bull
    cfg["entry_window"] = ["09:30", "10:00"]
    r = validate(instrument(df, now), market(60), now, cfg)
    assert r["decision"] == "NO TRADE" and "window" in mandatory_failures(r)


def test_high_vix_blocks(bull, cfg):
    df, now = bull
    r = validate(instrument(df, now), market(60, vix=28), now, cfg)
    assert r["decision"] == "NO TRADE" and "volatility" in mandatory_failures(r)


def test_illiquid_stock_blocks(bull, cfg):
    df, now = bull
    df = df.copy()
    df["volume"] = df["volume"] / 100                         # turnover far below 50 cr
    r = validate(instrument(df, now), market(60), now, cfg)
    assert r["decision"] == "NO TRADE" and "liquidity" in mandatory_failures(r)


def test_min_score_enforced(bull, cfg):
    df, now = bull
    cfg["min_score"] = 99
    r = validate(instrument(df, now), market(60), now, cfg)
    assert r["decision"] == "NO TRADE" and not mandatory_failures(r)
    assert any("below the minimum" in x for x in r["reasons"])


def test_false_breakout_rejected(bull, cfg):
    df, now = bull
    df = df.copy()
    last = df.index[-1]
    brk = df.loc[df.index[-2], "open"]                        # close back below the breakout bar's open
    df.loc[last, ["open", "high", "low", "close"]] = [df.loc[last, "open"], df.loc[last, "open"] * 1.001,
                                                      brk * 0.995, brk * 0.996]
    r = validate(instrument(df, now), market(60), now, cfg)
    assert r["decision"] == "NO TRADE"
    assert "false breakout" in check(r, "setup")["detail"] and "pa_confirm" in mandatory_failures(r)


def test_no_trade_without_direction(cfg):
    df, now = bullish_breakout()
    flat = df.copy()
    for col in ("open", "high", "low", "close"):
        flat[col] = 1000.0
    flat["high"] += 0.5; flat["low"] -= 0.5
    r = validate(instrument(flat, now), market(60), now, cfg)
    assert r["decision"] == "NO TRADE"


# ---------------------------------------------------------------- data quality

def test_stale_data_is_rejected(bull, cfg):
    df, now = bull
    later = now + timedelta(minutes=50)                      # newest candle is 65 min old
    r = validate(instrument(df, later), market(60), later, cfg)
    assert r["decision"] == "NO TRADE"
    assert check(r, "data_fresh")["status"] in ("FAIL", "UNAVAILABLE")


def test_missing_intraday_data(bull, cfg):
    df, now = bull
    r = validate(instrument(df.iloc[:0], now), market(60), now, cfg)
    assert r["decision"] == "NO TRADE" and r["score"] == 0


def test_short_daily_history(bull, cfg):
    df, now = bull
    inst = instrument(df, now)
    inst.daily = inst.daily.iloc[-5:]
    r = validate(inst, market(60), now, cfg)
    assert r["decision"] == "NO TRADE" and "daily_history" in mandatory_failures(r)


def test_missing_nifty_blocks(bull, cfg):
    df, now = bull
    mk = {"available": False, "score": None, "label": "UNAVAILABLE", "vix": None, "unavailable": ["nifty"]}
    r = validate(instrument(df, now), mk, now, cfg)
    assert r["decision"] == "NO TRADE"
    assert check(r, "market_dir")["status"] == "UNAVAILABLE"


def test_inconsistent_candle_rejected(bull, cfg):
    df, now = bull
    df = df.copy()
    df.iloc[-3, df.columns.get_loc("high")] = df.iloc[-3]["low"] - 5     # high below low
    r = validate(instrument(df, now), market(60), now, cfg)
    assert r["decision"] == "NO TRADE" and "data_consistent" in mandatory_failures(r)


def test_no_look_ahead_forming_candle_ignored(bull, cfg):
    """Adding a bar that hasn't closed yet must not change the decision (runner trims it)."""
    from scanner.data import completed
    df, now = bull
    forming = df.iloc[[-1]].copy()
    forming.index = forming.index + pd.Timedelta(minutes=15)
    forming[["close", "high"]] = forming[["close", "high"]] * 0.9 + 0  # wild, unfinished bar
    with_forming = pd.concat([df, forming])
    trimmed = completed(with_forming, 15, now)
    assert trimmed.index[-1] == df.index[-1]


def test_indicators_do_not_repaint(bull):
    df, _ = bull
    full_rsi, full_st = rsi(df["close"]), supertrend(df)[1]
    cut = df.iloc[:-6]
    assert rsi(cut["close"]).iloc[-1] == pytest.approx(full_rsi.iloc[len(cut) - 1])
    assert supertrend(cut)[1].iloc[-1] == full_st.iloc[len(cut) - 1]
    hi_full, lo_full = swings(df, 2, 2)
    hi_cut, lo_cut = swings(cut, 2, 2)
    # every swing confirmed on the shorter history is still a swing later
    assert set(hi_cut) <= set(hi_full) and set(lo_cut) <= set(lo_full)


# ---------------------------------------------------------------- scoring

def test_fno_weight_redistributed_when_not_applicable(bull, cfg):
    df, now = bull
    r = validate(instrument(df, now), market(60), now, cfg)
    assert check(r, "fno")["status"] == "NA"
    assert "derivatives" not in r["score_breakdown"]
    assert sum(v["max"] for v in r["score_breakdown"].values()) == pytest.approx(100, abs=0.2)


def test_fno_missing_data_scores_zero(bull, cfg):
    df, now = bull
    na = validate(instrument(df, now), market(60), now, cfg)
    r = validate(instrument(df, now, fno=True, chain=None, chain_attempted=True), market(60), now, cfg)
    assert check(r, "fno")["status"] == "UNAVAILABLE"
    assert r["score_breakdown"]["derivatives"] == {"points": 0.0, "max": 10.0}
    assert r["score"] < na["score"]                           # missing data is never awarded points


def test_market_labels():
    assert [label_for(s) for s in (70, 30, 0, -30, -70)] == [
        "Strong Bullish", "Bullish", "Neutral / Sideways", "Bearish", "Strong Bearish"]


# ---------------------------------------------------------------- derivatives

def _chain_payload(ts, put_bias=True):
    data = []
    for k in range(900, 1101, 20):
        ce_oi, pe_oi = (1000, 2000) if put_bias else (2000, 1000)
        data.append({"strikePrice": k, "expiryDate": "30-Dec-2026",
                     "CE": {"openInterest": ce_oi, "changeinOpenInterest": -50 if put_bias else 300,
                            "totalTradedVolume": 500, "bidprice": 10, "askPrice": 10.1},
                     "PE": {"openInterest": pe_oi, "changeinOpenInterest": 300 if put_bias else -50,
                            "totalTradedVolume": 500, "bidprice": 10, "askPrice": 10.1}})
    return {"records": {"timestamp": ts.strftime("%d-%b-%Y %H:%M:%S"), "underlyingValue": 1000,
                        "expiryDates": ["30-Dec-2026", "27-Jan-2027"], "data": data}}


NOW = datetime(2026, 12, 9, 11, 0, tzinfo=IST)


def test_chain_bullish_positioning():
    ch = parse_nse_chain(_chain_payload(NOW - timedelta(minutes=5)))
    a = analyse_chain(ch, 1, NOW)
    assert a["status"] == "PASS" and a["pcr"] == 2.0 and a["positioning"] == "bullish" and a["options_liquid"]
    assert analyse_chain(ch, -1, NOW)["status"] == "FAIL"     # opposes a SELL
    assert "UNAVAILABLE" in a["futures"]


def test_chain_stale_or_missing_is_unavailable():
    stale = parse_nse_chain(_chain_payload(NOW - timedelta(minutes=90)))
    for a in (analyse_chain(stale, 1, NOW), analyse_chain(None, 1, NOW)):
        assert a["status"] == "UNAVAILABLE" and a["fraction"] == 0.0


def test_max_pain():
    rows = [{"strike": k, "ce_oi": c, "pe_oi": p} for k, c, p in
            [(90, 0, 500), (100, 100, 100), (110, 500, 0)]]
    assert max_pain(rows) == 100


def test_chain_in_engine_counts_as_confirmation_only(bull, cfg):
    df, now = bull
    good = parse_nse_chain(_chain_payload(now - timedelta(minutes=5)))
    bad = parse_nse_chain(_chain_payload(now - timedelta(minutes=5), put_bias=False))
    r_good = validate(instrument(df, now, fno=True, chain=good, chain_attempted=True), market(60), now, cfg)
    r_bad = validate(instrument(df, now, fno=True, chain=bad, chain_attempted=True), market(60), now, cfg)
    assert check(r_good, "fno")["status"] == "PASS" and not check(r_good, "fno")["mandatory"]
    assert r_good["score"] > r_bad["score"]
    assert r_good["decision"] == "BUY"


# ---------------------------------------------------------------- risk

def test_position_size_by_risk(cfg):
    cfg.update(capital=500000, risk_pct=1.0, max_leverage=1.0)
    s = position_size("NSE:X", False, 1000, 12.5, cfg)       # 5000 risk / 12.5 = 400 shares = 4L value
    assert s["qty"] == 400 and s["actual_risk"] == 5000 and s["limited_by"] == "risk"


def test_position_size_capped_by_capital(cfg):
    s = position_size("NSE:X", False, 1000, 2.0, cfg)         # risk would allow 500, capital only 100
    assert s["qty"] == 100 and s["limited_by"] == "capital" and s["actual_risk"] <= 1000


def test_risk_pct_clamped():
    assert load_config(path=Path("/nonexistent"), risk_pct=3)["risk_pct"] == 1.0
    assert load_config(path=Path("/nonexistent"), risk_pct=0.1)["risk_pct"] == 0.5


def test_index_needs_lot_size(cfg):
    assert position_size("IDX:NIFTY", True, 24000, 40, cfg)["qty"] is None
    cfg["lot_sizes"] = {"IDX:NIFTY": 75}
    s = position_size("IDX:NIFTY", True, 24000, 6, cfg)       # 1000 / (6*75) = 2 lots
    assert s["lots"] == 2 and s["qty"] == 150 and s["actual_risk"] == 900


def test_sector_correlation(cfg):
    cfg["open_positions"] = ["TCS"]
    res = {c["id"]: c["status"] for c in account_checks("NSE:INFY", cfg)}
    assert res["correlation"] == "FAIL" and res["no_averaging"] == "PASS"


# ---------------------------------------------------------------- events

def test_events():
    t = date(2026, 12, 9)
    assert event_check("NSE:INFY", t, [], [t], False)["status"] == "FAIL"
    assert event_check("NSE:INFY", t, [], [t + timedelta(days=2)], False)["status"] == "WARN"
    assert event_check("NSE:INFY", t, [], None, False)["status"] == "WARN"
    assert event_check("NSE:INFY", t, [], [], False)["status"] == "PASS"
    manual = [{"date": "2026-12-09", "title": "RBI policy"}]
    assert event_check("IDX:NIFTY", t, manual, None, True)["status"] == "FAIL"


# ---------------------------------------------------------------- runner / history

def test_history_dedupes(tmp_path):
    run = {"evaluated_at": "2026-12-09T11:00:00+05:30",
           "results": [{"symbol": "NSE:A", "candle_time": "2026-12-09T10:45:00+05:30", "decision": "BUY",
                        "score": 90, "price": 1, "plan": {"valid": True, "entry": 1, "stop": 0.9, "target1": 1.2,
                                                          "target2": 1.3, "rr": 2, "qty": 5}, "checks": []}]}
    assert runner.update_history(tmp_path, run, None) == 1
    assert runner.update_history(tmp_path, run, None) == 0     # same candle never logged twice
    rows = json.loads((tmp_path / "history" / "2026-12-09.json").read_text())
    assert len(rows) == 1 and rows[0]["plan"]["rr"] == 2
    assert json.loads((tmp_path / "history" / "index.json").read_text()) == ["2026-12-09"]


def test_run_validation_demo_end_to_end():
    from scanner.data import DemoData
    from scanner.universe import NIFTY50
    syms = [f"NSE:{s}" for s in NIFTY50]
    d = DemoData(syms)
    cfg = load_config(path=Path("/nonexistent"), derivatives_enabled=False)
    run = runner.run_validation(d, d, syms[:8], cfg, earnings_fn=None, manual_events=[])
    assert len(run["results"]) == 10                         # 2 indices + 8 stocks
    for r in run["results"]:
        assert r["decision"] in ("BUY", "SELL", "NO TRADE")
        if r["decision"] != "NO TRADE":
            assert r["plan"]["stop"] and r["plan"]["rr"] >= 2
    json.dumps(run, default=str)
