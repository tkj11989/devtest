from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from scanner.data import IST, DemoData, YahooData, completed
from scanner.scan import _status, analyse
from scanner.zones import Zone, detect_zones, score_zone


def bars(rows, start="2026-12-01 09:15", freq="15min"):
    idx = pd.date_range(start, periods=len(rows), freq=freq, tz="Asia/Kolkata")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx).assign(volume=1000.0)


def noise(n, px=100.0):
    # small alternating candles to build an ATR of ~1
    return [(px, px + 0.5, px - 0.5, px + (0.3 if i % 2 else -0.3)) for i in range(n)]


def test_drop_base_rally_demand_zone():
    rows = noise(30)
    rows += [(100, 100.2, 97.0, 97.2)]                     # leg-in: drop
    rows += [(97.2, 97.8, 96.8, 97.4), (97.4, 97.9, 96.9, 97.3)]   # base
    rows += [(97.3, 101.6, 97.1, 101.5)]                   # leg-out: rally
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
    rows += [(97.3, 101.6, 97.1, 101.5)]                                 # leg-out: rally
    rows += noise(10, 102)
    return [z for z in detect_zones(bars(rows)) if z.kind == "demand"]


def test_base_limited_to_three_candles():
    assert _dbr_with_base(3)[0].base_count == 3
    assert _dbr_with_base(4) == []         # 4 base candles: rejected, not truncated to 3


def test_rally_base_drop_supply_and_test_count():
    rows = noise(30)
    rows += [(100, 103, 99.9, 102.9)]                      # leg-in rally
    rows += [(102.9, 103.3, 102.5, 102.7)]                 # base
    rows += [(102.7, 102.8, 98.6, 98.7)]                   # leg-out drop
    rows += [(98.7, 99.5, 98.5, 99.0)] * 3
    rows += [(99.0, 102.8, 98.9, 101.0)]                   # rallies into zone: test 1
    rows += [(101.0, 101.2, 99.0, 99.2)] * 3
    zones = detect_zones(bars(rows))
    s = [z for z in zones if z.kind == "supply"]
    assert len(s) == 1 and s[0].pattern == "RBD" and s[0].tests == 1


def _supply_with_tests(n):
    rows = noise(30)
    rows += [(100, 103, 99.9, 102.9), (102.9, 103.3, 102.5, 102.7), (102.7, 102.8, 98.6, 98.7)]
    for _ in range(n):
        rows += [(98.7, 99.5, 98.5, 99.0)] * 2
        rows += [(99.0, 102.8, 98.9, 101.0)]                # into the zone: one test
        rows += [(101.0, 101.2, 99.0, 99.2)] * 2
    return [z for z in detect_zones(bars(rows)) if z.kind == "supply"]


def test_max_two_tests():
    assert _supply_with_tests(2)[0].tests == 2
    assert _supply_with_tests(3) == []                      # third test: zone exhausted


def test_broken_zone_dropped():
    rows = noise(30)
    rows += [(100, 100.2, 97.0, 97.2), (97.2, 97.8, 96.8, 97.4), (97.3, 101.6, 97.1, 101.5)]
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
                if cat == "btst":
                    assert h["kind"] == "demand" and "Strong close" in h["badges"]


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
