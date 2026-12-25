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
    c = 0.1 * np.exp(0.05 * np.sin(k / 60.0) * (1 + 0.6 * np.sin(k / 700.0)) + 0.03 * np.sin(k / 1500.0))
    o = np.concatenate([[c[0]], c[:-1]])
    repo.store.write_month("um", "DOGEUSDT", "klines_1m", "2024-01", {
        "time": T0 + k.astype(np.int64) * 60_000, "open": o, "high": np.maximum(o, c) * 1.0005,
        "low": np.minimum(o, c) * 0.9995, "close": c, "volume": np.ones(n)})
    repo.rebuild_derived("DOGEUSDT", "2024-01")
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
    zpath = client.post(f"/api/strategies/{sid}/export-analysis").json()["path"]
    import csv as _csv
    import io as _io
    import json as _json
    import zipfile as _zip
    with _zip.ZipFile(zpath) as z:
        names = set(z.namelist())
        assert {"LEEME.txt", "estrategia.json", "resultado.json", "curva_capital.csv", "operaciones.csv",
                "velas_operaciones.csv", "salidas_alternativas.json", "captura.json"} <= names
        ops = list(_csv.DictReader(_io.StringIO(z.read("operaciones.csv").decode())))
        assert len(ops) == res["n_trades"]
        assert "i1_ema_valor_entrada" in ops[0] and ops[0]["momento_max_a_favor_utc"]
        assert float(ops[0]["max_a_favor_pct_precio"]) >= float(ops[0]["max_en_contra_pct_precio"])
        velas = list(_csv.DictReader(_io.StringIO(z.read("velas_operaciones.csv").decode())))
        assert {v["fase"] for v in velas} == {"antes", "dentro", "despues"}
        alt = _json.loads(z.read("salidas_alternativas.json"))
        assert abs(alt["real"]["pnl_total"] - sum(float(o["resultado_USDT"]) for o in ops)) < 1e-3
        assert set(alt["take_profit_fijo_pct"]) and alt["trailing_desde_la_entrada_pct"]["1"]["operaciones_cambiadas"] >= 0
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
    assert saved["indicators"][0]["params"] == {"length": 9, "source": "close", "ma_type": "sma", "ma_length": 14,
                                                "bb_mult": 2.0}
    assert client.get("/api/chart/layout").json() == saved
    assert client.put("/api/chart/layout", json={"layout": {"indicators": [{"type": "rsi", "params": {"length": 0}}]}}).status_code == 400
    # dibujos: se guardan con sus puntos; lo inválido se descarta
    draw = [{"id": "a", "type": "canal", "points": [{"time": 1, "price": 0.1}, {"time": 2, "price": 0.2},
                                                  {"time": 3, "price": 0.15}], "color": "#f0b90b", "width": 3},
            {"id": "b", "type": "nada", "points": [{"time": 1, "price": 1}]},
            {"id": "c", "type": "horizontal", "points": []}]
    saved = client.put("/api/chart/layout", json={"layout": {**lay, "drawings": draw}}).json()
    assert [d["id"] for d in saved["drawings"]] == ["a"] and saved["drawings"][0]["width"] == 3
    assert client.get("/api/chart/layout").json()["drawings"] == saved["drawings"]


def test_chart_rsi_smoothing_and_multi_timeframe(client):
    from backtester.engine.strategy import compute_indicator

    rsi = {"id": "r", "type": "rsi", "params": {"length": 14, "ma_type": "sma_bb", "ma_length": 20}}
    r = client.post("/api/chart/data", json={"tf": "5m", "limit": 300, "indicators": [rsi]}).json()
    keys = [ln["key"] for ln in r["indicators"][0]["lines"]]
    assert keys == ["valor", "media", "bb_superior", "bb_inferior"]
    none = {**rsi, "params": {"ma_type": "ninguna"}}
    r = client.post("/api/chart/data", json={"tf": "5m", "limit": 300, "indicators": [none]}).json()
    assert [ln["key"] for ln in r["indicators"][0]["lines"]] == ["valor"]
    assert client.post("/api/chart/data", json={"tf": "5m", "indicators": [
        {**rsi, "params": {"ma_type": "otra"}}]}).status_code == 400

    # varias temporalidades a la vez: 5m (la del gráfico), 1h y 4h; 1m es menor y se ignora
    mtf = {**rsi, "params": {"ma_type": "ninguna"}, "tfs": ["1h", "1m", "5m", "4h"]}
    r = client.post("/api/chart/data", json={"tf": "5m", "limit": 400, "indicators": [mtf]}).json()
    ind = r["indicators"][0]
    assert ind["tfs"] == ["1m", "5m", "1h", "4h"]
    lines = {ln["key"]: ln for ln in ind["lines"]}
    assert set(lines) == {"valor@5m", "valor@1h", "valor@4h"}
    assert lines["valor@1h"]["tf"] == "1h" and len(lines["valor@1h"]["values"]) == 400
    # el de 1 h coincide con el RSI calculado sobre velas de 1 h y solo cambia al cerrar cada hora
    h = client.get("/api/candles", params={"tf": "1h", "limit": 1000}).json()
    hb = {k: np.asarray(h[k], dtype=float) for k in ("open", "high", "low", "close", "volume")}
    hr = compute_indicator({"type": "rsi", "params": {"length": 14, "source": "close", "ma_type": "ninguna"}}, hb)["valor"]
    by_close = {t * 1000 + 3_600_000: v for t, v in zip(h["time"], hr)}
    for t, v in zip(r["time"], lines["valor@1h"]["values"]):
        close_ms = t * 1000 + 300_000
        last = max(c for c in by_close if c <= close_ms)
        assert v == pytest.approx(by_close[last], abs=1e-8)
    # la de 5 m es igual al RSI normal
    plain = client.post("/api/chart/data", json={"tf": "5m", "limit": 400, "indicators": [
        {**mtf, "tfs": []}]}).json()["indicators"][0]["lines"][0]["values"]
    assert lines["valor@5m"]["values"] == plain
    # la disposición guarda las temporalidades
    lay = {"indicators": [{**mtf, "style": {"levels": [{"value": 80, "color": "#f00", "visible": True}]}}]}
    saved = client.put("/api/chart/layout", json={"layout": lay}).json()
    assert saved["indicators"][0]["tfs"] == ["1m", "5m", "1h", "4h"]
    assert client.post("/api/chart/data", json={"tf": "5m", "demo": True, "indicators": [mtf]}).status_code == 200


def test_divergences_on_chart_and_strategy_with_higher_timeframe(client):
    div = {"id": "d", "type": "divergencia", "params": {"length": 7, "ma_length": 20, "pivot": 3, "max_range": 120, "wait": 120}}
    r = client.post("/api/chart/data", json={"tf": "5m", "limit": 800, "indicators": [div]}).json()
    ind = r["indicators"][0]
    assert [ln["key"] for ln in ind["lines"]] == ["valor", "media", "tendencia", "div_alcista", "div_bajista"]
    ev = ind["events"]
    assert ev["divergences"] and ev["trends"]
    d = ev["divergences"][-1]
    assert d["side"] in ("alcista", "bajista") and d["a"] < d["b"] < d["at"] < 800
    close = r["close"]  # por defecto la divergencia compara cierres, no mechas
    for d in ev["divergences"]:
        if d["a"] >= 0:
            assert d["pa"] == close[d["a"]] and d["pb"] == close[d["b"]]
            assert (d["pb"] < d["pa"]) if d["side"] == "alcista" else (d["pb"] > d["pa"])
    trend = ind["lines"][2]["values"]
    t = ev["trends"][-1]
    assert trend[t["at"]] == (1 if t["side"] == "alcista" else -1)

    # estrategia de 5m que vende en corto con la tendencia de 1h bajista y cierra cuando pasa a alcista
    cfg = client.get("/api/strategies/defaults").json()
    up = {"left": {"kind": "ind", "ind": "d", "line": "tendencia"}, "op": "mayor", "right": {"kind": "num", "value": 0}}
    dn = {**up, "op": "menor"}
    cfg.update(name="Tendencia 1h", start="2024-01-01", end="2024-01-03", timeframe="5m", direction="short",
               indicators=[{**div, "tf": "1h"}], rules={"short_entry": {"logic": "y", "conds": [dn]},
                                                        "short_exit": {"logic": "y", "conds": [up]}})
    sid = client.post("/api/strategies", json={"config": cfg}).json()["id"]
    assert client.get(f"/api/strategies/{sid}").json()["config"]["indicators"][0]["tf"] == "1h"
    assert client.post(f"/api/strategies/{sid}/run").status_code == 200
    j = wait_job(client)
    assert j["state"] == "terminado", j
    res = client.get(f"/api/strategies/{sid}/result").json()
    assert res["summary"]["all"]["trades"] > 0
    ch = client.get(f"/api/strategies/{sid}/chart?limit=200").json()
    assert ch["available"] and {ln["label"] for ln in ch["lines"]} == {"d RSI", "d EMA del RSI"}
    bad = {**cfg, "timeframe": "4h"}
    assert client.post("/api/strategies/validate", json={"config": bad}).status_code == 400
