from backtester import symbols
from backtester.engine.grid import GridConfig
from backtester.engine.strategy import StrategyConfig


def test_specs_fill_missing_rules():
    g = GridConfig.from_dict({"symbol": "BTCUSDT", "lower": 50000, "upper": 70000, "grids": 20})
    assert (g.tick, g.qty_step, g.min_notional, g.mmr_pct) == (0.1, 0.001, 100, 0.40)
    s = StrategyConfig.from_dict({"symbol": "xrpusdt"})
    assert s.symbol == "XRPUSDT" and (s.tick, s.qty_step, s.min_notional) == (0.0001, 0.1, 5)
    d = GridConfig.from_dict({"lower": 0.06, "upper": 0.2})  # sin moneda: DOGE, como antes
    assert (d.symbol, d.tick, d.qty_step, d.min_notional, d.mmr_pct) == ("DOGEUSDT", 0.00001, 1, 5, 0.65)
    e = GridConfig.from_dict({"symbol": "BTCUSDT", "lower": 50000, "upper": 70000, "tick": 0.5})  # lo escrito manda
    assert e.tick == 0.5


def test_exchange_info_updates_rules(monkeypatch):
    monkeypatch.setattr(symbols, "_override", {})
    n = symbols.apply_exchange_info({"symbols": [
        {"symbol": "TRXUSDT", "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.000001"},
                                          {"filterType": "LOT_SIZE", "stepSize": "10"},
                                          {"filterType": "MIN_NOTIONAL", "notional": "7"}]},
        {"symbol": "NOEXISTE", "filters": []}]})
    assert n == 1
    sp = symbols.spec("TRXUSDT")
    assert (sp["tick"], sp["qty_step"], sp["min_notional"]) == (0.000001, 10.0, 7.0)


def test_api_symbols():
    from fastapi.testclient import TestClient

    from backtester.server import AppState, create_app

    r = TestClient(create_app(AppState())).get("/api/symbols").json()["symbols"]
    names = [s["symbol"] for s in r]
    assert names[0] == "DOGEUSDT" and {"BTCUSDT", "XRPUSDT", "TRXUSDT"} <= set(names)


def test_defaults_per_symbol():
    from fastapi.testclient import TestClient

    from backtester.server import AppState, create_app

    c = TestClient(create_app(AppState()))
    b = c.get("/api/bots/defaults?symbol=BTCUSDT").json()
    assert b["symbol"] == "BTCUSDT" and b["tick"] == 0.1 and b["min_notional"] == 100
    s = c.get("/api/strategies/defaults?symbol=trxusdt").json()
    assert s["symbol"] == "TRXUSDT" and s["qty_step"] == 1 and s["tick"] == 0.00001
    d = c.get("/api/bots/defaults").json()
    assert d["symbol"] == "DOGEUSDT" and d["min_notional"] == 5
