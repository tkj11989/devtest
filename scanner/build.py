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
    (data_dir / "meta.json").write_text(json.dumps(summary))
    (out / ".nojekyll").touch()
    return summary
