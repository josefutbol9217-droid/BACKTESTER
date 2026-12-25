import numpy as np
import pytest

from backtester import ta
from backtester.engine.strategy import StrategyConfig, align_htf, compute_indicator, compute_indicators


def _series():
    """Caída fuerte (mínimo A), rebote, caída lenta a un mínimo B más bajo (RSI más alto), subida fuerte; y al revés."""
    seg = [np.full(80, 1.0) + 0.002 * np.sin(np.arange(80)),
           np.linspace(1.0, 0.80, 10),     # caída rápida: RSI muy bajo (A)
           np.linspace(0.80, 0.90, 12),    # rebote
           np.linspace(0.90, 0.78, 30),    # caída lenta a un mínimo más bajo: RSI no tan bajo (B)
           np.linspace(0.78, 1.10, 25),    # subida: el RSI cruza su media hacia arriba
           np.linspace(1.10, 1.30, 10),    # máximo A (RSI muy alto)
           np.linspace(1.30, 1.20, 12),
           np.linspace(1.20, 1.33, 30),    # máximo más alto con subida lenta: RSI más bajo (B)
           np.linspace(1.33, 0.95, 25)]    # caída: cruza la media hacia abajo
    c = np.concatenate(seg)
    return c, c * 1.001, c * 0.999


def _run(c, h, lo, ma=20):
    r = ta.rsi(c, 7)
    m = ta.ema(r, ma)
    return ta.rsi_divergences(h, lo, r, m, pivot=3, max_range=60, wait=40)


def test_detects_bullish_then_bearish_and_trend():
    c, h, lo = _series()
    trend, d_up, d_dn, ev = _run(c, h, lo)
    kinds = [int(e[0]) for e in ev]
    assert 1 in kinds and -1 in kinds and 2 in kinds and -2 in kinds
    up = next(e for e in ev if e[0] == 1)
    assert lo[up[2]] < lo[up[1]]  # precio: mínimo más bajo
    assert d_up[up[3]] == 1 and up[3] == up[2] + 3  # se conoce 3 velas después del pico
    t_up = next(e for e in ev if e[0] == 2)[2]
    t_dn = next(e for e in ev if e[0] == -2)[2]
    assert t_up < t_dn
    assert trend[t_up] == 1 and trend[t_up - 1] == 0 and trend[t_dn] == -1 and trend[-1] == -1


def test_no_lookahead():
    c, h, lo = _series()
    full = _run(c, h, lo)
    for cut in (110, 150, 200, 230):
        part = _run(c[:cut], h[:cut], lo[:cut])
        for a, b in zip(full[:3], part[:3]):
            np.testing.assert_array_equal(a[:cut], b)


def test_indicator_lines_and_strategy_on_higher_timeframe():
    c, h, lo = _series()
    n = c.shape[0]
    t = 1_700_000_000_000 // 3_600_000 * 3_600_000 + np.arange(n, dtype=np.int64) * 3_600_000
    hb = {"time": t, "open": c, "high": h, "low": lo, "close": c, "volume": np.ones(n)}
    ind = {"id": "d", "type": "divergencia", "params": {"length": 7, "source": "close", "ma_length": 20, "pivot": 3,
                                                       "max_range": 60, "wait": 40}}
    lines = compute_indicator(ind, hb)
    assert set(lines) >= {"valor", "media", "tendencia", "div_alcista", "div_bajista"}
    # estrategia de 15m con la tendencia de 1h: cada vela ve la última vela de 1h ya cerrada
    k = np.arange(n * 4, dtype=np.int64)
    bars = {"time": t[0] + k * 900_000, "open": np.repeat(c, 4), "high": np.repeat(h, 4), "low": np.repeat(lo, 4),
            "close": np.repeat(c, 4), "volume": np.ones(n * 4)}
    rule = {"logic": "y", "conds": [{"left": {"kind": "ind", "ind": "d", "line": "tendencia"}, "op": "mayor",
                                     "right": {"kind": "num", "value": 0}}]}
    cfg = StrategyConfig.from_dict({"timeframe": "15m", "direction": "long", "indicators": [{**ind, "tf": "1h"}],
                                    "rules": {"long_entry": rule}})
    inds = compute_indicators(cfg, bars, {"1h": hb})
    want = align_htf(bars["time"], 900_000, t, 3_600_000, lines["tendencia"])
    np.testing.assert_array_equal(inds["d"]["tendencia"], want)
    assert np.isnan(want[:3]).all() and want[3] == lines["tendencia"][0]  # la 1.ª hora se conoce al cerrar
    with pytest.raises(ValueError, match="mayor"):
        StrategyConfig.from_dict({"timeframe": "4h", "indicators": [{**ind, "tf": "1h"}], "rules": {"long_entry": rule}})
    same = StrategyConfig.from_dict({"timeframe": "1h", "indicators": [{**ind, "tf": "1h"}], "rules": {"long_entry": rule}})
    assert "tf" not in same.indicators[0]


def test_exit_modes_end_the_trend():
    c, h, lo = _series()
    _, _, _, ev = _run(c, h, lo)
    k = next(e for e in ev if e[0] == 2)[2] + 4
    c = np.concatenate([c[:k], np.linspace(c[k - 1], 0.60, 30)])  # tras la tendencia alcista, cae por debajo del mínimo B
    h, lo = c * 1.001, c * 0.999
    r = ta.rsi(c, 7)
    m = ta.ema(r, 20)
    base, _, _, ev0 = ta.rsi_divergences(h, lo, r, m, pivot=3, max_range=60, wait=40)
    t_up = next(e for e in ev0 if e[0] == 2)[2]
    assert base[-1] == 1  # sin salida rápida sigue alcista
    inval = lo[next(e for e in ev0 if e[0] == 1)[2]]
    tp, _, _, evp = ta.rsi_divergences(h, lo, r, m, pivot=3, max_range=60, wait=40, exit_mode=3, close=c)
    end = next(e for e in evp if e[0] == 3)[2]
    assert end > t_up and c[end] < inval and c[end - 1] >= inval and tp[end] == 0 and tp[end - 1] == 1 and tp[-1] == 0
    tc, _, _, evc = ta.rsi_divergences(h, lo, r, m, pivot=3, max_range=60, wait=40, exit_mode=1)
    fin = next(e for e in evc if e[0] == 3)[2]
    assert r[fin] < m[fin] and tc[fin] == 0 and tc[-1] == 0


def test_price_source_close_vs_wicks():
    """Con el mismo RSI: si la mecha del 2.º mínimo baja más pero su cierre no, solo «mechas» ve la divergencia."""
    c, h, lo = _series()
    r = ta.rsi(c, 7)
    m = ta.ema(r, 20)
    ev = _run(c, h, lo)[3]
    up = next(e for e in ev if e[0] == 1)
    a, b = int(up[1]), int(up[2])
    close = c.copy()
    close[b] = c[a] + 0.01  # el cierre del 2.º mínimo queda por encima del primero
    _, _, _, ev_w = ta.rsi_divergences(h, lo, r, m, pivot=3, max_range=60, wait=40)
    _, _, _, ev_c = ta.rsi_divergences(close, close, r, m, pivot=3, max_range=60, wait=40)
    assert any(e[0] == 1 and e[1] == a and e[2] == b for e in ev_w)
    assert not any(e[0] == 1 and e[1] == a and e[2] == b for e in ev_c)
