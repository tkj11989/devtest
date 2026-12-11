import numpy as np
import pandas as pd

from ..indicators import rsi
from .base import Strategy


class RsiReversion(Strategy):
    """Buy oversold (RSI < low), exit when RSI > exit. Optional mirrored shorts."""

    name = "rsi_reversion"

    def __init__(self, period: int = 14, low: float = 30, high: float = 70, exit: float = 50,
                 allow_short: bool = False):
        super().__init__(period=period, low=low, high=high, exit=exit, allow_short=allow_short)
        self.period, self.low, self.high, self.exit, self.allow_short = period, low, high, exit, allow_short

    @property
    def warmup(self):
        return self.period * 3

    def signals(self, df):
        r = rsi(df["close"], self.period).to_numpy()
        out = np.zeros(len(r), dtype=int)
        pos = 0
        for i in range(self.warmup, len(r)):
            if pos == 0:
                if r[i] < self.low:
                    pos = 1
                elif self.allow_short and r[i] > self.high:
                    pos = -1
            elif pos == 1 and r[i] > self.exit:
                pos = 0
            elif pos == -1 and r[i] < self.exit:
                pos = 0
            out[i] = pos
        return pd.Series(out, index=df.index)
