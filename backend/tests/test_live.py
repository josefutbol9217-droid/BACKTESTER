"""Prueba en vivo en la cuenta DEMO: con un servidor falso que imita a Binance demo."""

import json
from urllib.parse import parse_qs

import httpx
import numpy as np
import pytest

from backtester import live
from backtester.engine.strategy import StrategyConfig

T0 = 1_767_225_600_000  # 2026-01-01 UTC
MIN = 60_000


class FakeDemo:
    def __init__(self):
        self.now = T0 + 600 * MIN + 3000  # 3 s después del cierre de una vela
        self.closes = {}  # minuto -> cierre
        self.default = 0.10
        self.pos = 0.0
        self.entry = 0.0
        self.orders = []
        self.hedge = False
        self.leverage = None
        self.margin_type = None
        self.price = 0.10

    def close_at(self, i):
        return self.closes.get(i, self.default)

    def handler(self, req: httpx.Request) -> httpx.Response:
        assert req.url.host == "demo-fapi.binance.com"  # nunca el servidor real
        q = {k: v[0] for k, v in parse_qs(req.url.query.decode()).items()}
        path = req.url.path
        if path.startswith("/fapi/v1/") or path.startswith("/fapi/v2/"):
            pass
        if path == "/fapi/v1/time":
            return httpx.Response(200, json={"serverTime": self.now})
        if path == "/fapi/v1/exchangeInfo":
            return httpx.Response(200, json={"symbols": [{"symbol": "DOGEUSDT", "filters": [
                {"filterType": "MARKET_LOT_SIZE", "stepSize": "1", "minQty": "1"},
                {"filterType": "MIN_NOTIONAL", "notional": "5"},
                {"filterType": "PRICE_FILTER", "tickSize": "0.00001"}]}]})
        if path == "/fapi/v1/ticker/price":
            return httpx.Response(200, json={"symbol": "DOGEUSDT", "price": str(self.price)})
        if path == "/fapi/v1/klines":
            lim = int(q["limit"])
            end = int(q.get("endTime", self.now))
            last = min(end, self.now) // MIN
            rows = []
            for m in range(last - lim + 1, last + 1):
                c = self.close_at(m)
                o = self.close_at(m - 1)
                rows.append([m * MIN, str(o), str(max(o, c)), str(min(o, c)), str(c), "1000", m * MIN + MIN - 1])
            return httpx.Response(200, json=rows)
        # firmadas
        assert "signature" in q and req.headers["X-MBX-APIKEY"] == "k" * 30
        if path == "/fapi/v1/positionSide/dual":
            return httpx.Response(200, json={"dualSidePosition": self.hedge})
        if path == "/fapi/v2/balance":
            return httpx.Response(200, json=[{"asset": "USDT", "balance": "5000", "availableBalance": "4990"}])
        if path == "/fapi/v2/positionRisk":
            return httpx.Response(200, json=[{"symbol": "DOGEUSDT", "positionSide": "BOTH", "positionAmt": str(self.pos),
                                              "entryPrice": str(self.entry), "markPrice": str(self.price),
                                              "unRealizedProfit": "0", "liquidationPrice": "0", "leverage": "10"}])
        if path == "/fapi/v1/marginType":
            self.margin_type = q["marginType"]
            return httpx.Response(200, json={"code": 200, "msg": "success"})
        if path == "/fapi/v1/leverage":
            self.leverage = int(q["leverage"])
            return httpx.Response(200, json={"leverage": self.leverage})
        if path == "/fapi/v1/order":
            qty = float(q["quantity"])
            sign = 1 if q["side"] == "BUY" else -1
            if q.get("reduceOnly") == "true":
                assert abs(self.pos) >= qty
            self.orders.append({"side": q["side"], "qty": qty, "reduce": q.get("reduceOnly") == "true", "price": self.price})
            new = self.pos + sign * qty
            if self.pos == 0:
                self.entry = self.price
            self.pos = new
            return httpx.Response(200, json={"orderId": len(self.orders), "executedQty": str(qty), "avgPrice": str(self.price)})
        return httpx.Response(404, json={"code": -1, "msg": "no"})

    def transport(self):
        return httpx.MockTransport(self.handler)


def rule(op, value):
    return {"logic": "y", "conds": [{"left": {"kind": "price", "field": "close"}, "op": op,
                                    "right": {"kind": "num", "value": value}}]}


def make_cfg(**kw):
    rules = {"long_entry": rule("mayor", 0.12), "long_exit": rule("menor", 0.11),
             "short_entry": {"logic": "y", "conds": []}, "short_exit": {"logic": "y", "conds": []}}
    return StrategyConfig.from_dict({"timeframe": "1m", "direction": "long", "indicators": [], "rules": rules, **kw})


@pytest.fixture
def fake():
    return FakeDemo()


def runner(fake, cfg=None, margin=1.0, lev=10):
    c = live.DemoClient("k" * 30, "s" * 30, transport=fake.transport())
    r = live.LiveRunner(c, cfg or make_cfg(), "x", margin, lev, clock=lambda: fake.now / 1000, sleep=lambda s: None)
    return r


def advance(fake, r, minutes, close=None):
    """Avanza el reloj minuto a minuto; `close` fija el cierre de las velas nuevas."""
    for _ in range(minutes):
        m = fake.now // MIN
        if close is not None:
            fake.closes[m] = close
            fake.price = close
        fake.now += MIN
        r.tick()


def test_never_talks_to_real_server():
    with pytest.raises(live.LiveError):
        live.DemoClient("k" * 30, "s" * 30, base="https://fapi.binance.com")
    assert live.DEMO_BASE == "https://demo-fapi.binance.com"


def test_target_side_matches_engine():
    assert live.target_side(0, 1, True, True) == 1
    assert live.target_side(0, 5, True, True) == 0  # las dos entradas a la vez: nada
    assert live.target_side(1, 2, True, True) == 0
    assert live.target_side(1, 4, True, True) == -1  # reversa
    assert live.target_side(1, 4, True, False) == 1
    assert live.target_side(-1, 8, True, True) == 0


def test_runs_strategy_on_demo_with_one_dollar_x10(fake):
    r = runner(fake)
    r.prepare()
    assert fake.leverage == 10 and fake.margin_type == "ISOLATED"
    r.started = fake.now
    r.last_bar = (fake.now // MIN - 1) * MIN
    advance(fake, r, 3)
    assert fake.orders == []
    # el cierre pasa de 0.12: al cerrar la vela se compra a mercado 1 USDT × 10 = 10 USDT → 76 DOGE a 0.13
    advance(fake, r, 1, close=0.13)
    assert fake.orders == [{"side": "BUY", "qty": 76.0, "reduce": False, "price": 0.13}]
    assert r.pos["side"] == 1 and r.last_signal["signals"] == ["entrada long"]
    advance(fake, r, 2, close=0.125)  # entre 0.11 y 0.12: sigue dentro
    assert len(fake.orders) == 1
    advance(fake, r, 1, close=0.105)  # < 0.11: salida
    assert fake.orders[-1] == {"side": "SELL", "qty": 76.0, "reduce": True, "price": 0.105}
    assert fake.pos == 0 and r.pos["side"] == 0
    t = r.trades[-1]
    assert t["side"] == "long" and t["reason"] == "señal de salida"
    assert t["pnl"] == pytest.approx(76 * (0.105 - 0.13))
    snap = r.snapshot()
    json.dumps(snap)  # se puede mandar a la interfaz


def test_stop_loss_is_watched_between_bars(fake):
    r = runner(fake, make_cfg(sl_mode="pct", sl_value=2.0))
    r.prepare()
    r.last_bar = (fake.now // MIN - 1) * MIN
    advance(fake, r, 1, close=0.13)
    assert r.pos["sl"] == pytest.approx(0.13 * 0.98)
    fake.price = 0.1270  # cae por debajo del SL dentro de la vela
    r.tick()
    assert fake.orders[-1]["reduce"] and r.trades[-1]["reason"] == "stop loss"


def test_rebuy_on_demo_averages_and_moves_stop(fake):
    rules = {"long_entry": rule("mayor", 0.12), "long_exit": rule("mayor", 0.2), "long_add": rule("menor", 0.12),
             "short_entry": {"logic": "y", "conds": []}, "short_exit": {"logic": "y", "conds": []}}
    r = runner(fake, make_cfg(rules=rules, sl_mode="pct", sl_value=10, dca_max=1, dca_size_pct=100, dca_mult=2,
                              dca_min_dist_pct=5))
    r.prepare()
    r.last_bar = (fake.now // MIN - 1) * MIN
    advance(fake, r, 1, close=0.13)  # entrada: 76 DOGE a 0.13
    advance(fake, r, 1, close=0.1199)  # −7.8 % y < 0.12: recompra con el mismo margen (≈9.88 USDT × 10 ÷ 0.1199)
    assert fake.orders[-1] == {"side": "BUY", "qty": 82.0, "reduce": False, "price": 0.1199}
    avg = (76 * 0.13 + 82 * 0.1199) / 158
    assert r.pos["qty"] == 158 and r.pos["entry"] == pytest.approx(avg) and r.pos["n_add"] == 1
    assert r.pos["sl"] == pytest.approx(avg * 0.9)
    advance(fake, r, 1, close=0.115)  # máximo 1 recompra (y el SL nuevo, ≈0.1123, no se toca)
    assert len(fake.orders) == 2
    fake.price = 0.21
    advance(fake, r, 1, close=0.21)
    assert fake.orders[-1]["reduce"] and fake.orders[-1]["qty"] == 158
    assert r.trades[-1]["adds"] == 1 and r.trades[-1]["pnl"] == pytest.approx(158 * (0.21 - avg))


def test_capital_mode_uses_strategy_size_and_limit_rebuys_in_pct(fake):
    """Con capital asignado: entrada con el % de la estrategia y recompras de la tabla en % del capital,
    que se compran en cuanto el precio llega a su distancia (sin esperar el cierre de la vela)."""
    cfg = make_cfg(size_mode="pct", size_value=50, dca_margin_mode="pct", dca_steps=[{"margin": 25, "dist_pct": 10}])
    c = live.DemoClient("k" * 30, "s" * 30, transport=fake.transport())
    r = live.LiveRunner(c, cfg, "x", 1.0, 2, clock=lambda: fake.now / 1000, sleep=lambda s: None, capital=100)
    r.prepare()
    r.last_bar = (fake.now // MIN - 1) * MIN
    advance(fake, r, 1, close=0.13)  # entrada: 50 % de 100 = 50 USDT × 2 → 769 DOGE
    assert fake.orders[-1]["qty"] == 769.0
    fake.price = 0.1169  # −10,1 % desde la entrada, dentro de la vela
    r.tick()
    assert r.pos["n_add"] == 1 and fake.orders[-1] == {"side": "BUY", "qty": 427.0, "reduce": False, "price": 0.1169}
    assert r.snapshot()["capital"] == 100


def test_checks_before_starting(fake):
    r = runner(fake, margin=0.4, lev=10)  # 4 USDT < 5 USDT mínimo
    with pytest.raises(live.LiveError, match="mínimo"):
        r.prepare()
    fake.hedge = True
    with pytest.raises(live.LiveError, match="cobertura"):
        runner(fake).prepare()
    fake.hedge = False
    fake.pos = 50
    with pytest.raises(live.LiveError, match="posición abierta"):
        runner(fake).prepare()


def test_position_closed_outside_is_detected(fake):
    r = runner(fake)
    r.prepare()
    r.last_bar = (fake.now // MIN - 1) * MIN
    advance(fake, r, 1, close=0.13)
    fake.pos = 0  # liquidada o cerrada a mano en Binance
    r.tick()
    assert r.pos["side"] == 0 and r.trades[-1]["reason"] == "cerrada fuera del programa"


def test_api_keys_and_status(tmp_path, monkeypatch, fake):
    from fastapi.testclient import TestClient

    from backtester.server import create_app

    real = live.DemoClient.__init__

    def patched(self, *a, **kw):
        kw["transport"] = fake.transport()
        real(self, *a, **kw)

    monkeypatch.setattr(live.DemoClient, "__init__", patched)
    with TestClient(create_app()) as c:
        assert c.get("/api/demo/config").json()["has_keys"] is False
        r = c.put("/api/demo/config", json={"api_key": "k" * 30, "api_secret": "s" * 30}).json()
        assert r["has_keys"] and r["account"]["available"] == 4990
        assert c.get("/api/demo/account").json()["position"]["qty"] == 0
        assert c.get("/api/demo/status").json()["state"] == "detenido"
        assert c.post("/api/demo/start", json={"strategy_id": "nada"}).status_code == 404
        assert c.delete("/api/demo/config").json()["has_keys"] is False
