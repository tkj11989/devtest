import json

import pytest

from scanner.build import build_site
from scanner.data import DemoData
from scanner.scan import Scanner


def test_build_site(tmp_path):
    sc = Scanner(DemoData(days=300), ["NSE:INFY", "NSE:TCS", "NSE:RELIANCE", "NSE:SBIN"])
    out = tmp_path / "site"
    build_site(sc, out, demo=True)
    assert (out / "index.html").exists() and (out / ".nojekyll").exists()
    meta = json.loads((out / "data" / "meta.json").read_text())
    assert meta["demo"] is True and set(meta["categories"]) == {"intraday", "btst", "weekly", "monthly", "weekly_all", "daily_all"}
    assert meta["stocks"]["published"] >= 4 and (out / "data" / "stocks" / "index.json").exists()
    assert "mystocks.js" in (out / "index.html").read_text() and "mystocks.js" in (out / "sw.js").read_text()
    for cat in meta["categories"]:
        res = json.loads((out / "data" / f"{cat}.json").read_text())
        for h in res["hits"]:
            assert not h["chart"].startswith("/")          # relative: works under /<repo>/ on Pages
            chart = json.loads((out / h["chart"]).read_text())
            assert chart["candles"]


class Broken:
    def now(self):
        return DemoData().now()

    def candles(self, symbol, tf):
        raise LookupError("no data")


def test_build_refuses_when_everything_fails(tmp_path):
    with pytest.raises(SystemExit):
        build_site(Scanner(Broken(), ["NSE:A", "NSE:B"]), tmp_path / "site", demo=False)
