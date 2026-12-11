from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def now_ist() -> datetime:
    return datetime.now(IST)


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    SL = "SL"        # stop-loss limit
    SL_M = "SL-M"    # stop-loss market


class Product(str, Enum):
    INTRADAY = "INTRADAY"   # Zerodha MIS
    CNC = "CNC"             # delivery
    MARGIN = "MARGIN"       # Zerodha NRML (F&O carry)


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


@dataclass
class OrderRequest:
    symbol: str                 # common format, e.g. "NSE:RELIANCE"
    side: Side
    qty: int
    order_type: OrderType = OrderType.MARKET
    product: Product = Product.INTRADAY
    price: float = 0.0          # limit price
    trigger_price: float = 0.0  # stop trigger
    tag: str = "algo"


@dataclass
class Order:
    order_id: str
    symbol: str
    side: Side
    qty: int
    status: OrderStatus
    filled_qty: int = 0
    avg_price: float = 0.0
    message: str = ""


@dataclass
class Position:
    symbol: str
    qty: int                    # +long / -short
    avg_price: float
    pnl: float = 0.0            # realised + unrealised, as reported by broker
    ltp: float = 0.0
    product: str = ""


@dataclass
class Funds:
    available: float
    used: float = 0.0
    raw: dict = field(default_factory=dict)
