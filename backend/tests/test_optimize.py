import numpy as np
import pytest

from backtester.data.repo import Repo
from backtester.engine import optimize
from backtester.engine.strategy import StrategyConfig, run_strategy
from test_strategy import SYM, put, walk

T0 = 1704067200000


def rsi_config(**kw):
    cond = lambda op, v: {"logic": "y", "conds": [{"left": {"kind": "ind", "ind": "r", "line": "valor"}, "op": op,  # noqa: E731
                                                   "right": {"kind": "num", "value": v}}]}
    d = {"name": "RSI", "timeframe": "1m", "start": "2024-01-01", "end": "2024-01-10", "direction": "long",
         "capital": 100, "size_mode": "pct", "size_value": 100, "leverage": 1, "use_1s": False, "funding": False,
         "indicators": [{"id": "r", "type": "rsi", "params": {"length": 14, "ma_type": "ninguna"}}],
         "rules": {"long_entry": cond("menor", 25), "long_exit": cond("mayor", 70),
                   "short_entry": {"logic": "y", "conds": []}, "short_exit": {"logic": "y", "conds": []}}}
    d.update(kw)
    return d


@pytest.fixture
def repo(tmp_path):
    r = Repo(tmp_path)
    b = walk(10 * 1440, 11)
    b["volume"] = np.ones(b["time"].shape[0])
    put(r, "klines_1m", b)
    return r


def test_parameters_and_plan():
    ps = {p["path"]: p for p in optimize.parameters(rsi_config())}
    assert "ind:r:length" in ps and ps["ind:r:length"]["kind"] == "int"
    assert "cond:long_entry:0:right" in ps and "cond:long_exit:0:right" in ps
    assert "risk:leverage" in ps and "risk:sl_value" not in ps  # sin stop loss no se ofrece
    spec = {"params": [{"path": "ind:r:length", "from": 7, "to": 21, "step": 7},
                       {"path": "cond:long_entry:0:right", "from": 15, "to": 30, "step": 5}]}
    params, grids = optimize.plan(rsi_config(), spec)
    assert grids == [[7, 14, 21], [15.0, 20.0, 25.0, 30.0]]
    with pytest.raises(ValueError, match="combinaciones"):
        optimize.plan(rsi_config(), {"params": [{"path": "cond:long_entry:0:right", "from": 0, "to": 100, "step": 0.01}]})
    with pytest.raises(ValueError):
        optimize.plan(rsi_config(), {"params": [{"path": "ind:r:length", "from": 0, "to": 5, "step": 1}]})


def test_optimization_matches_single_runs_and_checks_unseen_data(repo):
    spec = {"params": [{"path": "ind:r:length", "from": 7, "to": 14, "step": 7},
                       {"path": "cond:long_entry:0:right", "from": 20, "to": 30, "step": 5}],
            "objective": "pnl", "min_trades": 1, "split_pct": 70}
    res = optimize.run_optimization(repo, {"config": rsi_config(), "spec": spec})
    assert res["combos"] == 6 and len(res["rows"]) == 6
    assert res["train"] == {"start": "2024-01-01", "end": "2024-01-07"} and res["test"]["start"] == "2024-01-08"
    valid = [r for r in res["rows"] if r["valid"]]
    assert [r["score"] for r in valid] == sorted([r["score"] for r in valid], reverse=True)
    best = res["rows"][0]
    # el mismo resultado que una corrida normal con esos valores
    d = optimize._apply_all(rsi_config(end="2024-01-07"), optimize.plan(rsi_config(), spec)[0], best["values"])
    single = run_strategy(repo, StrategyConfig.from_dict(d))["summary"]
    assert best["train"]["pnl_pct"] == pytest.approx(single["pnl_pct"])
    assert best["train"]["trades"] == single["all"]["trades"]
    assert "test" in best and best["test"] is not None


def test_api_optimize_and_apply(tmp_path, monkeypatch):
    import time

    from fastapi.testclient import TestClient

    from backtester import api_backtest, api_data
    from backtester.config import load_config
    from backtester.server import create_app

    monkeypatch.setenv("BACKTESTER_DOWNLOADS", str(tmp_path / "descargas"))
    api_data.shutdown_service()
    monkeypatch.setattr(api_backtest, "_job", None)
    r = Repo(load_config().data_dir)
    b = walk(10 * 1440, 11)
    put(r, "klines_1m", b)
    r.close()
    with TestClient(create_app()) as c:
        sid = c.post("/api/strategies", json={"config": rsi_config()}).json()["id"]
        ps = c.get(f"/api/strategies/{sid}/optimize/params").json()["params"]
        assert any(p["path"] == "ind:r:length" for p in ps)
        spec = {"params": [{"path": "cond:long_entry:0:right", "from": 20, "to": 30, "step": 10}], "min_trades": 1}
        assert c.post(f"/api/strategies/{sid}/optimize", json={"spec": spec}).json()["kind"] == "optimizacion"
        for _ in range(400):
            j = c.get("/api/backtest/job").json()
            if j["state"] != "corriendo":
                break
            time.sleep(0.05)
        assert j["state"] == "terminado", j
        res = c.get(f"/api/strategies/{sid}/optimize/result").json()
        assert res["combos"] == 2
        new = c.post(f"/api/strategies/{sid}/optimize/apply", json={"values": [30.0]}).json()
        assert new["id"] != sid and new["config"]["name"].endswith("(optimizada)")
        assert new["config"]["rules"]["long_entry"]["conds"][0]["right"]["value"] == 30.0
    api_data.shutdown_service()
