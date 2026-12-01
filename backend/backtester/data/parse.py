"""Lectura de los ZIP de data.binance.vision a arreglos NumPy (sin pasar nunca por CSV en disco).

Se lee por bloques y por posición de columna (los archivos antiguos no tienen encabezado):
así la memoria se mantiene baja incluso con meses de 25 millones de trades.
"""

from __future__ import annotations

import zipfile
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pandas as pd

from .bars import BAR_COLS, merge_bars, normalize_time_ms, trades_to_seconds

CHUNK_ROWS = 1_000_000


def _csv_member(zf: zipfile.ZipFile) -> str:
    names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
    if not names:
        raise ValueError("El ZIP no contiene ningún CSV")
    return names[0]


def _has_header(zf: zipfile.ZipFile, name: str) -> bool:
    with zf.open(name) as f:
        first = f.readline().strip()
    return bool(first) and not (first[:1].isdigit() or first[:1] == b"-")


def _chunks(path: Path, dtypes: dict[int, type], chunk_rows: int) -> Iterator[pd.DataFrame]:
    with zipfile.ZipFile(path) as zf:
        name = _csv_member(zf)
        skip = 1 if _has_header(zf, name) else 0
        with zf.open(name) as f:
            yield from pd.read_csv(
                f,
                header=None,
                skiprows=skip,
                usecols=list(dtypes),
                dtype=dtypes,
                engine="c",
                chunksize=chunk_rows,
            )


def _dedupe_sorted(cols: dict[str, np.ndarray]) -> tuple[dict[str, np.ndarray], int]:
    """Ordena por tiempo y elimina tiempos repetidos (se queda con el último). Devuelve los duplicados quitados."""
    t = cols["time"]
    if t.shape[0] == 0:
        return cols, 0
    if not np.all(t[1:] >= t[:-1]):
        idx = np.argsort(t, kind="stable")
        cols = {k: v[idx] for k, v in cols.items()}
        t = cols["time"]
    keep = np.ones(t.shape[0], bool)
    keep[:-1] = t[1:] != t[:-1]
    dups = int((~keep).sum())
    if dups:
        cols = {k: v[keep] for k, v in cols.items()}
    return cols, dups


def _concat(parts: list[dict[str, np.ndarray]], keys: tuple[str, ...]) -> dict[str, np.ndarray]:
    if not parts:
        return {k: np.empty(0, np.int64 if k == "time" else np.float64) for k in keys}
    return {k: np.concatenate([p[k] for p in parts]) for k in keys}


def read_klines_zip(path: Path, chunk_rows: int = CHUNK_ROWS) -> tuple[dict[str, np.ndarray], int]:
    dtypes = {0: np.int64, 1: np.float64, 2: np.float64, 3: np.float64, 4: np.float64, 5: np.float64}
    parts = []
    for ch in _chunks(path, dtypes, chunk_rows):
        part = {c: ch[i].to_numpy() for i, c in enumerate(BAR_COLS)}
        part["time"] = normalize_time_ms(part["time"])
        parts.append(part)
    return _dedupe_sorted(_concat(parts, BAR_COLS))


def read_funding_zip(path: Path, chunk_rows: int = CHUNK_ROWS) -> tuple[dict[str, np.ndarray], int]:
    parts = []
    for ch in _chunks(path, {0: np.int64, 2: np.float64}, chunk_rows):
        t = normalize_time_ms(ch[0].to_numpy())
        # Binance anota la hora del funding con algunos ms de más (p. ej. …00013): se lleva al segundo.
        parts.append({"time": t - t % 1000, "rate": ch[2].to_numpy()})
    return _dedupe_sorted(_concat(parts, ("time", "rate")))


def read_aggtrades_zip(path: Path, chunk_rows: int = CHUNK_ROWS) -> tuple[dict[str, np.ndarray], int]:
    """aggTrades → velas de 1 s, por bloques para no llenar la memoria."""
    parts = []
    for ch in _chunks(path, {1: np.float64, 2: np.float64, 5: np.int64}, chunk_rows):
        t = normalize_time_ms(ch[5].to_numpy())
        parts.append(trades_to_seconds(t, ch[1].to_numpy(), ch[2].to_numpy()))
    return merge_bars(parts, 1000), 0


def read_zip(parser: str, path: Path) -> tuple[dict[str, np.ndarray], int]:
    if parser == "klines":
        return read_klines_zip(path)
    if parser == "funding":
        return read_funding_zip(path)
    if parser == "aggtrades":
        return read_aggtrades_zip(path)
    raise ValueError(f"Formato desconocido: {parser}")
