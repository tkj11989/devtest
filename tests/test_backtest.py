import numpy as np
import pandas as pd

from algo.backtest import run_backtest
from algo.strategies import get_strategy
from algo.strategies.base import Strategy


class AlwaysLong(Strategy):
    warmup = 0

    def signals(self, df):
        return pd.Series(1, index=df.index)


def test_always_long_matches_buy_and_hold_from_second_open(candles):
    df = candles(np.linspace(100, 120, 50), freq="1D")
    res = run_backtest(df, AlwaysLong(), cost_bps=0)
    # signal on bar0 close -> enter bar1 open (=bar0 close=100), hold to last close
    assert res.equity.iloc[-1] == np.float64(res.equity.iloc[-1])
    assert abs(res.equity.iloc[-1] - 120 / 100) < 1e-9
    assert len(res.trades) == 1


def test_costs_reduce_returns(candles):
    rng = np.random.default_rng(0)
    df = candles(100 + rng.standard_normal(500).cumsum(), freq="1D")
    s = get_strategy("ema_crossover", {"fast": 5, "slow": 20, "allow_short": True})
    a = run_backtest(df, s, cost_bps=0).equity.iloc[-1]
    b = run_backtest(df, s, cost_bps=20).equity.iloc[-1]
    assert b < a


def test_no_lookahead(candles):
    """Changing the future must not change past equity."""
    rng = np.random.default_rng(1)
    closes = 100 + rng.standard_normal(300).cumsum()
    s = get_strategy("ema_crossover", {"fast": 5, "slow": 20})
    a = run_backtest(candles(closes, freq="1D"), s).equity
    closes2 = closes.copy()
    closes2[200:] += 50
    b = run_backtest(candles(closes2, freq="1D"), s).equity
    assert np.allclose(a.iloc[:200], b.iloc[:200])


def test_intraday_flat_overnight(candles):
    day1 = candles(np.linspace(100, 110, 75), start="2026-12-01 09:15")
    day2 = candles(np.linspace(110, 120, 75), start="2026-12-02 09:15")
    df = pd.concat([day1, day2])
    res = run_backtest(df, AlwaysLong(), cost_bps=0, intraday=True)
    for t in res.trades:
        assert t.entry_time.date() == t.exit_time.date()
        assert t.exit_time.time() <= pd.Timestamp("15:15").time()
    assert len(res.trades) == 2
    assert res.stats()["trades"] == 2
