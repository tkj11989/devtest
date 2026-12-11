from datetime import datetime, timedelta

import numpy as np

from algo.brokers.base import Broker
from algo.brokers.paper import PaperBroker
from algo.engine import Engine
from algo.models import IST
from algo.risk import RiskManager
from algo.strategies.base import Strategy


class FakeData(Broker):
    name = "fake"

    def __init__(self, df):
        self.df = df

    def ltp(self, symbols):
        return {s: float(self.df["close"].iloc[-1]) for s in symbols}

    def history(self, symbol, start, end, timeframe=5):
        return self.df[self.df.index <= end]

    def place_order(self, req): raise NotImplementedError
    def cancel_order(self, oid): ...
    def orders(self): return []
    def positions(self): return []
    def funds(self): ...


class Fixed(Strategy):
    warmup = 1

    def __init__(self, d):
        super().__init__()
        self.d = d

    def signals(self, df):
        import pandas as pd
        return pd.Series(self.d, index=df.index)


def setup(candles, direction, **risk):
    df = candles(np.full(40, 100.0))
    data = FakeData(df)
    paper = PaperBroker(data, slippage_bps=0)
    r = RiskManager(kill_switch_file="/nonexistent/KILL", **risk)
    strat = Fixed(direction)
    eng = Engine(data, paper, strat, r, ["NSE:X"], timeframe=5, capital_per_trade=10_000)
    now = df.index[-1].to_pydatetime() + timedelta(minutes=5, seconds=3)
    return eng, paper, strat, now


def test_enters_and_exits(candles):
    eng, paper, strat, now = setup(candles, 1)
    eng.step(now)
    assert paper.position_map()["NSE:X"].qty == 100
    eng.step(now)                       # no resize / duplicate order
    assert len(paper.orders()) == 1
    strat.d = 0
    eng.step(now)
    assert "NSE:X" not in paper.position_map()


def test_flip_long_to_short(candles):
    eng, paper, strat, now = setup(candles, 1)
    eng.step(now)
    strat.d = -1
    eng.step(now)
    assert paper.position_map()["NSE:X"].qty == -100


def test_square_off_time(candles):
    eng, paper, strat, now = setup(candles, 1)
    eng.step(now)
    eng.step(now.replace(hour=15, minute=12))
    assert not paper.position_map()


def test_kill_switch_squares_off(candles, tmp_path):
    eng, paper, strat, now = setup(candles, 1)
    eng.step(now)
    k = tmp_path / "KILL"
    eng.risk.kill_switch_file = str(k)
    k.touch()
    eng.step(now)
    assert not paper.position_map()
