import argparse
import logging
from pathlib import Path


def make_scanner(demo: bool):
    from .data import DemoData, YahooData
    from .scan import Scanner
    from .universe import load_universe
    universe = load_universe()
    return Scanner(DemoData() if demo else YahooData(universe), universe)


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
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)

    scanner = make_scanner(a.demo)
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


main()