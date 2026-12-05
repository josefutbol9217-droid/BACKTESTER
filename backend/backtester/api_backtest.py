"""Rutas de la API para los bots de grid y sus backtests."""

from __future__ import annotations

import os
import threading

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .api_data import service
from .engine import bots
from .engine.grid import GridConfig, grid_estimates
from .engine.grid import price_at
from .engine.jobs import BacktestJob
from .paths import downloads_dir

router = APIRouter(prefix="/api")

_job: BacktestJob | None = None
_job_lock = threading.Lock()


class BotIn(BaseModel):
    config: dict


def _cfg(d: dict) -> GridConfig:
    try:
        return GridConfig.from_dict(d)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


def _bot(bot_id: str) -> dict:
    try:
        return bots.get_bot(bot_id)
    except KeyError:
        raise HTTPException(404, "Ese bot no existe") from None


@router.get("/bots")
def list_bots():
    return bots.list_bots()


@router.get("/bots/defaults")
def defaults():
    return GridConfig().to_dict()


@router.get("/bots/{bot_id}")
def get_bot(bot_id: str):
    return _bot(bot_id)


@router.post("/bots")
def create_bot(body: BotIn):
    _cfg(body.config)
    return bots.save_bot(body.config)


@router.put("/bots/{bot_id}")
def update_bot(bot_id: str, body: BotIn):
    _bot(bot_id)
    _cfg(body.config)
    return bots.save_bot(body.config, bot_id)


@router.delete("/bots/{bot_id}")
def delete_bot(bot_id: str):
    _bot(bot_id)
    if _job and _job.running and _job.bot_id == bot_id:
        raise HTTPException(409, "Ese bot se está probando ahora")
    bots.delete_bot(bot_id)
    return {"ok": True}


@router.post("/grid/estimate")
def estimate(body: BotIn):
    cfg = _cfg(body.config)
    price = cfg.trigger_price or price_at(service().repo, cfg.symbol, cfg.start_ms())
    try:
        return {"start_price": price, **grid_estimates(cfg, price)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.post("/bots/{bot_id}/run")
def run(bot_id: str):
    global _job
    bot = _bot(bot_id)
    cfg = _cfg(bot["config"])
    svc = service()
    with _job_lock:
        if _job and _job.running:
            raise HTTPException(409, "Ya hay un backtest en curso")
        if svc.busy():
            raise HTTPException(409, "Espera a que termine la descarga de datos")
        _job = BacktestJob(svc.repo, bot_id, cfg)
        _job.start_background()
        return _job.snapshot()


@router.get("/backtest/job")
def job():
    return _job.snapshot() if _job else None


@router.post("/backtest/cancel")
def cancel():
    if not _job:
        raise HTTPException(404, "No hay ningún backtest")
    _job.cancel()
    return _job.snapshot()


@router.get("/bots/{bot_id}/result")
def result(bot_id: str):
    _bot(bot_id)
    return bots.load_result(bot_id)


@router.get("/bots/{bot_id}/fills")
def fills(bot_id: str, offset: int = 0, limit: int = 200, kind: str | None = None):
    _bot(bot_id)
    return bots.fills_page(bot_id, offset, limit, kind)


@router.post("/bots/{bot_id}/export")
def export(bot_id: str):
    _bot(bot_id)
    try:
        path = bots.export_csv(bot_id, downloads_dir())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"path": str(path)}


@router.post("/bots/{bot_id}/open-export-folder")
def open_folder(bot_id: str):
    folder = downloads_dir()
    if hasattr(os, "startfile"):
        os.startfile(folder)  # noqa: S606
        return {"ok": True}
    return {"ok": False, "path": str(folder)}


def shutdown_backtest() -> None:
    if _job and _job.running:
        _job.cancel()
        _job.wait(10)
