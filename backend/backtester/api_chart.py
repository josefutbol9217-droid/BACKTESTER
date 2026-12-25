"""Rutas del gráfico principal: velas con indicadores y la disposición guardada."""

from __future__ import annotations

import json
import math
import os

import numpy as np
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .api_data import service
from .data.bars import resample
from .data.datasets import ALL_TFS
from .engine.strategy import (
    TF_MS,
    active_lines,
    align_htf,
    clean_indicators,
    compute_indicator,
    indicators_warmup,
)
from .paths import app_state_dir

router = APIRouter(prefix="/api/chart")
MAX_CHART_INDICATORS = 12
MAX_TFS = 8


def clean_tfs(value) -> list[str]:
    """Temporalidades extra de un indicador (vista multi-temporalidad), en orden de menor a mayor."""
    if not isinstance(value, list):
        return []
    return [tf for tf in ALL_TFS if tf in value][:MAX_TFS]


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
    for ind, given in zip(inds, body.indicators):
        tfs = clean_tfs(given.get("tfs"))
        try:
            events = None
            if not tfs:
                lines = compute_indicator(ind, bars)
                rows = [{"key": key, "label": label, "values": _clean(lines[key][k:])}
                        for key, label in active_lines(ind)]
                if "_eventos" in lines:
                    events = _div_events(lines, bars, k, (ind.get("params") or {}).get("price_source", "cierre") == "mechas")
            else:
                rows = []
                for htf in tfs:
                    vals = _htf_lines(body, ind, bars, k, htf)
                    if vals is None:
                        continue
                    rows += [{"key": f"{key}@{htf}", "label": f"{label} {htf}", "tf": htf,
                              "values": _clean(vals[key])} for key, label in active_lines(ind)]
        except Exception as exc:  # pragma: no cover - fórmulas probadas aparte
            out_inds.append({"id": ind["id"], "error": str(exc), "lines": []})
            continue
        out_inds.append({"id": ind["id"], "type": ind["type"], "params": ind["params"], "tfs": tfs,
                         "lines": rows, **({"events": events} if events is not None else {})})
    return {"available": True, "tf": body.tf, "demo": body.demo, "symbol": body.symbol.upper(),
            **{c: raw[c][k:] for c in ("time", "open", "high", "low", "close", "volume")},
            "indicators": out_inds}


def _div_events(lines: dict, bars: dict, k: int, mechas: bool = False) -> dict:
    """Divergencias y cambios de tendencia visibles, con índices de vela contados desde la primera vela enviada."""
    r = lines["valor"]
    divs, trends = [], []
    for kind, a, b, at in lines["_eventos"].tolist():
        if abs(kind) == 1:
            if b < k:
                continue
            col = ("low" if kind > 0 else "high") if mechas else "close"
            divs.append({"side": "alcista" if kind > 0 else "bajista", "a": a - k, "b": b - k, "at": at - k,
                         "ra": round(float(r[a]), 4), "rb": round(float(r[b]), 4),
                         "pa": float(bars[col][a]), "pb": float(bars[col][b])})
        elif b >= k:
            trends.append({"side": ("alcista" if kind > 0 else "bajista") if abs(kind) == 2 else "fin", "at": b - k})
    return {"divergences": divs[-400:], "trends": trends[-400:]}


def _htf_lines(body: ChartIn, ind: dict, bars: dict, k: int, htf: str) -> dict | None:
    """Calcula el indicador en la temporalidad `htf` y lo alinea a las velas visibles del gráfico."""
    tf_ms, htf_ms = TF_MS[body.tf], TF_MS[htf]
    time = bars["time"][k:]
    if htf_ms < tf_ms:
        return None  # una temporalidad menor que la del gráfico no se puede dibujar vela a vela
    if htf_ms == tf_ms:
        lines = compute_indicator(ind, bars)
        return {key: v[k:] for key, v in lines.items()}
    warm = indicators_warmup([ind])
    if body.demo:
        hb = resample(bars, htf_ms)
    else:
        end_ms = int(time[-1]) + tf_ms
        count = int((end_ms - int(time[0])) // htf_ms) + warm + 2
        raw = service().candles(body.symbol, htf, end_ms, min(count, 60000))
        if raw is None or not raw["time"]:
            return {key: np.full(time.shape[0], np.nan) for key, _ in active_lines(ind)}
        hb = {c: np.asarray(raw[c], dtype=np.float64) for c in ("open", "high", "low", "close", "volume")}
        hb["time"] = np.asarray(raw["time"], dtype=np.int64) * 1000
    lines = compute_indicator(ind, hb)
    return {key: align_htf(time, tf_ms, hb["time"], htf_ms, v) for key, v in lines.items()}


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


DRAWING_TYPES = {"tendencia", "rayo", "extendida", "horizontal", "vertical", "canal", "rectangulo", "medir"}
MAX_DRAWINGS = 300


def clean_drawings(raw) -> list[dict]:
    """Dibujos del gráfico (líneas, canales…): puntos en tiempo (s, UTC) y precio. Se descarta lo inválido."""
    out = []
    if not isinstance(raw, list):
        return out
    for d in raw[:MAX_DRAWINGS]:
        if not isinstance(d, dict) or d.get("type") not in DRAWING_TYPES:
            continue
        pts = []
        for p in d.get("points") or []:
            try:
                t, pr = float(p["time"]), float(p["price"])
            except (KeyError, TypeError, ValueError):
                break
            if not (math.isfinite(t) and math.isfinite(pr)):
                break
            pts.append({"time": t, "price": pr})
        if not 1 <= len(pts) <= 3:
            continue
        color = d.get("color") if isinstance(d.get("color"), str) and len(d.get("color")) <= 30 else "#2962ff"
        try:
            width = min(6.0, max(1.0, float(d.get("width", 2))))
        except (TypeError, ValueError):
            width = 2.0
        out.append({"id": str(d.get("id", ""))[:40], "type": d["type"], "points": pts, "color": color, "width": width})
    return out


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
    data = {"indicators": [{**c, "style": s, "tfs": clean_tfs(i.get("tfs"))}
                           for c, s, i in zip(clean, styles, inds)],
            "drawings": clean_drawings(lay.get("drawings"))}  # dibujos de DOGEUSDT (como antes)
    # dibujos de las otras monedas, por símbolo
    other = lay.get("drawings_by") if isinstance(lay.get("drawings_by"), dict) else {}
    data["drawings_by"] = {str(k).upper()[:20]: clean_drawings(v) for k, v in list(other.items())[:40]
                           if str(k).upper() != "DOGEUSDT"}
    text = json.dumps(data, ensure_ascii=False)
    if len(text) > 400_000:
        raise HTTPException(400, "La configuración del gráfico es demasiado grande")
    p = _layout_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)
    return data
