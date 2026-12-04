"""Rutas de la API para la pantalla «Datos», la configuración y las velas."""

from __future__ import annotations

import os
import threading
from dataclasses import asdict
from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .config import SECOND_SOURCES, load_config, save_config
from .data.datasets import ALL_TFS, DATASETS, SECOND_SOURCE_TO_KIND
from .data.service import DataService

router = APIRouter(prefix="/api")

_service: DataService | None = None
_service_lock = threading.Lock()


def service() -> DataService:
    global _service
    with _service_lock:
        cfg = load_config()
        if _service is None or Path(cfg.data_dir) != _service.data_dir:
            if _service is not None:
                _service.close()
            _service = DataService(cfg.data_dir)
        return _service


def shutdown_service() -> None:
    global _service
    with _service_lock:
        if _service is not None:
            _service.close()
            _service = None


def _date(s: str, field: str) -> date:
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise HTTPException(400, f"Fecha inválida en «{field}»: {s}") from None


# --- configuración ---------------------------------------------------------------------
class ConfigIn(BaseModel):
    data_dir: str | None = None
    second_source: str | None = None
    use_cloud: bool | None = None


@router.get("/config")
def get_config():
    cfg = load_config()
    return {**asdict(cfg), "second_sources": list(SECOND_SOURCES)}


@router.put("/config")
def put_config(body: ConfigIn):
    cfg = load_config()
    if body.data_dir is not None and body.data_dir != cfg.data_dir:
        if _service is not None and _service.busy():
            raise HTTPException(409, "No se puede cambiar la carpeta durante una descarga")
        p = Path(os.path.expandvars(os.path.expanduser(body.data_dir.strip())))
        if not p.is_absolute():
            raise HTTPException(400, "La carpeta debe ser una ruta completa (por ejemplo D:\\Datos\\Backtester)")
        try:
            p.mkdir(parents=True, exist_ok=True)
            probe = p / ".prueba_escritura"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            raise HTTPException(400, f"No se puede escribir en esa carpeta: {exc}") from None
        cfg.data_dir = str(p)
    if body.second_source is not None:
        if body.second_source not in SECOND_SOURCES:
            raise HTTPException(400, "Fuente de 1 s inválida")
        cfg.second_source = body.second_source
    if body.use_cloud is not None:
        cfg.use_cloud = body.use_cloud
    save_config(cfg)
    return get_config()


# --- datos -----------------------------------------------------------------------------
@router.get("/data/datasets")
def datasets():
    cfg = load_config()
    return {
        "datasets": [{"kind": d.kind, "label": d.label, "market": d.market} for d in DATASETS.values()],
        "second_kind": SECOND_SOURCE_TO_KIND[cfg.second_source],
        "timeframes": ALL_TFS,
    }


@router.get("/data/inventory")
def inventory(symbol: str = "DOGEUSDT"):
    return service().inventory(symbol)


class SyncIn(BaseModel):
    symbol: str = "DOGEUSDT"
    start: str
    end: str
    kinds: list[str]
    use_cloud: bool | None = None


@router.post("/data/sync")
def start_sync(body: SyncIn):
    kinds = [k for k in body.kinds if k in DATASETS]
    if not kinds:
        raise HTTPException(400, "Elige al menos un tipo de datos")
    try:
        cfg = load_config()
        use_cloud = cfg.use_cloud if body.use_cloud is None else body.use_cloud
        job = service().start_sync(
            body.symbol, kinds, _date(body.start, "start"), _date(body.end, "end"),
            use_cloud=use_cloud, cloud_repo=cfg.cloud_repo,
        )
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return job.snapshot()


@router.get("/data/job")
def job_status():
    job = service().job
    return job.snapshot() if job else None


@router.post("/data/job/{action}")
def job_action(action: str):
    job = service().job
    if not job:
        raise HTTPException(404, "No hay ninguna descarga")
    if action == "pause":
        job.pause()
    elif action == "resume":
        job.resume()
    elif action == "cancel":
        job.cancel()
    else:
        raise HTTPException(400, "Acción desconocida")
    return job.snapshot()


class KindIn(BaseModel):
    symbol: str = "DOGEUSDT"
    kind: str
    start: str | None = None
    end: str | None = None


@router.post("/data/verify")
def verify(body: KindIn):
    if body.kind not in DATASETS:
        raise HTTPException(400, "Tipo de datos desconocido")
    return service().repo.verify(body.kind, body.symbol.upper())


@router.post("/data/delete")
def delete(body: KindIn):
    svc = service()
    if body.kind not in DATASETS:
        raise HTTPException(400, "Tipo de datos desconocido")
    if svc.busy():
        raise HTTPException(409, "Espera a que termine la descarga")
    start = _date(body.start, "start") if body.start else None
    end = _date(body.end, "end") if body.end else None
    months = svc.repo.delete(body.kind, body.symbol.upper(), start, end)
    return {"deleted_months": months}


@router.get("/data/gaps")
def gap_list(kind: str, symbol: str = "DOGEUSDT"):
    if kind not in DATASETS:
        raise HTTPException(400, "Tipo de datos desconocido")
    return service().gap_list(symbol, kind)


@router.get("/data/coverage")
def coverage(kind: str, start: str, end: str, symbol: str = "DOGEUSDT"):
    if kind not in DATASETS:
        raise HTTPException(400, "Tipo de datos desconocido")
    return service().coverage(symbol, kind, _date(start, "start"), _date(end, "end"))


@router.get("/data/packs")
def packs():
    svc = service()
    svc.pack_dirs()[1].mkdir(parents=True, exist_ok=True)
    return {"dirs": [str(d) for d in svc.pack_dirs()], "packs": svc.list_packs()}


@router.post("/data/packs/import")
def import_packs():
    try:
        return service().start_import().snapshot()
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/data/packs/open-folder")
def open_pack_folder():
    """Abre la carpeta de importación en el Explorador de Windows."""
    folder = service().pack_dirs()[1]
    folder.mkdir(parents=True, exist_ok=True)
    if hasattr(os, "startfile"):
        os.startfile(folder)  # noqa: S606 - carpeta propia del programa
        return {"ok": True}
    return {"ok": False, "path": str(folder)}


@router.get("/data/log")
def data_log(limit: int = 100):
    return service().repo.index.recent_log(limit)


# --- velas -----------------------------------------------------------------------------
@router.get("/candles")
def candles(tf: str = "5m", symbol: str = "DOGEUSDT", end: int | None = None, limit: int = 2000):
    if tf not in ALL_TFS:
        raise HTTPException(400, "Temporalidad desconocida")
    limit = max(10, min(limit, 20000))
    data = service().candles(symbol, tf, None if end is None else end * 1000, limit)
    if data is None:
        return {"available": False}
    return {"available": True, "tf": tf, **data}
