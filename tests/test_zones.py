from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from scanner.data import IST, DemoData, YahooData, completed
from scanner.scan import _status, analyse, parent_zone, weekly_zones
from scanner.zones import Zone, absorption, detect_zones, score_zone, session_vwap, vwap_relation


def bars(rows, start="2026-12-01 09:15", freq="15min"):
    """rows: (o, h, l, c) or (o, h, l, c, volume); volume defaults to 1000."""
    rows = [tuple(r) + (1000.0,) if len(r) == 4 else tuple(r) for r in rows]
    idx = pd.date_range(start, periods=len(rows), freq=freq, tz="Asia/Kolkata")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close", "volume"], index=idx)


def noise(n, px=100.0):
    # small alternating candles to build an ATR of ~1
    return [(px, px + 0.5, px - 0.5, px + (0.3 if i % 2 else -0.3)) for i in range(n)]


def test_drop_base_rally_demand_zone():
    rows = noise(30)
    rows += [(100, 100.2, 97.0, 97.2)]                     # leg-in: drop
    rows += [(97.2, 97.8, 96.8, 97.4), (97.4, 97.9, 96.9, 97.3)]   # base
    rows += [(97.3, 101.6, 97.1, 101.5, 3000)]                   # leg-out: rally
    rows += noise(10, 102)
    zones = detect_zones(bars(rows))
    d = [z for z in zones if z.kind == "demand"]
    assert len(d) == 1
    z = d[0]
    assert z.pattern == "DBR" and z.base_count == 2
    assert z.proximal == pytest.approx(97.4)               # highest base body
    assert z.distal == pytest.approx(96.8)                 # lowest low
    assert z.tests == 0


def _dbr_with_base(n_base):
    rows = noise(30)
    rows += [(100, 100.2, 97.0, 97.2)]                                   # leg-in: drop
    rows += [(97.2, 97.8, 96.8, 97.4) if i % 2 else (97.4, 97.9, 96.9, 97.3) for i in range(n_base)]
    rows += [(97.3, 101.6, 97.1, 101.5, 3000)]                                 # leg-out: rally
    rows += noise(10, 102)
    return [z for z in detect_zones(bars(rows)) if z.kind == "demand"]


def test_base_is_last_two_small_candles():
    assert _dbr_with_base(1)[0].base_count == 1
    assert _dbr_with_base(2)[0].base_count == 2
    z = _dbr_with_base(4)[0]               # only the 2 small candles where the rally starts are the base
    assert z.base_count == 2 and z.pattern == "DBR"


def test_reference_chart_zone_at_start_of_green_candles():
    # user's reference chart: drop, ~7 small candles, strong green + explosive green closing above the swing high
    chart = [
        (85.0, 86.0, 80.0, 82.0), (82.0, 92.5, 81.5, 92.0), (92.0, 97.5, 91.5, 97.0), (97.0, 98.0, 95.0, 95.5),
        (95.5, 101.0, 95.0, 99.0), (99.0, 101.0, 94.5, 95.0),
        (95.0, 95.5, 87.5, 88.0), (88.0, 89.5, 85.5, 86.0), (86.0, 87.5, 83.0, 84.5), (85.0, 86.0, 81.5, 82.0),
        (82.0, 83.5, 80.5, 82.1), (82.3, 82.6, 80.8, 81.0), (80.8, 83.2, 79.5, 83.0), (83.0, 88.0, 82.8, 84.0),
        (84.0, 84.6, 83.0, 84.3), (84.8, 85.5, 83.3, 84.1), (84.2, 84.6, 84.0, 84.4),   # all small: quiet area
        (84.4, 90.0, 84.0, 89.5, 3000), (89.5, 106.0, 89.0, 104.0, 5000),
        (104.0, 108.0, 98.0, 101.0), (101.0, 104.0, 99.5, 103.5), (103.5, 107.0, 102.5, 105.0),
    ]
    z = [z for z in detect_zones(bars(noise(30, 84) + chart)) if z.kind == "demand"]
    assert len(z) == 1
    z = z[0]
    assert z.base_count == 2 and z.leg_count == 2 and z.bos_level == pytest.approx(101.0)
    assert z.proximal == pytest.approx(84.8) and z.distal == pytest.approx(83.3)   # where the green candles start


def test_prior_tests_fresh_or_single():
    from scanner.zones import Zone, prior_tests
    z = Zone("demand", "DBR", 100, 99, None, 10, 1, 2.0)
    assert prior_tests(z, 50) == 0                          # never touched: fresh
    z.tests, z.last_test_idx = 1, 49
    assert prior_tests(z, 50) == 0                          # first touch is happening now: still fresh
    z.tests, z.last_test_idx = 1, 30
    assert prior_tests(z, 50) == 1                          # touched once earlier: single
    z.tests, z.last_test_idx = 2, 48
    assert prior_tests(z, 50) == 1                          # once before + now: single
    z.tests, z.last_test_idx = 2, 30
    assert prior_tests(z, 50) == 2                          # twice before: not tradable


def test_rally_base_drop_supply_and_test_count():
    rows = noise(30)
    rows += [(100, 103, 99.9, 102.9)]                      # leg-in rally
    rows += [(102.9, 103.3, 102.5, 102.7)]                 # base
    rows += [(102.7, 102.8, 98.6, 98.7, 3000)]                   # leg-out drop
    rows += [(98.7, 99.5, 98.5, 99.0)] * 3
    rows += [(99.0, 102.8, 98.9, 101.0)]                   # rallies into zone: test 1
    rows += [(101.0, 101.2, 99.0, 99.2)] * 3
    zones = detect_zones(bars(rows))
    s = [z for z in zones if z.kind == "supply"]
    assert len(s) == 1 and s[0].pattern == "RBD" and s[0].tests == 1


def _supply_with_tests(n):
    rows = noise(30)
    rows += [(100, 103, 99.9, 102.9), (102.9, 103.3, 102.5, 102.7), (102.7, 102.8, 98.6, 98.7, 3000)]
    for _ in range(n):
        rows += [(98.7, 99.5, 98.5, 99.0)] * 2
        rows += [(99.0, 102.8, 98.9, 101.0)]                # into the zone: one test
        rows += [(101.0, 101.2, 99.0, 99.2)] * 2
    return [z for z in detect_zones(bars(rows)) if z.kind == "supply"]


def test_max_two_tests():
    assert _supply_with_tests(2)[0].tests == 2
    assert _supply_with_tests(3) == []                      # third test: zone exhausted


def test_leg_out_needs_volume():
    rows = noise(30)
    rows += [(100, 100.2, 97.0, 97.2), (97.2, 97.8, 96.8, 97.4), (97.3, 101.6, 97.1, 101.5, 1000)]
    rows += noise(10, 102)
    assert not [z for z in detect_zones(bars(rows)) if z.kind == "demand"]   # 1.0x avg volume
    rows[32] = (97.3, 101.6, 97.1, 101.5, 2400)
    z = [z for z in detect_zones(bars(rows)) if z.kind == "demand"][0]
    assert z.leg_volume == pytest.approx(2.4)


def test_vwap_and_absorption():
    df = bars([(100, 101, 99, 100, 1000), (100, 103, 99, 102, 3000)], freq="15min")
    vw = session_vwap(df)
    assert vw.iloc[-1] == pytest.approx((100 * 1000 + (103 + 99 + 102) / 3 * 3000) / 4000)
    nxt = bars([(50, 51, 49, 50, 500)], start="2026-12-02 09:15")
    assert session_vwap(pd.concat([df, nxt])).iloc[-1] == pytest.approx(50)   # resets daily

    z = Zone("demand", "DBR", 100.0, 98.0, pd.Timestamp("2026-12-01", tz=IST), 0, 1, 2.0)
    assert vwap_relation(z, 101, 99.5) == "zone"
    assert vwap_relation(z, 103, 101) == "with"
    assert vwap_relation(z, 99, 101) == "against"
    assert vwap_relation(z, 99, None) is None

    rows = noise(25) + [(99.5, 99.9, 99.3, 99.6, 5000)]                     # huge volume, tiny candle
    assert absorption(bars(rows), z, a=1.0)
    rows[-1] = (99.5, 99.9, 99.3, 99.6, 1000)
    assert not absorption(bars(rows), z, a=1.0)


def test_broken_zone_dropped():
    rows = noise(30)
    rows += [(100, 100.2, 97.0, 97.2), (97.2, 97.8, 96.8, 97.4), (97.3, 101.6, 97.1, 101.5, 3000)]
    rows += [(101.5, 101.6, 95.0, 95.5)]                   # closes below distal -> broken
    rows += noise(5, 95)
    assert not [z for z in detect_zones(bars(rows)) if z.kind == "demand" and z.distal > 96]


def test_status_and_score():
    z = Zone("demand", "DBR", 100.0, 98.0, pd.Timestamp("2026-12-01", tz=IST), 10, 1, 2.0)
    assert _status(z, 99.0, 1.0, 50, 1.0) == "in_zone"
    assert _status(z, 100.8, 1.0, 50, 1.0) == "approaching"
    assert _status(z, 103.0, 1.0, 50, 1.0) is None
    assert _status(z, 97.0, 1.0, 50, 1.0) is None
    z.tests, z.last_test_idx = 1, 48
    assert _status(z, 101.2, 1.0, 50, 1.0) == "bouncing"
    assert score_zone(z, "up") > score_zone(z, "down")
    assert score_zone(z, "up", "with") > score_zone(z, "up", "against")
    z.leg_volume = 3.0
    hi = score_zone(z, "up")
    z.leg_volume = 1.2
    assert hi > score_zone(z, "up")


def test_completed_drops_forming_candle():
    df = bars(noise(4))
    last = df.index[-1].to_pydatetime()
    assert len(completed(df, 15, last + timedelta(minutes=5))) == 3
    assert len(completed(df, 15, last + timedelta(minutes=15))) == 4


def test_demo_scan_end_to_end():
    data = DemoData(days=300)
    for cat in ("intraday", "btst", "weekly"):
        for sym in ("NSE:INFY", "NSE:TCS", "NSE:SBIN"):
            hits, ctx = analyse(data, sym, cat)
            assert ctx is not None
            for h in hits:
                assert h["status"] in ("in_zone", "bouncing", "approaching")
                if h["kind"] == "demand":
                    assert h["stop"] < h["zone_bottom"] <= h["zone_top"]
                else:
                    assert h["stop"] > h["zone_top"]
                assert h["rr"] is None or h["rr"] < 15     # min-risk floor prevents absurd R:R
                assert h["base_count"] <= 2 and h["prior_tests"] <= 1
                assert h["freshness"] == ("fresh" if h["prior_tests"] == 0 else "single")
                side = "BUY" if h["kind"] == "demand" else "SELL"
                if cat != "weekly":                                                  # weekly: the weekly zone sets direction
                    assert h["trend"] == ("up" if h["kind"] == "demand" else "down")  # HTF trend is a hard filter
                ok = h["net_rr"] is not None and h["net_rr"] >= 1.8
                assert h["tier"] == "A"                                              # tier B not traded by default
                if not ok:
                    assert h["action"] in ("NO_TRADE", "SKIP_FEE_DRAG")
                elif h["size_mult"] == 0:
                    assert h["action"] == "SKIP_REGIME" and h["regime"] != ("up" if h["kind"] == "demand" else "down")
                elif h["trigger"]:
                    assert h["action"] == side and h["status"] != "approaching"
                else:
                    assert h["action"] == ("WATCH" if h["status"] == "approaching" else "SETUP_READY")
                assert "LIMIT" not in h["action"]
                if cat in ("weekly", "intraday"):                                    # zone inside a weekly / daily zone
                    wz = h["parent_zone"]
                    assert wz["tf"] == ("W" if cat == "weekly" else "D")
                    assert wz["kind"] == h["kind"] and wz["bottom"] <= h["zone_bottom"] <= h["zone_top"] <= wz["top"]
                if cat == "intraday":
                    assert h["tf"] in (60, 30, 15) and len(hits) == 1                # best zone only
                if cat == "btst":
                    assert h["kind"] == "demand" and "Strong close" in h["badges"]
                    assert h["vwap_rel"] != "against"


def fake_yahoo(calls):
    def download(tickers, period, interval, **kw):
        calls.append((tuple(tickers), interval))
        if interval == "1d":
            idx = pd.date_range("2026-11-02", periods=30, freq="B", tz="Asia/Kolkata")
        else:
            idx = pd.date_range("2026-12-10 09:15", periods=8, freq=interval.replace("m", "min"), tz="Asia/Kolkata")
            idx = idx.append(pd.DatetimeIndex([idx[-1] + pd.Timedelta(minutes=7)]))   # stray live row
        frames = {}
        for t in tickers:
            f = pd.DataFrame({"Open": 10.0, "High": 11.0, "Low": 9.0, "Close": 10.5, "Adj Close": 10.5,
                              "Volume": 100.0}, index=idx)
            f.iloc[1] = np.nan                                                       # missing bar
            if t == "BAD.BO":
                f[:] = np.nan                     # yfinance returns all-NaN columns for failed tickers
            frames[t] = f
        return pd.concat(frames, axis=1)
    return download


def test_yahoo_parsing_and_batching():
    calls = []
    yd = YahooData(["NSE:INFY", "NSE:M&M", "BSE:BAD"], download=fake_yahoo(calls))
    assert YahooData.to_yahoo("NSE:M&M") == "M&M.NS" and YahooData.to_yahoo("BSE:BAD") == "BAD.BO"
    df = yd.candles("NSE:INFY", 15)
    assert list(df.columns) == ["open", "high", "low", "close", "volume"]
    assert str(df.index.tz) == "Asia/Kolkata"
    assert len(df) == 7                         # 8 bars - 1 NaN; stray 7-minute row dropped
    yd.candles("NSE:M&M", 15)
    assert len(calls) == 1                      # one batch request per timeframe
    d = yd.candles("NSE:INFY", "D")
    assert (d.index == d.index.normalize()).all()
    with pytest.raises(LookupError):
        yd.candles("BSE:BAD", 15)


def _dbr_leg(leg):
    rows = noise(30)                                       # swing highs at 100.5
    rows += [(100, 100.2, 97.0, 97.2)]                     # leg-in: drop
    rows += [(97.2, 97.8, 96.8, 97.4)]                     # base
    rows += leg
    rows += noise(6, 103)                                  # price stays above the zone
    return [z for z in detect_zones(bars(rows)) if z.kind == "demand"]


def _run(n, start=97.4, step=0.9):
    """n consecutive green candles, body 0.9 of range 1.1 (strong body, NOT explosive on their own)."""
    out = []
    for i in range(n):
        o = start + i * step
        out.append((o, o + step + 0.1, o - 0.1, o + step, 3000 if i == 0 else 1000))
    return out


def test_leg_out_run_of_strong_candles_breaking_previous_high():
    z = _dbr_leg(_run(4))                                  # 97.4 -> 101.0 closes above the 100.5 swing high
    assert len(z) == 1
    assert z[0].leg_count == 4 and z[0].bos_level == pytest.approx(100.5)


def test_leg_out_must_break_previous_high():
    assert _dbr_leg(_run(2)) == []                         # strong run, but stops at 99.2 < 100.5
    explosive = [(97.4, 99.6, 97.3, 99.5, 3000)]           # explosive candle that fails to cut the high
    assert _dbr_leg(explosive) == []


def test_leg_out_single_candle_must_be_explosive():
    assert _dbr_leg([(97.4, 101.0, 97.3, 100.9, 3000)])    # explosive and breaks 100.5
    weak = [(100.0, 100.9, 99.9, 100.8, 3000)]             # gap-up small candle: strong body, breaks 100.5, not explosive
    assert _dbr_leg(weak) == []


def test_no_small_candle_last_red_candle_is_the_base():
    rows = noise(30)                                       # swing highs at 100.5
    rows += [(100, 100.2, 98.0, 98.2)]                     # drop
    rows += [(98.2, 98.4, 96.9, 97.0)]                     # last red candle (big body, not small)
    rows += _run(4, start=97.0, step=1.0)                  # strong green run, closes 101.0 > 100.5
    rows += noise(6, 103)
    z = [z for z in detect_zones(bars(rows)) if z.kind == "demand"]
    assert len(z) == 1 and z[0].base_count == 1 and z[0].pattern == "DBR"
    assert z[0].proximal == pytest.approx(98.2)            # red candle's body top
    assert z[0].distal == pytest.approx(96.9)              # lowest low of the red candle / first green


def test_leg_out_must_close_above_previous_high_not_just_wick():
    leg = [(97.4, 99.5, 97.3, 99.4, 3000), (99.4, 100.9, 99.3, 100.4)]   # wick 100.9 crosses 100.5, close 100.4 does not
    assert _dbr_leg(leg) == []


# ---- confirmation, HTF filter and cost-aware R:R (scanner/scan.py) ----
from scanner.scan import confirmation, net_rr, round_trip_cost


def _demand_zone():
    return Zone("demand", "DBR", proximal=100.0, distal=99.0, formed_at=None, formed_idx=0, base_count=1, leg_strength=2.0)


def test_no_confirmation_while_price_just_sits_in_zone():
    df = bars(noise(10, 103) + [(101, 101.2, 99.8, 100.0), (100.0, 100.2, 99.6, 99.9)])   # in zone, closes inside
    assert confirmation(df, _demand_zone(), a=1.0) is None


def test_confirmation_close_back_above_proximal():
    df = bars(noise(10, 103) + [(101, 101.2, 99.8, 99.9), (99.9, 100.8, 99.7, 100.6)])    # dipped in, closed back above
    assert confirmation(df, _demand_zone(), a=1.0) == "reclaim"


def test_confirmation_wick_rejection_then_break_of_prior_highs():
    rows = noise(10, 103) + [(100.9, 101.0, 99.5, 100.7),     # touch: lower wick 1.2 of 1.5 range (80%)
                             (100.7, 101.1, 100.4, 100.9),
                             (100.9, 101.6, 100.8, 101.5)]    # closes above the prior 2 highs (101.1)
    assert confirmation(bars(rows), _demand_zone(), a=1.0) == "breakout"


def test_close_below_distal_buffer_cancels_setup():
    rows = noise(10, 103) + [(100, 100.1, 98.5, 98.6), (98.6, 100.8, 98.5, 100.6)]       # closed 98.6 < 99 - 0.25
    assert confirmation(bars(rows), _demand_zone(), a=1.0) is None


def test_supply_mirror():
    z = Zone("supply", "RBD", proximal=100.0, distal=101.0, formed_at=None, formed_idx=0, base_count=1, leg_strength=2.0)
    rows = noise(10, 97) + [(99, 100.2, 98.8, 100.1), (100.1, 100.3, 99.2, 99.4)]          # poked in, closed back below
    assert confirmation(bars(rows), z, a=1.0) == "reclaim"


def test_net_rr_accounts_for_costs():
    # delivery trade, Rs10k: 2% target / 1% stop is 2R gross but well under 1.8 after ~Rs69 costs + slippage
    gross = (102 - 100) / (100 - 99)
    net = net_rr(100, 99, 102, 1, "weekly")
    assert gross == 2 and net < 1.0
    assert round_trip_cost(100, 102, 1, "weekly") > 60          # Rs20 x 2 brokerage + 0.1% STT x 2 + slippage
    assert net_rr(100, 99, 102, 1, "intraday") > net           # intraday charges are much lower
    assert net_rr(100, 95, 112, 1, "weekly") >= 1.8            # wide swing plan survives the costs


def test_zone_tiers_true_base_A_v_turn_B():
    assert _dbr_leg(_run(4))[0].tier == "A"                 # 1 small base candle
    rows = noise(30) + [(100, 100.2, 98.0, 98.2), (98.2, 98.4, 96.9, 97.0)] + _run(4, start=97.0, step=1.0) + noise(6, 103)
    z = [z for z in detect_zones(bars(rows)) if z.kind == "demand"]
    assert z[0].tier == "B"                                  # V-turn: last red candle as base


def test_leg_out_needs_displacement():
    # small swing high just above the base, broken by 2 strong but tiny candles: no explosive candle, < 1.5 ATR move
    rows = noise(30, 97.6)                                   # swing highs at 98.1
    rows += [(97.6, 97.7, 96.9, 97.0)]                       # leg-in: small drop
    rows += [(97.0, 97.3, 96.8, 97.1)]                       # base
    rows += [(97.1, 97.65, 97.05, 97.6, 3000), (97.6, 98.25, 97.55, 98.2)]   # strong bodies, +1.1 total, closes > 98.1
    rows += noise(6, 99)
    assert [z for z in detect_zones(bars(rows)) if z.kind == "demand"] == []


def test_regime_size_modes():
    from scanner.scan import regime_size
    assert regime_size("up", "demand", "hard") == 1 and regime_size("mixed", "demand", "hard") == 0
    assert regime_size("down", "supply", "hard") == 1 and regime_size("up", "supply", "hard") == 0
    assert regime_size("mixed", "demand", "size") == 0.5 and regime_size("down", "demand", "size") == 0
    assert regime_size("unknown", "demand", "size") == 0 and regime_size("down", "demand", "off") == 1


def test_index_state_intraday_and_daily():
    from scanner.scan import _index_state
    up = bars([(100 + i * 0.2, 100.4 + i * 0.2, 99.9 + i * 0.2, 100.3 + i * 0.2) for i in range(40)])
    down = bars([(100 - i * 0.2, 100.1 - i * 0.2, 99.6 - i * 0.2, 99.7 - i * 0.2) for i in range(40)])
    assert _index_state(up, False) == "up" and _index_state(down, False) == "down"
    assert _index_state(up, True) == "up" and _index_state(down, True) == "down"
    assert _index_state(up.iloc[:10], True) == "unknown"


def test_confirmation_volume_check():
    from scanner.scan import confirm_volume_ok
    rows = noise(25)
    assert not confirm_volume_ok(bars(rows + [(100, 100.5, 99.5, 100.3, 1000)]), 1.1)   # average volume
    assert confirm_volume_ok(bars(rows + [(100, 100.5, 99.5, 100.3, 1200)]), 1.1)       # 1.2x average
    assert confirm_volume_ok(bars(rows + [(100, 100.5, 99.5, 100.3, 1000)]), 0)         # check off


def test_parent_zone_inside_and_overlap():
    wk = [Zone("demand", "DBR", 105.0, 95.0, None, 0, 1, 2.0), Zone("supply", "RBD", 130.0, 135.0, None, 0, 1, 2.0)]
    inside = Zone("demand", "DBR", 102.0, 98.0, None, 0, 1, 2.0)
    straddle = Zone("demand", "DBR", 97.0, 93.0, None, 0, 1, 2.0)
    outside = Zone("demand", "DBR", 90.0, 88.0, None, 0, 1, 2.0)
    wrong_kind = Zone("supply", "RBD", 100.0, 102.0, None, 0, 1, 2.0)
    assert parent_zone(inside, wk, "inside") is wk[0]
    assert parent_zone(straddle, wk, "inside") is None and parent_zone(straddle, wk, "overlap") is wk[0]
    assert parent_zone(outside, wk, "overlap") is None
    assert parent_zone(wrong_kind, wk, "overlap") is None


def test_weekly_zones_skip_unfinished_week():
    data = DemoData(days=400)
    daily = completed(data.candles("NSE:INFY", "D"), "D", data.now())
    zs = weekly_zones(daily, data.now())
    assert all(z.formed_at.date() <= daily.index[-1].date() for z in zs)
    assert weekly_zones(daily.iloc[-60:], data.now()) == []          # fewer than 30 weekly candles


def test_weekly_tab_has_no_trend_filter_by_default():
    from scanner.scan import CATEGORIES
    assert CATEGORIES["weekly"]["settings"]["require_htf_trend"] is False
    assert CATEGORIES["weekly"]["settings"]["regime_mode"] == "off"
    assert "settings" not in CATEGORIES["intraday"] and "settings" not in CATEGORIES["btst"]


def test_intraday_multi_timeframe_best_zone():
    from scanner.scan import CATEGORIES, analyse as an
    assert CATEGORIES["intraday"]["child_tfs"] == (60, 30, 15) and CATEGORIES["intraday"]["parent"] == "D"
    data = DemoData(days=300)
    for sym in ("NSE:INFY", "NSE:TCS", "NSE:SBIN", "NSE:RELIANCE", "NSE:HDFCBANK", "NSE:ITC"):
        hits, ctx = an(data, sym, "intraday")
        assert len(hits) <= 1
        if hits:
            assert ctx["tf"] == hits[0]["tf"]                                  # chart is the chosen timeframe
            assert "tf_confluence" in hits[0]
        assert ctx is None or ctx["parent_tf"] == "D"
        for t in (60, 30, 15):                                                  # each timeframe alone still works
            h1, c1 = an(data, sym, "intraday", tf=t)
            assert c1 is None or c1["tf"] == t


def test_probability_key_prefers_tradable_then_quality():
    from scanner.scan import probability_key
    base = {"status": "in_zone", "score": 50, "tf_confluence": 0}
    a = {**base, "action": "NO_TRADE", "score": 90}
    b = {**base, "action": "SETUP_READY"}
    c = {**base, "action": "WATCH", "status": "approaching", "tf_confluence": 1}
    assert sorted([a, b, c], key=probability_key) == [c, b, a]      # confluence +10 beats readiness at equal score


def test_demo_30_minute_candles():
    data = DemoData(days=30)
    m30 = data.candles("NSE:INFY", 30)
    assert str(m30.index[0].time()) == "09:15:00" and (m30.index[1] - m30.index[0]).seconds == 1800


def test_monthly_candles_and_completed():
    from scanner.data import monthly
    data = DemoData(days=800)
    d = data.candles("NSE:INFY", "D")
    m = monthly(d)
    assert all(t.day == 1 for t in m.index) and m["high"].iloc[-1] == d[d.index >= m.index[-1]]["high"].max()
    now = data.now()                                                       # 11 Dec: December not finished
    assert completed(m, "M", now).index[-1].month == 11
    assert completed(m, "M", now.replace(year=2027, month=1, day=4)).index[-1].month == 12


def test_monthly_tab_all_stocks():
    from scanner.scan import CATEGORIES, Scanner
    cfg = CATEGORIES["monthly"]
    assert cfg["tf"] == "M" and cfg["all_stocks"] and cfg["settings"]["regime_mode"] == "off"
    data = DemoData(days=2600)
    syms = ["NSE:INFY", "NSE:TCS", "NSE:SBIN", "NSE:HAL", "NSE:RELIANCE", "NSE:ITC", "NSE:LT", "NSE:BEL"]
    res = Scanner(data, syms).scan("monthly")
    assert res["all_stocks"] is True and res["scanned"] == len(syms) and not res["errors"]
    for h in res["hits"]:
        _, ctx = analyse(data, h["symbol"], "monthly")
        if h["target"]:                                                    # target capped at 3 monthly ATRs
            assert abs(h["target"] - h["entry"]) <= 3 * ctx["atr"] + 0.01


def test_zone_at_rally_start_with_pause_candles():
    """Rally from the base, two small pause candles, then a strong candle closes above the swing high:
    the zone is the base where the rally started, not the pause (EXIDEIND monthly 2026 case)."""
    leg = [(97.4, 99.0, 97.3, 98.9, 3000),               # strong green, not past 100.5
           (98.9, 99.6, 98.5, 99.1), (99.1, 99.5, 98.7, 98.95),   # pause candles, close above the base high 97.8
           (98.95, 101.2, 98.9, 101.0, 2500)]            # strong green closes above 100.5
    z = _dbr_leg(leg)
    assert len(z) == 1 and z[0].distal == pytest.approx(96.8) and z[0].proximal == pytest.approx(97.4)
    assert z[0].leg_count == 4


def test_pause_that_gives_back_the_base_ends_the_rally():
    leg = [(97.4, 99.0, 97.3, 98.9, 3000), (98.9, 99.0, 97.0, 97.5),   # pause closes back below base high 97.8
           (97.5, 101.2, 97.4, 101.0, 2500)]
    assert all(z.distal != pytest.approx(96.8) for z in _dbr_leg(leg))


def test_wick_through_far_edge_breaks_zone():
    rows = noise(30) + [(100, 100.2, 97.0, 97.2), (97.2, 97.8, 96.8, 97.4)] + _run(4)
    ok = rows + noise(6, 103) + [(103, 103.2, 97.0, 98.0)]           # dips to 97.0: above distal 96.8
    hit = rows + noise(6, 103) + [(103, 103.2, 96.7, 98.0)]          # wick to 96.7 < 96.8, close above
    assert [z for z in detect_zones(bars(ok)) if z.kind == "demand" and z.distal == pytest.approx(96.8)]
    assert not [z for z in detect_zones(bars(hit)) if z.kind == "demand" and z.distal == pytest.approx(96.8)]


def test_yahoo_30_minute_built_from_15_minute_on_nse_grid():
    calls = []
    y = YahooData(["NSE:INFY"], download=fake_yahoo(calls))
    m30 = y.candles("NSE:INFY", 30)
    assert [c[1] for c in calls] == ["15m"]                          # no separate (clock-aligned) 30m download
    assert [t.strftime("%H:%M") for t in m30.index[:3]] == ["09:15", "09:45", "10:15"]


def test_missing_child_timeframe_does_not_hide_the_others():
    class Partial(DemoData):
        def candles(self, symbol, tf):
            if tf == 30:
                raise LookupError("no 30 data")
            return super().candles(symbol, tf)
    hits, ctx = analyse(Partial(days=300), "NSE:INFY", "intraday")
    assert ctx is not None and ctx["tf"] in (60, 15)


def test_forming_candle_wick_breaks_zone():
    from scanner.scan import drop_breached
    sup = Zone("supply", "RBD", proximal=1303.5, distal=1414.9, formed_at=None, formed_idx=0, base_count=2, leg_strength=2.0)
    dem = Zone("demand", "DBR", proximal=315.35, distal=287.0, formed_at=None, formed_idx=0, base_count=1, leg_strength=2.0)
    forming = pd.DataFrame({"open": [1381.0], "high": [1452.3], "low": [1348.2], "close": [1381.3]})
    assert drop_breached([sup, dem], forming) == [dem]           # DRREDDY Dec 2026 wick 1452.3 > 1414.9
    assert drop_breached([sup], forming.assign(high=1410.0)) == [sup]
    assert drop_breached([dem], pd.DataFrame({"low": [286.0], "high": [300.0]})) == []


def test_all_stocks_weekly_and_daily_lists():
    from scanner.scan import CATEGORIES, Scanner
    for cat, tf in (("weekly_all", "W"), ("daily_all", "D")):
        cfg = CATEGORIES[cat]
        assert cfg["tf"] == tf and cfg["all_stocks"] and cfg["settings"] == CATEGORIES["monthly"]["settings"]
    data = DemoData(days=400)
    w = data.candles("NSE:INFY", "W")
    assert all(t.dayofweek == 4 for t in w.index)                       # weekly candles labelled Friday
    assert completed(w, "W", data.now()).index[-1] == w.index[-1]      # demo ends Fri 11 Dec 15:30: week closed
    assert completed(w, "W", data.now().replace(hour=11)).index[-1] < w.index[-1]
    syms = ["NSE:INFY", "NSE:TCS", "NSE:SBIN", "NSE:HAL", "NSE:RELIANCE", "NSE:ITC"]
    for cat in ("weekly_all", "daily_all"):
        res = Scanner(data, syms).scan(cat)
        assert res["all_stocks"] and not res["errors"]
        for h in res["hits"]:
            assert (h["kind"] == "demand" and h["zone_bottom"] <= h["price"]) or (h["kind"] == "supply" and h["zone_top"] >= h["price"])
