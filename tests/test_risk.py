from datetime import datetime

from algo.models import IST, OrderRequest, Side
from algo.risk import RiskManager

T = datetime(2026, 12, 1, 10, 0, tzinfo=IST)


def req(q=10):
    return OrderRequest("NSE:X", Side.BUY, q)


def test_entry_checks():
    r = RiskManager(max_qty_per_order=50, max_open_positions=2, kill_switch_file="/nonexistent/KILL")
    assert r.allow(req(), is_exit=False, open_positions=0, now=T)[0]
    assert not r.allow(req(100), is_exit=False, open_positions=0, now=T)[0]
    assert not r.allow(req(), is_exit=False, open_positions=2, now=T)[0]
    assert not r.allow(req(), is_exit=False, open_positions=0, now=T.replace(hour=9, minute=16))[0]
    assert not r.allow(req(), is_exit=False, open_positions=0, now=T.replace(hour=15, minute=5))[0]


def test_daily_loss_halts_entries_but_not_exits():
    r = RiskManager(max_daily_loss=1000, kill_switch_file="/nonexistent/KILL")
    r.check_pnl(-1200)
    assert r.halted_reason
    assert not r.allow(req(), is_exit=False, open_positions=0, now=T)[0]
    assert r.allow(req(10_000), is_exit=True, open_positions=1, now=T)[0]
    r.new_day(T.date().replace(day=2))
    assert not r.halted_reason


def test_kill_switch(tmp_path):
    k = tmp_path / "KILL"
    r = RiskManager(kill_switch_file=str(k))
    assert r.allow(req(), is_exit=False, open_positions=0, now=T)[0]
    k.touch()
    assert not r.allow(req(), is_exit=False, open_positions=0, now=T)[0]


def test_order_cap():
    r = RiskManager(max_orders_per_day=1, kill_switch_file="/nonexistent/KILL")
    r.record_order()
    assert not r.allow(req(), is_exit=False, open_positions=0, now=T)[0]
