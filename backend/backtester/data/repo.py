"""Repositorio de datos: une el almacenamiento binario con el índice."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np

from .bars import gaps, resample
from .datasets import DATASETS, DAY_MS, DERIVED_TFS, Dataset, derived_kind
from .index import Index
from .store import Store, month_bounds_ms, month_of_ms, month_str


def day_str(d: date) -> str:
    return d.isoformat()


def days_between(start: date, end: date) -> list[str]:
    n = (end - start).days
    return [day_str(start + timedelta(days=i)) for i in range(n + 1)] if n >= 0 else []


def real_gaps(g0: np.ndarray, g1: np.ndarray, have_days: set[str]) -> tuple[np.ndarray, np.ndarray]:
    """Deja solo los huecos que caen en días descargados (lo no descargado no es un hueco)."""
    keep = []
    for i, (a, b) in enumerate(zip(g0.tolist(), g1.tolist())):
        d0, d1 = a // DAY_MS, (b - 1) // DAY_MS
        if all(str(np.datetime64(d, "D")) in have_days for d in range(d0, d1 + 1)):
            keep.append(i)
    idx = np.array(keep, dtype=np.int64)
    return g0[idx], g1[idx]


def days_with_data(t_ms: np.ndarray) -> set[str]:
    if t_ms.shape[0] == 0:
        return set()
    u = np.unique(t_ms // DAY_MS)
    return {str(np.datetime64(int(x), "D")) for x in u}


class Repo:
    def __init__(self, data_dir: Path | str):
        self.root = Path(data_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.store = Store(self.root)
        self.index = Index(self.root / "index.db")

    def close(self) -> None:
        self.index.close()

    # --- escritura -------------------------------------------------------------
    def ingest(
        self,
        ds: Dataset,
        symbol: str,
        cols: dict[str, np.ndarray],
        days: list[str],
        status: str,
        source: str,
        dups: int = 0,
    ) -> int:
        """Guarda datos nuevos y marca `days` en el índice. Devuelve los bytes escritos."""
        key = ds.key(symbol)
        written = 0
        t = cols["time"]
        if t.shape[0]:
            midx = month_of_ms(t)
            for m in np.unique(midx):
                month = month_str(int(m))
                sel = midx == m
                sub = {k: v[sel] for k, v in cols.items()}
                merged, size = self.store.merge_month(ds.market, symbol, ds.kind, month, sub)
                written += size
                have = self.have_days(key, month) | (days_with_data(sub["time"]) & set(days))
                self.index.set_month(key, month, bytes=size, dups=dups, **self._month_stats(ds, merged, have))
                dups = 0
                if ds.kind == "klines_1m":
                    self.rebuild_derived(symbol, month, merged)
        present = days_with_data(t)
        have = [d for d in days if d in present]
        absent = [d for d in days if d not in present]
        if have:
            self.index.set_days(key, have, status, source)
        if absent and status in ("ok", "api"):
            self.index.set_days(key, absent, "missing", source)
        return written

    def rebuild_derived(self, symbol: str, month: str, bars_1m: dict[str, np.ndarray] | None = None) -> None:
        """Recalcula 3m…1D de un mes a partir de sus velas de 1m."""
        if bars_1m is None:
            bars_1m = self.store.read_month("um", symbol, "klines_1m", month)
            if bars_1m is None:
                return
        for tf, minutes in DERIVED_TFS.items():
            kind = derived_kind(tf)
            r = resample(bars_1m, minutes * 60_000)
            size = self.store.write_month("um", symbol, kind, month, r)
            self.index.set_month(
                f"um/{symbol}/{kind}",
                month,
                rows=int(r["time"].shape[0]),
                first_ms=int(r["time"][0]) if r["time"].shape[0] else None,
                last_ms=int(r["time"][-1]) if r["time"].shape[0] else None,
                bytes=size,
            )

    def have_days(self, key: str, month: str) -> set[str]:
        st = self.index.day_status(key, f"{month}-01", f"{month}-31")
        return {d for d, s in st.items() if s in ("ok", "api", "partial")}

    @staticmethod
    def _month_stats(ds: Dataset, cols: dict[str, np.ndarray], have_days: set[str]) -> dict:
        t = cols["time"]
        stats = {
            "rows": int(t.shape[0]),
            "first_ms": int(t[0]) if t.shape[0] else None,
            "last_ms": int(t[-1]) if t.shape[0] else None,
            "gaps": None,
            "gap_bars": None,
        }
        if ds.dense and ds.bar_ms and t.shape[0] > 1:
            g0, g1 = real_gaps(*gaps(t, ds.bar_ms), have_days)
            stats["gaps"] = int(g0.shape[0])
            stats["gap_bars"] = int(((g1 - g0) // ds.bar_ms).sum())
        return stats

    # --- borrar -------------------------------------------------------------------
    def delete(self, kind: str, symbol: str, start: date | None = None, end: date | None = None) -> list[str]:
        """Borra meses completos dentro de [start, end] (o todo). Devuelve los meses borrados."""
        ds = DATASETS[kind]
        months = self.store.months(ds.market, symbol, kind)
        if start is not None and end is not None:
            months = [m for m in months if start.isoformat()[:7] <= m <= end.isoformat()[:7]]
        kinds = [kind] + ([derived_kind(tf) for tf in DERIVED_TFS] if kind == "klines_1m" else [])
        for k in kinds:
            self.store.delete_months(ds.market, symbol, k, months)
            self.index.delete_months(f"{ds.market}/{symbol}/{k}", months)
        for m in months:
            m0, m1 = month_bounds_ms(m)
            last = str(np.datetime64(m1 - DAY_MS, "ms").astype("datetime64[D]"))
            self.index.delete_days(ds.key(symbol), f"{m}-01", last)
        return months

    # --- verificar ------------------------------------------------------------------
    def verify(self, kind: str, symbol: str) -> dict:
        """Revisa que cada mes se pueda leer, esté ordenado y sin valores inválidos."""
        ds = DATASETS[kind]
        problems = []
        months = self.store.months(ds.market, symbol, kind)
        for m in months:
            data = self.store.read_month(ds.market, symbol, kind, m, mmap=True)
            if data is None:
                problems.append(f"{m}: faltan archivos")
                continue
            t = data["time"]
            n = t.shape[0]
            if any(v.shape[0] != n for v in data.values()):
                problems.append(f"{m}: columnas de distinto largo")
            if n > 1 and not bool(np.all(np.diff(t) > 0)):
                problems.append(f"{m}: tiempos desordenados o repetidos")
            m0, m1 = month_bounds_ms(m)
            if n and (t[0] < m0 or t[-1] >= m1):
                problems.append(f"{m}: hay filas fuera del mes")
            for k, v in data.items():
                if k != "time" and not bool(np.all(np.isfinite(v))):
                    problems.append(f"{m}: valores inválidos en «{k}»")
            if kind == "klines_1m" and {"high", "low", "open", "close"} <= data.keys():
                bad = (data["high"] < np.maximum(data["open"], data["close"])) | (
                    data["low"] > np.minimum(data["open"], data["close"])
                )
                if bool(bad.any()):
                    problems.append(f"{m}: {int(bad.sum())} velas con máximo/mínimo incoherente")
            del data
        return {"months": len(months), "ok": not problems, "problems": problems}
