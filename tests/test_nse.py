"""NSE option-chain / FII-DII parsing and fetch fallbacks, against real NSE responses (no network)."""
import json
import urllib.error
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from scanner.btst.institutional import NseInstitutional, parse_fii_dii
from scanner.data import IST
from scanner.intraday.derivatives import NseOptionChain, analyse_chain, max_pain, nearest_expiry, parse_nse_chain
from scanner.nse_probe import probe

FX = Path(__file__).parent / "fixtures" / "nse"
load = lambda name: json.loads((FX / name).read_text())  # noqa: E731
TS = datetime(2026, 9, 29, 15, 40, tzinfo=IST)


def test_parse_nextapi_index_chain():
    ch = parse_nse_chain(load("chain_NIFTY_06-Oct-2026.json"), "06-Oct-2026")
    assert ch["timestamp"] == TS and ch["underlying"] == 22716.2 and ch["expiry"] == "06-Oct-2026"
    assert len(ch["rows"]) == 107 and ch["rows"] == sorted(ch["rows"], key=lambda r: r["strike"])
    assert sum(r["ce_oi"] for r in ch["rows"]) > 0 and sum(r["pe_oi"] for r in ch["rows"]) > 0
    assert 18000 < max_pain(ch["rows"]) < 27000


def test_parse_nextapi_stock_chain_and_analysis():
    ch = parse_nse_chain(load("chain_RELIANCE_27-Oct-2026.json"), "27-Oct-2026")
    assert ch["underlying"] == 1182 and len(ch["rows"]) == 45
    res = analyse_chain(ch, 1, TS + timedelta(minutes=5))
    assert res["status"] in ("PASS", "WARN", "FAIL") and res["pcr"] > 0 and res["atm_strike"] > 0
    stale = analyse_chain(ch, 1, TS + timedelta(hours=3))
    assert stale["status"] == "UNAVAILABLE"                   # stale data never earns points


def test_parse_legacy_records_layout_still_supported():
    nxt = load("chain_NIFTY_06-Oct-2026.json")
    legacy = {"records": {"timestamp": nxt["timestamp"], "underlyingValue": nxt["underlyingValue"],
                          "expiryDates": ["06-Oct-2026"], "data": [{**r, "expiryDate": "06-Oct-2026"} for r in nxt["data"]]}}
    assert parse_nse_chain(legacy)["rows"] == parse_nse_chain(nxt, "06-Oct-2026")["rows"]


def test_nearest_expiry_skips_past_dates():
    exps = load("dropdown_NIFTY.json")["expiryDates"]
    assert nearest_expiry(exps, date(2026, 9, 29)) == "29-Sep-2026"      # expiry day itself
    assert nearest_expiry(exps, date(2026, 9, 30)) == "06-Oct-2026"
    assert nearest_expiry([], date(2026, 9, 30)) is None


def test_parse_fii_dii():
    assert parse_fii_dii(load("fiidii.json")) == {"fii": -9980.22, "dii": 6952.71, "date": "2026-09-29"}


class FakeNse(NseInstitutional):
    """Serves recorded responses by path; `block` = path prefixes that answer HTTP 403."""

    def __init__(self, routes, block=(), home_status=200):
        super().__init__(timeout=1)
        self.routes, self.block, self.home_status, self.calls = routes, block, home_status, []
        self.MIN_INTERVAL = 0

    def _open(self, path, accept=None):
        self.calls.append(path)
        if path == "/":
            if self.home_status != 200:
                raise urllib.error.HTTPError(self.BASE, self.home_status, "Forbidden", {}, None)
            return b"<html></html>"
        if any(path.startswith(b) for b in self.block):
            raise urllib.error.HTTPError(self.BASE + path, 403, "Forbidden", {}, None)
        for prefix, body in self.routes.items():
            if path.startswith(prefix):
                return json.dumps(body).encode()
        raise urllib.error.HTTPError(self.BASE + path, 404, "Not Found", {}, None)


Q = NseOptionChain.QUOTE_API
NEXT_ROUTES = {
    f"{Q}?functionName=getOptionChainDropdown&symbol=NIFTY": load("dropdown_NIFTY.json"),
    f"{Q}?functionName=getOptionChainData&symbol=NIFTY&params=expiryDate%3D": load("chain_NIFTY_06-Oct-2026.json"),
    "/api/fiidiiTradeReact": load("fiidii.json"),
}


@pytest.fixture
def sept30(monkeypatch):
    import scanner.intraday.derivatives as d

    class FixedDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 9, 30, 11, 0, tzinfo=tz or IST)
    monkeypatch.setattr(d, "datetime", FixedDT)


def test_fetch_uses_nextapi_first(sept30):
    c = FakeNse(NEXT_ROUTES)
    ch = c.fetch("NIFTY", True)
    assert ch and c.source == "nextapi" and len(ch["rows"]) == 107 and ch["expiry"] == "06-Oct-2026"
    assert c.calls[0] == "/" and "expiryDate%3D06-Oct-2026" in c.calls[-1]
    assert not any("option-chain-v3" in p for p in c.calls)


def test_fetch_falls_back_to_v3_then_legacy(sept30):
    v3 = {"records": {**{k: v for k, v in load("chain_NIFTY_06-Oct-2026.json").items() if k != "data"},
                      "expiryDates": ["06-Oct-2026"],
                      "data": [{**r, "expiryDate": "06-Oct-2026"} for r in load("chain_NIFTY_06-Oct-2026.json")["data"]]}}
    c = FakeNse({"/api/option-chain-contract-info": {"expiryDates": ["29-Sep-2026", "06-Oct-2026"]},
                 "/api/option-chain-v3": v3}, block=(Q,))
    assert c.fetch("NIFTY", True) and c.source == "v3"
    c2 = FakeNse({"/api/option-chain-indices": v3}, block=(Q, "/api/option-chain-contract-info"))
    assert c2.fetch("NIFTY", True) and c2.source == "legacy"


def test_403_refreshes_session_once():
    c = FakeNse(NEXT_ROUTES)
    real_open, state = c._open, {"n": 0}

    def flaky(path, accept=None):
        if path.startswith("/api/fiidii") and state["n"] == 0:
            state["n"] += 1
            raise urllib.error.HTTPError(c.BASE + path, 403, "Forbidden", {}, None)
        return real_open(path, accept)
    c._open = flaky
    assert parse_fii_dii(c._get("/api/fiidiiTradeReact"))["fii"] == -9980.22
    assert c.calls.count("/") == 2                         # primed, then refreshed after the 403


def test_blocked_nse_marks_unavailable_and_stops_trying(sept30):
    c = FakeNse({}, home_status=403)
    assert c.fetch("NIFTY", True) is None and c.failed and "HTTP Error 403" in c.failed
    n = len(c.calls)
    assert c.fetch("RELIANCE", False) is None and len(c.calls) == n      # circuit breaker: no more requests


def test_probe_reports_each_source():
    ok = probe(client=FakeNse(NEXT_ROUTES), bhav_fetch=lambda d: "h\nrow1\nrow2", today=date(2026, 9, 30))
    assert ok["home"]["ok"] and ok["fii_dii"]["ok"] and ok["delivery"]["ok"]
    assert ok["option_chain"]["ok"] and "107 strikes" in ok["option_chain"]["detail"]

    def blocked_bhav(d):
        raise urllib.error.HTTPError("x", 403, "Forbidden", {}, None)
    bad = probe(client=FakeNse({}, home_status=403), bhav_fetch=blocked_bhav, today=date(2026, 9, 30))
    assert not any(bad[k]["ok"] for k in ("home", "option_chain", "fii_dii", "delivery"))
    assert bad["home"]["detail"] == "HTTP 403"
