from unittest.mock import MagicMock

from algo.brokers.fyers import FyersBroker, from_fyers, to_fyers
from algo.brokers.zerodha import ZerodhaBroker
from algo.models import OrderRequest, OrderType, Product, Side


def test_fyers_symbols():
    assert to_fyers("NSE:RELIANCE") == "NSE:RELIANCE-EQ"
    assert to_fyers("NSE:TATAPOWER") == "NSE:TATAPOWER-EQ"
    assert to_fyers("NSE:NIFTY26D0826000CE") == "NSE:NIFTY26D0826000CE"
    assert to_fyers("NSE:NIFTY26DECFUT") == "NSE:NIFTY26DECFUT"
    assert to_fyers("NSE:NIFTY50-INDEX") == "NSE:NIFTY50-INDEX"
    assert from_fyers("NSE:RELIANCE-EQ") == "NSE:RELIANCE"


def test_fyers_place_order_payload():
    c = MagicMock()
    c.place_order.return_value = {"s": "ok", "id": "123"}
    oid = FyersBroker(c).place_order(OrderRequest("NSE:SBIN", Side.SELL, 3, OrderType.MARKET, Product.INTRADAY))
    assert oid == "123"
    d = c.place_order.call_args.kwargs["data"]
    assert d["symbol"] == "NSE:SBIN-EQ" and d["side"] == -1 and d["type"] == 2 and d["qty"] == 3
    assert d["productType"] == "INTRADAY"


def test_fyers_positions_and_history():
    c = MagicMock()
    c.positions.return_value = {"s": "ok", "netPositions": [
        {"symbol": "NSE:SBIN-EQ", "netQty": -3, "netAvg": 800.0, "pl": 12.5, "ltp": 796, "productType": "INTRADAY"}]}
    c.history.return_value = {"s": "ok", "candles": [[1764561300, 1, 2, 0.5, 1.5, 100]]}
    b = FyersBroker(c)
    p = b.positions()[0]
    assert (p.symbol, p.qty, p.pnl) == ("NSE:SBIN", -3, 12.5)
    df = b.history("NSE:SBIN", __import__("datetime").datetime(2025, 12, 1), __import__("datetime").datetime(2025, 12, 1), 5)
    assert str(df.index.tz) == "Asia/Kolkata" and df["close"].iloc[0] == 1.5


def test_zerodha_place_order_mapping():
    k = MagicMock()
    k.VARIETY_REGULAR = "regular"
    k.place_order.return_value = 999
    oid = ZerodhaBroker(k).place_order(OrderRequest("NSE:INFY", Side.BUY, 2, OrderType.MARKET, Product.INTRADAY))
    assert oid == "999"
    kw = k.place_order.call_args.kwargs
    assert kw["exchange"] == "NSE" and kw["tradingsymbol"] == "INFY" and kw["product"] == "MIS"
    assert kw["transaction_type"] == "BUY" and kw["order_type"] == "MARKET" and kw["price"] is None
    assert kw["market_protection"] == -1
