from fastapi.testclient import TestClient

from backtester import __version__
from backtester.server import AppState, create_app, demo_candles


def client(state=None):
    return TestClient(create_app(state or AppState()))


def test_health():
    r = client().get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "version": __version__}


def test_diagnostics_numba_works():
    d = client().get("/api/diagnostics").json()
    assert d["python"].startswith("3.")
    assert d["numba"]["ok"], d["numba"]
    assert d["second_source"] == "futures_aggtrades"


def test_heartbeat_updates_state():
    st = AppState()
    assert st.last_heartbeat is None
    client(st).post("/api/heartbeat")
    assert st.last_heartbeat is not None


def test_demo_candles_are_valid_ohlc():
    c = demo_candles(500)
    assert len(c["time"]) == 500
    for o, h, l, cl in zip(c["open"], c["high"], c["low"], c["close"]):
        assert l <= min(o, cl) and h >= max(o, cl)
    assert all(b - a == 300 for a, b in zip(c["time"], c["time"][1:]))


def test_selftest_runs_numba_data_functions():
    assert client().get("/api/selftest").json() == {"ok": True}
