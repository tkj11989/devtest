from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .config import ROOT, load_config


def _setup_logging() -> None:
    (ROOT / "logs").mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        handlers=[logging.StreamHandler(sys.stdout),
                  logging.FileHandler(ROOT / "logs" / f"{datetime.now():%Y-%m-%d}.log")],
    )


def cmd_login(a):
    from .tokens import save_token
    if a.broker == "zerodha":
        from .brokers.zerodha import ZerodhaBroker as B
        key = "request_token"
    else:
        from .brokers.fyers import FyersBroker as B
        key = "auth_code"
    print(f"1. Open this URL and log in:\n\n   {B.login_url()}\n")
    print("2. After login you'll be redirected (page may not load - that's fine).")
    url = input("3. Paste the full redirected URL here: ").strip()
    qs = parse_qs(urlparse(url).query)
    code = qs.get(key, [url])[0]
    save_token(a.broker, B.exchange_token(code))
    print(f"{a.broker} token saved for today.")


def cmd_status(a):
    from .brokers import get_broker
    b = get_broker(a.broker)
    f = b.funds()
    print(f"[{b.name}] available={f.available:,.2f} used={f.used:,.2f}")
    for p in b.positions():
        print(f"  {p.symbol:25s} qty={p.qty:>6} avg={p.avg_price:>10.2f} ltp={p.ltp:>10.2f} pnl={p.pnl:>10.2f}")


def _tf(v):
    v = str(v).upper()
    return v if v == "D" else int(v)


def _parse_date(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d")


def _fetch(broker, symbol, start, end, tf):
    """Fetch in chunks (Fyers limits intraday ranges to ~100 days per call)."""
    import pandas as pd
    parts, cur = [], start
    step = timedelta(days=90 if str(tf) != "D" else 365)
    while cur <= end:
        nxt = min(cur + step, end)
        parts.append(broker.history(symbol, cur, nxt, tf))
        cur = nxt + timedelta(days=1)
    df = pd.concat([p for p in parts if not p.empty])
    return df[~df.index.duplicated()].sort_index()


def cmd_fetch(a):
    from .brokers import get_broker
    cfg = load_config(a.config)
    b = get_broker(a.broker or cfg["data_broker"])
    tf = _tf(a.timeframe or cfg["timeframe"])
    df = _fetch(b, a.symbol, _parse_date(a.start), _parse_date(a.end), tf)
    out = Path(a.out or ROOT / "data" / f"{a.symbol.replace(':', '_')}_{tf}.csv")
    out.parent.mkdir(exist_ok=True)
    df.to_csv(out, index_label="time")
    print(f"Saved {len(df)} candles -> {out}")


def cmd_backtest(a):
    from .backtest import load_csv, run_backtest
    from .strategies import get_strategy
    cfg = load_config(a.config)
    if a.csv:
        df = load_csv(a.csv)
    else:
        from .brokers import get_broker
        b = get_broker(a.broker or cfg["data_broker"])
        df = _fetch(b, a.symbol, _parse_date(a.start), _parse_date(a.end), _tf(a.timeframe or cfg["timeframe"]))
    name = a.strategy or cfg["strategy"]["name"]
    params = dict(cfg["strategy"].get("params") or {}) if name == cfg["strategy"]["name"] else {}
    for kv in a.param or []:
        k, v = kv.split("=", 1)
        params[k] = json.loads(v) if v[:1] in "-0123456789tf[{" else v
    strat = get_strategy(name, params)
    risk = cfg["risk"]
    res = run_backtest(df, strat, cost_bps=cfg["backtest"]["cost_bps"],
                       intraday=cfg["sizing"]["product"] == "INTRADAY" and not a.positional,
                       trade_end=risk["trade_end"], square_off=risk["square_off"])
    print(f"Strategy {strat.name} {strat.params} on {len(df)} bars")
    for k, v in res.stats().items():
        print(f"  {k:16s} {v}")
    if a.trades:
        for t in res.trades:
            print(f"  {t.entry_time} -> {t.exit_time} dir={t.direction:+d} {t.entry:.2f}->{t.exit:.2f} {t.ret*100:+.2f}%")


def cmd_run(a):
    from .brokers import get_broker
    from .brokers.paper import PaperBroker
    from .engine import Engine
    from .risk import RiskManager
    from .strategies import get_strategy
    cfg = load_config(a.config)
    data = get_broker(cfg["data_broker"])
    if cfg["mode"] == "live":
        if not a.live:
            sys.exit("config mode is 'live'. Re-run with --live to confirm REAL orders.")
        execb = data if cfg["exec_broker"] == cfg["data_broker"] else get_broker(cfg["exec_broker"])
    else:
        execb = PaperBroker(data, **cfg.get("paper", {}))
    eng = Engine(data, execb, get_strategy(cfg["strategy"]["name"], cfg["strategy"].get("params")),
                 RiskManager.from_config(cfg["risk"]), cfg["symbols"], cfg["timeframe"],
                 cfg["lookback_days"], cfg["sizing"]["product"], cfg["sizing"]["capital_per_trade"],
                 dry_run=a.dry_run)
    eng.run()


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m algo")
    p.add_argument("--config", help="path to config.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("login", help="daily login; saves access token")
    s.add_argument("broker", choices=["zerodha", "fyers"])
    s.set_defaults(fn=cmd_login)

    s = sub.add_parser("status", help="show funds & positions")
    s.add_argument("broker", choices=["zerodha", "fyers"])
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("fetch", help="download candles to CSV")
    s.add_argument("symbol")
    s.add_argument("--from", dest="start", required=True)
    s.add_argument("--to", dest="end", default=datetime.now().strftime("%Y-%m-%d"))
    s.add_argument("--timeframe")
    s.add_argument("--broker")
    s.add_argument("--out")
    s.set_defaults(fn=cmd_fetch)

    s = sub.add_parser("backtest", help="backtest a strategy")
    s.add_argument("--csv")
    s.add_argument("--symbol")
    s.add_argument("--from", dest="start")
    s.add_argument("--to", dest="end", default=datetime.now().strftime("%Y-%m-%d"))
    s.add_argument("--timeframe")
    s.add_argument("--broker")
    s.add_argument("--strategy")
    s.add_argument("--param", action="append", help="override, e.g. --param fast=5")
    s.add_argument("--positional", action="store_true", help="allow overnight holding")
    s.add_argument("--trades", action="store_true", help="print each trade")
    s.set_defaults(fn=cmd_backtest)

    s = sub.add_parser("run", help="run the trading engine (paper or live per config)")
    s.add_argument("--live", action="store_true", help="required confirmation for live mode")
    s.add_argument("--dry-run", action="store_true", help="log orders instead of sending")
    s.set_defaults(fn=cmd_run)

    a = p.parse_args(argv)
    _setup_logging()
    if a.cmd == "backtest" and not a.csv and not (a.symbol and a.start):
        p.error("backtest needs --csv, or --symbol and --from")
    a.fn(a)


if __name__ == "__main__":
    main()
