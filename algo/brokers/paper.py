"""Paper broker: simulated fills at live LTP (from a real data broker) + slippage."""
from __future__ import annotations

import itertools

from ..models import Funds, Order, OrderRequest, OrderStatus, OrderType, Position, Side
from .base import Broker


class PaperBroker(Broker):
    name = "paper"

    def __init__(self, data: Broker | None, starting_cash: float = 100_000, slippage_bps: float = 5):
        self.data = data
        self.cash = starting_cash
        self.slip = slippage_bps / 10_000
        self._ids = itertools.count(1)
        self._orders: list[Order] = []
        self._pos: dict[str, dict] = {}   # symbol -> {qty, avg, realised}
        self._last: dict[str, float] = {}

    # data passthrough
    def ltp(self, symbols):
        px = self.data.ltp(symbols)
        self._last.update(px)
        return px

    def history(self, symbol, start, end, timeframe=5):
        return self.data.history(symbol, start, end, timeframe)

    def set_price(self, symbol: str, price: float) -> None:
        """For tests / backtests without a data broker."""
        self._last[symbol] = price

    def place_order(self, req: OrderRequest) -> str:
        oid = f"P{next(self._ids)}"
        if req.order_type != OrderType.MARKET:
            self._orders.append(Order(oid, req.symbol, req.side, req.qty, OrderStatus.REJECTED,
                                      message="paper broker supports MARKET orders only"))
            return oid
        ltp = self._last.get(req.symbol) if self.data is None else self.ltp([req.symbol])[req.symbol]
        if ltp is None:
            raise RuntimeError(f"No price for {req.symbol}")
        sign = 1 if req.side == Side.BUY else -1
        px = ltp * (1 + sign * self.slip)
        self._fill(req.symbol, sign * req.qty, px)
        self._orders.append(Order(oid, req.symbol, req.side, req.qty, OrderStatus.FILLED, req.qty, px))
        return oid

    def _fill(self, symbol: str, dq: int, px: float) -> None:
        p = self._pos.setdefault(symbol, {"qty": 0, "avg": 0.0, "realised": 0.0})
        q = p["qty"]
        self.cash -= dq * px
        if q == 0 or (q > 0) == (dq > 0):            # open / add
            p["avg"] = (p["avg"] * abs(q) + px * abs(dq)) / (abs(q) + abs(dq))
            p["qty"] = q + dq
            return
        closed = min(abs(q), abs(dq))                 # reduce / close / flip
        p["realised"] += closed * (px - p["avg"]) * (1 if q > 0 else -1)
        p["qty"] = q + dq
        if p["qty"] == 0:
            p["avg"] = 0.0
        elif (p["qty"] > 0) != (q > 0):
            p["avg"] = px

    def cancel_order(self, order_id):
        pass  # market orders fill instantly

    def orders(self):
        return list(self._orders)

    def positions(self):
        out = []
        for s, p in self._pos.items():
            ltp = self._last.get(s, p["avg"])
            unreal = p["qty"] * (ltp - p["avg"]) if p["qty"] else 0.0
            out.append(Position(s, p["qty"], p["avg"], p["realised"] + unreal, ltp, "PAPER"))
        return out

    def funds(self):
        return Funds(available=self.cash)
