import json

from scanner import universe
from scanner.build import _build_stocks
from scanner.data import DemoData
from scanner.scan import CATEGORIES, Scanner, zone_map


def test_zone_map_nearest_zones_on_correct_side():
    d = DemoData(days=300)
    for cat in CATEGORIES:
        m = zone_map(d, "NSE:INFY", cat)
        assert m is not None and m["chart"]["candles"]
        p = m["price"]
        if m["demand"]:
            assert m["demand"]["kind"] == "demand" and m["demand"]["bottom"] <= p
        if m["supply"]:
            assert m["supply"]["kind"] == "supply" and m["supply"]["top"] >= p
        for z in m["zones"]:
            assert z["status"] in ("in_zone", "bouncing", "approaching", "far")
            assert (z["kind"] == "demand" and z["bottom"] <= p) or (z["kind"] == "supply" and z["top"] >= p)
        # the nearest demand is the closest one of all listed demand zones
        dem = [z for z in m["zones"] if z["kind"] == "demand"]
        if dem and m["demand"]["status"] != "in_zone":
            assert abs(m["demand"]["distance_pct"]) == min(abs(z["distance_pct"]) for z in dem)


def test_zone_map_includes_zones_behind_scan_setups(monkeypatch):
    """Every actionable setup the scan finds must show up as that side's zone in the map."""
    import scanner.scan as sc
    monkeypatch.setitem(sc.SETTINGS, "parent_zone_mode", "off")    # demo data has too few nested setups
    d = DemoData(days=300)
    seen = 0
    for sym in ["NSE:INFY", "NSE:TCS", "NSE:SBIN", "NSE:HAL", "NSE:RELIANCE", "NSE:IRFC", "NSE:ITC", "NSE:LT"]:
        for cat in CATEGORIES:
            m = zone_map(d, sym, cat)
            for h in m["setups"]:
                seen += 1
                zones = [(z["bottom"], z["top"]) for z in m["zones"] if z["kind"] == h["kind"]]
                assert (h["zone_bottom"], h["zone_top"]) in zones
    assert seen > 0


def test_pick_list_merges_and_dedupes(tmp_path, monkeypatch):
    f = tmp_path / "my_stocks.txt"
    f.write_text("# comment\nirfc\nNSE:TCS\n\nBSE:ABC  # trailing comment\nIRFC\n")
    monkeypatch.setattr(universe, "MY_STOCKS", f)
    assert universe.load_pick_list(["NSE:TCS", "NSE:INFY"]) == ["NSE:TCS", "NSE:INFY", "NSE:IRFC", "BSE:ABC"]


def test_shipped_my_stocks_file_parses():
    extra = universe._read(universe.MY_STOCKS)
    assert len(extra) > 50 and all(s.startswith("NSE:") for s in extra) and len(set(extra)) == len(extra)


class PartlyBroken(DemoData):
    def candles(self, symbol, tf):
        if symbol == "NSE:BAD":
            raise LookupError("no data")
        return super().candles(symbol, tf)


def test_build_stocks_writes_index_and_files(tmp_path):
    sc = Scanner(PartlyBroken(days=300), ["NSE:INFY", "NSE:TCS"])
    res = _build_stocks(sc, tmp_path, demo=True, pick_list=["NSE:INFY", "NSE:TCS", "NSE:IRFC", "NSE:BAD"])
    assert res == {"published": 3, "failed": 1}
    ix = json.loads((tmp_path / "stocks" / "index.json").read_text())
    assert [s["ticker"] for s in ix["stocks"]] == ["INFY", "TCS", "IRFC"] and ix["errors"] == ["NSE:BAD"]
    for s in ix["stocks"]:
        assert not s["file"].startswith("/") and set(s["tf"]) == {c for c in CATEGORIES if CATEGORIES[c].get("map", True)}
        for t in s["tf"].values():
            for side in ("demand", "supply"):
                assert t[side] is None or set(t[side]) == {"top", "bottom", "status", "distance_pct", "tests"}
        full = json.loads((tmp_path.parent / tmp_path.name / s["file"].replace("data/", "")).read_text())
        assert set(full["tf"]) == {c for c in CATEGORIES if CATEGORIES[c].get("map", True)} and all(v["chart"]["candles"] for v in full["tf"].values())
