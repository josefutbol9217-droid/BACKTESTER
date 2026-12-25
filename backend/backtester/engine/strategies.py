"""Estrategias guardadas (JSON por nombre) y el último resultado de cada una."""

from __future__ import annotations

import csv
import json
import re
import time
import uuid
from pathlib import Path

import numpy as np

from ..paths import app_state_dir
from .bots import _lock, _safe_id, _write_json, results_dir
from .strategy import TF_MS, StrategyConfig, trade_rows


def strategies_dir() -> Path:
    d = app_state_dir() / "estrategias"
    d.mkdir(parents=True, exist_ok=True)
    return d


def list_strategies() -> list[dict]:
    out = []
    for p in strategies_dir().glob("*.json"):
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        last = None
        res = results_dir() / f"{s['id']}.json"
        if res.exists():
            try:
                last = json.loads(res.read_text(encoding="utf-8")).get("summary")
            except (OSError, ValueError):
                pass
        out.append({"id": s["id"], "name": s["config"].get("name"), "symbol": s["config"].get("symbol", "DOGEUSDT"), "timeframe": s["config"].get("timeframe"),
                    "updated": s.get("updated"),
                    "last": None if last is None else {k: last.get(k) for k in ("pnl_pct", "pnl", "profitable")}})
    out.sort(key=lambda b: b.get("updated") or 0, reverse=True)
    return out


def get_strategy(sid: str) -> dict:
    p = strategies_dir() / f"{_safe_id(sid)}.json"
    if not p.exists():
        raise KeyError(sid)
    return json.loads(p.read_text(encoding="utf-8"))


def save_strategy(config: dict, sid: str | None = None) -> dict:
    cfg = StrategyConfig.from_dict(config)
    with _lock:
        if sid is None:
            sid = uuid.uuid4().hex[:12]
        else:
            _safe_id(sid)
        s = {"id": sid, "type": "estrategia", "config": cfg.to_dict(), "updated": time.time()}
        _write_json(strategies_dir() / f"{sid}.json", s)
    return s


def delete_strategy(sid: str) -> None:
    _safe_id(sid)
    for p in (strategies_dir() / f"{sid}.json", results_dir() / f"{sid}.json", results_dir() / f"{sid}.npz",
              results_dir() / f"{sid}_opt.json"):
        p.unlink(missing_ok=True)


def save_result(sid: str, result: dict) -> None:
    _safe_id(sid)
    tr = result["_trades"]
    public = {k: v for k, v in result.items() if k != "_trades"}
    public["n_trades"] = int(tr.shape[0])
    public["saved"] = time.time()
    with _lock:
        np.savez(results_dir() / f"{sid}.npz", trades=tr)
        _write_json(results_dir() / f"{sid}.json", public)


def load_result(sid: str) -> dict | None:
    p = results_dir() / f"{_safe_id(sid)}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def load_trades(sid: str) -> np.ndarray | None:
    p = results_dir() / f"{_safe_id(sid)}.npz"
    if not p.exists():
        return None
    with np.load(p) as z:
        return z["trades"]


def trades_page(sid: str, offset: int, limit: int, side: str | None = None, only_flagged: bool = False) -> dict:
    tr = load_trades(sid)
    if tr is None:
        return {"total": 0, "rows": []}
    rows = list(trade_rows(tr))
    if side in ("long", "short"):
        rows = [r for r in rows if r["side"] == side]
    if only_flagged:
        rows = [r for r in rows if r["flagged"]]
    offset = max(0, offset)
    return {"total": len(rows), "rows": rows[offset: offset + max(1, min(limit, 1000))]}


def export_csv(sid: str, folder: Path) -> Path:
    s = get_strategy(sid)
    tr = load_trades(sid)
    if tr is None:
        raise ValueError("Esa estrategia todavía no tiene resultados")
    name = re.sub(r"[^\w\- ]+", "", s["config"].get("name") or "estrategia").strip() or "estrategia"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"Estrategia {name} {time.strftime('%Y-%m-%d %H%M')}.csv"
    num = lambda v, d: "" if v is None else f"{v:.{d}f}".replace(".", ",")  # noqa: E731
    fmt_t = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t))  # noqa: E731
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["n", "lado", "entrada_utc", "precio_entrada", "salida_utc", "precio_salida", "cantidad_DOGE",
                    "valor_USDT", "margen_USDT", "resultado_USDT", "resultado_%_margen", "comisiones_USDT",
                    "funding_USDT", "maxima_ganancia_USDT", "maxima_perdida_USDT", "velas", "motivo_salida",
                    "acumulado_USDT", "notas"])
        for r in trade_rows(tr, tf_ms=TF_MS.get(s["config"].get("timeframe"), 60_000)):
            w.writerow([r["n"], r["side"], fmt_t(r["entry_time"]), num(r["entry_price"], 8), fmt_t(r["exit_time"]),
                        num(r["exit_price"], 8), num(r["qty"], 4), num(r["value"], 4), num(r["margin"], 4),
                        num(r["pnl"], 6), num(r["pnl_pct"], 4), num(r["fees"], 6), num(r["funding"], 6),
                        num(r["runup"], 6), num(r["drawdown"], 6), r["bars"], r["reason"], num(r["cum_pnl"], 6),
                        r["notes"]])
    return path


def save_optimization(sid: str, result: dict) -> None:
    _safe_id(sid)
    with _lock:
        _write_json(results_dir() / f"{sid}_opt.json", {**result, "saved": time.time()})


def load_optimization(sid: str) -> dict | None:
    p = results_dir() / f"{_safe_id(sid)}_opt.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))
