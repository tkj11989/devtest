"""Runs the phone-side BTST logic tests (node) against real engine output."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from btst_fixtures import build, cfg  # noqa: E402

from scanner.btst import overnight  # noqa: E402
from scanner.btst.costs import round_trip  # noqa: E402
from scanner.btst.engine import validate  # noqa: E402
from scanner.btst.runner import run_btst  # noqa: E402,F401


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_btst_logic_js(tmp_path):
    c = cfg()
    inp, mkt, feats = build()
    r = validate(inp, mkt, feats, [], overnight.market_risk(mkt, inp.f.index[-1].date(), [], c), c)
    assert r["decision"] == "BUY"
    pub = {k: c[k] for k in ("capital", "risk_pct", "max_position_pct", "max_overnight_exposure_pct", "max_open_btst",
                             "max_per_sector", "gap_stress_mult", "buy_score", "watch_score", "min_rr", "entry_window",
                             "max_data_age_min", "costs")}
    fx = tmp_path / "fx.json"
    fx.write_text(json.dumps({"buy": r, "config": pub, "evaluated_at": inp.now.isoformat(),
                              "costs": round_trip(1000, 1020, 100, c["costs"])}, default=str))
    p = subprocess.run(["node", "--test", str(Path(__file__).parent / "js" / "btst_logic.test.js")],
                       env={**os.environ, "FIXTURE": str(fx)}, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "# pass 11" in p.stdout and "# fail 0" in p.stdout, p.stdout
