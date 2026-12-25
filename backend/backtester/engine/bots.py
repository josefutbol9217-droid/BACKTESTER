"""Bots guardados (JSON) y último resultado de cada uno."""

from __future__ import annotations

import csv
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

import numpy as np

from ..paths import app_state_dir
from .grid import GridConfig, fills_rows

_lock = threading.Lock()


def bots_dir() -> Path:
    d = app_state_dir() / "bots"
    d.mkdir(parents=True, exist_ok=True)
    return d


def results_dir() -> Path:
    d = app_state_dir() / "resultados"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_id(bot_id: str) -> str:
    if not re.fullmatch(r"[a-f0-9]{8,32}", bot_id or ""):
        raise KeyError(bot_id)
    return bot_id


def _write_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def list_bots() -> list[dict]:
    out = []
    for p in sorted(bots_dir().glob("*.json")):
        try:
            b = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        res = results_dir() / f"{b['id']}.json"
        last = None
        if res.exists():
            try:
                last = json.loads(res.read_text(encoding="utf-8")).get("summary")
            except (OSError, ValueError):
                pass
        out.append({"id": b["id"], "type": b["type"], "name": b["config"].get("name"), "symbol": b["config"].get("symbol", "DOGEUSDT"), "updated": b.get("updated"),
                    "last": None if last is None else {k: last.get(k) for k in ("pnl_pct", "pnl", "profitable", "liquidated")}})
    out.sort(key=lambda b: b.get("updated") or 0, reverse=True)
    return out


def get_bot(bot_id: str) -> dict:
    p = bots_dir() / f"{_safe_id(bot_id)}.json"
    if not p.exists():
        raise KeyError(bot_id)
    return json.loads(p.read_text(encoding="utf-8"))


def save_bot(config: dict, bot_id: str | None = None) -> dict:
    cfg = GridConfig.from_dict(config)
    with _lock:
        if bot_id is None:
            bot_id = uuid.uuid4().hex[:12]
        else:
            _safe_id(bot_id)
        bot = {"id": bot_id, "type": "grid", "config": cfg.to_dict(), "updated": time.time()}
        _write_json(bots_dir() / f"{bot_id}.json", bot)
    return bot


def delete_bot(bot_id: str) -> None:
    _safe_id(bot_id)
    for p in (bots_dir() / f"{bot_id}.json", results_dir() / f"{bot_id}.json", results_dir() / f"{bot_id}.npz"):
        p.unlink(missing_ok=True)


# --- resultados ----------------------------------------------------------------------------------
def save_result(bot_id: str, result: dict) -> None:
    _safe_id(bot_id)
    fills = result["_fills"]
    public = {k: v for k, v in result.items() if k != "_fills"}
    public["n_fills"] = int(fills["time"].shape[0])
    public["saved"] = time.time()
    with _lock:
        np.savez(results_dir() / f"{bot_id}.npz", **fills)
        _write_json(results_dir() / f"{bot_id}.json", public)


def load_result(bot_id: str) -> dict | None:
    p = results_dir() / f"{_safe_id(bot_id)}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def load_fills(bot_id: str) -> dict | None:
    p = results_dir() / f"{_safe_id(bot_id)}.npz"
    if not p.exists():
        return None
    with np.load(p) as z:
        return {k: z[k] for k in z.files}


def fills_page(bot_id: str, offset: int, limit: int, kind: str | None = None) -> dict:
    fills = load_fills(bot_id)
    if fills is None:
        return {"total": 0, "rows": []}
    if kind == "especiales":  # todo lo que no es una orden normal del grid
        sel = np.nonzero(fills["kind"] != 0)[0]
        fills = {k: v[sel] for k, v in fills.items()}
    total = int(fills["time"].shape[0])
    rows = list(fills_rows(fills, max(0, offset), max(1, min(limit, 1000))))
    return {"total": total, "rows": rows}


def export_csv(bot_id: str, folder: Path) -> Path:
    bot = get_bot(bot_id)
    fills = load_fills(bot_id)
    if fills is None:
        raise ValueError("Ese bot todavía no tiene resultados")
    name = re.sub(r"[^\w\- ]+", "", bot["config"].get("name") or "bot").strip() or "bot"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"Backtest {name} {time.strftime('%Y-%m-%d %H%M')}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["n", "fecha_utc", "tipo", "lado", "precio", "cantidad_DOGE", "valor_USDT", "grid", "pnl_realizado_USDT"])
        for r in fills_rows(fills):
            w.writerow([
                r["n"], time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(r["time"])), r["kind"], r["side"],
                f"{r['price']:.8f}".replace(".", ","), f"{r['qty']:.4f}".replace(".", ","),
                f"{r['value']:.4f}".replace(".", ","), r["grid"] or "", f"{r['realized']:.6f}".replace(".", ","),
            ])
    return path
