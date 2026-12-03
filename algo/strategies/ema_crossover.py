import numpy as np
import pandas as pd

from ..indicators import ema
from .base import Strategy


class EmaCrossover(Strategy):
    """Long when fast EMA > slow EMA; short (if allowed) or flat otherwise."""

    name = "ema_crossover"

    def __init__(self, fast: int = 9, slow: int = 21, allow_short: bool = False):
        super().__init__(fast=fast, slow=slow, allow_short=allow_short)
        self.fast, self.slow, self.allow_short = fast, slow, allow_short

    @property
    def warmup(self):
        return self.slow * 3

    def signals(self, df):
        f, s = ema(df["close"], self.fast), ema(df["close"], self.slow)
        sig = np.where(f > s, 1, -1 if self.allow_short else 0)
        out = pd.Series(sig, index=df.index)
        out.iloc[: self.warmup] = 0
        return out
