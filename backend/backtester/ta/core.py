"""Implementación de los indicadores (NumPy + Numba). Ver la explicación en __init__.py."""

from __future__ import annotations

import os

import numpy as np
from numba import njit

_CACHE = os.path.exists(__file__)

SOURCES = ("close", "open", "high", "low", "hl2", "hlc3", "ohlc4")
DAY_MS = 86_400_000


def source(bars: dict, name: str) -> np.ndarray:
    """Fuente de precio como en Pine: close, open, high, low, hl2, hlc3, ohlc4."""
    o, h, lo, c = bars["open"], bars["high"], bars["low"], bars["close"]
    if name in ("close", "open", "high", "low"):
        return np.asarray(bars[name], dtype=np.float64)
    if name == "hl2":
        return (h + lo) / 2
    if name == "hlc3":
        return (h + lo + c) / 3
    if name == "ohlc4":
        return (o + h + lo + c) / 4
    raise ValueError(f"Fuente desconocida: {name}")


@njit(cache=_CACHE)
def sma(x, length):
    n = x.shape[0]
    out = np.full(n, np.nan)
    s = 0.0
    cnt = 0  # valores válidos consecutivos dentro de la ventana
    for i in range(n):
        v = x[i]
        if v != v:
            s = 0.0
            cnt = 0
            continue
        s += v
        cnt += 1
        if cnt > length:
            s -= x[i - length]
            cnt = length
        if cnt == length:
            out[i] = s / length
    return out


@njit(cache=_CACHE)
def _ewm(x, length, alpha):
    """EMA/RMA con semilla = SMA de los primeros `length` valores válidos (como ta.ema/ta.rma)."""
    n = x.shape[0]
    out = np.full(n, np.nan)
    s = 0.0
    cnt = 0
    prev = np.nan
    for i in range(n):
        v = x[i]
        if v != v:
            if prev == prev:
                out[i] = prev  # Pine conserva el último valor si la fuente es na
            continue
        if prev != prev:
            s += v
            cnt += 1
            if cnt == length:
                prev = s / length
                out[i] = prev
        else:
            prev = alpha * v + (1.0 - alpha) * prev
            out[i] = prev
    return out


def ema(x: np.ndarray, length: int) -> np.ndarray:
    return _ewm(np.asarray(x, dtype=np.float64), int(length), 2.0 / (length + 1))


def rma(x: np.ndarray, length: int) -> np.ndarray:
    return _ewm(np.asarray(x, dtype=np.float64), int(length), 1.0 / length)


@njit(cache=_CACHE)
def stdev(x, length):
    """Desviación estándar poblacional de las últimas `length` velas (ta.stdev, sesgada)."""
    n = x.shape[0]
    out = np.full(n, np.nan)
    for i in range(length - 1, n):
        m = 0.0
        ok = True
        for j in range(i - length + 1, i + 1):
            if x[j] != x[j]:
                ok = False
                break
            m += x[j]
        if not ok:
            continue
        m /= length
        v = 0.0
        for j in range(i - length + 1, i + 1):
            d = x[j] - m
            v += d * d
        out[i] = np.sqrt(v / length)
    return out


@njit(cache=_CACHE)
def _wma(x, length):
    n = x.shape[0]
    out = np.full(n, np.nan)
    norm = length * (length + 1) / 2.0
    for i in range(length - 1, n):
        s = 0.0
        ok = True
        for k in range(length):
            v = x[i - k]
            if v != v:
                ok = False
                break
            s += v * (length - k)
        if ok:
            out[i] = s / norm
    return out


def wma(x: np.ndarray, length: int) -> np.ndarray:
    """Media ponderada lineal (ta.wma)."""
    return _wma(np.asarray(x, dtype=np.float64), int(length))


def vwma(x: np.ndarray, volume: np.ndarray, length: int) -> np.ndarray:
    """Media ponderada por volumen (ta.vwma = sma(x·vol) / sma(vol))."""
    x = np.asarray(x, dtype=np.float64)
    v = np.asarray(volume, dtype=np.float64)
    v = np.where(np.isnan(x), np.nan, v)
    with np.errstate(divide="ignore", invalid="ignore"):
        return sma(x * v, int(length)) / sma(v, int(length))


def rsi(x: np.ndarray, length: int = 14) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    ch = np.empty_like(x)
    ch[0] = np.nan
    ch[1:] = np.diff(x)
    up = rma(np.where(np.isnan(ch), np.nan, np.maximum(ch, 0.0)), length)
    dn = rma(np.where(np.isnan(ch), np.nan, np.maximum(-ch, 0.0)), length)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(dn == 0, 100.0, np.where(up == 0, 0.0, 100.0 - 100.0 / (1.0 + up / dn)))
    out[np.isnan(up) | np.isnan(dn)] = np.nan
    return out


def bb(x: np.ndarray, length: int = 20, mult: float = 2.0):
    basis = sma(np.asarray(x, dtype=np.float64), int(length))
    dev = mult * stdev(np.asarray(x, dtype=np.float64), int(length))
    return basis, basis + dev, basis - dev


def macd(x: np.ndarray, fast: int = 12, slow: int = 26, signal: int = 9):
    line = ema(x, fast) - ema(x, slow)
    sig = ema(line, signal)
    return line, sig, line - sig


@njit(cache=_CACHE)
def _stoch_raw(c, h, lo, length):
    n = c.shape[0]
    out = np.full(n, np.nan)
    for i in range(length - 1, n):
        hh = -np.inf
        ll = np.inf
        for j in range(i - length + 1, i + 1):
            if h[j] > hh:
                hh = h[j]
            if lo[j] < ll:
                ll = lo[j]
        rng = hh - ll
        out[i] = 0.0 if rng == 0 else 100.0 * (c[i] - ll) / rng
    return out


def stoch(bars: dict, k_length: int = 14, k_smooth: int = 1, d_length: int = 3):
    """Stochastic de TradingView: %K = sma(stoch, k_smooth), %D = sma(%K, d_length)."""
    raw = _stoch_raw(bars["close"], bars["high"], bars["low"], int(k_length))
    k = sma(raw, int(k_smooth)) if k_smooth > 1 else raw
    return k, sma(k, int(d_length))


def true_range(bars: dict) -> np.ndarray:
    h, lo, c = bars["high"], bars["low"], bars["close"]
    pc = np.empty_like(c)
    pc[0] = np.nan
    pc[1:] = c[:-1]
    tr = np.maximum(h - lo, np.maximum(np.abs(h - pc), np.abs(lo - pc)))
    tr[0] = h[0] - lo[0]  # ta.tr(true): en la primera vela, high − low
    return tr


def atr(bars: dict, length: int = 14) -> np.ndarray:
    return rma(true_range(bars), length)


def adx(bars: dict, di_length: int = 14, adx_smoothing: int = 14):
    """ta.dmi: devuelve (+DI, −DI, ADX)."""
    h, lo = bars["high"], bars["low"]
    up = np.empty_like(h)
    dn = np.empty_like(h)
    up[0] = dn[0] = np.nan
    up[1:] = h[1:] - h[:-1]
    dn[1:] = lo[:-1] - lo[1:]
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    plus_dm[0] = minus_dm[0] = np.nan
    tr = true_range(bars)
    tr[0] = np.nan
    trur = rma(tr, di_length)
    with np.errstate(divide="ignore", invalid="ignore"):
        plus = 100.0 * rma(plus_dm, di_length) / trur
        minus = 100.0 * rma(minus_dm, di_length) / trur
        s = plus + minus
        dx = np.abs(plus - minus) / np.where(s == 0, 1.0, s)
    return plus, minus, 100.0 * rma(dx, adx_smoothing)


@njit(cache=_CACHE)
def _vwap(t, src, vol):
    n = t.shape[0]
    out = np.full(n, np.nan)
    day = -1
    sv = 0.0
    v = 0.0
    for i in range(n):
        d = t[i] // 86_400_000
        if d != day:
            day = d
            sv = 0.0
            v = 0.0
        sv += src[i] * vol[i]
        v += vol[i]
        out[i] = sv / v if v > 0 else src[i]
    return out


def vwap(bars: dict, src: str = "hlc3") -> np.ndarray:
    """VWAP con reinicio diario a las 00:00 UTC (sesión de 24 h de las criptomonedas)."""
    return _vwap(np.asarray(bars["time"], dtype=np.int64), source(bars, src), np.asarray(bars["volume"], dtype=np.float64))


def crossover(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """ta.crossover: a > b ahora y a <= b en la vela anterior."""
    prev_a = np.concatenate([[np.nan], a[:-1]])
    prev_b = np.concatenate([[np.nan], b[:-1]])
    with np.errstate(invalid="ignore"):
        return (a > b) & (prev_a <= prev_b)


def crossunder(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    prev_a = np.concatenate([[np.nan], a[:-1]])
    prev_b = np.concatenate([[np.nan], b[:-1]])
    with np.errstate(invalid="ignore"):
        return (a < b) & (prev_a >= prev_b)


@njit(cache=_CACHE)
def _divergence_kernel(high, low, close, r, m, L, R, rmin, rmax, wait, exit_mode):
    n = r.shape[0]
    trend = np.zeros(n)
    d_up = np.zeros(n)
    d_dn = np.zeros(n)
    ev = np.zeros((n + 4, 4), np.int64)  # tipo (+1/-1 divergencia, +2/-2 cambio de tendencia), a, b, vela
    ne = 0
    plo = np.empty(n, np.int64)
    phi = np.empty(n, np.int64)
    nlo = 0
    nhi = 0
    pend = 0
    pend_at = -1
    pos = 0
    last = 0
    pend_px = 0.0
    inval = 0.0
    for i in range(n):
        p = i - R
        if p - L >= 0:
            bad = False
            for k in range(p - L, p + R + 1):
                if np.isnan(r[k]):
                    bad = True
                    break
            if not bad:
                is_lo = True
                is_hi = True
                for k in range(p - L, p + R + 1):
                    if k < p:
                        if not (r[k] > r[p]):
                            is_lo = False
                        if not (r[k] < r[p]):
                            is_hi = False
                    elif k > p:
                        if r[k] < r[p]:
                            is_lo = False
                        if r[k] > r[p]:
                            is_hi = False
                for side in (1, -1):
                    if (side == 1 and not is_lo) or (side == -1 and not is_hi):
                        continue
                    cnt = nlo if side == 1 else nhi
                    for q in range(cnt - 1, -1, -1):
                        a = plo[q] if side == 1 else phi[q]
                        if p - a > rmax:
                            break
                        if p - a < rmin:
                            continue
                        if side == 1:
                            cond = r[p] > r[a] and low[p] < low[a]
                        else:
                            cond = r[p] < r[a] and high[p] > high[a]
                        if not cond:
                            continue
                        clean = True
                        for k in range(a + 1, p):
                            line = r[a] + (r[p] - r[a]) * (k - a) / (p - a)
                            if (side == 1 and not (r[k] > line)) or (side == -1 and not (r[k] < line)):
                                clean = False
                                break
                        if clean:
                            ev[ne, 0] = side
                            ev[ne, 1] = a
                            ev[ne, 2] = p
                            ev[ne, 3] = i
                            ne += 1
                            if side == 1:
                                d_up[i] = 1.0
                            else:
                                d_dn[i] = 1.0
                            pend = side
                            pend_at = i
                            pend_px = low[p] if side == 1 else high[p]  # extremo del precio en el 2.º pico
                            break
                    if side == 1:
                        plo[nlo] = p
                        nlo += 1
                    else:
                        phi[nhi] = p
                        nhi += 1
        ok = i > 0 and not np.isnan(m[i]) and not np.isnan(m[i - 1]) and not np.isnan(r[i - 1])
        up = ok and r[i - 1] <= m[i - 1] and r[i] > m[i]
        dn = ok and r[i - 1] >= m[i - 1] and r[i] < m[i]
        flipped = False
        if pend != 0 and i - pend_at <= wait and ((pend == 1 and up) or (pend == -1 and dn)):
            if pend != pos:
                pos = pend
                last = pos
                inval = pend_px
                flipped = True
                ev[ne, 0] = 2 * pend
                ev[ne, 1] = pend_at
                ev[ne, 2] = i
                ev[ne, 3] = i
                ne += 1
                pend = 0
        if exit_mode == 3 and not flipped:
            if pos != 0 and ((pos == 1 and close[i] < inval) or (pos == -1 and close[i] > inval)):
                ev[ne, 0] = 3 * pos  # el cierre rompió el extremo de la divergencia: el patrón quedó invalidado
                ev[ne, 1] = i
                ev[ne, 2] = i
                ev[ne, 3] = i
                ne += 1
                pos = 0
        elif exit_mode > 0 and not flipped:
            if pos != 0 and ((pos == 1 and dn) or (pos == -1 and up)):
                ev[ne, 0] = 3 * pos  # fin de la tendencia: el RSI volvió a cruzar su media en contra
                ev[ne, 1] = i
                ev[ne, 2] = i
                ev[ne, 3] = i
                ne += 1
                pos = 0
            elif exit_mode == 2 and pos == 0 and last != 0 and ((last == 1 and up) or (last == -1 and dn)):
                pos = last  # vuelve a la misma tendencia al cruzar otra vez a favor
                ev[ne, 0] = 2 * pos
                ev[ne, 1] = i
                ev[ne, 2] = i
                ev[ne, 3] = i
                ne += 1
        trend[i] = pos
    return trend, d_up, d_dn, ev[:ne]


def rsi_divergences(high, low, r, m, pivot: int = 5, max_range: int = 60, wait: int = 60, min_range: int = 5,
                    exit_mode: int = 0, close=None):
    """Divergencias regulares del RSI y la tendencia que confirman al cruzar el RSI su media.

    Divergencia alcista: dos mínimos del RSI (pivotes de `pivot` velas a cada lado) unidos por una línea que el RSI no
    cruza entre ellos; el RSI hace un mínimo más alto y el precio un mínimo más bajo. Bajista: lo mismo con los máximos.
    Se conoce `pivot` velas después del segundo pivote (no mira el futuro). La tendencia pasa a +1 cuando, después de
    una divergencia alcista (como mucho `wait` velas después), el RSI cruza su media hacia arriba; a −1 con una bajista
    y el cruce hacia abajo. Devuelve tendencia, divergencia alcista (1 en la vela en que se confirma), bajista y eventos.

    exit_mode 0: la tendencia dura hasta la señal contraria. 1: pasa a 0 (neutral) cuando el RSI cruza su media en
    contra; vuelve solo con una divergencia nueva. 2: igual, pero vuelve a la misma tendencia si cruza otra vez a favor.
    3: pasa a 0 si una vela cierra más allá del extremo del precio de la divergencia (mínimo en la alcista, máximo en la
    bajista); vuelve solo con una divergencia nueva.
    """
    f = lambda a: np.ascontiguousarray(a, dtype=np.float64)  # noqa: E731
    return _divergence_kernel(f(high), f(low), f(close if close is not None else (np.asarray(high) + np.asarray(low)) / 2), f(r), f(m), int(pivot), int(pivot), int(min_range), int(max_range), int(wait), int(exit_mode))
