"""Monedas de futuros USDⓈ-M con las que se puede trabajar y sus reglas de Binance.

La lista se eligió el 25-dic-2026 con los datos oficiales (data.binance.vision):
- cotizan en futuros perpetuos desde 2020 (al menos 5 años de historia, incluido 2021-2022);
- siguen activas;
- volumen medio de junio a noviembre de 2026 alto (de 46 M a 11 000 M USDT por día);
- no son monedas estables ni cambiaron de nombre (eso corta la historia).

Paso de precio (tick) y de cantidad: sacados de las operaciones reales (aggTrades del 20-nov-2026).
Orden mínima: 5 USDT, salvo BTC (100) y ETH (20), como en Binance.
Margen de mantenimiento: primer nivel aproximado; se puede cambiar en cada bot o estrategia.
En la PC del usuario, el programa intenta actualizar tick, paso y mínimo desde Binance (exchangeInfo, público).
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

log = logging.getLogger(__name__)

# símbolo: (nombre, desde, tick, paso de cantidad, orden mínima USDT, margen de mantenimiento %)
_BASE: dict[str, tuple[str, str, float, float, float, float]] = {
    "DOGEUSDT": ("Dogecoin", "2020-07", 0.00001, 1, 5, 0.65),
    "BTCUSDT": ("Bitcoin", "2020-01", 0.1, 0.001, 100, 0.40),
    "ETHUSDT": ("Ethereum", "2020-01", 0.01, 0.001, 20, 0.40),
    "SOLUSDT": ("Solana", "2020-09", 0.01, 0.01, 5, 0.65),
    "XRPUSDT": ("XRP", "2020-01", 0.0001, 0.1, 5, 0.65),
    "BNBUSDT": ("BNB", "2020-02", 0.01, 0.01, 5, 0.65),
    "ADAUSDT": ("Cardano", "2020-01", 0.0001, 1, 5, 0.65),
    "LINKUSDT": ("Chainlink", "2020-01", 0.001, 0.01, 5, 0.65),
    "AVAXUSDT": ("Avalanche", "2020-09", 0.001, 1, 5, 0.65),
    "LTCUSDT": ("Litecoin", "2020-01", 0.01, 0.001, 5, 0.65),
    "BCHUSDT": ("Bitcoin Cash", "2020-01", 0.01, 0.001, 5, 0.65),
    "TRXUSDT": ("TRON", "2020-01", 0.00001, 1, 5, 0.65),
}

_lock = threading.Lock()
_override: dict[str, dict] = {}  # reglas actualizadas desde Binance (si se pudo)


def symbols() -> list[str]:
    return list(_BASE)


def _asset(symbol: str) -> str:
    return symbol[:-4] if symbol.endswith("USDT") else symbol


def spec(symbol: str) -> dict:
    """Reglas de una moneda. Si no está en la lista, devuelve las de DOGE con el nombre del activo."""
    symbol = str(symbol).upper()
    name, since, tick, step, min_not, mmr = _BASE.get(symbol, _BASE["DOGEUSDT"])
    out = {"symbol": symbol, "asset": _asset(symbol), "name": name if symbol in _BASE else symbol, "since": since,
           "tick": tick, "qty_step": step, "min_notional": min_not, "mmr_pct": mmr, "known": symbol in _BASE}
    with _lock:
        out.update(_override.get(symbol, {}))
    return out


def all_specs() -> list[dict]:
    return [spec(s) for s in _BASE]


def apply_exchange_info(info: dict) -> int:
    """Toma tick, paso y mínimo de la respuesta de /fapi/v1/exchangeInfo. Devuelve cuántas monedas actualizó."""
    n = 0
    for s in info.get("symbols", []):
        sym = s.get("symbol")
        if sym not in _BASE:
            continue
        upd = {}
        for f in s.get("filters", []):
            try:
                if f.get("filterType") == "PRICE_FILTER":
                    upd["tick"] = float(f["tickSize"])
                elif f.get("filterType") == "LOT_SIZE":
                    upd["qty_step"] = float(f["stepSize"])
                elif f.get("filterType") == "MIN_NOTIONAL":
                    upd["min_notional"] = float(f.get("notional") or f.get("minNotional"))
            except (KeyError, TypeError, ValueError):
                continue
        if upd:
            with _lock:
                _override[sym] = upd
            n += 1
    return n


def load_cache(path: Path) -> None:
    try:
        apply_exchange_info(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass


def refresh_from_binance(cache: Path | None = None, timeout: float = 10.0) -> int:
    """Intenta leer las reglas públicas de Binance (sin claves). Si falla, se quedan las de la tabla."""
    try:
        import httpx

        r = httpx.get("https://fapi.binance.com/fapi/v1/exchangeInfo", timeout=timeout)
        r.raise_for_status()
        info = r.json()
    except Exception as exc:  # sin conexión, bloqueo por país, etc.
        log.info("No se pudieron actualizar las reglas de las monedas desde Binance: %s", exc)
        return 0
    n = apply_exchange_info(info)
    if cache is not None and n:
        try:
            slim = {"symbols": [s for s in info.get("symbols", []) if s.get("symbol") in _BASE]}
            cache.write_text(json.dumps(slim), encoding="utf-8")
        except OSError:
            pass
    return n
