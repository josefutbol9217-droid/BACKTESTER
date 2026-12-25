"""Rutas de la API para los bots de grid y sus backtests."""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
import threading

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .api_data import service
from .engine import analysis, bots, optimize, strategies
from .engine.strategy import StrategyConfig, catalog, chart_window, run_strategy
from .engine.grid import GridConfig, grid_estimates
from .engine.grid import _day_ms, _qty, price_at
from .engine.jobs import BacktestJob
from .paths import downloads_dir
from .symbols import spec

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


def _last_day(symbol: str) -> date | None:
    """Último día completo con velas de la moneda (o None si no hay datos)."""
    try:
        c = service().candles(symbol, "1D", None, 2)
        if not c or len(c["time"]) < 2:
            return None
        return datetime.fromtimestamp(c["time"][-2], timezone.utc).date()
    except Exception:
        return None


@router.get("/bots/defaults")
def defaults(symbol: str = "DOGEUSDT"):
    """Bot nuevo para la moneda: reglas de Binance de esa moneda y rango de ±10 % alrededor del último cierre."""
    symbol = symbol.upper()
    if symbol == "DOGEUSDT":
        return GridConfig.from_dict({}).to_dict()
    d = {"symbol": symbol}
    last = _last_day(symbol)
    if last is not None:  # el último mes con datos, con un rango de ±10 % alrededor del precio del inicio
        d.update(start=(last - timedelta(days=29)).isoformat(), end=last.isoformat())
        px = price_at(service().repo, symbol, _day_ms(d["start"]))
        if px:
            sp = spec(symbol)
            rnd = lambda v: round(round(v / sp["tick"]) * sp["tick"], 10)  # noqa: E731
            d.update(lower=rnd(px * 0.9), upper=rnd(px * 1.1))
    try:
        cfg = GridConfig.from_dict(d)
        cfg.levels()
    except ValueError:  # sin datos de la moneda: sus reglas, y el rango lo escribe el usuario
        sp = spec(symbol)
        return {**GridConfig().to_dict(), "symbol": symbol, "lower": None, "upper": None,
                **{k: sp[k] for k in ("tick", "qty_step", "mmr_pct", "min_notional")}}
    # menos grids si cada orden no llega al mínimo de Binance de la moneda (100 USDT en BTC)
    while cfg.grids > 2 and _qty(cfg) * cfg.lower < cfg.min_notional:
        cfg.grids = max(2, int(cfg.grids * 0.8))
    return cfg.to_dict()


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


# --- estrategias (modo manual) -----------------------------------------------------------------
def _scfg(d: dict) -> StrategyConfig:
    try:
        return StrategyConfig.from_dict(d)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


def _strategy(sid: str) -> dict:
    try:
        return strategies.get_strategy(sid)
    except KeyError:
        raise HTTPException(404, "Esa estrategia no existe") from None


@router.get("/strategies")
def list_strategies():
    return strategies.list_strategies()


@router.get("/strategies/catalog")
def strategy_catalog():
    return catalog()


@router.get("/strategies/defaults")
def strategy_defaults(symbol: str = "DOGEUSDT"):
    return StrategyConfig.from_dict({"symbol": symbol.upper()}).to_dict()


@router.post("/strategies/validate")
def validate_strategy(body: BotIn):
    return {"config": _scfg(body.config).to_dict()}


@router.get("/strategies/{sid}")
def get_strategy(sid: str):
    return _strategy(sid)


@router.post("/strategies")
def create_strategy(body: BotIn):
    _scfg(body.config)
    return strategies.save_strategy(body.config)


@router.put("/strategies/{sid}")
def update_strategy(sid: str, body: BotIn):
    _strategy(sid)
    _scfg(body.config)
    return strategies.save_strategy(body.config, sid)


@router.delete("/strategies/{sid}")
def delete_strategy(sid: str):
    _strategy(sid)
    if _job and _job.running and _job.bot_id == sid:
        raise HTTPException(409, "Esa estrategia se está probando ahora")
    strategies.delete_strategy(sid)
    return {"ok": True}


@router.post("/strategies/{sid}/run")
def run_strategy_route(sid: str):
    global _job
    s = _strategy(sid)
    cfg = _scfg(s["config"])
    svc = service()
    with _job_lock:
        if _job and _job.running:
            raise HTTPException(409, "Ya hay un backtest en curso")
        if svc.busy():
            raise HTTPException(409, "Espera a que termine la descarga de datos")
        _job = BacktestJob(svc.repo, sid, cfg, runner=run_strategy, saver=strategies.save_result, kind="estrategia")
        _job.start_background()
        return _job.snapshot()


@router.get("/strategies/{sid}/optimize/params")
def optimize_params(sid: str):
    s = _strategy(sid)
    try:
        return {"params": optimize.parameters(s["config"]), "objectives": optimize.OBJECTIVES,
                "max_combos": optimize.MAX_COMBOS, "max_params": optimize.MAX_PARAMS}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


class OptimizeIn(BaseModel):
    spec: dict


@router.post("/strategies/{sid}/optimize")
def optimize_route(sid: str, body: OptimizeIn):
    global _job
    s = _strategy(sid)
    try:
        optimize.plan(s["config"], body.spec)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    svc = service()
    with _job_lock:
        if _job and _job.running:
            raise HTTPException(409, "Ya hay un backtest en curso")
        if svc.busy():
            raise HTTPException(409, "Espera a que termine la descarga de datos")
        _job = BacktestJob(svc.repo, sid, {"config": s["config"], "spec": body.spec}, runner=optimize.run_optimization,
                           saver=strategies.save_optimization, kind="optimizacion")
        _job.start_background()
        return _job.snapshot()


@router.get("/strategies/{sid}/optimize/result")
def optimize_result(sid: str):
    _strategy(sid)
    return strategies.load_optimization(sid)


class ApplyIn(BaseModel):
    values: list
    as_copy: bool = True


@router.post("/strategies/{sid}/optimize/apply")
def optimize_apply(sid: str, body: ApplyIn):
    """Guarda la estrategia con los valores de una combinación (por defecto como copia)."""
    s = _strategy(sid)
    res = strategies.load_optimization(sid)
    if not res:
        raise HTTPException(404, "No hay una optimización guardada")
    if len(body.values) != len(res["params"]):
        raise HTTPException(400, "Valores incompletos")
    cfg = s["config"]
    for p, v in zip(res["params"], body.values):
        cfg = optimize.apply_value(cfg, p["path"], v)
    if body.as_copy:
        name = (cfg.get("name") or "Estrategia")[:80]
        cfg = {**cfg, "name": name if name.endswith("(optimizada)") else name + " (optimizada)"}
    try:
        return strategies.save_strategy(cfg, None if body.as_copy else sid)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/strategies/{sid}/result")
def strategy_result(sid: str):
    _strategy(sid)
    return strategies.load_result(sid)


@router.get("/strategies/{sid}/trades")
def strategy_trades(sid: str, offset: int = 0, limit: int = 200, side: str | None = None, flagged: bool = False):
    _strategy(sid)
    return strategies.trades_page(sid, offset, limit, side, flagged)


@router.get("/strategies/{sid}/chart")
def strategy_chart(sid: str, center: int | None = None, limit: int = 600):
    cfg = _scfg(_strategy(sid)["config"])
    return chart_window(service().repo, cfg, strategies.load_trades(sid), None if center is None else center * 1000, limit)


@router.post("/strategies/{sid}/export")
def strategy_export(sid: str):
    _strategy(sid)
    try:
        path = strategies.export_csv(sid, downloads_dir())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"path": str(path)}


@router.post("/strategies/{sid}/export-analysis")
def strategy_export_analysis(sid: str):
    _strategy(sid)
    try:
        path = analysis.export_package(service().repo, sid, downloads_dir())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"path": str(path)}


def shutdown_backtest() -> None:
    if _job and _job.running:
        _job.cancel()
        _job.wait(10)
