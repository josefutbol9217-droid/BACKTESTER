import math
from datetime import date

import numpy as np
import pytest

from backtester.data.datasets import DATASETS
from backtester.data.repo import Repo
from backtester.engine.grid import GridConfig, fills_rows, run_grid

SYM = "DOGEUSDT"
T0 = 1704067200000  # 2024-01-01 UTC


def walk(n, seed, start=0.1, vol=0.0015, step_ms=60_000, t0=T0):
    """Precio que oscila alrededor de start (seno + ruido), para que el grid opere mucho."""
    rng = np.random.default_rng(seed)
    k = np.arange(n)
    c = start * np.exp(0.08 * np.sin(k / 97.0) + np.cumsum(rng.normal(0, vol, n)) * 0.3)
    o = np.concatenate([[start], c[:-1]]) * (1 + rng.normal(0, vol / 4, n))
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, vol / 2, n)))
    lo = np.minimum(o, c) * (1 - np.abs(rng.normal(0, vol / 2, n)))
    t = t0 + np.arange(n, dtype=np.int64) * step_ms
    return {"time": t, "open": o, "high": h, "low": lo, "close": c, "volume": np.ones(n)}


def put(repo, kind, cols):
    month = "2024-01"
    repo.store.write_month("um", SYM, kind, month, cols)


def reference(bars, levels, q, mode, maker, taker, cross, slip, open_init=True):
    """Simulación orden por orden (sin el atajo de n1) para comparar."""
    n = len(levels) - 1
    fills = []
    orders = None
    pos = 0.0
    prev = None
    for t, o, h, lo, c in bars:
        if orders is None:
            p = o
            # casilla i: ('buy', Li) o ('sell', Li+1)
            k = int(np.argmin(np.abs(np.asarray(levels) - p)))  # el nivel más cercano queda sin orden
            orders = [("sell", levels[i + 1]) if i >= k else ("buy", levels[i]) for i in range(n)]
            n1 = sum(1 for x in orders if x[0] == "sell")
            b = {0: q * n1, 1: 0.0, 2: q * n}[mode]
            if not open_init and mode != 0:
                # sin posición inicial: en long, las casillas de arriba tienen una venta «virtual» (no hay qué
                # vender): cuando el precio llega, no se opera y la casilla pasa a tener su compra. En short, al revés.
                b = q * n1
                orders = [("vsell", levels[i + 1]) if mode == 1 and i >= k else ("vbuy", levels[i]) if mode == 2 and i < k
                          else x for i, x in enumerate(orders)]
            target = q * n1 - b
            if target:
                px = p * (1 + slip) if target > 0 else p * (1 - slip)
                fills.append((t, round(px, 10), target))
            prev = o
        path = [prev, o] + ([h, lo] if h - o <= o - lo else [lo, h]) + [c]
        for a, bb in zip(path[:-1], path[1:]):
            if bb > a:
                while True:
                    cands = [(px, i) for i, (side, px) in enumerate(orders) if side in ("sell", "vsell") and px <= bb - cross]
                    if not cands:
                        break
                    px, i = min(cands)
                    if orders[i][0] == "sell":
                        fills.append((t, round(px, 10), -q))
                    orders[i] = ("buy", levels[i])
            elif bb < a:
                while True:
                    cands = [(px, i) for i, (side, px) in enumerate(orders) if side in ("buy", "vbuy") and px >= bb + cross]
                    if not cands:
                        break
                    px, i = max(cands)
                    if orders[i][0] == "buy":
                        fills.append((t, round(px, 10), q))
                    orders[i] = ("sell", levels[i + 1])
        prev = c
    return fills


@pytest.mark.parametrize("direction,mode,open_init", [("neutral", 0, False), ("long", 1, True), ("short", 2, True),
                                                      ("long", 1, False), ("short", 2, False)])
@pytest.mark.parametrize("fill_mode", ["cruce", "toque"])
def test_matches_order_by_order_reference(tmp_path, direction, mode, open_init, fill_mode):
    repo = Repo(tmp_path / "d")
    bars = walk(3000, seed=mode + 7)
    put(repo, "klines_1m", bars)
    cfg = GridConfig(start="2024-01-01", end="2024-01-31", lower=0.085, upper=0.115, grids=17,
                     direction=direction, investment=500, leverage=2, fill_mode=fill_mode, close_at_end=False,
                     fee_maker_pct=0.02, fee_taker_pct=0.05, slippage_pct=0.0, mmr_pct=0.0, open_initial=open_init)
    r = run_grid(repo, cfg)
    q = r["summary"]["qty_per_grid"]
    rows = list(fills_rows(r["_fills"]))
    got = [(row["time"] * 1000, round(row["price"], 10), row["qty"] if row["side"] == "compra" else -row["qty"]) for row in rows]
    lv = np.array(r["levels"])
    cross = cfg.tick if fill_mode == "cruce" else 0.0
    ref = reference(zip(bars["time"], bars["open"], bars["high"], bars["low"], bars["close"]), lv, q, mode,
                    0.0002, 0.0005, cross, 0.0, open_init)
    assert len(got) > 30
    assert got == ref

    # contabilidad: capital final = inversión + realizado − comisiones + funding + no realizado
    s = r["summary"]
    assert math.isclose(sum(row["realized"] for row in rows), s["realized"], abs_tol=1e-6)
    fees = sum(row["value"] * (0.0002 if row["kind"] == "grid" else 0.0005) for row in rows)
    assert math.isclose(fees, s["fees"], rel_tol=1e-9)
    last_c = bars["close"][-1]
    expect = 500 + s["realized"] - s["fees"] + s["funding"] + s["position_end"] * (last_c - s["avg_price_end"])
    assert math.isclose(s["final"], expect, rel_tol=1e-9)
    # posición = q·n1 − B: nunca pasa del grid completo
    assert s["max_position"] <= q * cfg.grids + 1e-9


def test_cycle_profit_and_close_at_end(tmp_path):
    repo = Repo(tmp_path / "d")
    # el precio sube y baja entre 0.1 y 0.11 varias veces
    seq = [0.1, 0.11] * 5 + [0.1]
    n = len(seq)
    c = np.array(seq)
    o = np.concatenate([[0.1], c[:-1]])
    bars = {"time": T0 + np.arange(n, dtype=np.int64) * 60_000, "open": o, "high": np.maximum(o, c),
            "low": np.minimum(o, c), "close": c, "volume": np.ones(n)}
    put(repo, "klines_1m", bars)
    cfg = GridConfig(start="2024-01-01", end="2024-01-01", lower=0.099, upper=0.111, grids=12,
                     direction="neutral", investment=1000, leverage=1, fill_mode="toque",
                     fee_maker_pct=0, fee_taker_pct=0, slippage_pct=0)
    r = run_grid(repo, cfg)
    s = r["summary"]
    q = s["qty_per_grid"]
    # 1 grid = 0.001; 10 niveles cruzados por cada viaje de ida y vuelta, 5 viajes
    assert s["cycles"] == 50
    assert math.isclose(s["grid_profit"], 50 * q * 0.001, rel_tol=1e-9)
    assert s["position_end"] == 0  # terminó donde empezó
    assert math.isclose(s["final"], 1000 + s["grid_profit"], rel_tol=1e-9)


def test_funding_sign_long_pays(tmp_path):
    repo = Repo(tmp_path / "d")
    n = 1440
    c = np.full(n, 0.1)
    bars = {"time": T0 + np.arange(n, dtype=np.int64) * 60_000, "open": c, "high": c, "low": c, "close": c,
            "volume": np.ones(n)}
    put(repo, "klines_1m", bars)
    put(repo, "funding", {"time": np.array([T0 + 8 * 3600_000, T0 + 16 * 3600_000], dtype=np.int64),
                          "rate": np.array([0.0001, 0.0001])})
    cfg = GridConfig(start="2024-01-01", end="2024-01-01", lower=0.05, upper=0.2, grids=10, direction="long",
                     investment=1000, leverage=2, fee_maker_pct=0, fee_taker_pct=0, slippage_pct=0, close_at_end=False,
                     open_initial=True)
    r = run_grid(repo, cfg)
    s = r["summary"]
    pos = s["position_end"]
    assert pos > 0
    assert math.isclose(s["funding"], -2 * pos * 0.1 * 0.0001, rel_tol=1e-9)


def test_liquidation_with_mark_price(tmp_path):
    repo = Repo(tmp_path / "d")
    n = 600
    c = np.linspace(0.1, 0.03, n)  # caída fuerte por debajo del grid
    o = np.concatenate([[0.1], c[:-1]])
    bars = {"time": T0 + np.arange(n, dtype=np.int64) * 60_000, "open": o, "high": np.maximum(o, c),
            "low": np.minimum(o, c), "close": c, "volume": np.ones(n)}
    put(repo, "klines_1m", bars)
    put(repo, "mark_1m", {k: v.copy() for k, v in bars.items()})
    cfg = GridConfig(start="2024-01-01", end="2024-01-01", lower=0.08, upper=0.12, grids=20, direction="long",
                     investment=100, leverage=10, mmr_pct=0.5)
    r = run_grid(repo, cfg)
    s = r["summary"]
    assert s["liquidated"] and s["final"] == 0 and s["stop_reason"] == "LIQUIDADO"
    assert s["mark_estimated_bars"] == 0
    lp = s["liquidation_price"]
    assert 0.03 < lp < 0.1
    # en el precio de liquidación, el capital es igual al margen de mantenimiento
    rows = list(fills_rows(r["_fills"]))
    liq = rows[-1]
    assert liq["kind"] == "liquidacion" and liq["price"] == lp
    before = rows[:-1]
    pos = sum(x["qty"] if x["side"] == "compra" else -x["qty"] for x in before)
    real = sum(x["realized"] for x in before)
    fees = sum(x["value"] * (0.0002 if x["kind"] == "grid" else 0.0005) for x in before)
    cost = sum((x["qty"] if x["side"] == "compra" else -x["qty"]) * x["price"] for x in before)
    eq = 100 + (pos * lp - cost) - fees  # capital si se cerrara todo en lp
    assert math.isclose(eq, 0.005 * pos * lp, rel_tol=1e-6)
    assert r["equity"]["equity"][-1] == 0
    assert not any("precio de marca" in w for w in r["warnings"])


def test_stop_low_closes_everything(tmp_path):
    repo = Repo(tmp_path / "d")
    n = 300
    c = np.linspace(0.1, 0.07, n)
    o = np.concatenate([[0.1], c[:-1]])
    bars = {"time": T0 + np.arange(n, dtype=np.int64) * 60_000, "open": o, "high": np.maximum(o, c),
            "low": np.minimum(o, c), "close": c, "volume": np.ones(n)}
    put(repo, "klines_1m", bars)
    cfg = GridConfig(start="2024-01-01", end="2024-01-01", lower=0.09, upper=0.11, grids=10, direction="long",
                     investment=1000, leverage=1, stop_low=0.085, slippage_pct=0.1)
    r = run_grid(repo, cfg)
    s = r["summary"]
    rows = list(fills_rows(r["_fills"]))
    assert rows[-1]["kind"] == "tope" and math.isclose(rows[-1]["price"], 0.085 * 0.999)
    assert s["stop_reason"].startswith("Se detuvo") and s["position_end"] == 0
    # después del tope ya no hay más operaciones
    assert rows[-1]["time"] == max(row["time"] for row in rows)


def test_trigger_price_waits(tmp_path):
    repo = Repo(tmp_path / "d")
    n = 200
    c = np.concatenate([np.linspace(0.12, 0.101, 100), np.linspace(0.1, 0.095, 100)])
    o = np.concatenate([[0.12], c[:-1]])
    bars = {"time": T0 + np.arange(n, dtype=np.int64) * 60_000, "open": o, "high": np.maximum(o, c),
            "low": np.minimum(o, c), "close": c, "volume": np.ones(n)}
    put(repo, "klines_1m", bars)
    cfg = GridConfig(start="2024-01-01", end="2024-01-01", lower=0.09, upper=0.11, grids=10, direction="neutral",
                     investment=1000, leverage=1, trigger_price=0.1005)
    r = run_grid(repo, cfg)
    s = r["summary"]
    assert T0 + 98 * 60_000 <= s["start_time"] * 1000 <= T0 + 100 * 60_000
    assert math.isclose(s["start_price"], 0.1005)
    cfg.trigger_price = 0.05
    with pytest.raises(ValueError, match="activación"):
        run_grid(repo, cfg)


def test_one_second_bars_replace_minutes(tmp_path):
    repo = Repo(tmp_path / "d")
    m = walk(2 * 1440, seed=3)
    put(repo, "klines_1m", m)
    # velas de 1 s solo para el 2 de enero
    s1 = walk(86400, seed=4, start=float(m["close"][1439]), vol=0.0002, step_ms=1000, t0=T0 + 86_400_000)
    put(repo, "trades_1s", s1)
    repo.index.set_days(DATASETS["trades_1s"].key(SYM), ["2024-01-02"], "ok", "prueba")
    cfg = GridConfig(start="2024-01-01", end="2024-01-02", lower=0.08, upper=0.12, grids=20)
    r = run_grid(repo, cfg)
    s = r["summary"]
    assert s["bars_1s"] == 86400 and s["bars_1m"] == 1440
    assert s["days_1s"] == 1 and s["days_1m"] == 1
    assert any("1 de 2 días" in w for w in r["warnings"])


def test_validation_messages():
    with pytest.raises(ValueError, match="superior"):
        GridConfig(lower=0.2, upper=0.1).validate()
    with pytest.raises(ValueError, match="grids"):
        GridConfig(grids=1).validate()
    with pytest.raises(ValueError, match="angosto"):
        GridConfig(lower=0.1, upper=0.1001, grids=100).levels()
    with pytest.raises(ValueError, match="No hay velas"):
        run_grid(Repo_tmp(), GridConfig(start="2019-01-01", end="2019-01-02"))


def Repo_tmp():
    import tempfile

    return Repo(tempfile.mkdtemp())


def test_geometric_levels():
    lv = GridConfig(lower=0.05, upper=0.2, grids=4, spacing="geometrica").levels()
    r = lv[1:] / lv[:-1]
    assert np.allclose(r, r[0], rtol=1e-3) and lv[0] == 0.05 and lv[-1] == 0.2


def test_future_months_and_missing_mark_days(tmp_path):
    repo = Repo(tmp_path / "d")
    bars = walk(2 * 1440, seed=5)
    put(repo, "klines_1m", bars)
    # precio de marca solo para el 1 de enero
    put(repo, "mark_1m", {k: v[:1440].copy() for k, v in bars.items()})
    cfg = GridConfig(start="2024-01-01", end="2099-12-31", lower=0.08, upper=0.12, grids=20)
    r = run_grid(repo, cfg)
    w = " ".join(r["warnings"])
    assert "2099" not in w and "Meses sin datos" in w  # solo hasta hoy (los meses vacíos de 2024 en adelante sí)
    assert "1 día(s) (02/01/2024)" in w


def test_drawdown_uses_mark_not_last_price_wicks(tmp_path):
    repo = Repo(tmp_path / "d")
    n = 600
    c = np.full(n, 0.1)
    o = c.copy()
    lo = c * 0.999
    lo[300] = 0.02  # mecha de un minuto en el último precio (el precio de marca no la tiene)
    bars = {"time": T0 + np.arange(n, dtype=np.int64) * 60_000, "open": o, "high": c * 1.001, "low": lo, "close": c,
            "volume": np.ones(n)}
    put(repo, "klines_1m", bars)
    mark = {k: v.copy() for k, v in bars.items()}
    mark["low"] = c * 0.999
    put(repo, "mark_1m", mark)
    cfg = GridConfig(start="2024-01-01", end="2024-01-01", lower=0.05, upper=0.15, grids=20, direction="long",
                     investment=1000, leverage=3, fee_maker_pct=0, fee_taker_pct=0, slippage_pct=0)
    r = run_grid(repo, cfg)
    s = r["summary"]
    assert not s["liquidated"]
    assert s["max_dd"] < 1000 and s["max_dd_pct"] < 100


def test_estimated_liquidation_matches_backtest(tmp_path):
    from backtester.engine.grid import grid_estimates

    repo = Repo(tmp_path / "d")
    n = 2000
    c = np.linspace(0.1, 0.05, n)  # caída sin rebotes
    o = np.concatenate([[0.1], c[:-1]])
    bars = {"time": T0 + np.arange(n, dtype=np.int64) * 60_000, "open": o, "high": np.maximum(o, c),
            "low": np.minimum(o, c), "close": c, "volume": np.ones(n)}
    put(repo, "klines_1m", bars)
    put(repo, "mark_1m", {k: v.copy() for k, v in bars.items()})
    for d in ("long", "neutral"):
        cfg = GridConfig(start="2024-01-01", end="2024-01-02", lower=0.09, upper=0.11, grids=10, direction=d,
                         investment=8.5, leverage=20, slippage_pct=0, fill_mode="toque",
                         fee_maker_pct=0, fee_taker_pct=0)  # la estimación (como Binance) no cuenta comisiones
        est = grid_estimates(cfg, 0.1)["liquidation"]["down"]
        r = run_grid(repo, cfg)
        assert r["summary"]["liquidated"]
        assert r["summary"]["liquidation_price"] == pytest.approx(est["price"], rel=1e-9)
    # un grid con 20x se liquida mucho más lejos que una orden normal con 20x (≈ −4,5 %)
    cfg = GridConfig(lower=0.09, upper=0.11, grids=10, direction="long", investment=8.5, leverage=20)
    assert grid_estimates(cfg, 0.1)["liquidation"]["down"]["pct"] < -6


def test_matches_binance_screen():
    """Captura de la app de Binance (grid de futuros DOGEUSDT, 05/12/2026):
    neutral, 0,04–0,05, 2 grids geométrico, 0,35 USDT, 75x, precio 0,04476 →
    155 DOGE por orden, 11,76 % por grid, liquidación estimada 0,03799 (long) y 0,05192 (short)."""
    from backtester.engine.grid import grid_estimates

    cfg = GridConfig(lower=0.04, upper=0.05, grids=2, spacing="geometrica", direction="neutral",
                     investment=0.35, leverage=75)
    e = grid_estimates(cfg, 0.04476)
    assert e["qty_per_grid"] == 155
    assert round(e["profit_pct_min"], 2) == 11.76
    assert round(e["liquidation"]["down"]["price"], 5) == 0.03799
    assert round(e["liquidation"]["up"]["price"], 5) == 0.05192
    assert round(e["liquidation"]["binance"]["down"], 5) == 0.03799
    assert round(e["liquidation"]["binance"]["up"], 5) == 0.05192
    # la cantidad exacta de Binance también se puede escribir a mano
    cfg.qty_override = 200
    assert grid_estimates(cfg, 0.04476)["qty_per_grid"] == 200


def test_matches_binance_screen_long_2x():
    """Segunda captura de Binance (07/12/2026): long, 0,04–0,06, 10 grids geométrico, 50,5 USDT, 2x,
    precio 0,04927 → 148 DOGE por orden, 4,09 % por grid, «Precio de Liq. estimado 0.00000»."""
    from backtester.engine.grid import grid_estimates

    cfg = GridConfig(lower=0.04, upper=0.06, grids=10, spacing="geometrica", direction="long",
                     investment=50.5, leverage=2)
    e = grid_estimates(cfg, 0.04927)
    assert e["qty_per_grid"] == 148
    assert e["profit_pct_min"] == 4.09
    liq = e["liquidation"]
    # Binance muestra 0: las 5 compras de abajo (740 DOGE ≈ 32 USDT) valen menos que el margen
    assert liq["initial_position"] == 0 and liq["binance"]["down"] == 0.0
    # sin posición inicial (como se usa por defecto), ni el peor caso llega a liquidar
    assert liq["down"] is None
    # con la opción «abrir posición al iniciar», la posición llega a 1480 DOGE (≈ 68,6 USDT) y sí se liquida
    cfg.open_initial = True
    liq = grid_estimates(cfg, 0.04927)["liquidation"]
    assert liq["initial_position"] == 740 and liq["binance"]["down"] == 0.0
    assert 0.012 < liq["down"]["price"] < 0.013


def test_matches_binance_screen_long_5x():
    """Tercera captura (07/12/2026): long, 0,03449–0,06, 20 grids geométrico, 50,5 USDT, 5x →
    208 DOGE por orden, 2,76 % por grid, liquidación estimada 0,02240."""
    from backtester.engine.grid import grid_estimates

    cfg = GridConfig(lower=0.03449, upper=0.06, grids=20, spacing="geometrica", direction="long",
                     investment=50.5, leverage=5)
    e = grid_estimates(cfg, 0.04927)
    assert e["qty_per_grid"] == 208
    assert e["profit_pct_min"] == 2.76
    assert e["liquidation"]["binance"]["down"] == pytest.approx(0.02240, abs=2e-5)


def test_matches_binance_short_10x_profit():
    """Cuarta comparación (07/12/2026): short, 0,04–0,06383, 30 grids geométrico, 50,5 USDT, 10x →
    Binance muestra 1,52 % por grid (la comisión se cobra sobre el precio de cada orden)."""
    from backtester.engine.grid import grid_estimates

    cfg = GridConfig(lower=0.04, upper=0.06383, grids=30, spacing="geometrica", direction="short",
                     investment=50.5, leverage=10)
    e = grid_estimates(cfg, 0.0491)
    assert e["profit_pct_min"] == 1.52
    assert e["qty_per_grid"] == 255  # Binance: 255 DOGE
    assert e["liquidation"]["binance"]["up"] == pytest.approx(0.06771, abs=2e-5)  # Binance: 0.06771


def test_no_initial_position_uses_levels_above_start(tmp_path):
    """Long sin posición inicial (como el bot real del 15-oct-2026): si el precio sube por encima del inicio y
    luego oscila allí, Binance pone compras en esos niveles y hace ciclos. Antes el programa los dejaba apagados."""
    repo = Repo(tmp_path / "d")
    n = 600
    k = np.arange(n)
    c = np.where(k < 100, 0.100, 0.106 + 0.002 * np.sin(k / 7.0))  # sube a 0,106 y oscila ±0,002
    o = np.concatenate([[0.100], c[:-1]])
    bars = {"time": T0 + k.astype(np.int64) * 60_000, "open": o, "high": np.maximum(o, c) * 1.0005,
            "low": np.minimum(o, c) * 0.9995, "close": c, "volume": np.ones(n)}
    put(repo, "klines_1m", bars)
    for direction, lo, hi in (("long", 0.095, 0.112), ("short", 0.088, 0.105)):
        if direction == "short":
            cs = 0.2 - c  # espejo: baja de 0,100 a 0,094 y oscila
            os_ = np.concatenate([[0.100], cs[:-1]])
            put(repo, "klines_1m", {**bars, "open": os_, "close": cs, "high": np.maximum(os_, cs) * 1.0005,
                                    "low": np.minimum(os_, cs) * 0.9995})
        cfg = GridConfig(start="2024-01-01", end="2024-01-02", lower=lo, upper=hi, grids=17, direction=direction,
                         investment=500, leverage=2, open_initial=False, slippage_pct=0.0)
        s = run_grid(repo, cfg)["summary"]
        assert s["cycles"] >= 10, (direction, s["cycles"])
