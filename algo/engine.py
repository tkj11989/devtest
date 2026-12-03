"""Live/paper trading loop.

Every candle close: fetch history from data broker -> strategy target ->
diff against current position -> risk checks -> order on exec broker.
"""
from __future__ import annotations

import logging
import math
import time as _time
from datetime import datetime, timedelta

from .brokers.base import Broker
from .models import OrderRequest, OrderType, Product, Side, now_ist
from .risk import RiskManager
from .strategies.base import Strategy

log = logging.getLogger("engine")


class Engine:
    def __init__(self, data: Broker, execb: Broker, strategy: Strategy, risk: RiskManager,
                 symbols: list[str], timeframe: int = 5, lookback_days: int = 10,
                 product: str = "INTRADAY", capital_per_trade: float = 20000, dry_run: bool = False):
        self.data, self.exec, self.strategy, self.risk = data, execb, strategy, risk
        self.symbols, self.tf, self.lookback = symbols, timeframe, lookback_days
        self.product = Product(product)
        self.capital = capital_per_trade
        self.dry_run = dry_run

    # ----- sizing -----
    def qty_for(self, price: float) -> int:
        return max(0, math.floor(self.capital / price))

    # ----- order routing -----
    def _send(self, symbol: str, delta: int, is_exit: bool, now: datetime, open_positions: int) -> bool:
        side = Side.BUY if delta > 0 else Side.SELL
        req = OrderRequest(symbol, side, abs(delta), OrderType.MARKET, self.product, tag=self.strategy.name)
        ok, why = self.risk.allow(req, is_exit=is_exit, open_positions=open_positions, now=now)
        if not ok:
            log.info("BLOCKED %s %s %d: %s", symbol, side.value, abs(delta), why)
            return False
        if self.dry_run:
            log.info("DRY-RUN %s %s %d", symbol, side.value, abs(delta))
            return True
        try:
            oid = self.exec.place_order(req)
            self.risk.record_order()
            log.info("ORDER %s %s %d -> %s (%s)", symbol, side.value, abs(delta), oid, self.exec.name)
            return True
        except Exception as e:  # noqa: BLE001 - never crash the loop on one bad order
            log.exception("Order failed for %s: %s", symbol, e)
            return False

    def square_off_all(self, reason: str) -> None:
        now = now_ist()
        for sym, p in self.exec.position_map().items():
            if self.product == Product.INTRADAY and p.product not in ("MIS", "INTRADAY", "PAPER", ""):
                continue  # don't touch delivery holdings
            log.warning("Square off %s qty %d (%s)", sym, p.qty, reason)
            self._send(sym, -p.qty, True, now, 0)

    # ----- one iteration -----
    def step(self, now: datetime | None = None) -> None:
        now = now or now_ist()
        self.risk.new_day(now.date())

        if self.risk.kill_switch():
            self.risk.halt("kill switch file present")
            self.square_off_all("kill switch")
            return

        positions = self.exec.position_map()
        self.risk.check_pnl(self.exec.day_pnl())
        if self.risk.halted_reason:
            if positions:
                self.square_off_all(self.risk.halted_reason)
            return

        if self.product == Product.INTRADAY and self.risk.past_square_off(now):
            if positions:
                self.square_off_all("square-off time")
            return

        start = now - timedelta(days=self.lookback)
        for sym in self.symbols:
            try:
                df = self.data.history(sym, start, now, self.tf)
            except Exception as e:  # noqa: BLE001
                log.error("history failed for %s: %s", sym, e)
                continue
            df = self._completed(df, now)
            if df.empty:
                continue
            target_dir = self.strategy.target(df)
            cur = positions.get(sym).qty if sym in positions else 0
            price = float(df["close"].iloc[-1])
            if target_dir == 0:
                target = 0
            elif cur != 0 and (cur > 0) == (target_dir > 0):
                target = cur                       # already positioned; don't resize every bar
            else:
                target = target_dir * self.qty_for(price)
            delta = target - cur
            if delta == 0:
                continue
            log.info("%s close=%.2f target_dir=%d cur=%d -> delta=%d", sym, price, target_dir, cur, delta)
            if cur != 0 and (target == 0 or (target > 0) != (cur > 0)):
                # exit first (always allowed), then a separate entry for a flip
                if self._send(sym, -cur, True, now, len(positions)) and not self.dry_run:
                    positions.pop(sym, None)
                if target != 0:
                    self._send(sym, target, False, now, len(positions))
            else:
                self._send(sym, delta, False, now, len(positions))

    def _completed(self, df, now):
        """Drop the still-forming candle."""
        if df.empty:
            return df
        last_open = df.index[-1]
        if last_open + timedelta(minutes=self.tf) > now:
            return df.iloc[:-1]
        return df

    # ----- main loop -----
    def run(self) -> None:
        log.info("Engine started: data=%s exec=%s strategy=%s symbols=%s tf=%dm",
                 self.data.name, self.exec.name, self.strategy.name, self.symbols, self.tf)
        while True:
            now = now_ist()
            if now.weekday() >= 5:
                log.info("Weekend. Exiting.")
                return
            if now.time() >= datetime.strptime("15:30", "%H:%M").time():
                log.info("Market closed. Final positions: %s", self.exec.positions())
                return
            try:
                self.step(now)
            except Exception:  # noqa: BLE001
                log.exception("step failed")
            _time.sleep(self._seconds_to_next_bar(now_ist()))

    def _seconds_to_next_bar(self, now: datetime) -> float:
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        mins = (now - midnight).total_seconds() / 60
        # NSE candles align to 09:15; e.g. 5m bars close at 09:20, 09:25 ...
        offset = 9 * 60 + 15
        nxt = offset + (math.floor((mins - offset) / self.tf) + 1) * self.tf
        return max(1.0, (midnight + timedelta(minutes=nxt, seconds=3) - now).total_seconds())
