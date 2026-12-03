from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time
from pathlib import Path

from .models import OrderRequest

log = logging.getLogger("risk")


def _t(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


@dataclass
class RiskManager:
    max_daily_loss: float = 2000
    max_qty_per_order: int = 500
    max_open_positions: int = 3
    max_orders_per_day: int = 40
    trade_start: str = "09:20"
    trade_end: str = "15:00"
    square_off: str = "15:10"
    kill_switch_file: str = "KILL"

    orders_today: int = 0
    halted_reason: str = ""
    _day: date | None = field(default=None, repr=False)

    @classmethod
    def from_config(cls, cfg: dict) -> "RiskManager":
        return cls(**cfg)

    def new_day(self, today: date) -> None:
        if self._day != today:
            self._day, self.orders_today, self.halted_reason = today, 0, ""

    def halt(self, reason: str) -> None:
        if not self.halted_reason:
            log.error("TRADING HALTED: %s", reason)
        self.halted_reason = reason

    def kill_switch(self) -> bool:
        return Path(self.kill_switch_file).exists()

    def in_entry_window(self, now: datetime) -> bool:
        return _t(self.trade_start) <= now.time() < _t(self.trade_end)

    def past_square_off(self, now: datetime) -> bool:
        return now.time() >= _t(self.square_off)

    def check_pnl(self, day_pnl: float) -> None:
        if day_pnl <= -abs(self.max_daily_loss):
            self.halt(f"daily loss {day_pnl:.0f} breached limit {-abs(self.max_daily_loss):.0f}")

    def allow(self, req: OrderRequest, *, is_exit: bool, open_positions: int, now: datetime) -> tuple[bool, str]:
        """Exits (reducing/closing a position) are never blocked, so you can always
        get flat. Entries go through every check."""
        if req.qty <= 0:
            return False, "qty <= 0"
        if is_exit:
            return True, ""
        if req.qty > self.max_qty_per_order:
            return False, f"qty {req.qty} > max_qty_per_order {self.max_qty_per_order}"
        if self.orders_today >= self.max_orders_per_day:
            return False, "max_orders_per_day reached"
        if self.kill_switch():
            return False, "kill switch file present"
        if self.halted_reason:
            return False, f"halted: {self.halted_reason}"
        if not self.in_entry_window(now):
            return False, "outside entry window"
        if open_positions >= self.max_open_positions:
            return False, "max_open_positions reached"
        return True, ""

    def record_order(self) -> None:
        self.orders_today += 1
