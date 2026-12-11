"""Runs the browser-side account-gate tests (node) against real engine output."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from intraday_fixtures import bullish_breakout, instrument, market  # noqa: E402

from scanner.intraday.config import load_config  # noqa: E402
from scanner.intraday.engine import validate  # noqa: E402
from scanner.intraday.market import SECTOR_OF  # noqa: E402


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_validation_js(tmp_path):
    cfg = load_config(path=Path("/nonexistent"))
    df, now = bullish_breakout()
    buy = validate(instrument(df, now), market(60), now, cfg)
    assert buy["decision"] == "BUY"
    # same set-up on an index: the server can't size it without a lot size, so it is NO TRADE there
    nifty = validate(instrument(df, now, symbol="IDX:NIFTY", is_index=True), market(60), now, cfg)
    nifty_failed = [c["id"] for c in nifty["checks"] if c["mandatory"] and c["status"] in ("FAIL", "UNAVAILABLE")]
    assert nifty_failed == ["qty", "fno"] or set(nifty_failed) <= {"qty", "fno"}
    # index F&O data isn't fetched in this test, so drop that one check for the JS lot-size scenario
    nifty["checks"] = [c for c in nifty["checks"] if c["id"] != "fno"]
    fx = tmp_path / "fx.json"
    fx.write_text(json.dumps({"buy": buy, "nifty": nifty, "evaluated_at": now.isoformat(), "sectors": SECTOR_OF},
                             default=str))
    p = subprocess.run(["node", "--test", str(Path(__file__).parent / "js" / "validation.test.js")],
                       env={**os.environ, "FIXTURE": str(fx)}, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "# pass 10" in p.stdout and "# fail 0" in p.stdout, p.stdout
