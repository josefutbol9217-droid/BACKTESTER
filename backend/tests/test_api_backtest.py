import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backtester import api_backtest, api_data
from backtester.config import load_config
from backtester.data.repo import Repo
from backtester.server import create_app

T0 = 1704067200000


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("BACKTESTER_DOWNLOADS", str(tmp_path / "descargas"))
    api_data.shutdown_service()
    monkeypatch.setattr(api_backtest, "_job", None)
    data_dir = load_config().data_dir
    repo = Repo(data_dir)
    n = 3 * 1440
    k = np.arange(n)
    c = 0.1 * np.exp(0.05 * np.sin(k / 60.0))
    o = np.concatenate([[c[0]], c[:-1]])
    repo.store.write_month("um", "DOGEUSDT", "klines_1m", "2024-01", {
        "time": T0 + k.astype(np.int64) * 60_000, "open": o, "high": np.maximum(o, c) * 1.0005,
        "low": np.minimum(o, c) * 0.9995, "close": c, "volume": np.ones(n)})
    repo.close()
    with TestClient(create_app()) as c:
        yield c
    api_data.shutdown_service()


def wait_job(client):
    for _ in range(300):
        j = client.get("/api/backtest/job").json()
        if j["state"] != "corriendo":
            return j
        time.sleep(0.05)
    raise AssertionError("el backtest no terminó")


def test_bot_crud_run_result_export(client, tmp_path):
    cfg = client.get("/api/bots/defaults").json()
    cfg.update(name="Prueba", start="2024-01-01", end="2024-01-03", lower=0.09, upper=0.11, grids=20)
    est = client.post("/api/grid/estimate", json={"config": cfg}).json()
    assert est["start_price"] == pytest.approx(0.1) and est["qty_per_grid"] > 0 and len(est["levels"]) == 21

    bot = client.post("/api/bots", json={"config": cfg}).json()
    bid = bot["id"]
    assert [b["name"] for b in client.get("/api/bots").json()] == ["Prueba"]
    cfg["grids"] = 30
    assert client.put(f"/api/bots/{bid}", json={"config": cfg}).json()["config"]["grids"] == 30
    assert client.post("/api/bots", json={"config": {**cfg, "upper": 0.01}}).status_code == 400

    assert client.get(f"/api/bots/{bid}/result").json() is None
    r = client.post(f"/api/bots/{bid}/run")
    assert r.status_code == 200, r.text
    j = wait_job(client)
    assert j["state"] == "terminado", j
    res = client.get(f"/api/bots/{bid}/result").json()
    s = res["summary"]
    assert s["cycles"] > 10 and s["grid_profit"] > 0 and res["n_fills"] > 20
    assert len(res["equity"]["time"]) == len(res["equity"]["equity"]) > 60
    page = client.get(f"/api/bots/{bid}/fills?offset=0&limit=5").json()
    assert page["total"] == res["n_fills"] and len(page["rows"]) == 5
    assert client.get("/api/bots").json()[0]["last"]["pnl_pct"] == pytest.approx(s["pnl_pct"])

    path = client.post(f"/api/bots/{bid}/export").json()["path"]
    text = open(path, encoding="utf-8-sig").read().splitlines()
    assert text[0].startswith("n;fecha_utc;tipo") and len(text) == res["n_fills"] + 1

    assert client.delete(f"/api/bots/{bid}").json() == {"ok": True}
    assert client.get(f"/api/bots/{bid}").status_code == 404
    assert client.get("/api/bots/no-es-un-id").status_code == 404


def test_run_error_is_reported(client):
    cfg = client.get("/api/bots/defaults").json()
    cfg.update(start="2019-01-01", end="2019-01-05")
    bid = client.post("/api/bots", json={"config": cfg}).json()["id"]
    client.post(f"/api/bots/{bid}/run")
    j = wait_job(client)
    assert j["state"] == "error" and "No hay velas" in j["error"]


def test_strategy_crud_run_result_chart_export(client, tmp_path):
    cat = client.get("/api/strategies/catalog").json()
    assert "rsi" in cat["indicators"] and "cruza_arriba" in cat["operators"] and "15m" in cat["timeframes"]
    cfg = client.get("/api/strategies/defaults").json()
    cfg.update(name="Cruce", start="2024-01-01", end="2024-01-03", timeframe="1m", sl_mode="pct", sl_value=1)
    s = client.post("/api/strategies", json={"config": cfg}).json()
    sid = s["id"]
    assert [x["name"] for x in client.get("/api/strategies").json()] == ["Cruce"]
    bad = {**cfg, "rules": {}}
    assert client.post("/api/strategies", json={"config": bad}).status_code == 400
    assert client.post("/api/strategies/validate", json={"config": bad}).status_code == 400

    assert client.get(f"/api/strategies/{sid}/result").json() is None
    r = client.post(f"/api/strategies/{sid}/run")
    assert r.status_code == 200, r.text
    j = wait_job(client)
    assert j["state"] == "terminado", j
    assert j["kind"] == "estrategia"
    res = client.get(f"/api/strategies/{sid}/result").json()
    assert res["summary"]["all"]["trades"] > 0 and res["n_trades"] == res["summary"]["all"]["trades"]
    page = client.get(f"/api/strategies/{sid}/trades?limit=5").json()
    assert page["total"] == res["n_trades"] and len(page["rows"]) <= 5
    t0 = page["rows"][0]["entry_time"]
    ch = client.get(f"/api/strategies/{sid}/chart?center={t0}&limit=200").json()
    assert ch["available"] and len(ch["time"]) == 200 and ch["time"][0] <= t0 <= ch["time"][-1]
    assert {ln["label"] for ln in ch["lines"]} == {"i1 EMA", "i2 EMA"} and ch["trades"]
    out = client.post(f"/api/strategies/{sid}/export").json()["path"]
    text = open(out, encoding="utf-8-sig").read().splitlines()
    assert text[0].startswith("n;lado;entrada_utc") and len(text) == res["n_trades"] + 1
    assert client.delete(f"/api/strategies/{sid}").json()["ok"]
    assert client.get(f"/api/strategies/{sid}").status_code == 404


def test_chart_data_with_indicators_and_layout(client):
    body = {"tf": "1m", "limit": 500, "indicators": [{"id": "e", "type": "ema", "params": {"length": 20}},
                                                       {"id": "m", "type": "macd"}]}
    r = client.post("/api/chart/data", json=body).json()
    assert r["available"] and len(r["time"]) == 500
    e = r["indicators"][0]["lines"][0]["values"]
    assert len(e) == 500 and e[0] is not None  # con calentamiento: ya tiene valor desde la primera vela
    assert [ln["key"] for ln in r["indicators"][1]["lines"]] == ["macd", "senal", "histograma"]
    # velas anteriores a un momento (para ir cargando historia hacia atrás)
    older = client.post("/api/chart/data", json={**body, "end": r["time"][0]}).json()
    assert older["time"][-1] < r["time"][0]
    assert client.post("/api/chart/data", json={**body, "indicators": [{"type": "nada"}]}).status_code == 400
    assert client.post("/api/chart/data", json={**body, "demo": True}).json()["demo"]

    assert client.get("/api/chart/layout").json()["indicators"][0]["type"] == "volumen"
    lay = {"indicators": [{"id": "r", "type": "rsi", "params": {"length": 9}, "style": {"colors": {"valor": "#ff0000"}}}]}
    saved = client.put("/api/chart/layout", json={"layout": lay}).json()
    assert saved["indicators"][0]["params"] == {"length": 9, "source": "close"}
    assert client.get("/api/chart/layout").json() == saved
    assert client.put("/api/chart/layout", json={"layout": {"indicators": [{"type": "rsi", "params": {"length": 0}}]}}).status_code == 400
