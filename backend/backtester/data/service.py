"""Servicio de datos usado por la API: inventario, trabajos de descarga, verificación y borrado."""

from __future__ import annotations

import threading
from datetime import date
from pathlib import Path

import numpy as np

from .bars import gaps
from .datasets import ALL_TFS, DATASETS, DERIVED_TFS, derived_kind
from .cloud import DEFAULT_CLOUD_REPO, CloudJob
from .packs import ImportJob, default_pack_dirs, find_packs, pack_status
from .repo import Repo, real_gaps
from .sync import SyncJob, utc_today

HAS_DATA = ("ok", "api", "partial")


def _ranges(days: list[str]) -> list[list[str]]:
    """Agrupa días consecutivos en rangos [inicio, fin]."""
    out: list[list[str]] = []
    prev = None
    for d in days:
        cur = date.fromisoformat(d)
        if prev is not None and (cur - prev).days == 1:
            out[-1][1] = d
        else:
            out.append([d, d])
        prev = cur
    return out


class DataService:
    def __init__(self, data_dir: Path | str):
        self._lock = threading.Lock()
        self.repo = Repo(data_dir)
        self.repo.store.recover()
        self.job: SyncJob | None = None

    @property
    def data_dir(self) -> Path:
        return self.repo.root

    def close(self) -> None:
        if self.job and self.job.running:
            self.job.cancel()
            self.job.wait(10)
        self.repo.close()

    # --- descargas ------------------------------------------------------------------
    def start_sync(
        self, symbol: str, kinds: list[str], start: date, end: date, *, use_cloud: bool = False,
        cloud_repo: str | None = None, **kw,
    ):
        with self._lock:
            if self.job and self.job.running:
                raise RuntimeError("Ya hay una descarga en curso")
            if end < start:
                raise ValueError("La fecha de fin es anterior a la de inicio")
            if use_cloud:
                job = CloudJob(
                    self.repo, symbol, kinds, start, end,
                    cloud_repo=cloud_repo or DEFAULT_CLOUD_REPO, today=kw.get("today"),
                    transport=kw.get("cloud_transport"), sync_transport=kw.get("transport"),
                )
            else:
                kw.pop("cloud_transport", None)
                job = SyncJob(self.repo, symbol, kinds, start, end, **kw)
            self.job = job
            job.start_background()
            return job

    # --- paquetes preparados en la nube ------------------------------------------------
    def pack_dirs(self) -> list[Path]:
        return default_pack_dirs(self.data_dir)

    def list_packs(self) -> list[dict]:
        return [pack_status(self.repo, p) for p in find_packs(self.pack_dirs())]

    def start_import(self, only_new: bool = True) -> ImportJob:
        with self._lock:
            if self.job and self.job.running:
                raise RuntimeError("Espera a que termine la tarea en curso")
            packs = [p for p in self.list_packs() if "error" not in p and not (only_new and p["imported"])]
            if not packs:
                raise ValueError("No hay paquetes nuevos para importar")
            job = ImportJob(self.repo, [Path(p["path"]) for p in packs])
            self.job = job
            job.start_background()
            return job

    def busy(self) -> bool:
        return bool(self.job and self.job.running)

    # --- inventario -------------------------------------------------------------------
    def inventory(self, symbol: str) -> dict:
        symbol = symbol.upper()
        out = []
        for kind, ds in DATASETS.items():
            key = ds.key(symbol)
            days = self.repo.index.all_days(key)
            with_data = [d for d, s in days if s in HAS_DATA]
            missing = [d for d, s in days if s == "missing"]
            months = self.repo.index.months(key)
            entry = {
                "kind": kind,
                "label": ds.label,
                "market": ds.market,
                "ranges": _ranges(with_data),
                "days": len(with_data),
                "api_days": sum(1 for _, s in days if s in ("api", "partial")),
                "missing_days": len(missing),
                "missing_ranges": _ranges(missing)[:20],
                "rows": sum(m["rows"] or 0 for m in months),
                "gaps": sum(m["gaps"] or 0 for m in months) if ds.dense else None,
                "gap_bars": sum(m["gap_bars"] or 0 for m in months) if ds.dense else None,
                "dups": sum(m["dups"] or 0 for m in months),
                "bytes": self.repo.store.size_bytes(ds.market, symbol, kind),
                "months": len(months),
            }
            if kind == "klines_1m":
                entry["derived"] = [
                    {
                        "tf": tf,
                        "rows": sum(m["rows"] or 0 for m in self.repo.index.months(f"um/{symbol}/{derived_kind(tf)}")),
                        "bytes": self.repo.store.size_bytes("um", symbol, derived_kind(tf)),
                    }
                    for tf in DERIVED_TFS
                ]
            out.append(entry)
        total = sum(e["bytes"] for e in out) + sum(
            d["bytes"] for e in out for d in e.get("derived", [])
        )
        return {"symbol": symbol, "data_dir": str(self.data_dir), "datasets": out, "total_bytes": total}

    def gap_list(self, symbol: str, kind: str, limit: int = 200) -> list[dict]:
        ds = DATASETS[kind]
        if not ds.bar_ms:
            return []
        result = []
        prev_last = None
        key = ds.key(symbol.upper())
        have = {d for d, s in self.repo.index.all_days(key) if s in HAS_DATA}
        for month in self.repo.store.months(ds.market, symbol.upper(), kind):
            data = self.repo.store.read_month(ds.market, symbol.upper(), kind, month, mmap=True)
            if data is None:
                continue
            t = np.array(data["time"])
            del data
            if prev_last is not None and t.shape[0]:
                t = np.concatenate([[prev_last], t])
            g0, g1 = real_gaps(*gaps(t, ds.bar_ms), have)
            for a, b in zip(g0.tolist(), g1.tolist()):
                result.append({"start_ms": a, "end_ms": b, "bars": (b - a) // ds.bar_ms})
                if len(result) >= limit:
                    return result
            if t.shape[0]:
                prev_last = int(t[-1])
        return result

    def coverage(self, symbol: str, kind: str, start: date, end: date) -> dict:
        """Cuántos días faltan en un rango (para avisar en el gráfico)."""
        ds = DATASETS[kind]
        end = min(end, utc_today())
        st = self.repo.index.day_status(ds.key(symbol.upper()), start.isoformat(), end.isoformat())
        total = (end - start).days + 1 if end >= start else 0
        have = sum(1 for s in st.values() if s in HAS_DATA or s == "missing")
        return {"kind": kind, "total_days": total, "missing_days": max(total - have, 0)}

    # --- velas ---------------------------------------------------------------------------
    def candles(self, symbol: str, tf: str, end_ms: int | None = None, limit: int = 2000) -> dict | None:
        if tf not in ALL_TFS:
            raise ValueError(f"Temporalidad desconocida: {tf}")
        kind = "klines_1m" if tf == "1m" else derived_kind(tf)
        store = self.repo.store
        months = store.months("um", symbol.upper(), kind)
        if not months:
            return None
        parts = []
        count = 0
        for month in reversed(months):
            data = store.read_month("um", symbol.upper(), kind, month, mmap=True)
            if data is None:
                continue
            t = data["time"]
            i1 = t.shape[0] if end_ms is None else int(np.searchsorted(t, end_ms, "left"))
            i0 = max(0, i1 - (limit - count))
            if i1 > i0:
                parts.append({k: np.array(v[i0:i1]) for k, v in data.items()})
                count += i1 - i0
            del data
            if count >= limit:
                break
        if not parts:
            return {"time": [], "open": [], "high": [], "low": [], "close": [], "volume": []}
        parts.reverse()
        cols = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
        return {
            "time": (cols["time"] // 1000).tolist(),
            **{k: cols[k].tolist() for k in ("open", "high", "low", "close", "volume")},
        }
