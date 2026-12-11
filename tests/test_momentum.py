"""Focus-20 momentum rules on hand-built candles."""
from datetime import date, datetime, time, timedelta

import pandas as pd

from scanner import momentum as mo
from scanner.data import IST

D = date(2026, 12, 10)


def bars(path, d=D):
    """path = list of (open, high, low, close) for consecutive 15-min bars from 09:15."""
    idx = [datetime.combine(d, time(9, 15), tzinfo=IST) + timedelta(minutes=15 * i) for i in range(len(path))]
    return pd.DataFrame(path, columns=["open", "high", "low", "close"], index=pd.DatetimeIndex(idx)).assign(volume=1000.0)


def daily(prev_close, d=D):
    idx = pd.DatetimeIndex([pd.Timestamp(d - timedelta(days=1), tz=IST), pd.Timestamp(d, tz=IST)])
    return pd.DataFrame({"open": [prev_close] * 2, "high": [prev_close] * 2, "low": [prev_close] * 2,
                         "close": [prev_close, prev_close], "volume": [1.0, 1.0]}, index=idx)


def strong_first_hour(pc=100.0):
    # 4 bars 09:15-10:00, closing at the high: +2% on the day, close position 1.0
    return [(pc, pc + 0.5, pc - 0.2, pc + 0.5), (pc + 0.5, pc + 1.0, pc + 0.4, pc + 1.0),
            (pc + 1.0, pc + 1.5, pc + 0.9, pc + 1.5), (pc + 1.5, pc + 2.0, pc + 1.4, pc + 2.0)]


def flat_day(n, px=100.0):
    return [(px, px + 0.05, px - 0.05, px)] * n


class Data:
    def __init__(self, series):
        self.s = series                                  # {symbol: (15m df, daily df)}

    def candles(self, sym, tf):
        if sym not in self.s:
            raise LookupError(sym)
        return self.s[sym][0] if tf == 15 else self.s[sym][1]


def nifty(up_pct):
    end = 20000 * (1 + up_pct / 100)
    step = (end - 20000) / 4
    fh = [(20000 + step * i, 20000 + step * (i + 1), 20000 + step * i, 20000 + step * (i + 1)) for i in range(4)]
    return bars(fh + flat_day(21, end)), daily(20000)


def run(stock_path, up_pct=0.4, at=time(15, 40), pc=100.0):
    data = Data({"NSE:X": (bars(stock_path), daily(pc))})
    ctx = Data({mo.NIFTY: nifty(up_pct)})
    return mo.evaluate(data, ctx, ["NSE:X"], datetime.combine(D, at, tzinfo=IST))


def test_buy_signal_closed_at_square_off():
    path = strong_first_hour() + [(102.1, 103.0, 101.5, 102.8)] + [(102.8, 103.2, 102.5, 103.0)] * 19
    out = run(path)
    r = out["results"][0]
    assert out["market"]["status"] == "PASS" and out["phase"] == "done"
    assert r["status"] == "BUY" and r["entry"] == 102.1 and r["stop"] == 99.8          # stop = first-hour low
    assert r["outcome"] == "CLOSED" and r["exit"] == 103.0 and r["ret_pct"] > 0


def test_stop_hit_fills_at_stop_or_gap_open():
    path = strong_first_hour() + [(102.1, 102.3, 101.0, 101.2), (101.2, 101.3, 98.0, 98.5)] + flat_day(18, 98.5)
    r = run(path)["results"][0]
    assert r["outcome"] == "STOPPED" and r["exit"] == 99.8 and r["exit_time"] == "10:30"
    gap = strong_first_hour() + [(102.1, 102.3, 101.0, 101.2), (99.0, 99.5, 98.0, 98.5)] + flat_day(18, 98.5)
    assert run(gap)["results"][0]["exit"] == 99.0                                        # opened below the stop


def test_market_filter_blocks_trades():
    out = run(strong_first_hour() + flat_day(21, 102), up_pct=0.10)
    assert out["market"]["status"] == "FAIL" and out["results"][0]["status"] == "NO TRADE"
    assert "market filter" in out["results"][0]["reasons"][0]


def test_weak_or_faded_first_hour_rejected():
    weak = [(100, 100.6, 99.9, 100.5)] * 4 + flat_day(21, 100.5)                        # only +0.5%
    assert "needs > +1.34%" in " ".join(run(weak)["results"][0]["reasons"])
    faded = strong_first_hour()[:3] + [(101.5, 103.0, 101.4, 101.9)] + flat_day(21, 101.9)  # +1.9% but closed off the high
    r = run(faded)["results"][0]
    assert r["status"] == "NO TRADE" and "top 10%" in " ".join(r["reasons"])


def test_waits_during_first_hour_and_pending_entry():
    path = strong_first_hour() + flat_day(21, 102)
    early = run(path, at=time(9, 50))
    assert early["phase"] == "first_hour" and early["market"]["status"] == "WAIT"
    assert early["results"][0]["status"] == "WAIT"
    # 10:16: the 10:15 bar has started (open known) but not closed
    live = run(path, at=time(10, 16))
    r = live["results"][0]
    assert live["phase"] == "live" and r["status"] == "BUY" and r["entry"] == 102 and r["outcome"] == "OPEN"


def test_missing_data_never_signals():
    data = Data({})
    ctx = Data({mo.NIFTY: nifty(0.5)})
    out = mo.evaluate(data, ctx, ["NSE:NOPE"], datetime.combine(D, time(12), tzinfo=IST))
    assert out["results"][0]["status"] == "NO DATA"
    out2 = mo.evaluate(Data({"NSE:X": (bars(strong_first_hour() + flat_day(21, 102)), daily(100))}), Data({}),
                       ["NSE:X"], datetime.combine(D, time(12), tzinfo=IST))
    assert out2["market"]["status"] == "UNAVAILABLE" and out2["results"][0]["status"] == "NO TRADE"


def test_history_keeps_finished_trades_and_updates_open_ones():
    path_open = strong_first_hour() + [(102.1, 102.5, 101.9, 102.3)] * 3
    open_run = run(path_open, at=time(11, 5))
    h1 = mo.update_history(None, open_run)
    assert h1["trades"][0]["outcome"] == "OPEN" and "net_10k" not in h1["trades"][0]
    done = run(strong_first_hour() + [(102.1, 103.0, 101.5, 102.8)] + [(102.8, 103.2, 102.5, 103.0)] * 19)
    h2 = mo.update_history(h1, done)
    t = h2["trades"][0]
    assert len(h2["trades"]) == 1 and t["outcome"] == "CLOSED" and t["net_10k"] > 0
    assert h2["sessions"][D.isoformat()]["market"] == "PASS"
    h3 = mo.update_history(h2, open_run)                 # a later stale run never rewrites a finished trade
    assert h3["trades"][0]["outcome"] == "CLOSED"


def test_net_per_10k_includes_costs():
    assert mo.net_per_10k(100, 100) < 0                  # flat trade loses slippage + charges
    assert 0 < mo.net_per_10k(100, 101) < 100
