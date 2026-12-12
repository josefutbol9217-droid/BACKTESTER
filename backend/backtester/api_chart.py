"""Rutas del gráfico principal: velas con indicadores y la disposición guardada."""

from __future__ import annotations

import json
import math
import os

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .api_data import service
from .data.datasets import ALL_TFS
from .engine.strategy import INDICATORS, clean_indicators, compute_indicator, indicators_warmup
from .paths import app_state_dir

router = APIRouter(prefix="/api/chart")
MAX_CHART_INDICATORS = 12


class ChartIn(BaseModel):
    tf: str = "5m"
    symbol: str = "DOGEUSDT"
    end: int | None = None  # segundos UTC (exclusivo)
    limit: int = 5000
    indicators: list = []
    demo: bool = False


def _clean(values: np.ndarray) -> list:
    return [None if not math.isfinite(v) else round(float(v), 10) for v in values]


@router.post("/data")
def chart_data(body: ChartIn):
    if body.tf not in ALL_TFS:
        raise HTTPException(400, "Temporalidad desconocida")
    try:
        inds = clean_indicators(body.indicators, MAX_CHART_INDICATORS)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    limit = max(10, min(int(body.limit), 20000))
    warm = indicators_warmup(inds) if inds else 0
    if body.demo:
        from .server import demo_candles

        raw = demo_candles(min(limit + warm, 25000))
    else:
        raw = service().candles(body.symbol, body.tf, None if body.end is None else body.end * 1000, limit + warm)
    if raw is None or not raw["time"]:
        return {"available": False}
    bars = {k: np.asarray(raw[k], dtype=np.float64) for k in ("open", "high", "low", "close", "volume")}
    bars["time"] = np.asarray(raw["time"], dtype=np.int64) * 1000
    k = max(0, bars["time"].shape[0] - limit)
    out_inds = []
    for ind in inds:
        try:
            lines = compute_indicator(ind, bars)
        except Exception as exc:  # pragma: no cover - fórmulas probadas aparte
            out_inds.append({"id": ind["id"], "error": str(exc), "lines": []})
            continue
        out_inds.append({"id": ind["id"], "type": ind["type"], "params": ind["params"],
                         "lines": [{"key": key, "label": label, "values": _clean(lines[key][k:])}
                                   for key, label in INDICATORS[ind["type"]]["lines"]]})
    return {"available": True, "tf": body.tf, "demo": body.demo,
            **{c: raw[c][k:] for c in ("time", "open", "high", "low", "close", "volume")},
            "indicators": out_inds}


def _layout_path():
    return app_state_dir() / "grafico.json"


DEFAULT_LAYOUT = {"indicators": [{"id": "vol", "type": "volumen", "params": {"ma_length": 20}, "style": {}}]}


@router.get("/layout")
def get_layout():
    p = _layout_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return DEFAULT_LAYOUT


class LayoutIn(BaseModel):
    layout: dict


@router.put("/layout")
def put_layout(body: LayoutIn):
    lay = body.layout
    inds = lay.get("indicators") or []
    try:
        clean = clean_indicators(inds, MAX_CHART_INDICATORS)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    styles = [i.get("style") if isinstance(i.get("style"), dict) else {} for i in inds]
    data = {"indicators": [{**c, "style": s} for c, s in zip(clean, styles)]}
    text = json.dumps(data, ensure_ascii=False)
    if len(text) > 100_000:
        raise HTTPException(400, "La configuración del gráfico es demasiado grande")
    p = _layout_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)
    return data
