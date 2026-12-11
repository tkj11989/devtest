import pytest

from algo.brokers.paper import PaperBroker
from algo.models import OrderRequest, OrderStatus, OrderType, Side


def test_long_round_trip_pnl():
    b = PaperBroker(None, starting_cash=100_000, slippage_bps=0)
    b.set_price("NSE:X", 100)
    b.place_order(OrderRequest("NSE:X", Side.BUY, 10))
    b.set_price("NSE:X", 110)
    assert b.positions()[0].pnl == pytest.approx(100)  # unrealised
    b.place_order(OrderRequest("NSE:X", Side.SELL, 10))
    p = b.positions()[0]
    assert p.qty == 0 and p.pnl == pytest.approx(100)
    assert b.funds().available == pytest.approx(100_100)


def test_flip_short_and_slippage():
    b = PaperBroker(None, slippage_bps=10)
    b.set_price("NSE:X", 100)
    b.place_order(OrderRequest("NSE:X", Side.BUY, 5))
    b.place_order(OrderRequest("NSE:X", Side.SELL, 10))   # flip to -5
    p = b.position_map()["NSE:X"]
    assert p.qty == -5
    assert p.avg_price == pytest.approx(99.9)
    assert p.pnl < 0  # paid slippage both ways


def test_limit_rejected():
    b = PaperBroker(None)
    b.set_price("NSE:X", 100)
    oid = b.place_order(OrderRequest("NSE:X", Side.BUY, 1, OrderType.LIMIT, price=99))
    assert next(o for o in b.orders() if o.order_id == oid).status == OrderStatus.REJECTED
