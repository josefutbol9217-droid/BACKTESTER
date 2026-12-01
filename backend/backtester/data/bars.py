"""Operaciones numéricas sobre velas (Numba): resampling y agregación de trades a 1 s."""

from __future__ import annotations

import os

import numpy as np
from numba import njit

# La caché de Numba necesita el archivo fuente; en el programa empaquetado se incluye
# (ver packaging/backtester.spec). Si no estuviera, se compila sin caché.
_CACHE = os.path.exists(__file__)

BAR_COLS = ("time", "open", "high", "low", "close", "volume")


@njit(cache=_CACHE)
def _bucket_ohlcv(t, o, h, l, c, v, step, offset):  # noqa: E741
    n = t.shape[0]
    ot = np.empty(n, np.int64)
    oo = np.empty(n, np.float64)
    oh = np.empty(n, np.float64)
    ol = np.empty(n, np.float64)
    oc = np.empty(n, np.float64)
    ov = np.empty(n, np.float64)
    k = -1
    cur = np.int64(-1)
    for i in range(n):
        b = t[i] - ((t[i] - offset) % step)
        if k < 0 or b != cur:
            k += 1
            cur = b
            ot[k] = b
            oo[k] = o[i]
            oh[k] = h[i]
            ol[k] = l[i]
            oc[k] = c[i]
            ov[k] = v[i]
        else:
            if h[i] > oh[k]:
                oh[k] = h[i]
            if l[i] < ol[k]:
                ol[k] = l[i]
            oc[k] = c[i]
            ov[k] += v[i]
    k += 1
    return ot[:k], oo[:k], oh[:k], ol[:k], oc[:k], ov[:k]


def resample(bars: dict[str, np.ndarray], step_ms: int, offset_ms: int = 0) -> dict[str, np.ndarray]:
    """Agrupa velas ordenadas por tiempo en velas de `step_ms`.

    open = primero, high = máximo, low = mínimo, close = último, volume = suma.
    Las velas empiezan en múltiplos de `step_ms` desde la época UTC (1D = 00:00 UTC).
    """
    if bars["time"].shape[0] == 0:
        return {k: bars[k][:0] for k in BAR_COLS}
    out = _bucket_ohlcv(
        bars["time"].astype(np.int64),
        bars["open"].astype(np.float64),
        bars["high"].astype(np.float64),
        bars["low"].astype(np.float64),
        bars["close"].astype(np.float64),
        bars["volume"].astype(np.float64),
        np.int64(step_ms),
        np.int64(offset_ms),
    )
    # copia: los arreglos de Numba se reservan con el tamaño de la entrada
    return {k: np.ascontiguousarray(v).copy() for k, v in zip(BAR_COLS, out)}


@njit(cache=_CACHE)
def _trades_to_seconds(t, p, q):
    n = t.shape[0]
    ot = np.empty(n, np.int64)
    oo = np.empty(n, np.float64)
    oh = np.empty(n, np.float64)
    ol = np.empty(n, np.float64)
    oc = np.empty(n, np.float64)
    ov = np.empty(n, np.float64)
    k = -1
    cur = np.int64(-1)
    for i in range(n):
        s = t[i] - t[i] % 1000
        if k < 0 or s != cur:
            k += 1
            cur = s
            ot[k] = s
            oo[k] = p[i]
            oh[k] = p[i]
            ol[k] = p[i]
            oc[k] = p[i]
            ov[k] = q[i]
        else:
            if p[i] > oh[k]:
                oh[k] = p[i]
            if p[i] < ol[k]:
                ol[k] = p[i]
            oc[k] = p[i]
            ov[k] += q[i]
    k += 1
    return ot[:k], oo[:k], oh[:k], ol[:k], oc[:k], ov[:k]


def trades_to_seconds(time_ms: np.ndarray, price: np.ndarray, qty: np.ndarray) -> dict[str, np.ndarray]:
    """Convierte trades (ordenados por tiempo) en velas OHLCV de 1 segundo.

    Solo se crean velas en los segundos con al menos una operación.
    """
    if time_ms.shape[0] == 0:
        return {k: np.empty(0, np.int64 if k == "time" else np.float64) for k in BAR_COLS}
    order_ok = bool(np.all(time_ms[1:] >= time_ms[:-1]))
    if not order_ok:
        idx = np.argsort(time_ms, kind="stable")
        time_ms, price, qty = time_ms[idx], price[idx], qty[idx]
    out = _trades_to_seconds(
        time_ms.astype(np.int64), price.astype(np.float64), qty.astype(np.float64)
    )
    # copia: los arreglos de Numba se reservan con el tamaño de la entrada
    return {k: np.ascontiguousarray(v).copy() for k, v in zip(BAR_COLS, out)}


def merge_bars(parts: list[dict[str, np.ndarray]], step_ms: int) -> dict[str, np.ndarray]:
    """Une bloques consecutivos de velas, combinando la vela que quede partida en el borde.

    Los bloques deben venir en orden. Solo se toca la fila del borde, sin reagrupar todo.
    """
    parts = [dict(p) for p in parts if p["time"].shape[0]]
    if not parts:
        return {k: np.empty(0, np.int64 if k == "time" else np.float64) for k in BAR_COLS}
    kept = [parts[0]]
    for b in parts[1:]:
        a = kept[-1]
        if b["time"][0] == a["time"][-1]:
            a["high"][-1] = max(a["high"][-1], b["high"][0])
            a["low"][-1] = min(a["low"][-1], b["low"][0])
            a["close"][-1] = b["close"][0]
            a["volume"][-1] += b["volume"][0]
            b = {k: v[1:] for k, v in b.items()}
        if b["time"].shape[0]:
            kept.append(b)
    parts = kept
    out = {k: np.concatenate([p[k] for p in parts]) for k in BAR_COLS}
    t = out["time"]
    if t.shape[0] > 1 and not bool(np.all(t[1:] > t[:-1])):
        # bloques desordenados o solapados: se reagrupa todo (caso raro)
        idx = np.argsort(t, kind="stable")
        out = resample({k: v[idx] for k, v in out.items()}, step_ms)
    return out


def normalize_time_ms(t: np.ndarray) -> np.ndarray:
    """Detecta si el tiempo está en ms, µs o ns y lo devuelve en ms (int64)."""
    t = t.astype(np.int64, copy=False)
    if t.shape[0] == 0:
        return t
    mx = int(t.max())
    if mx > 10**17:
        return t // 1_000_000
    if mx > 10**14:
        return t // 1_000
    return t


def gaps(time_ms: np.ndarray, step_ms: int) -> tuple[np.ndarray, np.ndarray]:
    """Huecos: (inicio, fin) de cada salto mayor a un intervalo (en ms, fin exclusivo)."""
    if time_ms.shape[0] < 2:
        return np.empty(0, np.int64), np.empty(0, np.int64)
    d = np.diff(time_ms)
    idx = np.nonzero(d > step_ms)[0]
    return time_ms[idx] + step_ms, time_ms[idx + 1]
