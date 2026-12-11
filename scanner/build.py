"""Run all scans and write a static website (app + JSON data) for GitHub Pages."""
from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

from .scan import CATEGORIES, Scanner

log = logging.getLogger("scanner.build")
STATIC = Path(__file__).with_name("static")


def _safe(symbol: str) -> str:
    return symbol.replace(":", "_").replace("&", "and")


def build_site(scanner: Scanner, out: Path, demo: bool) -> dict:
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(STATIC, out)
    data_dir = out / "data"
    summary = {"demo": demo, "universe": len(scanner.universe), "categories": {}}
    for cat in CATEGORIES:
        res = scanner.scan(cat)
        (data_dir / "charts" / cat).mkdir(parents=True, exist_ok=True)
        for sym in sorted({h["symbol"] for h in res["hits"]}):
            try:
                chart = scanner.chart(sym, cat)
            except Exception as e:  # noqa: BLE001
                log.warning("chart %s %s: %s", cat, sym, e)
                continue
            for h in res["hits"]:
                if h["symbol"] == sym:
                    h["chart"] = f"data/charts/{cat}/{_safe(sym)}.json"
            (data_dir / "charts" / cat / f"{_safe(sym)}.json").write_text(json.dumps(chart, separators=(",", ":")))
        (data_dir / f"{cat}.json").write_text(json.dumps({**res, "demo": demo}, separators=(",", ":")))
        summary["categories"][cat] = len(res["hits"])
        log.info("%s: %d hits, %d errors", cat, len(res["hits"]), len(res["errors"]))
    failed = [c for c in CATEGORIES if summary["categories"][c] == 0 and scanner.last_errors.get(c, 0) >= len(scanner.universe)]
    if len(failed) == len(CATEGORIES):
        raise SystemExit("Every symbol failed to download; not publishing (previous results stay live).")
    summary["signals"] = _build_signals(scanner, data_dir, demo)
    (data_dir / "meta.json").write_text(json.dumps(summary))
    (out / ".nojekyll").touch()
    return summary


def _build_signals(scanner: Scanner, data_dir: Path, demo: bool) -> dict:
    """Run the Intraday Trade Validation Engine and publish data/signals.json + history log.
    A failure here never breaks the zone scanner."""
    import os

    from .data import DemoData, YahooData
    from .intraday.config import load_config
    from .intraday.events import yahoo_earnings
    from .intraday.runner import CONTEXT_SYMBOLS, run_validation, update_history
    try:
        cfg = load_config(**({"derivatives_enabled": False} if demo else {}))
        ctx = scanner.data if demo else YahooData(CONTEXT_SYMBOLS)
        run = run_validation(scanner.data, ctx, scanner.universe, cfg=cfg, now=scanner.data.now(),
                             earnings_fn=None if demo else yahoo_earnings)
        run["demo"] = demo
        (data_dir / "signals.json").write_text(json.dumps(run, separators=(",", ":"), default=str))
        added = update_history(data_dir, run, None if demo else os.environ.get("PAGES_URL"))
        log.info("signals: %s, %d new history rows", run["counts"], added)
        return run["counts"]
    except Exception as e:  # noqa: BLE001
        log.exception("intraday validation failed")
        (data_dir / "signals.json").write_text(json.dumps({"error": str(e), "results": [], "demo": demo}))
        return {"error": str(e)}
