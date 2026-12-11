"""Fyers API v3 adapter.  pip install fyers-apiv3"""
from __future__ import annotations

import re
from datetime import datetime

import pandas as pd

from ..config import env
from ..models import Funds, Order, OrderRequest, OrderStatus, OrderType, Position, Product, Side
from ..tokens import load_token
from .base import Broker, candles_to_df

_TYPE = {OrderType.LIMIT: 1, OrderType.MARKET: 2, OrderType.SL_M: 3, OrderType.SL: 4}
_PRODUCT = {Product.INTRADAY: "INTRADAY", Product.CNC: "CNC", Product.MARGIN: "MARGIN"}
_STATUS = {1: OrderStatus.CANCELLED, 2: OrderStatus.FILLED, 5: OrderStatus.REJECTED}


_DERIV = re.compile(r"(\d+(CE|PE)|FUT)$")   # option = strike digits + CE/PE (not RELIANCE!)


def to_fyers(symbol: str) -> str:
    """'NSE:RELIANCE' -> 'NSE:RELIANCE-EQ'. Symbols that already carry a Fyers
    suffix/derivative name (e.g. 'NSE:NIFTY24DECFUT', 'NSE:SBIN-EQ') pass through."""
    exch, s = symbol.split(":", 1)
    if "-" in s or _DERIV.search(s):
        return symbol
    return f"{exch}:{s}-EQ"


def from_fyers(symbol: str) -> str:
    return symbol[:-3] if symbol.endswith("-EQ") else symbol


def _check(resp: dict) -> dict:
    if resp.get("s") != "ok":
        raise RuntimeError(f"Fyers error: {resp}")
    return resp


class FyersBroker(Broker):
    name = "fyers"

    def __init__(self, client=None):
        if client is None:
            from fyers_apiv3 import fyersModel
            client = fyersModel.FyersModel(client_id=env("FYERS_CLIENT_ID"), token=load_token("fyers"),
                                           is_async=False, log_path="")
        self.f = client

    # ---------- auth ----------
    @staticmethod
    def _session():
        from fyers_apiv3 import fyersModel
        return fyersModel.SessionModel(client_id=env("FYERS_CLIENT_ID"), secret_key=env("FYERS_SECRET_KEY"),
                                       redirect_uri=env("FYERS_REDIRECT_URI"), response_type="code",
                                       grant_type="authorization_code")

    @classmethod
    def login_url(cls) -> str:
        return cls._session().generate_authcode()

    @classmethod
    def exchange_token(cls, auth_code: str) -> str:
        s = cls._session()
        s.set_token(auth_code)
        resp = s.generate_token()
        if "access_token" not in resp:
            raise RuntimeError(f"Fyers login failed: {resp}")
        return resp["access_token"]

    # ---------- data ----------
    def ltp(self, symbols):
        resp = _check(self.f.quotes(data={"symbols": ",".join(to_fyers(s) for s in symbols)}))
        return {from_fyers(q["n"]): float(q["v"]["lp"]) for q in resp["d"]}

    def history(self, symbol, start: datetime, end: datetime, timeframe=5) -> pd.DataFrame:
        resp = _check(self.f.history(data={
            "symbol": to_fyers(symbol),
            "resolution": str(timeframe),
            "date_format": "1",
            "range_from": start.strftime("%Y-%m-%d"),
            "range_to": end.strftime("%Y-%m-%d"),
            "cont_flag": "1",
        }))
        return candles_to_df(resp.get("candles", []), ts_unit="s")

    # ---------- trading ----------
    def place_order(self, req: OrderRequest) -> str:
        resp = _check(self.f.place_order(data={
            "symbol": to_fyers(req.symbol),
            "qty": req.qty,
            "type": _TYPE[req.order_type],
            "side": 1 if req.side == Side.BUY else -1,
            "productType": _PRODUCT[req.product],
            "limitPrice": req.price,
            "stopPrice": req.trigger_price,
            "validity": "DAY",
            "disclosedQty": 0,
            "offlineOrder": False,
            "orderTag": "".join(c for c in req.tag if c.isalnum())[:20] or "algo",
        }))
        return str(resp["id"])

    def cancel_order(self, order_id):
        _check(self.f.cancel_order(data={"id": order_id}))

    def orders(self):
        resp = _check(self.f.orderbook())
        return [Order(
            order_id=str(o["id"]),
            symbol=from_fyers(o["symbol"]),
            side=Side.BUY if o["side"] == 1 else Side.SELL,
            qty=int(o["qty"]),
            status=_STATUS.get(o["status"], OrderStatus.PENDING),
            filled_qty=int(o.get("filledQty") or 0),
            avg_price=float(o.get("tradedPrice") or 0),
            message=o.get("message", ""),
        ) for o in resp.get("orderBook", [])]

    def positions(self):
        resp = _check(self.f.positions())
        return [Position(
            symbol=from_fyers(p["symbol"]),
            qty=int(p["netQty"]),
            avg_price=float(p["netAvg"]),
            pnl=float(p["pl"]),
            ltp=float(p.get("ltp") or 0),
            product=p.get("productType", ""),
        ) for p in resp.get("netPositions", [])]

    def funds(self):
        resp = _check(self.f.funds())
        rows = {r["title"]: r for r in resp.get("fund_limit", [])}
        avail = rows.get("Available Balance", {}).get("equityAmount", 0)
        used = rows.get("Utilized Amount", {}).get("equityAmount", 0)
        return Funds(available=float(avail), used=float(used), raw=resp)
