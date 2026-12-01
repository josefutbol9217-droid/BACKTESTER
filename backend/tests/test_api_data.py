import time

import pytest
from fastapi.testclient import TestClient

from backtester import api_data
from backtester.data import sync as sync_mod
from backtester.server import AppState, create_app
from fakebinance import FakeBinance


@pytest.fixture
def client(tmp_path, monkeypatch):
    fake = FakeBinance()
    monkeypatch.setattr(sync_mod, "DEFAULT_TRANSPORT", fake.transport())
    monkeypatch.setattr(sync_mod, "RETRY_BASE_DELAY", 0.001)
    with TestClient(create_app(AppState())) as c:
        r = c.put("/api/config", json={"data_dir": str(tmp_path / "datos")})
        assert r.status_code == 200, r.text
        yield c
    api_data.shutdown_service()


def wait_job(c):
    for _ in range(500):
        j = c.get("/api/data/job").json()
        if j["state"] in ("terminado", "cancelado", "error"):
            return j
        time.sleep(0.02)
    raise AssertionError("la descarga no terminó")


def test_config_validation(client, tmp_path):
    assert client.put("/api/config", json={"data_dir": "relativa/no"}).status_code == 400
    assert client.put("/api/config", json={"second_source": "xx"}).status_code == 400
    r = client.put("/api/config", json={"second_source": "spot"}).json()
    assert r["second_source"] == "spot"
    assert client.get("/api/data/datasets").json()["second_kind"] == "spot_1s"


def test_sync_inventory_candles_flow(client):
    assert client.get("/api/candles?tf=5m").json() == {"available": False}
    r = client.post("/api/data/sync", json={"start": "2024-01-01", "end": "2024-01-31", "kinds": ["klines_1m", "funding"]})
    assert r.status_code == 200, r.text
    j = wait_job(client)
    assert j["state"] == "terminado" and j["failed_files"] == 0, j
    inv = client.get("/api/data/inventory").json()
    k = {d["kind"]: d for d in inv["datasets"]}
    assert k["klines_1m"]["ranges"] == [["2024-01-01", "2024-01-31"]]
    assert k["funding"]["rows"] == 93
    c = client.get("/api/candles?tf=1D&limit=100").json()
    assert c["available"] and len(c["time"]) == 31
    cov = client.get("/api/data/coverage?kind=klines_1m&start=2023-12-20&end=2024-01-31").json()
    assert cov["missing_days"] == 12
    assert client.post("/api/data/verify", json={"kind": "klines_1m"}).json()["ok"]
    assert client.post("/api/data/delete", json={"kind": "funding"}).json()["deleted_months"] == ["2024-01"]


def test_bad_requests(client):
    assert client.post("/api/data/sync", json={"start": "2024-13-01", "end": "2024-01-31", "kinds": ["klines_1m"]}).status_code == 400
    assert client.post("/api/data/sync", json={"start": "2024-02-01", "end": "2024-01-31", "kinds": ["klines_1m"]}).status_code == 400
    assert client.post("/api/data/sync", json={"start": "2024-01-01", "end": "2024-01-31", "kinds": []}).status_code == 400
    assert client.get("/api/candles?tf=7m").status_code == 400
