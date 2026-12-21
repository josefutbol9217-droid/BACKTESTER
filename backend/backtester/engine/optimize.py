"""Optimizador: prueba todas las combinaciones de los valores elegidos y las ordena por resultado y riesgo.

Para no engañarse con el pasado, el periodo se parte en dos:
  * «entrenamiento» (por defecto el primer 70 %): ahí se prueban todas las combinaciones;
  * «comprobación» (el 30 % restante): las mejores se corren ahí, con datos que el optimizador no vio.
Una combinación que gana en el entrenamiento pero pierde en la comprobación probablemente solo
«se aprendió» el pasado.

Para ir rápido, todas las variantes usan velas de 1 m como datos finos (sin velas de 1 s) y los datos
se cargan una sola vez. Al elegir una combinación conviene correrla normal (con velas de 1 s).
"""

from __future__ import annotations

import copy
import itertools
import math
import time
from datetime import date, timedelta

from ..data.repo import Repo
from .grid import Cancelled
from .strategy import (
    INDICATORS,
    OPERATORS,
    TF_MS,
    StrategyConfig,
    load_bars,
    month_cache,
    run_strategy,
    warmup_bars,
)

MAX_COMBOS = 3000
MAX_PARAMS = 6
TOP_CHECK = 20
OBJECTIVES = {
    "ret_dd": "Ganancia ÷ drawdown (recomendado)",
    "pnl": "Ganancia neta",
    "pf": "Factor de beneficio",
    "sharpe": "Ratio de Sharpe",
}
RISK_PARAMS = {"leverage": ("Apalancamiento", 1, 125, "float"), "sl_value": ("Stop loss", 0, 1e9, "float"),
               "tp_value": ("Take profit", 0, 1e9, "float"), "trail_value": ("Trailing", 0, 1e9, "float"),
               "be_value": ("Break-even (ganancia que lo activa)", 0, 1e9, "float"),
               "dca_max": ("Recompras: máximo por operación", 0, 50, "int"),
               "dca_size_pct": ("Recompras: margen de la primera (% de la entrada)", 0.0001, 100000, "float"),
               "dca_mult": ("Recompras: multiplicador", 0.01, 100, "float"),
               "dca_min_dist_pct": ("Recompras: distancia mínima (%)", 0, 99, "float")}


# --- qué se puede optimizar ---------------------------------------------------------------------
def parameters(config: dict) -> list[dict]:
    """Lista de valores de la estrategia que se pueden variar (para armar el formulario)."""
    cfg = StrategyConfig.from_dict(config)
    out = []
    for ind in cfg.indicators:
        spec = INDICATORS[ind["type"]]
        for p in spec["params"]:
            if p["kind"] in ("int", "float"):
                out.append({"path": f"ind:{ind['id']}:{p['key']}", "label": f"{ind['id']} · {spec['label']} · {p['label']}",
                            "value": ind["params"][p["key"]], "kind": p["kind"], "min": p["min"], "max": p["max"]})
    for g, grp in cfg.rules.items():
        for i, c in enumerate(grp["conds"]):
            for side in ("right", "right2"):
                op = c.get(side)
                if isinstance(op, dict) and op.get("kind") == "num":
                    out.append({"path": f"cond:{g}:{i}:{side}",
                                "label": f"Regla {_GROUP_NAMES[g]} #{i + 1}: {_operand(c.get('left'))} "
                                + f"{OPERATORS.get(c.get('op'), c.get('op'))}" + (" (2.º número)" if side == "right2" else ""),
                                "value": op["value"], "kind": "float",
                                "min": -1e12, "max": 1e12})
    for key, (label, lo, hi, kind) in RISK_PARAMS.items():
        if key.startswith("dca_"):
            show = (not cfg.dca_steps and cfg.dca_max > 0
                    and bool(cfg.rules["long_add"]["conds"] or cfg.rules["short_add"]["conds"]))
        else:
            show = key == "leverage" or getattr(cfg, key.replace("_value", "_mode")) != "no"
        if show:
            out.append({"path": f"risk:{key}", "label": label, "value": getattr(cfg, key), "kind": kind, "min": lo, "max": hi})
    for k, st in enumerate(cfg.dca_steps):
        out.append({"path": f"dca:{k}:margin", "label": f"Recompra {k + 1} · margen ({'% del capital' if cfg.dca_margin_mode == 'pct' else 'USDT'})", "value": st["margin"],
                    "kind": "float", "min": 0.0001, "max": 1e9})
        out.append({"path": f"dca:{k}:dist_pct", "label": f"Recompra {k + 1} · distancia desde la entrada (%)",
                    "value": st["dist_pct"], "kind": "float", "min": 0.0001, "max": 99.9})
    return out


def _operand(op) -> str:
    if not isinstance(op, dict):
        return "?"
    if op.get("kind") == "ind":
        return f"{op.get('ind')} {op.get('line')}"
    if op.get("kind") == "price":
        return f"precio {op.get('field')}"
    return str(op.get("value"))


_GROUP_NAMES = {"long_entry": "entrada long", "long_exit": "salida long", "short_entry": "entrada short",
                "short_exit": "salida short", "long_add": "recompra long", "short_add": "recompra short"}


def apply_value(config: dict, path: str, value) -> dict:
    d = copy.deepcopy(config)
    kind, *rest = path.split(":")
    if kind == "ind":
        iid, key = rest
        for ind in d["indicators"]:
            if ind["id"] == iid:
                ind.setdefault("params", {})[key] = value
                return d
        raise ValueError(f"No existe el indicador {iid}")
    if kind == "cond":
        g, i, side = rest
        d["rules"][g]["conds"][int(i)][side]["value"] = value
        return d
    if kind == "dca":
        k, key = rest
        d["dca_steps"][int(k)][key] = value
        return d
    if kind == "risk" and rest[0] in RISK_PARAMS:
        d[rest[0]] = value
        return d
    raise ValueError(f"Valor desconocido: {path}")


def _values(p: dict, kind: str) -> list:
    try:
        a, b, step = float(p["from"]), float(p["to"]), float(p["step"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("Cada valor necesita «desde», «hasta» y «paso» numéricos") from None
    if step <= 0 or b < a:
        raise ValueError("«Hasta» debe ser mayor o igual que «desde» y el paso mayor que 0")
    n = int(math.floor((b - a) / step + 1e-9)) + 1
    if n > MAX_COMBOS:
        raise ValueError(f"Son {n} combinaciones solo en un valor; el máximo es {MAX_COMBOS}. Usa un paso más grande.")
    vals = [a + k * step for k in range(n)]
    if kind == "int":
        vals = sorted({int(round(v)) for v in vals})
    else:
        vals = [round(v, 10) for v in vals]
    return vals


def plan(config: dict, spec: dict) -> tuple[list[dict], list[list]]:
    """Revisa lo pedido y devuelve los parámetros y la lista de valores de cada uno."""
    avail = {p["path"]: p for p in parameters(config)}
    chosen = spec.get("params") or []
    if not chosen:
        raise ValueError("Elige al menos un valor para optimizar")
    if len(chosen) > MAX_PARAMS:
        raise ValueError(f"Como mucho {MAX_PARAMS} valores a la vez")
    params, grids = [], []
    for p in chosen:
        info = avail.get(p.get("path"))
        if info is None:
            raise ValueError(f"No se puede optimizar «{p.get('path')}»")
        vals = _values(p, info["kind"])
        bad = [v for v in vals if not info["min"] <= v <= info["max"]]
        if bad:
            raise ValueError(f"«{info['label']}» debe estar entre {info['min']} y {info['max']}")
        params.append(info)
        grids.append(vals)
    total = math.prod(len(g) for g in grids)
    if total > MAX_COMBOS:
        raise ValueError(f"Son {total} combinaciones; el máximo es {MAX_COMBOS}. Usa pasos más grandes o menos valores.")
    return params, grids


def score(s: dict, objective: str) -> float:
    if objective == "pnl":
        return s["pnl_pct"]
    if objective == "pf":
        pf = s["all"]["profit_factor"]
        return pf if pf is not None else (1e6 if s["all"]["trades"] else -1e9)
    if objective == "sharpe":
        return s["sharpe"] if s["sharpe"] is not None else -1e9
    return s["pnl_pct"] / max(s["max_dd_pct"], 1.0)


def _row(s: dict) -> dict:
    a = s["all"]
    return {"pnl_pct": s["pnl_pct"], "max_dd_pct": s["max_dd_pct"], "trades": a["trades"], "win_rate": a["win_rate"],
            "profit_factor": a["profit_factor"], "worst_adverse_pct": s.get("worst_adverse_pct"),
            "safe_leverage": s.get("safe_leverage"), "liquidations": s["liquidations"], "sharpe": s["sharpe"],
            "buy_hold_pct": s["buy_hold_pct"]}


def _split_day(start: str, end: str, pct: float) -> str:
    d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    days = (d1 - d0).days + 1
    k = max(1, min(days - 1, int(round(days * pct / 100))))
    return (d0 + timedelta(days=k)).isoformat()


# --- corrida -------------------------------------------------------------------------------------
def run_optimization(repo: Repo, job: dict, progress=None, cancelled=None) -> dict:
    t0 = time.perf_counter()
    config, spec = job["config"], job["spec"]
    base = StrategyConfig.from_dict(config)
    params, grids = plan(config, spec)
    objective = spec.get("objective", "ret_dd")
    if objective not in OBJECTIVES:
        raise ValueError("Objetivo desconocido")
    min_trades = int(spec.get("min_trades", 10))
    no_liq = bool(spec.get("exclude_liquidated", True))
    split_pct = float(spec.get("split_pct", 70))
    if not 0 <= split_pct <= 95:
        raise ValueError("La parte de entrenamiento debe estar entre 0 y 95 %")
    use_split = split_pct > 0 and base.start < base.end
    split = _split_day(base.start, base.end, split_pct) if use_split else None
    train_end = (date.fromisoformat(split) - timedelta(days=1)).isoformat() if split else base.end

    combos = list(itertools.product(*grids))
    # velas con el calentamiento más largo de todas las variantes
    warm = max(warmup_bars(StrategyConfig.from_dict(_apply_all(config, params, [max(g) for g in grids]))),
               warmup_bars(base))
    tf = TF_MS[base.timeframe]
    end_ms = min(base.end_ms(), (int(time.time() * 1000) // 86_400_000 + 1) * 86_400_000)
    if progress:
        progress(0.0, "Cargando datos…")
    bars = load_bars(repo, base, base.start_ms() - warm * tf, end_ms)
    if bars is None:
        raise ValueError("No hay velas descargadas en ese rango de fechas. Descárgalas en la pestaña «Datos».")
    months = month_cache(repo, base, bars["time"], end_ms, use_1s=False, cancelled=cancelled,
                         progress=(lambda f, m: progress(0.05 * f, m)) if progress else None)

    rows = []
    errors = 0
    t_loop = time.perf_counter()
    for k, values in enumerate(combos):
        if cancelled and cancelled():
            raise Cancelled()
        if progress and (k % 1 == 0):
            eta = ""
            if k:
                per = (time.perf_counter() - t_loop) / k
                eta = f" · faltan ≈ {_fmt_secs(per * (len(combos) - k + min(TOP_CHECK, len(combos))))}"
            progress(0.05 + 0.85 * k / len(combos), f"Combinación {k + 1} de {len(combos)}{eta}")
        d = _apply_all(config, params, values)
        d.update(end=train_end, use_1s=False)
        try:
            cfg = StrategyConfig.from_dict(d)
            s = run_strategy(repo, cfg, bars=bars, months_data=months, cancelled=cancelled)["summary"]
        except Cancelled:
            raise
        except ValueError:
            errors += 1
            continue
        row = {"values": list(values), "train": _row(s)}
        ok = s["all"]["trades"] >= min_trades and not (no_liq and s["liquidations"] > 0)
        row["valid"] = ok
        row["score"] = score(s, objective) if ok else None
        rows.append(row)

    ranked = sorted(rows, key=lambda r: (r["valid"], r["score"] if r["score"] is not None else -1e18), reverse=True)
    # comprobación con los datos que el optimizador no vio
    if split:
        top = [r for r in ranked if r["valid"]][:TOP_CHECK]
        for j, r in enumerate(top):
            if cancelled and cancelled():
                raise Cancelled()
            if progress:
                progress(0.9 + 0.1 * j / max(len(top), 1), f"Comprobando las mejores ({j + 1} de {len(top)})")
            d = _apply_all(config, params, r["values"])
            d.update(start=split, use_1s=False)
            try:
                s = run_strategy(repo, StrategyConfig.from_dict(d), bars=bars, months_data=months, cancelled=cancelled)
                r["test"] = _row(s["summary"])
            except ValueError:
                r["test"] = None
    base_values = [p["value"] for p in params]
    return {
        "params": [{"path": p["path"], "label": p["label"], "kind": p["kind"]} for p in params],
        "base_values": base_values,
        "objective": objective,
        "objective_label": OBJECTIVES[objective],
        "min_trades": min_trades,
        "exclude_liquidated": no_liq,
        "train": {"start": base.start, "end": train_end},
        "test": {"start": split, "end": base.end} if split else None,
        "combos": len(combos),
        "valid": sum(1 for r in rows if r["valid"]),
        "errors": errors,
        "rows": ranked[:500],
        "elapsed_s": round(time.perf_counter() - t0, 1),
        "strategy_name": base.name,
        "timeframe": base.timeframe,
        "leverage": base.leverage,
    }


def _apply_all(config: dict, params: list[dict], values) -> dict:
    d = config
    for p, v in zip(params, values):
        d = apply_value(d, p["path"], v)
    return d


def _fmt_secs(s: float) -> str:
    s = int(s)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s"
    return f"{s // 3600} h {s % 3600 // 60:02d} min"
