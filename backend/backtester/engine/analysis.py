"""Paquete de análisis de una estrategia (un .zip con todo lo que se ve en pantalla, en archivos legibles).

Sirve para revisar a fondo una estrategia fuera del programa: configuración, resumen, curva de capital,
operaciones con su máximo a favor / en contra y cuándo ocurrió, las velas con los indicadores alrededor de
cada operación, la última optimización y unas simulaciones aproximadas de salidas alternativas
(take profit fijo, stop a break-even y trailing) hechas sobre el recorrido real de cada operación.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import time
import zipfile
from pathlib import Path

import numpy as np

from ..data.repo import Repo
from . import signal_kernel as K
from .strategy import INDICATORS, REASONS, TF_MS, StrategyConfig, compute_indicators, htf_list, load_bars, load_htf, trade_rows, warmup_bars

BEFORE = 30          # velas antes de la entrada
AFTER = 30           # velas después de la salida
MAX_INSIDE = 600     # velas dentro de la operación (si dura más, se agrupan)
MAX_TRADES_CANDLES = 1500
TP_LEVELS = (0.5, 1, 1.5, 2, 3, 4, 5, 7.5, 10, 15, 20)
BE_LEVELS = (0.3, 0.5, 1, 1.5, 2, 3, 5)
TRAIL_LEVELS = (0.5, 1, 1.5, 2, 3, 5, 7.5, 10)


def _t(ms) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(int(ms) // 1000))


def _r(v, d=8):
    if v is None:
        return None
    v = float(v)
    return None if not math.isfinite(v) else round(v, d)


def _jd(o):
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    raise TypeError(type(o).__name__)


def _csv(rows: list[list], header: list[str]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=",", lineterminator="\n")
    w.writerow(header)
    for r in rows:
        w.writerow(["" if v is None else v for v in r])
    return buf.getvalue().encode("utf-8")


# --- recorrido de cada operación --------------------------------------------------------------------
def _paths(tr: np.ndarray, t: np.ndarray) -> list[tuple[int, int, int]]:
    """Velas en las que cada operación estuvo abierta: (inicio, fin sin la vela de salida, fin con ella).

    Si la salida fue en la apertura (señal), la vela de salida no cuenta; si fue dentro de la vela
    (SL, TP, trailing, liquidación), la vela de salida cuenta para el máximo a favor / en contra.
    """
    out = []
    for r in tr:
        i0 = max(int(np.searchsorted(t, r[K.T_ET], "right")) - 1, 0)
        i1 = max(int(np.searchsorted(t, r[K.T_XT], "right")) - 1, i0 + 1)
        at_open = int(r[K.T_REASON]) in (K.R_SIGNAL, K.R_REVERSE, K.R_END)
        out.append((i0, i1, i1 if at_open else min(i1 + 1, t.shape[0])))
    return out


def _alt_exits(tr, bars, paths, taker: float):
    """Simula salidas alternativas con velas (aproximado: dentro de una vela se asume lo peor primero)."""
    hi, lo = bars["high"], bars["low"]
    side = tr[:, K.T_SIDE]
    q = tr[:, K.T_QTY]
    ep = tr[:, K.T_EP]
    actual = tr[:, K.T_PNL]

    def pnl_at(j, x):
        return side[j] * q[j] * (x - ep[j]) - q[j] * ep[j] * taker - q[j] * x * taker

    def run(rule) -> dict:
        tot, wins, changed = 0.0, 0, 0
        for j, (i0, i1, _) in enumerate(paths):
            x = rule(j, i0, i1)
            p = actual[j] if x is None else pnl_at(j, x)
            changed += x is not None
            tot += float(p)
            wins += int(p > 0)
        n = len(paths)
        return {"pnl_total": round(tot, 4), "ganadoras": wins, "perdedoras": n - wins,
                "aciertos_pct": round(wins / n * 100, 2) if n else None, "operaciones_cambiadas": changed}

    def fav(j, i):
        return hi[i] if side[j] > 0 else lo[i]

    def adv(j, i):
        return lo[i] if side[j] > 0 else hi[i]

    def tp(pct):
        def rule(j, i0, i1):
            target = ep[j] * (1 + side[j] * pct / 100)
            for i in range(i0, i1):
                if side[j] * (fav(j, i) - target) >= 0:
                    return target
            return None
        return rule

    def be(pct):
        def rule(j, i0, i1):
            trig = ep[j] * (1 + side[j] * pct / 100)
            stop = ep[j] * (1 + side[j] * 2 * taker)   # entrada + comisiones de ida y vuelta
            armed = False
            for i in range(i0, i1):
                if armed and side[j] * (adv(j, i) - stop) <= 0:
                    return stop
                if side[j] * (fav(j, i) - trig) >= 0:
                    armed = True
            return None
        return rule

    def trail(pct):
        def rule(j, i0, i1):
            peak = ep[j]
            for i in range(i0, i1):
                stop = peak * (1 - side[j] * pct / 100)
                if side[j] * (adv(j, i) - stop) <= 0:
                    return stop
                f = fav(j, i)
                if side[j] * (f - peak) > 0:
                    peak = f
            return None
        return rule

    base = {"pnl_total": round(float(actual.sum()), 4), "ganadoras": int((actual > 0).sum()),
            "perdedoras": int((actual <= 0).sum())}
    return {
        "nota": ("Aproximado con las velas de la estrategia: si en una vela se tocan dos precios, se asume lo peor "
                 "primero. Se mantienen las salidas originales (señal, SL, liquidación) cuando ocurren antes. "
                 "Comisiones taker en ambas puntas; sin funding."),
        "real": base,
        "take_profit_fijo_pct": {str(p): run(tp(p)) for p in TP_LEVELS},
        "stop_a_break_even_al_ganar_pct": {str(p): run(be(p)) for p in BE_LEVELS},
        "trailing_desde_la_entrada_pct": {str(p): run(trail(p)) for p in TRAIL_LEVELS},
    }


# --- paquete --------------------------------------------------------------------------------------
def build_package(repo: Repo, strategy: dict, result: dict, trades: np.ndarray, optimization: dict | None) -> bytes:
    rcfg = result["config"]
    cfg = StrategyConfig.from_dict(rcfg)
    tf_ms = TF_MS[cfg.timeframe]
    files: dict[str, bytes] = {}
    warn = []

    files["estrategia.json"] = json.dumps({"guardada": strategy["config"], "usada_en_el_resultado": rcfg},
                                          ensure_ascii=False, indent=2, default=_jd).encode("utf-8")
    files["resultado.json"] = json.dumps({"resumen": result["summary"], "avisos": result.get("warnings", []),
                                          "guardado": _t(result.get("saved", 0) * 1000)},
                                         ensure_ascii=False, indent=2, default=_jd).encode("utf-8")
    eq = result.get("equity") or {}
    if eq.get("time"):
        files["curva_capital.csv"] = _csv(
            [[_t(t * 1000), e, d, b] for t, e, d, b in zip(eq["time"], eq["equity"], eq["drawdown_pct"], eq["buy_hold"])],
            ["tiempo_utc", "capital_USDT", "drawdown_pct", "comprar_y_mantener_USDT"])
    if optimization:
        files["optimizacion.json"] = json.dumps(optimization, ensure_ascii=False, indent=2, default=_jd).encode("utf-8")

    # velas e indicadores de todo el periodo
    bars = None
    if trades.shape[0]:
        start = int(trades[:, K.T_ET].min()) - (BEFORE + warmup_bars(cfg)) * tf_ms
        end = int(trades[:, K.T_XT].max()) + (AFTER + 2) * tf_ms
        bars = load_bars(repo, cfg, start, end)
        if bars is None:
            warn.append("No se encontraron las velas descargadas: el paquete va sin velas ni simulaciones.")
    lines: list[tuple[str, np.ndarray]] = []
    if bars is not None:
        inds = compute_indicators(cfg, bars, load_htf(repo, cfg, int(bars["time"][0]), end) if htf_list(cfg) else None)
        for ind in cfg.indicators:
            for key, _label in INDICATORS[ind["type"]]["lines"]:
                a = np.asarray(inds[ind["id"]][key], dtype=np.float64)
                if np.isfinite(a).any():
                    lines.append((f"{ind['id']}_{ind['type']}_{key}", a))

    rows = list(trade_rows(trades, tf_ms=tf_ms))
    paths = _paths(trades, bars["time"]) if bars is not None else None

    # operaciones
    head = ["n", "lado", "entrada_utc", "precio_entrada", "salida_utc", "precio_salida", "motivo_salida", "cantidad_DOGE",
            "recompras", "precio_entrada_inicial", "margen_USDT", "resultado_USDT", "resultado_pct_precio", "comisiones_USDT", "funding_USDT",
            "max_a_favor_USDT", "max_a_favor_pct_precio", "precio_max_a_favor", "momento_max_a_favor_utc",
            "max_en_contra_USDT", "max_en_contra_pct_precio", "precio_max_en_contra", "momento_max_en_contra_utc",
            "en_contra_antes_del_max_a_favor_pct", "captura_pct_del_max", "estuvo_en_positivo", "velas",
            "acumulado_USDT", "notas"]
    for name, _a in lines:
        head += [f"{name}_entrada", f"{name}_en_max_a_favor", f"{name}_salida"]
    out_rows = []
    for j, r in enumerate(rows):
        tr = trades[j]
        side = 1 if r["side"] == "long" else -1
        ep = r["entry_price"]
        fee_rt = 2 * cfg.fee_taker_pct / 100
        fav_pct = side * (tr[K.T_BEST] - ep) / ep * 100
        adv_pct = side * (tr[K.T_WORST] - ep) / ep * 100
        real_pct = side * (r["exit_price"] - ep) / ep * 100
        t_best = t_worst = None
        adv_before = None
        ib = ix = None
        if paths is not None:
            i0, _, i1 = paths[j]
            seg = slice(i0, max(i1, i0 + 1))
            f = bars["high"][seg] if side > 0 else bars["low"][seg]
            a = bars["low"][seg] if side > 0 else bars["high"][seg]
            kb = int(np.argmax(f)) if side > 0 else int(np.argmin(f))
            kw = int(np.argmin(a)) if side > 0 else int(np.argmax(a))
            ib = i0 + kb
            t_best = _t(bars["time"][ib])
            t_worst = _t(bars["time"][i0 + kw])
            pre = a[: kb + 1]
            adv_before = side * ((pre.min() if side > 0 else pre.max()) - ep) / ep * 100
            ix = min(int(np.searchsorted(bars["time"], tr[K.T_XT], "right")) - 1, bars["time"].shape[0] - 1)
        row = [r["n"], r["side"], _t(r["entry_time"] * 1000), ep, _t(r["exit_time"] * 1000), r["exit_price"], r["reason"],
               _r(r["qty"], 4), r["adds"], r["first_entry_price"], _r(r["margin"], 6), _r(r["pnl"], 6), _r(real_pct, 4), _r(r["fees"], 6),
               _r(r["funding"], 6), _r(r["runup"], 6), _r(fav_pct, 4), _r(tr[K.T_BEST]), t_best,
               _r(r["drawdown"], 6), _r(adv_pct, 4), _r(tr[K.T_WORST]), t_worst, _r(adv_before, 4),
               _r(real_pct / fav_pct * 100, 1) if fav_pct > 0 else None,
               "si" if fav_pct > fee_rt * 100 else "no", r["bars"], _r(r["cum_pnl"], 6), r["notes"]]
        if paths is not None:
            i0 = paths[j][0]
            for _name, a in lines:
                row += [_r(a[max(i0 - 1, 0)], 6), _r(a[ib], 6), _r(a[max(ix - 1, 0)], 6)]
        out_rows.append(row)
    files["operaciones.csv"] = _csv(out_rows, head)

    # velas alrededor de cada operación
    if paths is not None:
        n_out = min(len(paths), MAX_TRADES_CANDLES)
        if len(paths) > n_out:
            warn.append(f"velas_operaciones.csv solo trae las primeras {n_out} operaciones.")
        vrows = []
        T, O, H, L, C, V = (bars[k] for k in ("time", "open", "high", "low", "close", "volume"))
        n_bars = T.shape[0]
        for j in range(n_out):
            i0, i1, _ = paths[j]
            n = j + 1

            def emit(a, b, phase, agg=1):
                for s in range(a, b, agg):
                    e = min(s + agg, b)
                    if s >= n_bars:
                        break
                    e = min(e, n_bars)
                    vrows.append([n, phase, _t(T[s]), O[s], H[s:e].max(), L[s:e].min(), C[e - 1], _r(V[s:e].sum(), 2)]
                                 + [_r(a_[e - 1], 6) for _nm, a_ in lines])

            emit(max(i0 - BEFORE, 0), i0, "antes")
            inside = max(i1 - i0 + 1, 1)
            emit(i0, i0 + inside, "dentro", max(1, math.ceil(inside / MAX_INSIDE)))
            emit(i0 + inside, i0 + inside + AFTER, "despues")
        files["velas_operaciones.csv"] = _csv(
            vrows, ["n_operacion", "fase", "tiempo_utc", "open", "high", "low", "close", "volumen"] + [nm for nm, _ in lines])
        files["salidas_alternativas.json"] = json.dumps(
            _alt_exits(trades, bars, paths, cfg.fee_taker_pct / 100), ensure_ascii=False, indent=2, default=_jd).encode("utf-8")

    # resumen de captura
    if rows:
        fav = trades[:, K.T_SIDE] * (trades[:, K.T_BEST] - trades[:, K.T_EP]) / trades[:, K.T_EP] * 100
        real = trades[:, K.T_SIDE] * (trades[:, K.T_XP] - trades[:, K.T_EP]) / trades[:, K.T_EP] * 100
        losers = trades[:, K.T_PNL] <= 0
        capture = {
            "operaciones": len(rows),
            "max_a_favor_promedio_pct": _r(fav.mean(), 4),
            "resultado_promedio_pct": _r(real.mean(), 4),
            "captura_promedio_pct_del_max": _r(real.sum() / fav.sum() * 100, 2) if fav.sum() > 0 else None,
            "perdedoras": int(losers.sum()),
            "perdedoras_que_estuvieron_en_positivo": int((losers & (fav > 2 * cfg.fee_taker_pct)).sum()),
            "max_a_favor_mediana_de_perdedoras_pct": _r(np.median(fav[losers]), 4) if losers.any() else None,
        }
    else:
        capture = {"operaciones": 0}

    files["LEEME.txt"] = _readme(cfg, strategy, result, capture, warn, list(files)).encode("utf-8")
    files["captura.json"] = json.dumps(capture, ensure_ascii=False, indent=2, default=_jd).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in ["LEEME.txt"] + [f for f in files if f != "LEEME.txt"]:
            z.writestr(name, files[name])
    return buf.getvalue()


def _readme(cfg, strategy, result, capture, warn, names) -> str:
    s = result["summary"]
    lines = [
        f"Paquete de análisis — estrategia «{cfg.name}» ({cfg.symbol} futuros USDⓈ-M, velas de {cfg.timeframe})",
        f"Creado: {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}",
        f"Periodo: {cfg.start} → {cfg.end} · apalancamiento ×{cfg.leverage:g} · capital {cfg.capital:g} USDT",
        f"Resultado: {s['pnl_pct']:+.2f} % · {s['all']['trades']} operaciones · drawdown máx. {s['max_dd_pct']:.2f} %",
        "",
        "Archivos:",
        "  estrategia.json             configuración (la guardada y la que se usó en el resultado)",
        "  resultado.json              resumen completo (lo de la pestaña Resultado)",
        "  curva_capital.csv           capital, drawdown y comprar y mantener",
        "  operaciones.csv             lista de operaciones con máximo a favor / en contra, cuándo pasó,",
        "                              (con recompras, precio_entrada es el promedio)",
        "                              qué parte del máximo se capturó y el valor de cada indicador en la",
        "                              entrada, en el máximo a favor y en la salida",
        "  velas_operaciones.csv       velas e indicadores desde 30 velas antes de cada entrada hasta 30",
        "                              después de la salida (fase antes/dentro/despues; si la operación es",
        "                              muy larga, las velas de dentro se agrupan)",
        "  salidas_alternativas.json   simulación aproximada con take profit fijo, stop a break-even y",
        "                              trailing, comparada con el resultado real",
        "  captura.json                cuánto del movimiento a favor se capturó en promedio",
        "  optimizacion.json           la última optimización (si hay)",
        "",
        "Notas: precios en USDT por DOGE, horas en UTC. Los % de precio son el movimiento del precio desde la",
        "entrada (sin apalancamiento); multiplica por el apalancamiento para el % sobre el margen.",
    ]
    if capture.get("operaciones"):
        lines += ["", "Captura:", f"  máximo a favor promedio {capture['max_a_favor_promedio_pct']} % · "
                  f"resultado promedio {capture['resultado_promedio_pct']} % · "
                  f"perdedoras que estuvieron en positivo: {capture['perdedoras_que_estuvieron_en_positivo']} de "
                  f"{capture['perdedoras']}"]
    if warn:
        lines += ["", "Avisos:"] + [f"  - {w}" for w in warn]
    return "\n".join(lines) + "\n"


def export_package(repo: Repo, sid: str, folder: Path) -> Path:
    from . import strategies

    s = strategies.get_strategy(sid)
    res = strategies.load_result(sid)
    tr = strategies.load_trades(sid)
    if res is None or tr is None:
        raise ValueError("Esa estrategia todavía no tiene resultados: córrela primero")
    data = build_package(repo, s, res, tr, strategies.load_optimization(sid))
    name = re.sub(r"[^\w\- ]+", "", s["config"].get("name") or "estrategia").strip() or "estrategia"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"Analisis {name} {time.strftime('%Y-%m-%d %H%M')}.zip"
    path.write_bytes(data)
    return path
