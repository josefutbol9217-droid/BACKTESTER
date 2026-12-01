"""Almacenamiento binario columnar: un .npy por columna, una carpeta por mes.

    {data_dir}/{market}/{symbol}/{kind}/{AAAA-MM}/{columna}.npy

Las escrituras son atómicas: se escribe en una carpeta temporal y luego se intercambia,
así un corte de luz o un cierre no deja un mes a medio escribir.
"""

from __future__ import annotations

import os
import shutil
import threading
import uuid
from pathlib import Path

import numpy as np

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(path: Path) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(str(path), threading.Lock())


def month_of_ms(t_ms: np.ndarray) -> np.ndarray:
    """Índice de mes (año*12 + mes-1) para cada tiempo en ms (UTC)."""
    m = t_ms.astype("datetime64[ms]").astype("datetime64[M]").astype(np.int64)  # meses desde 1970-01
    return m


def month_str(month_index: int) -> str:
    y, m = divmod(int(month_index), 12)
    return f"{1970 + y:04d}-{m + 1:02d}"


def month_bounds_ms(month: str) -> tuple[int, int]:
    start = np.datetime64(month, "M")
    return (
        int(start.astype("datetime64[ms]").astype(np.int64)),
        int((start + 1).astype("datetime64[ms]").astype(np.int64)),
    )


class Store:
    def __init__(self, root: Path | str):
        self.root = Path(root)

    # --- rutas -----------------------------------------------------------
    def kind_dir(self, market: str, symbol: str, kind: str) -> Path:
        return self.root / market / symbol / kind

    def month_dir(self, market: str, symbol: str, kind: str, month: str) -> Path:
        return self.kind_dir(market, symbol, kind) / month

    def months(self, market: str, symbol: str, kind: str) -> list[str]:
        d = self.kind_dir(market, symbol, kind)
        if not d.exists():
            return []
        return sorted(p.name for p in d.iterdir() if p.is_dir() and len(p.name) == 7 and p.name[4] == "-")

    # --- lectura ----------------------------------------------------------
    def read_month(self, market: str, symbol: str, kind: str, month: str, mmap: bool = False):
        d = self.month_dir(market, symbol, kind, month)
        if not (d / "time.npy").exists():
            return None
        out = {}
        for f in d.glob("*.npy"):
            out[f.stem] = np.load(f, mmap_mode="r" if mmap else None)
        return out

    def load_range(
        self, market: str, symbol: str, kind: str, start_ms: int | None = None, end_ms: int | None = None
    ) -> dict[str, np.ndarray] | None:
        """Concatena los meses que tocan [start_ms, end_ms) en arreglos en memoria."""
        parts = []
        for month in self.months(market, symbol, kind):
            m0, m1 = month_bounds_ms(month)
            if (end_ms is not None and m0 >= end_ms) or (start_ms is not None and m1 <= start_ms):
                continue
            data = self.read_month(market, symbol, kind, month, mmap=True)
            if data is None:
                continue
            t = data["time"]
            i0 = 0 if start_ms is None else int(np.searchsorted(t, start_ms, "left"))
            i1 = t.shape[0] if end_ms is None else int(np.searchsorted(t, end_ms, "left"))
            if i1 > i0:
                parts.append({k: np.array(v[i0:i1]) for k, v in data.items()})
            del data
        if not parts:
            return None
        keys = parts[0].keys()
        return {k: np.concatenate([p[k] for p in parts]) for k in keys}

    # --- escritura --------------------------------------------------------
    def write_month(self, market: str, symbol: str, kind: str, month: str, cols: dict[str, np.ndarray]) -> int:
        final = self.month_dir(market, symbol, kind, month)
        final.parent.mkdir(parents=True, exist_ok=True)
        tmp = final.parent / f".tmp-{month}-{uuid.uuid4().hex[:8]}"
        tmp.mkdir()
        size = 0
        for k, v in cols.items():
            p = tmp / f"{k}.npy"
            np.save(p, np.ascontiguousarray(v))
            size += p.stat().st_size
        self._swap(tmp, final)
        return size

    def merge_month(
        self, market: str, symbol: str, kind: str, month: str, new: dict[str, np.ndarray]
    ) -> tuple[dict[str, np.ndarray], int]:
        """Une datos nuevos con los del mes (los nuevos ganan si hay el mismo tiempo)."""
        final = self.month_dir(market, symbol, kind, month)
        with _lock_for(final):
            old = self.read_month(market, symbol, kind, month)
            if old is not None and old["time"].shape[0]:
                cols = {k: np.concatenate([old[k], new[k]]) for k in new}
                del old
                t = cols["time"]
                # Orden estable: a igual tiempo, el nuevo (que va después) queda último.
                idx = np.argsort(t, kind="stable")
                cols = {k: v[idx] for k, v in cols.items()}
                t = cols["time"]
                keep = np.ones(t.shape[0], bool)
                keep[:-1] = t[1:] != t[:-1]
                cols = {k: v[keep] for k, v in cols.items()}
            else:
                cols = new
            size = self.write_month(market, symbol, kind, month, cols)
        return cols, size

    def delete_months(self, market: str, symbol: str, kind: str, months: list[str] | None = None) -> None:
        d = self.kind_dir(market, symbol, kind)
        if months is None:
            shutil.rmtree(d, ignore_errors=True)
            return
        for m in months:
            shutil.rmtree(d / m, ignore_errors=True)

    def size_bytes(self, market: str, symbol: str, kind: str, month: str | None = None) -> int:
        d = self.kind_dir(market, symbol, kind)
        if month:
            d = d / month
        if not d.exists():
            return 0
        return sum(f.stat().st_size for f in d.rglob("*.npy"))

    def recover(self) -> None:
        """Repara escrituras interrumpidas. Llamar solo cuando no hay descargas en curso."""
        if not self.root.exists():
            return
        for market in self.root.iterdir():
            if not market.is_dir() or market.name.startswith((".", "_")):
                continue
            for sym in market.iterdir():
                if sym.is_dir():
                    for kind in sym.iterdir():
                        if kind.is_dir():
                            self._recover(kind)

    # --- internos ---------------------------------------------------------
    @staticmethod
    def _swap(tmp: Path, final: Path) -> None:
        old = final.parent / f".old-{final.name}-{uuid.uuid4().hex[:8]}"
        if final.exists():
            os.replace(final, old)
        os.replace(tmp, final)
        shutil.rmtree(old, ignore_errors=True)

    @staticmethod
    def _recover(kind_dir: Path) -> None:
        """Repara restos de una escritura interrumpida."""
        for p in kind_dir.iterdir():
            if p.name.startswith(".old-"):
                month = p.name[5:12]
                target = kind_dir / month
                if not target.exists():
                    os.replace(p, target)  # el intercambio se cortó a la mitad: se restaura
                else:
                    shutil.rmtree(p, ignore_errors=True)
            elif p.name.startswith(".tmp-"):
                shutil.rmtree(p, ignore_errors=True)
