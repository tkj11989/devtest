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
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)

    scanner = make_scanner(a.demo)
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


main()
