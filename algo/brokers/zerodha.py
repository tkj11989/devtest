"""Zerodha Kite Connect adapter.  pip install kiteconnect
Note: Kite historical candles need the paid Historical API add-on; use Fyers as
data_broker if you don't have it."""
from __future__ import annotations

from datetime import datetime

import pandas as pd

from ..config import env
from ..models import Funds, Order, OrderRequest, OrderStatus, OrderType, Position, Product, Side
from ..tokens import load_token
from .base import Broker, candles_to_df

_PRODUCT = {Product.INTRADAY: "MIS", Product.CNC: "CNC", Product.MARGIN: "NRML"}
_STATUS = {"COMPLETE": OrderStatus.FILLED, "CANCELLED": OrderStatus.CANCELLED, "REJECTED": OrderStatus.REJECTED}
_INTERVAL = {1: "minute", 3: "3minute", 5: "5minute", 10: "10minute", 15: "15minute",
             30: "30minute", 60: "60minute", "D": "day"}


def split(symbol: str) -> tuple[str, str]:
    exch, ts = symbol.split(":", 1)
    return exch, ts


class ZerodhaBroker(Broker):
    name = "zerodha"

    def __init__(self, kite=None):
        if kite is None:
            from kiteconnect import KiteConnect
            kite = KiteConnect(api_key=env("KITE_API_KEY"))
            kite.set_access_token(load_token("zerodha"))
        self.kite = kite
        self._tokens: dict[str, int] = {}

    # ---------- auth ----------
    @staticmethod
    def login_url() -> str:
        from kiteconnect import KiteConnect
        return KiteConnect(api_key=env("KITE_API_KEY")).login_url()

    @staticmethod
    def exchange_token(request_token: str) -> str:
        from kiteconnect import KiteConnect
        kite = KiteConnect(api_key=env("KITE_API_KEY"))
        data = kite.generate_session(request_token, api_secret=env("KITE_API_SECRET"))
        return data["access_token"]

    # ---------- data ----------
    def ltp(self, symbols):
        data = self.kite.ltp(symbols)
        for s, v in data.items():
            self._tokens[s] = v["instrument_token"]
        return {s: float(v["last_price"]) for s, v in data.items()}

    def _instrument_token(self, symbol: str) -> int:
        if symbol not in self._tokens:
            self.ltp([symbol])
        return self._tokens[symbol]

    def history(self, symbol, start: datetime, end: datetime, timeframe=5) -> pd.DataFrame:
        rows = self.kite.historical_data(self._instrument_token(symbol), start, end, _INTERVAL[timeframe])
        return candles_to_df([[r["date"], r["open"], r["high"], r["low"], r["close"], r["volume"]] for r in rows])

    # ---------- trading ----------
    def place_order(self, req: OrderRequest) -> str:
        exch, ts = split(req.symbol)
        k = self.kite
        return str(k.place_order(
            variety=k.VARIETY_REGULAR,
            exchange=exch,
            tradingsymbol=ts,
            transaction_type=req.side.value,
            quantity=req.qty,
            product=_PRODUCT[req.product],
            order_type=req.order_type.value,
            price=req.price or None,
            trigger_price=req.trigger_price or None,
            tag=req.tag[:20],
            # -1 = exchange "auto" market protection; required for API market orders
            market_protection=-1 if req.order_type in (OrderType.MARKET, OrderType.SL_M) else None,
        ))

    def cancel_order(self, order_id):
        self.kite.cancel_order(variety=self.kite.VARIETY_REGULAR, order_id=order_id)

    def orders(self):
        out = []
        for o in self.kite.orders():
            out.append(Order(
                order_id=str(o["order_id"]),
                symbol=f'{o["exchange"]}:{o["tradingsymbol"]}',
                side=Side(o["transaction_type"]),
                qty=int(o["quantity"]),
                status=_STATUS.get(o["status"], OrderStatus.PENDING),
                filled_qty=int(o.get("filled_quantity") or 0),
                avg_price=float(o.get("average_price") or 0),
                message=o.get("status_message") or "",
            ))
        return out

    def positions(self):
        return [Position(
            symbol=f'{p["exchange"]}:{p["tradingsymbol"]}',
            qty=int(p["quantity"]),
            avg_price=float(p["average_price"]),
            pnl=float(p["pnl"]),
            ltp=float(p["last_price"]),
            product=p["product"],
        ) for p in self.kite.positions()["net"]]

    def funds(self):
        eq = self.kite.margins()["equity"]
        return Funds(available=float(eq["net"]), used=float(eq["utilised"]["debits"]), raw=eq)
