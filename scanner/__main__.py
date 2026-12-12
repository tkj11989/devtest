import argparse
import logging
from pathlib import Path


def make_scanner(demo: bool):
    from .data import DemoData, YahooData
    from .scan import INDICES, Scanner
    from .universe import load_pick_list
    universe = load_pick_list()      # every stock selectable in the app (the app shows only your list of max 20)
    # NIFTY + BANKNIFTY are fetched with the stocks for the index regime gate (not scanned themselves)
    return Scanner(DemoData() if demo else YahooData(universe + [s for s in INDICES if s not in universe]), universe)


def main():
    p = argparse.ArgumentParser(prog="python -m scanner")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("build", help="scan + write the static app to a folder (for GitHub Pages)")
    s.add_argument("--out", default="site")
    s.add_argument("--demo", action="store_true", help="synthetic data instead of Yahoo Finance")
    s = sub.add_parser("scan", help="print one scan in the terminal")
    s.add_argument("category", choices=["intraday", "btst", "weekly"])
    s.add_argument("--demo", action="store_true")
    s = sub.add_parser("validate", help="run the intraday trade validation engine")
    s.add_argument("--demo", action="store_true")
    s.add_argument("--symbol", help="print the full report for one symbol, e.g. NSE:INFY or IDX:NIFTY")
    s = sub.add_parser("btst", help="run the BTST validation engine")
    s.add_argument("--demo", action="store_true")
    s.add_argument("--symbol", help="full checklist + report for one stock, e.g. NSE:INFY")
    s = sub.add_parser("btst-backtest", help="historical BTST backtest (downloads 6 years of daily data)")
    s.add_argument("--years", type=int, nargs="+", default=[1, 3, 5])
    s.add_argument("--out", help="also write the JSON result here")
    s.add_argument("--demo", action="store_true", help=argparse.SUPPRESS)
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)

    if a.cmd == "btst-backtest":
        return btst_backtest_cmd(a)
    scanner = make_scanner(a.demo)
    if a.cmd == "btst":
        return btst_cmd(scanner, a)
    if a.cmd == "validate":
        return validate_cmd(scanner, a)
    if a.cmd == "build":
        from .build import build_site
        summary = build_site(scanner, Path(a.out), a.demo)
        print(f"Site written to {a.out}/  {summary['categories']}")
        print(f"Preview: python -m http.server -d {a.out} 8000")
        return
    r = scanner.scan(a.category)
    print(f"{r['label']}: {len(r['hits'])} stocks in/near zones (of {r['scanned']})  {r['updated_at']}")
    for h in r["hits"]:
        print(f"  {h['ticker']:12s} {h['status']:11s} {h['kind']:6s} {h['pattern']}  "
              f"zone {h['zone_bottom']:>9.2f}-{h['zone_top']:<9.2f} ltp {h['price']:>9.2f}  "
              f"score {h['score']:>4}  RR {h['rr'] or '-'}  {', '.join(h['badges'])}")
    for e in r["errors"]:
        print("  ERROR", e)


def validate_cmd(scanner, a):
    from .data import YahooData
    from .intraday.config import load_config
    from .intraday.events import yahoo_earnings
    from .intraday.runner import CONTEXT_SYMBOLS, run_validation
    cfg = load_config(**({"derivatives_enabled": False} if a.demo else {}))
    ctx = scanner.data if a.demo else YahooData(CONTEXT_SYMBOLS)
    run = run_validation(scanner.data, ctx, scanner.universe, cfg=cfg, now=scanner.data.now(),
                         earnings_fn=None if a.demo else yahoo_earnings)
    m = run["market"]
    print(f"Market: {m['label']} ({m.get('score')})   evaluated {run['evaluated_at']}   {run['counts']}")
    print(f"Derivatives: {run['derivatives_source']}")
    if a.symbol:
        r = next((x for x in run["results"] if x["symbol"] == a.symbol), None)
        if not r:
            print("symbol not found")
            return
        print(f"\n{r['ticker']}: {r['decision']}  score {r['score']} ({r.get('grade')})")
        for c in r["checks"]:
            print(f"  {'*' if c['mandatory'] else ' '} {c['status']:11s} {c['name']}: {c['detail']}")
        for k, v in r["report"].items():
            print(f"\n{k.replace('_', ' ').upper()}:")
            for line in (v if isinstance(v, list) else [v]):
                print("  -", line)
        return
    for r in run["results"]:
        p = r.get("plan") or {}
        plan = (f"entry {p['entry']} SL {p['stop']} T1 {p['target1']} RR {p['rr']} qty {p.get('qty')}"
                if p.get("valid") else "")
        why = r["reasons"][0][:70] if r["reasons"] else ""
        print(f"  {r['ticker']:12s} {r['decision']:8s} {r.get('score', 0):5}  {plan}  {why}")


def btst_cmd(scanner, a):
    from .btst.config import load_config
    from .btst.delivery import DeliveryStore
    from .btst.institutional import NseInstitutional
    from .btst.runner import CONTEXT_SYMBOLS, run_btst, yahoo_calendar
    from .data import YahooData
    cfg = load_config(**({"derivatives_enabled": False, "delivery_enabled": False} if a.demo else {}))
    ctx = scanner.data if a.demo else YahooData(CONTEXT_SYMBOLS)
    run = run_btst(scanner.data, ctx, scanner.universe, cfg=cfg, now=scanner.data.now(),
                   delivery_store=DeliveryStore() if cfg["delivery_enabled"] else None,
                   nse=NseInstitutional() if cfg["derivatives_enabled"] else None,
                   calendar_fn=None if a.demo else yahoo_calendar)
    m = run["market"]
    print(f"Market: {m['label']} ({m.get('score')})  overnight {run['market_overnight']['class']}  {run['counts']}")
    print(f"Sources: {run['sources']}")
    if a.symbol:
        r = next((x for x in run["results"] if x["symbol"] == a.symbol), None)
        if not r:
            print("symbol not found")
            return
        print(f"\n{r['ticker']}: {r['decision']}  score {r['score']} ({r['grade']}), data {r['completeness']}%")
        for c in r["checks"]:
            print(f"  {(c['gate'] or '')[:4]:4s} {c['status']:11s} {c['name']}: {c['detail']}")
        for k, v in r["report"].items():
            print(f"\n{k.replace('_', ' ').upper()}:")
            for line in (v if isinstance(v, list) else [v]):
                print("  -", line)
        return
    for r in run["results"]:
        p = r.get("plan") or {}
        plan = f"entry {p['entry']} SL {p['stop']} T1 {p['target1']} RR {p['rr']} qty {p.get('qty')}" if p.get("valid") else ""
        why = (r["reasons"] or r.get("pending") or [""])[0][:70]
        print(f"  {r['ticker']:12s} {r['decision']:9s} {r.get('score', 0):5}  {plan}  {why}")


def btst_backtest_cmd(a):
    import json

    from .btst import backtest as bt
    from .universe import load_universe
    u = load_universe()
    stocks, ctx = bt.download(u, max(a.years))
    divs, earns = bt.corporate_events(list(stocks))
    res = bt.run(stocks, ctx, years=tuple(a.years), divs=divs, earns=earns or None)
    print(f"BTST backtest {res['start']} -> {res['end']}, {res['universe']} stocks, {res['signals']} BUY signals, earnings {res['earnings_dates']}")
    for w in res["windows"]:
        print(f"  {w['label']:24s} trades {w['trades']:4d}  win {w.get('win_rate', 0):5}%  PF {w.get('profit_factor')}  "
              f"avg win {w.get('avg_profit')}  avg loss {w.get('avg_loss')}  max DD {w['max_drawdown_pct']}%  "
              f"return {w['return_pct']}%  costs {w.get('costs')}")
    print("\nLimitations:")
    for x in res["limitations"]:
        print("  -", x)
    if a.out:
        Path(a.out).write_text(json.dumps(res, indent=1, default=str))


main()
