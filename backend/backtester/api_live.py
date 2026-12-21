"""Rutas de la prueba en vivo en la cuenta DEMO de Binance Futuros (dinero de prueba)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import live
from .engine import strategies
from .engine.strategy import StrategyConfig

router = APIRouter(prefix="/api/demo")


def _err(exc: Exception):
    raise HTTPException(400, str(exc)) from None


@router.get("/config")
def get_config():
    k = live.load_keys()
    return {"has_keys": bool(k), "key_hint": ("…" + k["api_key"][-4:]) if k else None, "server": live.DEMO_BASE}


class KeysIn(BaseModel):
    api_key: str
    api_secret: str


@router.put("/config")
def put_config(body: KeysIn):
    try:
        client = live.DemoClient(body.api_key.strip(), body.api_secret.strip())
        try:
            client.sync_time()
            bal = client.balance_usdt()
        finally:
            client.close()
        live.save_keys(body.api_key, body.api_secret)
    except live.LiveError as exc:
        _err(exc)
    except Exception as exc:  # sin conexión, etc.
        raise HTTPException(400, f"No se pudo conectar con Binance demo: {exc}") from None
    return {**get_config(), "account": bal}


@router.delete("/config")
def delete_config():
    r = live.current()
    if r is not None and r.running:
        raise HTTPException(409, "Detén la estrategia antes de borrar las claves")
    live.delete_keys()
    return get_config()


@router.get("/account")
def account(symbol: str = "DOGEUSDT"):
    try:
        c = live.client_from_keys()
        try:
            c.sync_time()
            return {"account": c.balance_usdt(), "position": c.position(symbol.upper()),
                    "hedge_mode": c.hedge_mode(), "price": c.last_price(symbol.upper())}
        finally:
            c.close()
    except live.LiveError as exc:
        _err(exc)
    except Exception as exc:
        raise HTTPException(400, f"No se pudo conectar con Binance demo: {exc}") from None


class StartIn(BaseModel):
    strategy_id: str
    margin: float = 1.0
    leverage: int = 10
    capital: float | None = None  # con capital: tamaño y recompras como en la estrategia


@router.post("/start")
def start(body: StartIn):
    try:
        s = strategies.get_strategy(body.strategy_id)
    except (KeyError, ValueError):
        raise HTTPException(404, "Estrategia no encontrada") from None
    try:
        cfg = StrategyConfig.from_dict(s["config"])
        live.start(cfg, body.strategy_id, body.margin, body.leverage, capital=body.capital)
    except (live.LiveError, ValueError) as exc:
        _err(exc)
    except Exception as exc:
        raise HTTPException(400, f"No se pudo conectar con Binance demo: {exc}") from None
    return status()


class StopIn(BaseModel):
    close: bool = False


@router.post("/stop")
def stop(body: StopIn):
    try:
        live.stop(body.close)
    except live.LiveError as exc:
        _err(exc)
    return status()


@router.post("/close-position")
def close_position(symbol: str = "DOGEUSDT"):
    """Cierra a mercado la posición de la cuenta demo (sirve también con el bot detenido)."""
    r = live.current()
    try:
        if r is not None and r.running:
            r.close_position("cerrada por ti")
        else:
            c = live.client_from_keys()
            try:
                c.sync_time()
                p = c.position(symbol.upper())
                if abs(p["qty"]) > 0:
                    c.market(symbol.upper(), "SELL" if p["qty"] > 0 else "BUY", abs(p["qty"]), reduce_only=True)
            finally:
                c.close()
    except live.LiveError as exc:
        _err(exc)
    return status()


@router.get("/status")
def status():
    r = live.current()
    if r is None:
        return {"state": "detenido", "history": live.last_history(), "server": live.DEMO_BASE}
    snap = r.snapshot()
    if not r.running and snap["state"] != "detenido":
        snap["state"] = "detenido"
    if snap["trades"]:
        live.save_history()
    return snap
