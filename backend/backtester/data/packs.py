"""Paquetes de datos ya convertidos («.btpack.zip»), preparados en la nube e importados en la PC.

Un paquete = un mes de un tipo de datos, en el mismo formato binario del programa,
comprimido con LZMA y con un manifiesto que lleva el SHA-256 de cada columna.
"""

from __future__ import annotations

import calendar
import hashlib
import io
import json
import threading
import time
import uuid
import zipfile
from pathlib import Path

import numpy as np

from .datasets import DATASETS
from .repo import Repo

PACK_FORMAT = 1
PACK_SUFFIX = ".btpack.zip"


def pack_name(symbol: str, kind: str, month: str) -> str:
    return f"{symbol}-{kind}-{month}{PACK_SUFFIX}"


def build_month_pack(repo: Repo, symbol: str, kind: str, month: str, out_dir: Path) -> Path | None:
    """Crea el paquete de un mes. Devuelve None si el mes no está completo en el repositorio."""
    ds = DATASETS[kind]
    key = ds.key(symbol)
    status = repo.index.day_status(key, f"{month}-01", f"{month}-31")
    n_days = calendar.monthrange(int(month[:4]), int(month[5:]))[1]
    if len(status) < n_days or any(s not in ("ok", "missing") for s in status.values()):
        return None
    data = repo.store.read_month(ds.market, symbol, kind, month)
    if data is None:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    final = out_dir / pack_name(symbol, kind, month)
    tmp = final.with_suffix(".tmp")
    columns = {}
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_LZMA) as zf:
        for col, arr in data.items():
            buf = io.BytesIO()
            np.save(buf, np.ascontiguousarray(arr))
            raw = buf.getvalue()
            zf.writestr(f"{col}.npy", raw)
            columns[col] = {"sha256": hashlib.sha256(raw).hexdigest(), "rows": int(arr.shape[0])}
        manifest = {
            "format": PACK_FORMAT,
            "symbol": symbol,
            "market": ds.market,
            "kind": kind,
            "month": month,
            "rows": int(data["time"].shape[0]),
            "days": dict(sorted(status.items())),
            "columns": columns,
            "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=1))
    tmp.replace(final)
    return final


class PackError(Exception):
    pass


def read_manifest(path: Path) -> dict:
    try:
        with zipfile.ZipFile(path) as zf:
            m = json.loads(zf.read("manifest.json"))
    except (zipfile.BadZipFile, KeyError, json.JSONDecodeError, OSError) as exc:
        raise PackError(f"{path.name}: no es un paquete válido ({exc})") from None
    if m.get("format") != PACK_FORMAT or m.get("kind") not in DATASETS:
        raise PackError(f"{path.name}: formato no compatible")
    return m


def import_pack(repo: Repo, path: Path) -> dict:
    """Verifica e importa un paquete. Devuelve su manifiesto."""
    m = read_manifest(path)
    ds = DATASETS[m["kind"]]
    cols: dict[str, np.ndarray] = {}
    with zipfile.ZipFile(path) as zf:
        for col, info in m["columns"].items():
            raw = zf.read(f"{col}.npy")
            if hashlib.sha256(raw).hexdigest() != info["sha256"]:
                raise PackError(f"{path.name}: la columna «{col}» está dañada (SHA-256 no coincide)")
            arr = np.load(io.BytesIO(raw))
            if arr.shape[0] != info["rows"]:
                raise PackError(f"{path.name}: la columna «{col}» tiene un largo inesperado")
            cols[col] = arr
    if "time" not in cols or not bool(np.all(np.diff(cols["time"]) > 0)):
        raise PackError(f"{path.name}: tiempos inválidos")
    days = m["days"]
    ok_days = [d for d, s in days.items() if s == "ok"]
    repo.ingest(ds, m["symbol"], cols, ok_days, "ok", "paquete")
    missing = [d for d, s in days.items() if s == "missing"]
    if missing:
        repo.index.set_days(ds.key(m["symbol"]), missing, "missing", "paquete")
    return m


def default_pack_dirs(data_dir: Path) -> list[Path]:
    from ..paths import downloads_dir

    return [downloads_dir(), data_dir / "_importar"]


def find_packs(dirs: list[Path]) -> list[Path]:
    found: dict[str, Path] = {}
    for d in dirs:
        if d.is_dir():
            for p in sorted(d.glob(f"*{PACK_SUFFIX}")):
                found.setdefault(p.name, p)
    return sorted(found.values(), key=lambda p: p.name)


def pack_status(repo: Repo, path: Path) -> dict:
    try:
        m = read_manifest(path)
    except PackError as exc:
        return {"file": path.name, "path": str(path), "error": str(exc)}
    ds = DATASETS[m["kind"]]
    have = repo.index.day_status(ds.key(m["symbol"]), f"{m['month']}-01", f"{m['month']}-31")
    imported = all(have.get(d) in ("ok", "missing") for d in m["days"])
    return {
        "file": path.name,
        "path": str(path),
        "symbol": m["symbol"],
        "kind": m["kind"],
        "month": m["month"],
        "rows": m["rows"],
        "size": path.stat().st_size,
        "imported": imported,
    }


class ImportJob:
    """Importación en segundo plano, con la misma forma de progreso que una descarga."""

    def __init__(self, repo: Repo, paths: list[Path]):
        self.id = uuid.uuid4().hex[:8]
        self.repo = repo
        self.paths = paths
        self._lock = threading.Lock()
        self._cancel = False
        self._thread: threading.Thread | None = None
        self.state = "importando"
        self.message = ""
        self.done = 0
        self.failed = 0
        self.done_bytes = 0
        self.total_bytes = sum(p.stat().st_size for p in paths)
        self.current: list[str] = []
        self.errors: list[str] = []
        self.rows = 0
        self.started = time.time()
        self.finished: float | None = None

    def start_background(self) -> None:
        self._thread = threading.Thread(target=self.run, name=f"import-{self.id}", daemon=True)
        self._thread.start()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def cancel(self) -> None:
        self._cancel = True

    def pause(self) -> None:  # la importación es rápida: no se pausa
        pass

    def resume(self) -> None:
        pass

    def run(self) -> None:
        for p in self.paths:
            if self._cancel:
                self.state, self.message = "cancelado", "Importación cancelada. Lo importado se conservó."
                break
            with self._lock:
                self.current = [p.name]
            try:
                m = import_pack(self.repo, p)
                with self._lock:
                    self.done += 1
                    self.rows += m["rows"]
            except Exception as exc:
                with self._lock:
                    self.failed += 1
                    self.errors.append(str(exc))
            with self._lock:
                self.done_bytes += p.stat().st_size
        else:
            self.state = "terminado"
            self.message = (
                f"Importados {self.done} paquete(s)." + (f" {self.failed} con error." if self.failed else "")
            )
        with self._lock:
            self.current = []
            self.finished = time.time()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "id": self.id,
                "kind_of_job": "import",
                "symbol": "",
                "kinds": [],
                "start": "",
                "end": "",
                "state": self.state if self.running or self.finished else "importando",
                "message": self.message,
                "total_files": len(self.paths),
                "done_files": self.done,
                "failed_files": self.failed,
                "missing_files": 0,
                "total_bytes": self.total_bytes,
                "done_bytes": self.done_bytes,
                "speed_bps": 0,
                "eta_s": None,
                "current": list(self.current),
                "errors": self.errors[-20:],
                "elapsed_s": round((self.finished or time.time()) - self.started, 1),
                "per_dataset": {},
            }
