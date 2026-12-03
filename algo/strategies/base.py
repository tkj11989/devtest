from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd


class Strategy(ABC):
    """A strategy maps candles -> desired position direction.

    Return +1 (be long), -1 (be short), 0 (be flat). The engine/backtester
    converts that target into orders, so strategies never deal with order plumbing.
    `signals()` must only use data up to each bar (no look-ahead).
    """

    name = "base"

    def __init__(self, **params):
        self.params = params

    @property
    def warmup(self) -> int:
        """Bars needed before signals are valid."""
        return 50

    @abstractmethod
    def signals(self, df: pd.DataFrame) -> pd.Series:
        """Target direction for every bar (index aligned with df)."""

    def target(self, df: pd.DataFrame) -> int:
        """Target for the latest completed bar."""
        if len(df) < self.warmup:
            return 0
        return int(self.signals(df).iloc[-1])
