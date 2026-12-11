import argparse
import logging
import os


def main():
    p = argparse.ArgumentParser(prog="python -m scanner")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the API + mobile app")
    s.add_argument("--demo", action="store_true", help="synthetic data, no broker login needed")
    s.add_argument("--host", default="0.0.0.0")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--refresh", type=float, default=5, help="minutes between auto scans")
    s = sub.add_parser("scan", help="print scan results in the terminal")
    s.add_argument("category", choices=["intraday", "btst", "weekly"])
    s.add_argument("--demo", action="store_true")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    from .server import build
    scanner = build(a.demo)
    if a.cmd == "scan":
        r = scanner.scan(a.category)
        print(f"{r['label']}: {len(r['hits'])} stocks in/near zones (of {r['scanned']})  {r['updated_at']}")
        for h in r["hits"]:
            print(f"  {h['ticker']:12s} {h['status']:11s} {h['kind']:6s} {h['pattern']}  "
                  f"zone {h['zone_bottom']:>9.2f}-{h['zone_top']:<9.2f} ltp {h['price']:>9.2f}  "
                  f"score {h['score']:>4}  RR {h['rr'] or '-'}  {', '.join(h['badges'])}")
        for e in r["errors"]:
            print("  ERROR", e)
        return

    import uvicorn
    from .server import create_app
    token = os.environ.get("SCANNER_TOKEN") or None
    if not token and not a.demo:
        print("Tip: set SCANNER_TOKEN in .env so only you can open the app.")
    uvicorn.run(create_app(scanner, a.demo, token, a.refresh), host=a.host, port=a.port, log_level="warning")


main()
