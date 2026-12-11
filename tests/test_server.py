import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from scanner.data import DemoData  # noqa: E402
from scanner.scan import Scanner  # noqa: E402
from scanner.server import create_app  # noqa: E402


@pytest.fixture
def client():
    sc = Scanner(DemoData(days=300), ["NSE:INFY", "NSE:TCS", "NSE:RELIANCE"])
    sc.scan_all()
    with TestClient(create_app(sc, demo=True, token="secret", refresh_min=999)) as c:
        yield c


def test_requires_token(client):
    assert client.get("/api/meta").status_code == 401
    assert client.get("/api/meta", headers={"X-Token": "wrong"}).status_code == 401
    assert client.get("/api/meta", headers={"X-Token": "secret"}).json()["demo"] is True


def test_scan_and_chart(client):
    h = {"X-Token": "secret"}
    r = client.get("/api/scan/weekly", headers=h).json()
    assert r["scanned"] == 3 and "hits" in r
    assert client.get("/api/scan/nope", headers=h).status_code == 404
    c = client.get("/api/chart", params={"symbol": "NSE:INFY", "category": "intraday"}, headers=h).json()
    assert len(c["candles"]) == 150 and c["tf"] == 15


def test_app_shell_public(client):
    assert "Zone Scanner" in client.get("/").text
    assert client.get("/manifest.json").status_code == 200
