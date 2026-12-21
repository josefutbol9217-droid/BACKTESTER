import math

import numpy as np
import pandas as pd
import pytest

from backtester import ta
from backtester.data.datasets import DATASETS
from backtester.data.repo import Repo
from backtester.engine import signal_kernel as K
from backtester.engine.strategy import StrategyConfig, build_signals, run_strategy, trade_rows

SYM = "DOGEUSDT"
T0 = 1704067200000  # 2024-01-01 UTC


def bars_from(c, o=None, h=None, lo=None, step_ms=60_000, t0=T0):
    c = np.asarray(c, dtype=np.float64)
    o = np.concatenate([[c[0]], c[:-1]]) if o is None else np.asarray(o, dtype=np.float64)
    h = np.maximum(o, c) if h is None else np.asarray(h, dtype=np.float64)
    lo = np.minimum(o, c) if lo is None else np.asarray(lo, dtype=np.float64)
    n = c.shape[0]
    return {"time": t0 + np.arange(n, dtype=np.int64) * step_ms, "open": o, "high": h, "low": lo, "close": c,
            "volume": np.ones(n)}


def walk(n, seed, step_ms=60_000):
    rng = np.random.default_rng(seed)
    c = 0.1 * np.exp(np.cumsum(rng.normal(0, 0.002, n)) + 0.03 * np.sin(np.arange(n) / 50))
    o = np.concatenate([[0.1], c[:-1]])
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.001, n)))
    lo = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.001, n)))
    return bars_from(c, o, h, lo, step_ms)


def put(repo, kind, cols, month="2024-01"):
    repo.store.write_month("um", SYM, kind, month, cols)


def price_rule(op, value):
    return {"logic": "y", "conds": [{"left": {"kind": "price", "field": "close"}, "op": op,
                                     "right": {"kind": "num", "value": value}}]}


def simple_cfg(**kw):
    rules = {"long_entry": price_rule("mayor", 0.105), "long_exit": {"logic": "y", "conds": []},
             "short_entry": {"logic": "y", "conds": []}, "short_exit": {"logic": "y", "conds": []}}
    base = dict(start="2024-01-01", end="2024-01-01", timeframe="1m", indicators=[], rules=rules, direction="long",
                capital=1000, leverage=1, size_mode="pct", size_value=100, fee_maker_pct=0, fee_taker_pct=0,
                slippage_pct=0, close_at_end=True)
    base.update(kw)
    return StrategyConfig.from_dict(base)


# --- indicadores ------------------------------------------------------------------------------------
def pine_rma(x, n):
    out = np.full(len(x), np.nan)
    vals = []
    for i, v in enumerate(x):
        if np.isnan(v):
            continue
        if np.isnan(out[i - 1]) if i else True:
            vals.append(v)
            if len(vals) == n:
                out[i] = np.mean(vals)
        else:
            out[i] = (out[i - 1] * (n - 1) + v) / n
    return out


def test_indicators_match_pine_formulas():
    b = walk(600, 1)
    c = pd.Series(b["close"])
    assert np.allclose(ta.sma(b["close"], 20), c.rolling(20).mean(), equal_nan=True)
    basis, up, dn = ta.bb(b["close"], 20, 2)
    assert np.allclose(up, c.rolling(20).mean() + 2 * c.rolling(20).std(ddof=0), equal_nan=True)
    # RSI con suavizado de Wilder
    ch = np.r_[np.nan, np.diff(b["close"])]
    g = pine_rma(np.where(np.isnan(ch), np.nan, np.maximum(ch, 0)), 14)
    l_ = pine_rma(np.where(np.isnan(ch), np.nan, np.maximum(-ch, 0)), 14)
    assert np.allclose(ta.rsi(b["close"], 14), 100 - 100 / (1 + g / l_), equal_nan=True)
    # ATR = RMA del true range (la primera vela usa máximo − mínimo)
    pc = np.r_[np.nan, b["close"][:-1]]
    tr = np.nanmax(np.vstack([b["high"] - b["low"], np.abs(b["high"] - pc), np.abs(b["low"] - pc)]), axis=0)
    assert np.allclose(ta.atr(b, 14), pine_rma(tr, 14), equal_nan=True)
    # EMA con semilla SMA, MACD a partir de ella
    e12 = ta.ema(b["close"], 12)
    assert np.isnan(e12[10]) and math.isclose(e12[11], b["close"][:12].mean())
    m, s, h = ta.macd(b["close"])
    assert np.allclose(h, m - s, equal_nan=True) and np.isnan(m[24]) and not np.isnan(m[25])
    # estocástico
    k, d = ta.stoch(b, 14, 1, 3)
    hh = pd.Series(b["high"]).rolling(14).max()
    ll = pd.Series(b["low"]).rolling(14).min()
    assert np.allclose(k, 100 * (c - ll) / (hh - ll), equal_nan=True)
    assert np.allclose(d, pd.Series(k).rolling(3).mean(), equal_nan=True)
    # VWAP se reinicia cada día
    v = ta.vwap({**b, "time": T0 + np.arange(600, dtype=np.int64) * 3_600_000})
    assert math.isclose(v[24], ta.source(b, "hlc3")[24])
    # ADX entre 0 y 100
    plus, minus, adx = ta.adx(b)
    ok = ~np.isnan(adx)
    assert ok.sum() > 500 and np.all((adx[ok] >= 0) & (adx[ok] <= 100))


def test_crossover_and_rules():
    a = np.array([1.0, 2, 3, 2, 1])
    b = np.full(5, 2.0)
    assert ta.crossover(a, b).tolist() == [False, False, True, False, False]
    assert ta.crossunder(a, b).tolist() == [False, False, False, False, True]
    bars = bars_from([0.1, 0.2, 0.3, 0.2, 0.1])
    cfg = simple_cfg(rules={
        "long_entry": {"logic": "o", "conds": [
            {"left": {"kind": "price", "field": "close"}, "op": "entre", "right": {"kind": "num", "value": 0.25},
             "right2": {"kind": "num", "value": 0.35}},
            {"left": {"kind": "price", "field": "close"}, "op": "menor", "right": {"kind": "num", "value": 0.15}}]},
        "long_exit": {"logic": "y", "conds": [
            {"left": {"kind": "price", "field": "close"}, "op": "mayor", "right": {"kind": "num", "value": 0.15}},
            {"left": {"kind": "price", "field": "close"}, "op": "cruza_abajo", "right": {"kind": "price", "field": "open"}}]}})
    sig = build_signals(cfg, bars)
    assert ((sig & 1) != 0).tolist() == [True, False, True, False, True]
    assert ((sig & 2) != 0).tolist() == [False, False, False, True, False]


def test_validation():
    with pytest.raises(ValueError, match="ninguna regla de entrada"):
        StrategyConfig.from_dict({"rules": {}})
    with pytest.raises(ValueError, match="ya no existe"):
        StrategyConfig.from_dict({"indicators": [], "rules": {"long_entry": {"logic": "y", "conds": [
            {"left": {"kind": "ind", "ind": "i9"}, "op": "mayor", "right": {"kind": "num", "value": 1}}]}}})
    with pytest.raises(ValueError, match="hasta 5"):
        StrategyConfig.from_dict({"indicators": [{"type": "ema"}] * 6})
    cfg = StrategyConfig.from_dict({"indicators": [{"id": "x", "type": "rsi"}], "rules": {"short_entry": {"logic": "y", "conds": [
        {"left": {"kind": "ind", "ind": "x"}, "op": "mayor", "right": {"kind": "num", "value": "70"}}]}}})
    assert cfg.indicators[0]["params"] == {"length": 14, "source": "close", "ma_type": "sma", "ma_length": 14, "bb_mult": 2.0}
    assert cfg.rules["short_entry"]["conds"][0]["left"]["line"] == "valor"


# --- ejecución --------------------------------------------------------------------------------------
def test_signal_at_close_executes_at_next_open():
    c = np.full(30, 0.1)
    c[10:] = 0.11
    o = np.concatenate([[0.1], c[:-1]])
    o[11] = 0.111  # apertura distinta del cierre anterior
    bars = bars_from(c, o)
    cfg = simple_cfg(slippage_pct=0.1, fee_taker_pct=0.05)
    r = run_strategy(None, cfg, bars=bars)
    t = list(trade_rows(r["_trades"]))
    assert len(t) == 1
    assert t[0]["entry_time"] * 1000 == T0 + 11 * 60_000
    assert math.isclose(t[0]["entry_price"], 0.111 * 1.001)
    # el margen más la comisión de apertura caben en el saldo
    assert t[0]["qty"] == math.floor(1000 / 1.0005 / (0.111 * 1.001))
    assert t[0]["reason"] == "fin de la prueba"


def test_no_lookahead():
    bars = walk(4000, 7)
    cfg = simple_cfg(
        indicators=[{"id": "a", "type": "ema", "params": {"length": 9}}, {"id": "b", "type": "sma", "params": {"length": 30}},
                    {"id": "r", "type": "rsi"}],
        rules={"long_entry": {"logic": "y", "conds": [{"left": {"kind": "ind", "ind": "a"}, "op": "cruza_arriba", "right": {"kind": "ind", "ind": "b"}}]},
               "long_exit": {"logic": "o", "conds": [{"left": {"kind": "ind", "ind": "r"}, "op": "mayor", "right": {"kind": "num", "value": 70}}]},
               "short_entry": {"logic": "y", "conds": [{"left": {"kind": "ind", "ind": "a"}, "op": "cruza_abajo", "right": {"kind": "ind", "ind": "b"}}]},
               "short_exit": {"logic": "y", "conds": []}},
        direction="ambos", end="2024-01-03", sl_mode="atr", sl_value=2, tp_mode="pct", tp_value=1.5, trail_mode="pct",
        trail_value=1, fee_taker_pct=0.05, slippage_pct=0.02, leverage=3)
    r1 = run_strategy(None, cfg, bars=bars)
    m = 2500
    changed = {k: v.copy() for k, v in bars.items()}
    rng = np.random.default_rng(99)
    f = np.exp(np.cumsum(rng.normal(0, 0.01, 4000 - m)))
    for k in ("open", "high", "low", "close"):
        changed[k][m:] *= f
    r2 = run_strategy(None, cfg, bars=changed)
    cut = (T0 + m * 60_000) // 1000
    a = [x for x in trade_rows(r1["_trades"]) if x["exit_time"] < cut]
    b = [x for x in trade_rows(r2["_trades"]) if x["exit_time"] < cut]
    assert len(a) > 20 and a == b


def _sl_tp_case(tmp_path, with_1s):
    repo = Repo(tmp_path / "d")
    c = np.full(20, 0.11)
    c[:11] = 0.1
    c[10] = 0.11
    o = np.concatenate([[0.1], c[:-1]])
    h = np.maximum(o, c)
    lo = np.minimum(o, c)
    h[12], lo[12] = 0.115, 0.105  # la vela 12 toca el SL y el TP
    put(repo, "klines_1m", bars_from(c, o, h, lo))
    if with_1s:
        # dentro de esa vela, el precio sube primero hasta 0,115 y después baja a 0,105
        p = np.concatenate([np.linspace(0.11, 0.115, 30), np.linspace(0.115, 0.105, 30)])
        s1 = bars_from(p, step_ms=1000, t0=T0 + 12 * 60_000)
        put(repo, "trades_1s", s1)
        repo.index.set_days(DATASETS["trades_1s"].key(SYM), ["2024-01-01"], "ok", "prueba")
    cfg = simple_cfg(sl_mode="pct", sl_value=1, tp_mode="pct", tp_value=2, tp_fill="toque")
    return run_strategy(repo, cfg)


def test_sl_and_tp_same_bar_without_1s_assumes_sl(tmp_path):
    r = _sl_tp_case(tmp_path, False)
    t = list(trade_rows(r["_trades"]))[0]
    assert t["reason"] == "stop loss" and t["flagged"] and math.isclose(t["exit_price"], 0.11 * 0.99)
    assert r["summary"]["ambiguous_exits"] == 1


def test_sl_and_tp_same_bar_resolved_with_1s(tmp_path):
    r = _sl_tp_case(tmp_path, True)
    t = list(trade_rows(r["_trades"]))[0]
    assert t["reason"] == "take profit" and not t["flagged"] and math.isclose(t["exit_price"], 0.11 * 1.02)
    assert r["summary"]["ambiguous_exits"] == 0


def test_gap_through_stop_fills_at_open():
    c = np.full(20, 0.11)
    c[:10] = 0.1
    o = np.concatenate([[0.1], c[:-1]])
    o[14], c[14:] = 0.1, 0.1  # salto hacia abajo en la apertura de la vela 14
    bars = bars_from(c, o)
    r = run_strategy(None, simple_cfg(sl_mode="pct", sl_value=5), bars=bars)
    t = list(trade_rows(r["_trades"]))[0]
    assert t["reason"] == "stop loss" and t["exit_price"] == 0.1 and t["exit_time"] * 1000 == T0 + 14 * 60_000


def test_trailing_stop_follows_price():
    c = np.concatenate([np.full(10, 0.1), [0.11], np.linspace(0.11, 0.12, 10), np.linspace(0.12, 0.10, 20)])
    bars = bars_from(c)
    r = run_strategy(None, simple_cfg(trail_mode="puntos", trail_value=0.005), bars=bars)
    t = list(trade_rows(r["_trades"]))[0]
    assert t["reason"] == "trailing stop" and math.isclose(t["exit_price"], 0.115)
    assert math.isclose(t["runup"], t["qty"] * (0.12 - 0.11))


def test_break_even_stop_after_reaching_profit():
    """Al ganar 5 % el stop pasa a la entrada + comisiones; si el precio vuelve, sale en break-even."""
    c = np.concatenate([np.full(10, 0.1), [0.11], np.linspace(0.11, 0.1166, 6), np.linspace(0.1166, 0.09, 20)])
    bars = bars_from(c)
    r = run_strategy(None, simple_cfg(be_mode="pct", be_value=5, fee_taker_pct=0.05), bars=bars)
    t = list(trade_rows(r["_trades"]))[0]
    assert t["reason"] == "break-even"
    assert math.isclose(t["exit_price"], t["entry_price"] * 1.001, rel_tol=1e-9)
    assert abs(t["pnl"]) < 0.01 * t["qty"] * t["entry_price"] / 100
    # sin llegar al 5 % no se activa: termina con la salida normal (fin de la prueba, en pérdida)
    c2 = np.concatenate([np.full(10, 0.1), [0.11], np.linspace(0.11, 0.114, 6), np.linspace(0.114, 0.09, 20)])
    t2 = list(trade_rows(run_strategy(None, simple_cfg(be_mode="pct", be_value=5), bars=bars_from(c2))["_trades"]))[0]
    assert t2["reason"] != "break-even" and t2["pnl"] < 0
    # con un SL más ajustado que el break-even, se queda el SL
    t3 = list(trade_rows(run_strategy(None, simple_cfg(be_mode="pct", be_value=1, trail_mode="pct", trail_value=1),
                                      bars=bars)["_trades"]))[0]
    assert t3["reason"] == "trailing stop"


def test_rebuys_average_price_and_exit_on_average():
    """Recompras: con la posición abierta y la regla de recompra cumplida (y 2 % de distancia) se suma margen
    (×2 cada vez); el precio de entrada pasa a ser el promedio y la salida se compara con él."""
    c = np.concatenate([np.full(10, 0.11), [0.12], [0.115, 0.11, 0.105, 0.10, 0.095, 0.09, 0.085], np.full(5, 0.10),
                        [0.11] * 5])
    bars = bars_from(c)
    rules = {"long_entry": price_rule("mayor", 0.115), "long_exit": price_rule("cruza_arriba", 0.1035),
             "long_add": price_rule("menor", 0.1125), "short_entry": {"logic": "y", "conds": []},
             "short_exit": {"logic": "y", "conds": []}}
    cfg = simple_cfg(rules=rules, size_value=10, dca_max=3, dca_size_pct=100, dca_mult=2, dca_min_dist_pct=2,
                     close_at_end=True)
    r = run_strategy(None, cfg, bars=bars)
    t = list(trade_rows(r["_trades"]))
    assert len(t) == 1
    t = t[0]
    # entrada a 0.12; recompras en las aperturas 0.11, 0.105 y 0.10 (máximo 3)
    assert t["adds"] == 3
    assert t["first_entry_price"] == pytest.approx(0.12)
    m0 = math.floor(100 / 0.12) * 0.12  # margen real de la entrada: base de las recompras
    qs = [math.floor(100 / 0.12), math.floor(m0 / 0.11), math.floor(2 * m0 / 0.105), math.floor(4 * m0 / 0.10)]
    avg = sum(q * p for q, p in zip(qs, (0.12, 0.11, 0.105, 0.10))) / sum(qs)
    assert t["qty"] == sum(qs)
    assert t["entry_price"] == pytest.approx(avg)
    assert t["exit_price"] == pytest.approx(0.11) and t["pnl"] > 0
    s = r["summary"]
    assert s["rebuys"] == 3 and s["trades_with_rebuys"] == 1 and s["max_rebuys"] == 3
    assert s["max_margin"] == pytest.approx(sum(q * p for q, p in zip(qs, (0.12, 0.11, 0.105, 0.10))))
    # sin recompras la misma operación pierde
    t0 = list(trade_rows(run_strategy(None, simple_cfg(rules=rules, size_value=10), bars=bars)["_trades"]))[0]
    assert t0["adds"] == 0 and t0["pnl"] < 0


def test_rebuy_needs_free_margin_and_moves_stop_loss():
    c = np.concatenate([np.full(10, 0.11), [0.12], np.linspace(0.115, 0.104, 6), np.full(3, 0.104)])
    rules = {"long_entry": price_rule("mayor", 0.115), "long_exit": {"logic": "y", "conds": []},
             "long_add": price_rule("menor", 0.11), "short_entry": {"logic": "y", "conds": []},
             "short_exit": {"logic": "y", "conds": []}}
    # 100 % del capital en la entrada: no queda margen para recomprar (se intenta una sola vez)
    r = run_strategy(None, simple_cfg(rules=rules, dca_max=2), bars=bars_from(c))
    assert list(trade_rows(r["_trades"]))[0]["adds"] == 0 and r["summary"]["rebuys_skipped"] == 1
    # 50 % + recompra del 100 % con el precio más abajo: no alcanza todo, se recompra con lo que queda
    r = run_strategy(None, simple_cfg(rules=rules, size_value=50, dca_max=1), bars=bars_from(c))
    t = list(trade_rows(r["_trades"]))[0]
    assert t["adds"] == 1 and r["summary"]["rebuys_reduced"] == 1
    assert 950 < t["margin"] <= 1000
    # SL 10 % desde 0.12 = 0.108: sin recompra salta; con recompra a 0.1084 el SL pasa a ≈0.1025 y no salta
    base = dict(rules=rules, size_value=30, sl_mode="pct", sl_value=10)
    t_no = list(trade_rows(run_strategy(None, simple_cfg(**base), bars=bars_from(c))["_trades"]))[0]
    assert t_no["reason"] == "stop loss"
    t = list(trade_rows(run_strategy(None, simple_cfg(**base, dca_max=1), bars=bars_from(c))["_trades"]))[0]
    assert t["adds"] == 1 and t["reason"] != "stop loss"


def test_rebuy_table_usdt_and_distance_from_first_entry():
    """Tabla de recompras: margen fijo en USDT por fila y distancia desde la entrada inicial; sin regla de
    recompra, se recompra solo por distancia."""
    c = np.concatenate([np.full(10, 0.11), [0.12], [0.118, 0.115, 0.113, 0.11, 0.106, 0.103, 0.10], np.full(5, 0.10),
                        [0.115] * 5])
    rules = {"long_entry": price_rule("mayor", 0.119), "long_exit": price_rule("cruza_arriba", 0.112),
             "short_entry": {"logic": "y", "conds": []}, "short_exit": {"logic": "y", "conds": []}}
    steps = [{"margin": 20, "dist_pct": 4}, {"margin": 40, "dist_pct": 10}, {"margin": 80, "dist_pct": 30}]
    cfg = simple_cfg(rules=rules, size_mode="usdt", size_value=10, dca_steps=steps, dca_order="cierre")
    t = list(trade_rows(run_strategy(None, cfg, bars=bars_from(c))["_trades"]))[0]
    # entrada a 0.12 (apertura tras el cierre 0.12 > 0.119)
    # recompra 1 (−4 % = 0.1152): cierre 0.115 → compra en la apertura siguiente a 0.115
    # recompra 2 (−10 % = 0.108): cierre 0.106 → compra a 0.106 · la 3 (−30 %) nunca llega
    qs = [math.floor(10 / 0.12), math.floor(20 / 0.115), math.floor(40 / 0.106)]
    assert t["adds"] == 2 and t["qty"] == sum(qs)
    assert t["entry_price"] == pytest.approx((qs[0] * 0.12 + qs[1] * 0.115 + qs[2] * 0.106) / sum(qs))
    assert t["first_entry_price"] == pytest.approx(0.12)
    with pytest.raises(ValueError, match="mayor que la de la recompra anterior"):
        simple_cfg(rules=rules, dca_steps=[{"margin": 10, "dist_pct": 5}, {"margin": 10, "dist_pct": 3}])


def test_rebuy_limit_orders_fill_inside_the_bar_and_pct_of_capital():
    """Recompras como órdenes límite: se llenan dentro de la vela a su precio exacto (comisión maker), aunque
    la vela cierre por encima; con margen en % del capital al abrir."""
    c = np.concatenate([np.full(10, 0.11), [0.12], [0.119, 0.118, 0.118, 0.118], np.full(5, 0.118)])
    lo = np.minimum(np.concatenate([[c[0]], c[:-1]]), c)
    lo[12] = 0.113  # mecha: −5,8 % desde 0.12, cierra en 0.118
    rules = {"long_entry": price_rule("mayor", 0.119), "long_exit": {"logic": "y", "conds": []},
             "short_entry": {"logic": "y", "conds": []}, "short_exit": {"logic": "y", "conds": []}}
    steps = [{"margin": 20, "dist_pct": 4}, {"margin": 30, "dist_pct": 10}]
    cfg = simple_cfg(rules=rules, size_mode="pct", size_value=10, dca_steps=steps, dca_margin_mode="pct",
                     fee_maker_pct=0.02, fee_taker_pct=0.05)
    r = run_strategy(None, cfg, bars=bars_from(c, lo=lo))
    t = list(trade_rows(r["_trades"]))[0]
    q0 = math.floor(100 / 0.12)
    q1 = math.floor(200 / 0.1152)  # 20 % de 1000 USDT, a 0.12 × 0.96 = 0.1152 (sin deslizamiento)
    assert t["adds"] == 1 and t["qty"] == q0 + q1
    assert t["entry_price"] == pytest.approx((q0 * 0.12 + q1 * 0.1152) / (q0 + q1))
    assert r["summary"]["dca_cover_pct"] > 50
    # al cierre (modo anterior) la mecha no alcanza: el cierre nunca baja de 0.1152
    t2 = list(trade_rows(run_strategy(None, simple_cfg(**{**cfg.__dict__, "dca_order": "cierre"}),
                                      bars=bars_from(c, lo=lo))["_trades"]))[0]
    assert t2["adds"] == 0


def test_rebuy_limit_before_stop_and_warning():
    """La recompra límite llega antes que el stop: el stop se recalcula desde el promedio. Y un stop más
    cerca que la primera recompra avisa."""
    c = np.concatenate([np.full(10, 0.11), [0.12], [0.114, 0.112, 0.1], np.full(3, 0.1)])
    rules = {"long_entry": price_rule("mayor", 0.119), "long_exit": {"logic": "y", "conds": []},
             "short_entry": {"logic": "y", "conds": []}, "short_exit": {"logic": "y", "conds": []}}
    cfg = simple_cfg(rules=rules, size_mode="usdt", size_value=100, dca_steps=[{"margin": 100, "dist_pct": 5}],
                     sl_mode="pct", sl_value=10)
    r = run_strategy(None, cfg, bars=bars_from(c))
    t = list(trade_rows(r["_trades"]))[0]
    assert t["adds"] == 1 and t["reason"] == "stop loss"
    assert t["exit_price"] == pytest.approx(t["entry_price"] * 0.9, rel=1e-6)
    cfg2 = simple_cfg(rules=rules, size_mode="usdt", size_value=100, dca_steps=[{"margin": 100, "dist_pct": 5}],
                      sl_mode="pct", sl_value=4)
    r2 = run_strategy(None, cfg2, bars=bars_from(c))
    assert list(trade_rows(r2["_trades"]))[0]["adds"] == 0
    assert any("antes que la primera recompra" in w for w in r2["warnings"])


def test_liquidation_isolated_with_mark(tmp_path):
    repo = Repo(tmp_path / "d")
    c = np.concatenate([np.full(10, 0.1), [0.11], np.full(5, 0.11), np.linspace(0.11, 0.09, 40)])
    bars = bars_from(c)
    put(repo, "klines_1m", bars)
    put(repo, "mark_1m", {k: v.copy() for k, v in bars.items()})
    cfg = simple_cfg(leverage=20, size_mode="usdt", size_value=100, fee_taker_pct=0.05, mmr_pct=0.65)
    r = run_strategy(repo, cfg)
    t = list(trade_rows(r["_trades"]))
    assert len(t) == 1 and t[0]["reason"] == "liquidación"
    q = t[0]["qty"]
    margin = q * 0.11 / 20
    assert math.isclose(t[0]["exit_price"], (q * 0.11 - margin) / (q * (1 - 0.0065)))
    assert math.isclose(t[0]["pnl"], -margin - q * 0.11 * 0.0005)
    assert math.isclose(r["summary"]["final"], 1000 + t[0]["pnl"])
    assert r["summary"]["liquidations"] == 1 and not any("marca" in w for w in r["warnings"])


def test_stop_beyond_liquidation_liquidates_and_never_loses_more_than_margin():
    """Un stop más lejos que la liquidación (SL 20 % con ×5): la posición se liquida antes, y con todo el
    capital en juego el saldo nunca queda negativo."""
    c = np.concatenate([np.full(10, 0.1), [0.11], np.full(3, 0.11), [0.08], np.full(5, 0.08)])
    cfg = simple_cfg(leverage=5, sl_mode="pct", sl_value=20, fee_taker_pct=0.05, mmr_pct=0.65)
    r = run_strategy(None, cfg, bars=bars_from(c))
    t = list(trade_rows(r["_trades"]))
    assert t[0]["reason"] == "liquidación"
    assert t[0]["exit_price"] > 0.11 * 0.8  # se liquida antes de llegar al stop (0.088)
    assert r["summary"]["final"] >= 0
    assert any("más lejos que la liquidación" in w for w in r["warnings"])


def test_funding_long_pays_short_receives(tmp_path):
    repo = Repo(tmp_path / "d")
    c = np.full(1440, 0.1)
    c[10:] = 0.11
    put(repo, "klines_1m", bars_from(c))
    put(repo, "funding", {"time": np.array([T0 + 8 * 3600_000, T0 + 16 * 3600_000], dtype=np.int64),
                          "rate": np.array([0.0001, 0.0001])})
    r = run_strategy(repo, simple_cfg())
    t = list(trade_rows(r["_trades"]))[0]
    assert math.isclose(t["funding"], -2 * t["qty"] * 0.11 * 0.0001)
    assert math.isclose(r["summary"]["funding"], t["funding"])
    r2 = run_strategy(repo, simple_cfg(funding=False))
    assert r2["summary"]["funding"] == 0
    short = simple_cfg(direction="short", rules={"short_entry": price_rule("mayor", 0.105)})
    t3 = list(trade_rows(run_strategy(repo, short)["_trades"]))[0]
    assert t3["side"] == "short" and math.isclose(t3["funding"], 2 * t3["qty"] * 0.11 * 0.0001)


def test_reverse_and_direction_filter():
    c = np.concatenate([np.full(10, 0.1), np.full(10, 0.11), np.full(10, 0.09), np.full(10, 0.1)])
    bars = bars_from(c)
    rules = {"long_entry": price_rule("mayor", 0.105), "short_entry": price_rule("menor", 0.095)}
    r = run_strategy(None, simple_cfg(direction="ambos", rules=rules), bars=bars)
    t = list(trade_rows(r["_trades"]))
    assert [x["side"] for x in t] == ["long", "short"]
    assert t[0]["reason"] == "señal contraria" and t[0]["exit_time"] == t[1]["entry_time"]
    r = run_strategy(None, simple_cfg(direction="long", rules=rules), bars=bars)
    assert [x["side"] for x in trade_rows(r["_trades"])] == ["long"]


def test_metrics_are_consistent():
    bars = walk(20000, 11, step_ms=300_000)
    cfg = simple_cfg(
        timeframe="5m", start="2024-01-01", end="2024-03-01", direction="ambos",
        indicators=[{"id": "r", "type": "rsi", "params": {"length": 14}}],
        rules={"long_entry": {"logic": "y", "conds": [{"left": {"kind": "ind", "ind": "r"}, "op": "cruza_arriba", "right": {"kind": "num", "value": 30}}]},
               "short_entry": {"logic": "y", "conds": [{"left": {"kind": "ind", "ind": "r"}, "op": "cruza_abajo", "right": {"kind": "num", "value": 70}}]}},
        sl_mode="pct", sl_value=2, tp_mode="pct", tp_value=3, fee_taker_pct=0.05, fee_maker_pct=0.02, slippage_pct=0.02, leverage=2)
    r = run_strategy(None, cfg, bars=bars)
    s = r["summary"]
    pnl = r["_trades"][:, K.T_PNL]
    assert s["all"]["trades"] == pnl.shape[0] > 30
    assert math.isclose(s["final"] - s["initial"], pnl.sum(), rel_tol=1e-9, abs_tol=1e-9)
    assert math.isclose(s["all"]["profit_factor"], pnl[pnl > 0].sum() / -pnl[pnl <= 0].sum())
    assert s["long"]["trades"] + s["short"]["trades"] == s["all"]["trades"]
    assert math.isclose(s["long"]["net"] + s["short"]["net"], s["all"]["net"])
    assert 0 <= s["max_dd_pct"] <= 100 and s["max_dd"] >= 0
    assert math.isclose(s["buy_hold_pct"], (bars["close"][-1] / bars["open"][0] - 1) * 100) or s["end_time"] * 1000 < bars["time"][-1]
    assert len(r["equity"]["time"]) == len(r["equity"]["equity"]) <= 5001
    assert sum(s["exit_reasons"].values()) == s["all"]["trades"]


def test_wma_vwma_and_rsi_smoothing_match_pine():
    from backtester.engine.strategy import align_htf, compute_indicator

    rng = np.random.default_rng(3)
    x = rng.normal(100, 5, 300)
    v = rng.uniform(1, 10, 300)
    n = 10
    w = np.arange(1, n + 1, dtype=float)
    ref_wma = pd.Series(x).rolling(n).apply(lambda a: (a * w).sum() / w.sum(), raw=True).to_numpy()
    np.testing.assert_allclose(ta.wma(x, n), ref_wma, equal_nan=True)
    ref_vwma = (pd.Series(x * v).rolling(n).mean() / pd.Series(v).rolling(n).mean()).to_numpy()
    np.testing.assert_allclose(ta.vwma(x, v, n), ref_vwma, equal_nan=True)

    b = walk(600, 5)
    base = {"length": 14, "source": "close", "ma_length": 20, "bb_mult": 2.5}
    r = ta.rsi(b["close"], 14)
    for mt, fn in (("sma", lambda a: ta.sma(a, 20)), ("ema", lambda a: ta.ema(a, 20)),
                   ("smma", lambda a: ta.rma(a, 20)), ("wma", lambda a: ta.wma(a, 20))):
        out = compute_indicator({"type": "rsi", "params": {**base, "ma_type": mt}}, b)
        np.testing.assert_allclose(out["valor"], r, equal_nan=True)
        np.testing.assert_allclose(out["media"], fn(r), equal_nan=True)
        assert np.isnan(out["bb_superior"]).all()
    out = compute_indicator({"type": "rsi", "params": {**base, "ma_type": "sma_bb"}}, b)
    dev = 2.5 * pd.Series(r).rolling(20).std(ddof=0).to_numpy()
    np.testing.assert_allclose(out["bb_superior"], ta.sma(r, 20) + dev, rtol=1e-9, equal_nan=True)
    np.testing.assert_allclose(out["bb_inferior"], ta.sma(r, 20) - dev, rtol=1e-9, equal_nan=True)

    # alineación sin mirar el futuro: la vela de 1 h que abre a las 00:00 se ve desde la vela de 5 m que cierra a la 01:00
    t5 = np.arange(36, dtype=np.int64) * 300_000
    th = np.arange(3, dtype=np.int64) * 3_600_000
    a = align_htf(t5, 300_000, th, 3_600_000, np.array([1.0, 2.0, 3.0]))
    assert np.isnan(a[:11]).all() and a[11] == 1.0 and a[22] == 1.0 and a[23] == 2.0 and a[35] == 3.0


def test_worst_adverse_move_and_safe_leverage(tmp_path):
    """La peor caída en contra (desde la entrada) y el apalancamiento máximo que la habría aguantado."""
    from backtester.engine.strategy import _build_result  # noqa: F401  (se prueba a través de run_strategy)

    repo = Repo(tmp_path)
    n = 200
    c = np.full(n, 0.10)
    c[50:] = 0.12  # entrada (cierre > 0.11) en la apertura de la vela 51 a 0.12
    lo = np.minimum(np.r_[c[0], c[:-1]], c)
    lo[80] = 0.09  # mecha: 25 % en contra
    c[120:] = 0.105  # salida (cierre < 0.11)
    b = bars_from(c, lo=lo)
    put(repo, "klines_1m", b)
    cfg = StrategyConfig.from_dict({"timeframe": "1m", "start": "2024-01-01", "end": "2024-01-01", "indicators": [],
                                    "direction": "long", "capital": 100, "size_mode": "pct", "size_value": 100,
                                    "use_1s": False, "funding": False,
                                    "rules": {"long_entry": price_rule("mayor", 0.11), "long_exit": price_rule("menor", 0.11),
                                              "short_entry": {"logic": "y", "conds": []}, "short_exit": {"logic": "y", "conds": []}}})
    res = run_strategy(repo, cfg, lambda *a: None, lambda: False)
    s = res["summary"]
    assert s["worst_adverse_trade"] == 1
    assert s["worst_adverse_pct"] == pytest.approx(25.0, rel=0.01)
    assert s["safe_leverage"] == 3  # 1 / (0.25 + 0.0065 + 0.001) ≈ 3.9 → ×3
