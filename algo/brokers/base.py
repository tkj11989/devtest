from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

import pandas as pd

from ..models import Funds, Order, OrderRequest, Position


class Broker(ABC):
    """Common interface. Symbols are always in the common format 'EXCHANGE:SYMBOL'."""

    name: str = "base"

    # --- market data ---
    @abstractmethod
    def ltp(self, symbols: list[str]) -> dict[str, float]: ...

    @abstractmethod
    def history(self, symbol: str, start: datetime, end: datetime, timeframe: int | str) -> pd.DataFrame:
        """Candles with DatetimeIndex (IST) and columns open, high, low, close, volume.
        timeframe: minutes as int, or 'D' for daily."""

    # --- trading ---
    @abstractmethod
    def place_order(self, req: OrderRequest) -> str: ...

    @abstractmethod
    def cancel_order(self, order_id: str) -> None: ...

    @abstractmethod
    def orders(self) -> list[Order]: ...

    @abstractmethod
    def positions(self) -> list[Position]: ...

    @abstractmethod
    def funds(self) -> Funds: ...

    # --- helpers ---
    def position_map(self) -> dict[str, Position]:
        return {p.symbol: p for p in self.positions() if p.qty != 0}

    def day_pnl(self) -> float:
        return sum(p.pnl for p in self.positions())


def candles_to_df(rows: list, ts_unit: str | None = None) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=["time", "open", "high", "low", "close", "volume"])
    if df.empty:
        return df.set_index("time")
    if ts_unit:
        t = pd.to_datetime(df["time"], unit=ts_unit, utc=True)
    else:
        t = pd.to_datetime(df["time"])
        if t.dt.tz is None:
            t = t.dt.tz_localize("Asia/Kolkata")
    df["time"] = t.dt.tz_convert("Asia/Kolkata")
    return df.set_index("time").astype(float)
