"""Estrategias por señales (modo manual): indicadores, reglas, simulación y métricas.

Una estrategia es un JSON con hasta 5 indicadores, cuatro grupos de reglas (entrada/salida long,
entrada/salida short) y la gestión de riesgo (tamaño, apalancamiento, SL, TP, trailing).
El modo código (fase 5) va a producir las mismas señales y usar el mismo motor.
"""

from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import date

import numpy as np

from .. import ta
from ..data.datasets import ALL_TFS, DERIVED_TFS, derived_kind
from ..data.repo import Repo
from ..data.store import month_bounds_ms
from ..symbols import spec
from . import signal_kernel as K
from .grid import DAY_MS, Cancelled, _day_ms, _day_ranges, _months, load_month

TF_MS = {"1m": 60_000, **{tf: m * 60_000 for tf, m in DERIVED_TFS.items()}}
MAX_INDICATORS = 5
MAX_CONDITIONS = 10

# --- catálogo de indicadores ---------------------------------------------------------------------
# Cada indicador: nombre, parámetros (clave, nombre, valor por defecto, mín, máx, tipo) y líneas que produce.
_SRC = {"key": "source", "label": "Fuente", "default": "close", "kind": "source"}
INDICATORS: dict[str, dict] = {
    "ema": {"label": "EMA (media exponencial)", "params": [
        {"key": "length", "label": "Periodo", "default": 20, "min": 1, "max": 2000, "kind": "int"}, _SRC],
        "lines": [["valor", "EMA"]]},
    "sma": {"label": "SMA (media simple)", "params": [
        {"key": "length", "label": "Periodo", "default": 50, "min": 1, "max": 2000, "kind": "int"}, _SRC],
        "lines": [["valor", "SMA"]]},
    "rsi": {"label": "RSI", "params": [
        {"key": "length", "label": "Periodo", "default": 14, "min": 1, "max": 500, "kind": "int"}, _SRC,
        {"key": "ma_type", "label": "Suavizado: tipo", "default": "sma", "kind": "select", "options": [
            ["ninguna", "Ninguno"], ["sma", "SMA"], ["sma_bb", "SMA + Bandas de Bollinger"], ["ema", "EMA"],
            ["smma", "SMMA (RMA)"], ["wma", "WMA"], ["vwma", "VWMA"]]},
        {"key": "ma_length", "label": "Suavizado: longitud", "default": 14, "min": 1, "max": 1000, "kind": "int"},
        {"key": "bb_mult", "label": "Desviación estándar BB", "default": 2.0, "min": 0.001, "max": 50,
         "kind": "float"}],
        "lines": [["valor", "RSI"], ["media", "Media del RSI"], ["bb_superior", "BB superior del RSI"],
                  ["bb_inferior", "BB inferior del RSI"]]},
    "bb": {"label": "Bandas de Bollinger", "params": [
        {"key": "length", "label": "Periodo", "default": 20, "min": 1, "max": 1000, "kind": "int"},
        {"key": "mult", "label": "Desviaciones", "default": 2.0, "min": 0.001, "max": 50, "kind": "float"}, _SRC],
        "lines": [["media", "Media"], ["superior", "Banda superior"], ["inferior", "Banda inferior"]]},
    "macd": {"label": "MACD", "params": [
        {"key": "fast", "label": "Rápida", "default": 12, "min": 1, "max": 500, "kind": "int"},
        {"key": "slow", "label": "Lenta", "default": 26, "min": 1, "max": 1000, "kind": "int"},
        {"key": "signal", "label": "Señal", "default": 9, "min": 1, "max": 500, "kind": "int"}, _SRC],
        "lines": [["macd", "MACD"], ["senal", "Señal"], ["histograma", "Histograma"]]},
    "stoch": {"label": "Estocástico", "params": [
        {"key": "k_length", "label": "%K periodo", "default": 14, "min": 1, "max": 500, "kind": "int"},
        {"key": "k_smooth", "label": "%K suavizado", "default": 1, "min": 1, "max": 100, "kind": "int"},
        {"key": "d_length", "label": "%D periodo", "default": 3, "min": 1, "max": 100, "kind": "int"}],
        "lines": [["k", "%K"], ["d", "%D"]]},
    "atr": {"label": "ATR", "params": [
        {"key": "length", "label": "Periodo", "default": 14, "min": 1, "max": 500, "kind": "int"}],
        "lines": [["valor", "ATR"]]},
    "vwap": {"label": "VWAP (diario)", "params": [{**_SRC, "default": "hlc3"}],
             "lines": [["valor", "VWAP"]]},
    "adx": {"label": "ADX / DMI", "params": [
        {"key": "di_length", "label": "Periodo DI", "default": 14, "min": 1, "max": 500, "kind": "int"},
        {"key": "adx_smoothing", "label": "Suavizado ADX", "default": 14, "min": 1, "max": 500, "kind": "int"}],
        "lines": [["adx", "ADX"], ["di_mas", "+DI"], ["di_menos", "−DI"]]},
    "divergencia": {"label": "Divergencias del RSI (tendencia)", "params": [
        {"key": "length", "label": "Periodo del RSI", "default": 28, "min": 2, "max": 500, "kind": "int"}, _SRC,
        {"key": "ma_length", "label": "EMA del RSI", "default": 200, "min": 2, "max": 1000, "kind": "int"},
        {"key": "pivot", "label": "Velas a cada lado del pico", "default": 5, "min": 1, "max": 50, "kind": "int"},
        {"key": "max_range", "label": "Máx. velas entre los dos picos", "default": 60, "min": 6, "max": 500, "kind": "int"},
        {"key": "wait", "label": "Máx. velas para cruzar la EMA", "default": 60, "min": 0, "max": 1000, "kind": "int"},
        {"key": "price_source", "label": "Precio de la divergencia", "default": "cierre", "kind": "select", "options": [
            ["cierre", "Cierre de la vela"], ["mechas", "Mechas (mínimo / máximo)"]]},
        {"key": "exit_mode", "label": "Fin de la tendencia", "default": "contraria", "kind": "select", "options": [
            ["contraria", "Solo con la señal contraria"], ["cruce", "Neutral al cruzar la EMA en contra"],
            ["cruce_vuelve", "Neutral al cruzar en contra; vuelve al cruzar a favor"],
            ["precio", "Neutral si el cierre rompe el mínimo/máximo de la divergencia"]]}],
        "lines": [["valor", "RSI"], ["media", "EMA del RSI"], ["tendencia", "Tendencia (1 alcista, −1 bajista)"],
                  ["div_alcista", "Divergencia alcista (1 al confirmarse)"],
                  ["div_bajista", "Divergencia bajista (1 al confirmarse)"]]},
    "volumen": {"label": "Volumen", "params": [
        {"key": "ma_length", "label": "Periodo de la media", "default": 20, "min": 1, "max": 1000, "kind": "int"}],
        "lines": [["valor", "Volumen"], ["media", "Media del volumen"]]},
}

OPERATORS = {
    "mayor": "es mayor que",
    "menor": "es menor que",
    "cruza_arriba": "cruza hacia arriba",
    "cruza_abajo": "cruza hacia abajo",
    "entre": "está entre",
}
PRICE_FIELDS = {"close": "Cierre", "open": "Apertura", "high": "Máximo", "low": "Mínimo",
                "hl2": "(Máx+Mín)/2", "hlc3": "(Máx+Mín+Cierre)/3", "ohlc4": "(A+M+m+C)/4", "volume": "Volumen"}
GROUPS = {"long_entry": "Entrada long", "long_exit": "Salida long", "short_entry": "Entrada short", "short_exit": "Salida short",
          "long_add": "Recompra long", "short_add": "Recompra short"}
DIRECTIONS = ("ambos", "long", "short")
SIZE_MODES = {"pct": 0, "usdt": 1, "doge": 2}
DIST_MODES = {"no": 0, "pct": 1, "puntos": 2, "atr": 3}
FILL_MODES = ("cruce", "toque")
REASONS = {K.R_SIGNAL: "señal de salida", K.R_SL: "stop loss", K.R_TP: "take profit", K.R_TRAIL: "trailing stop",
           K.R_LIQ: "liquidación", K.R_END: "fin de la prueba", K.R_REVERSE: "señal contraria",
           K.R_BE: "break-even"}


def catalog() -> dict:
    """Lo que necesita la interfaz para armar los formularios."""
    return {"indicators": INDICATORS, "operators": OPERATORS, "price_fields": PRICE_FIELDS, "groups": GROUPS,
            "timeframes": ALL_TFS, "sources": list(ta.SOURCES), "max_indicators": MAX_INDICATORS,
            "max_conditions": MAX_CONDITIONS}


def _empty_rules() -> dict:
    return {g: {"logic": "y", "conds": []} for g in GROUPS}


def _example_indicators() -> list:
    return [{"id": "i1", "type": "ema", "params": {"length": 20, "source": "close"}},
            {"id": "i2", "type": "ema", "params": {"length": 50, "source": "close"}}]


def _example_rules() -> dict:
    r = _empty_rules()
    cross_up = {"left": {"kind": "ind", "ind": "i1", "line": "valor"}, "op": "cruza_arriba",
                "right": {"kind": "ind", "ind": "i2", "line": "valor"}}
    cross_dn = {**cross_up, "op": "cruza_abajo"}
    r["long_entry"]["conds"] = [cross_up]
    r["long_exit"]["conds"] = [cross_dn]
    r["short_entry"]["conds"] = [cross_dn]
    r["short_exit"]["conds"] = [cross_up]
    return r


@dataclass
class StrategyConfig:
    name: str = "Mi estrategia"
    symbol: str = "DOGEUSDT"
    start: str = "2024-01-01"
    end: str = "2024-12-31"
    timeframe: str = "15m"
    indicators: list = field(default_factory=_example_indicators)
    rules: dict = field(default_factory=_example_rules)
    direction: str = "ambos"
    capital: float = 1000.0
    leverage: float = 1.0
    size_mode: str = "pct"  # pct: % del capital como margen; usdt: margen fijo; doge: cantidad fija
    size_value: float = 100.0
    sl_mode: str = "no"
    sl_value: float = 2.0
    tp_mode: str = "no"
    tp_value: float = 4.0
    trail_mode: str = "no"
    trail_value: float = 2.0
    be_mode: str = "no"         # stop a break-even: cuando la ganancia llega a esta distancia, el SL pasa a la entrada
    be_value: float = 1.0
    # recompras (DCA): con la posición abierta, si se cumple la regla de recompra se suma a la posición
    dca_max: int = 0              # recompras como máximo por operación (0 = sin recompras)
    dca_size_pct: float = 100.0   # margen de la primera recompra, en % del margen de la entrada
    dca_mult: float = 1.0         # cada recompra siguiente multiplica el margen por esto
    dca_min_dist_pct: float = 0.0  # el precio debe estar al menos este % en contra de la última compra
    # tabla de recompras (reemplaza a lo de arriba cuando tiene filas): cada fila es una recompra con su
    # margen en USDT y su distancia en % desde el precio de la ENTRADA INICIAL
    dca_steps: list = field(default_factory=list)
    dca_order: str = "limite"       # «limite»: órdenes límite puestas que se llenan dentro de la vela;
    #                                 «cierre»: se revisa al cierre y se compra a mercado en la apertura siguiente
    dca_margin_mode: str = "usdt"   # margen de la tabla en «usdt» o en «pct» (% del capital al abrir la operación)
    atr_length: int = 14
    tp_limit: bool = True  # TP como orden límite (maker, sin deslizamiento)
    tp_fill: str = "cruce"  # el TP límite se llena si el precio lo pasa por 1 tick («cruce») o con tocarlo
    fee_maker_pct: float = 0.02
    fee_taker_pct: float = 0.05
    slippage_pct: float = 0.02
    funding: bool = True
    mmr_pct: float = 0.65
    tick: float = 0.00001
    qty_step: float = 1.0
    min_notional: float | None = None  # orden mínima en USDT; None = la de la moneda (symbols.py)
    use_1s: bool = True
    close_at_end: bool = True
    notes: str = ""
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict) -> StrategyConfig:
        known = {f.name for f in fields(cls)}
        d = dict(d)
        sp = spec(d.get("symbol", "DOGEUSDT"))
        for k in ("tick", "qty_step", "mmr_pct"):  # lo que no venga, según la moneda
            if d.get(k) is None:
                d[k] = sp[k]
        cfg = cls(**{k: v for k, v in d.items() if k in known})
        cfg.validate()
        return cfg

    def to_dict(self) -> dict:
        return asdict(self)

    def start_ms(self) -> int:
        return _day_ms(self.start)

    def end_ms(self) -> int:
        return _day_ms(self.end) + DAY_MS

    def validate(self) -> None:
        def num(name, lo=None, hi=None):
            v = getattr(self, name)
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise ValueError(f"«{name}» debe ser un número") from None
            if not math.isfinite(v) or (lo is not None and v < lo) or (hi is not None and v > hi):
                raise ValueError(f"«{name}» está fuera de rango ({lo} a {hi})")
            setattr(self, name, v)

        self.symbol = str(self.symbol).upper()
        if self.min_notional is None:
            self.min_notional = spec(self.symbol)["min_notional"]
        self.name = str(self.name or "Mi estrategia")[:100]
        for d in ("start", "end"):
            try:
                date.fromisoformat(getattr(self, d))
            except (TypeError, ValueError):
                raise ValueError(f"Fecha inválida en «{d}»") from None
        if self.end < self.start:
            raise ValueError("La fecha final es anterior a la inicial")
        if self.timeframe not in TF_MS:
            raise ValueError("Temporalidad desconocida")
        if self.direction not in DIRECTIONS:
            raise ValueError("Dirección inválida (ambos, long o short)")
        num("capital", 1)
        num("leverage", 1, 125)
        if self.size_mode not in SIZE_MODES:
            raise ValueError("Modo de tamaño inválido")
        num("size_value", 0)
        if self.size_value <= 0 or (self.size_mode == "pct" and self.size_value > 100):
            raise ValueError("El tamaño de la posición debe ser mayor que 0 (y como mucho 100 %)")
        for m in ("sl", "tp", "trail", "be"):
            if getattr(self, f"{m}_mode") not in DIST_MODES:
                raise ValueError(f"Modo inválido en «{m}»")
            num(f"{m}_value", 0)
            if getattr(self, f"{m}_mode") != "no" and getattr(self, f"{m}_value") <= 0:
                raise ValueError(f"El valor de «{m}» debe ser mayor que 0")
        try:
            self.dca_max = int(self.dca_max)
        except (TypeError, ValueError):
            raise ValueError("Las recompras deben ser un número entero") from None
        if not 0 <= self.dca_max <= 50:
            raise ValueError("Las recompras deben estar entre 0 y 50")
        num("dca_size_pct", 0.0001, 100000)
        num("dca_mult", 0.01, 100)
        num("dca_min_dist_pct", 0, 99)
        if self.dca_order not in ("limite", "cierre"):
            raise ValueError("Tipo de orden de recompra inválido")
        if self.dca_margin_mode not in ("usdt", "pct"):
            raise ValueError("Modo de margen de recompra inválido")
        pct = self.dca_margin_mode == "pct"
        steps = []
        if not isinstance(self.dca_steps, list):
            raise ValueError("La tabla de recompras es inválida")
        if len(self.dca_steps) > K.DCA_STEPS:
            raise ValueError(f"Como mucho {K.DCA_STEPS} recompras en la tabla")
        prev = 0.0
        for k, st_ in enumerate(self.dca_steps):
            try:
                m = float(st_.get("margin"))
                d = float(st_.get("dist_pct"))
            except (AttributeError, TypeError, ValueError):
                raise ValueError(f"Recompra {k + 1}: pon el margen y la distancia en %") from None
            if not (math.isfinite(m) and m > 0):
                raise ValueError(f"Recompra {k + 1}: el margen debe ser mayor que 0")
            if pct and m > 100:
                raise ValueError(f"Recompra {k + 1}: el margen en % del capital debe ser como mucho 100 %")
            if not (math.isfinite(d) and 0 < d < 100):
                raise ValueError(f"Recompra {k + 1}: la distancia debe estar entre 0 y 100 %")
            if d <= prev:
                raise ValueError(f"Recompra {k + 1}: la distancia debe ser mayor que la de la recompra anterior ({prev:g} %)")
            prev = d
            steps.append({"margin": m, "dist_pct": d})
        self.dca_steps = steps
        if self.sl_mode == "pct" and self.sl_value >= 100:
            raise ValueError("El stop loss en % debe ser menor que 100")
        if self.trail_mode == "pct" and self.trail_value >= 100:
            raise ValueError("El trailing en % debe ser menor que 100")
        try:
            self.atr_length = int(self.atr_length)
        except (TypeError, ValueError):
            raise ValueError("El periodo del ATR debe ser un entero") from None
        if not 1 <= self.atr_length <= 500:
            raise ValueError("El periodo del ATR debe estar entre 1 y 500")
        if self.tp_fill not in FILL_MODES:
            raise ValueError("Modo de llenado del TP inválido")
        num("fee_maker_pct", -1, 5)
        num("fee_taker_pct", -1, 5)
        num("slippage_pct", 0, 10)
        num("mmr_pct", 0, 50)
        num("tick", 1e-12)
        num("qty_step", 0)
        for b in ("tp_limit", "funding", "use_1s", "close_at_end"):
            setattr(self, b, bool(getattr(self, b)))
        self._validate_indicators()
        self._validate_rules()

    def _validate_indicators(self) -> None:
        self.indicators = clean_indicators(self.indicators, MAX_INDICATORS)
        for ind in self.indicators:
            tf = ind.get("tf")
            if tf == self.timeframe:
                ind.pop("tf")
            elif tf and TF_MS[tf] < TF_MS.get(self.timeframe, 0):
                raise ValueError(f"Indicador {ind['id']}: su temporalidad ({tf}) debe ser mayor que la de la estrategia "
                                 f"({self.timeframe})")

    def _validate_operand(self, op, where: str) -> dict:
        if not isinstance(op, dict):
            raise ValueError(f"{where}: falta un valor")
        kind = op.get("kind")
        if kind == "num":
            try:
                v = float(op.get("value"))
            except (TypeError, ValueError):
                raise ValueError(f"{where}: el número no es válido") from None
            if not math.isfinite(v):
                raise ValueError(f"{where}: el número no es válido")
            return {"kind": "num", "value": v}
        if kind == "price":
            if op.get("field") not in PRICE_FIELDS:
                raise ValueError(f"{where}: campo de precio desconocido")
            return {"kind": "price", "field": op["field"]}
        if kind == "ind":
            ind = next((i for i in self.indicators if i["id"] == op.get("ind")), None)
            if ind is None:
                raise ValueError(f"{where}: usa un indicador que ya no existe")
            lines = [ln[0] for ln in INDICATORS[ind["type"]]["lines"]]
            line = op.get("line") or lines[0]
            if line not in lines:
                raise ValueError(f"{where}: línea del indicador desconocida")
            return {"kind": "ind", "ind": ind["id"], "line": line}
        raise ValueError(f"{where}: tipo de valor desconocido")

    def _validate_rules(self) -> None:
        rules = self.rules if isinstance(self.rules, dict) else {}
        clean = {}
        for g, label in GROUPS.items():
            grp = rules.get(g) or {}
            logic = grp.get("logic", "y")
            if logic not in ("y", "o"):
                raise ValueError(f"{label}: la lógica debe ser «y» u «o»")
            conds = grp.get("conds") or []
            if len(conds) > MAX_CONDITIONS:
                raise ValueError(f"{label}: como mucho {MAX_CONDITIONS} condiciones")
            out = []
            for k, c in enumerate(conds):
                where = f"{label}, condición {k + 1}"
                if not isinstance(c, dict) or c.get("op") not in OPERATORS:
                    raise ValueError(f"{where}: operador desconocido")
                cc = {"left": self._validate_operand(c.get("left"), where), "op": c["op"],
                      "right": self._validate_operand(c.get("right"), where)}
                if c["op"] == "entre":
                    cc["right2"] = self._validate_operand(c.get("right2"), where)
                out.append(cc)
            clean[g] = {"logic": logic, "conds": out}
        self.rules = clean
        if not clean["long_entry"]["conds"] and not clean["short_entry"]["conds"]:
            raise ValueError("La estrategia no tiene ninguna regla de entrada")
        if self.direction == "long" and not clean["long_entry"]["conds"]:
            raise ValueError("Elegiste solo long pero no hay reglas de entrada long")
        if self.direction == "short" and not clean["short_entry"]["conds"]:
            raise ValueError("Elegiste solo short pero no hay reglas de entrada short")


def clean_indicators(indicators, max_n: int) -> list[dict]:
    """Revisa tipos y parámetros (completa los que faltan con los valores por defecto)."""
    if not isinstance(indicators, list) or len(indicators) > max_n:
        raise ValueError(f"Se pueden usar hasta {max_n} indicadores")
    ids = set()
    clean = []
    for k, ind in enumerate(indicators):
        if not isinstance(ind, dict) or ind.get("type") not in INDICATORS:
            raise ValueError(f"Indicador {k + 1}: tipo desconocido")
        iid = str(ind.get("id") or f"i{k + 1}")[:20]
        if iid in ids:
            raise ValueError(f"Indicador {k + 1}: identificador repetido")
        ids.add(iid)
        spec = INDICATORS[ind["type"]]
        given = ind.get("params") or {}
        params = {}
        for p in spec["params"]:
            v = given.get(p["key"], p["default"])
            if p["kind"] == "source":
                if v not in ta.SOURCES:
                    raise ValueError(f"Indicador {k + 1}: fuente desconocida")
            elif p["kind"] == "select":
                if v not in [o[0] for o in p["options"]]:
                    raise ValueError(f"Indicador {k + 1}: «{p['label']}» tiene una opción desconocida")
            else:
                try:
                    v = int(v) if p["kind"] == "int" else float(v)
                except (TypeError, ValueError):
                    raise ValueError(f"Indicador {k + 1}: «{p['label']}» debe ser un número") from None
                if not p["min"] <= v <= p["max"]:
                    raise ValueError(f"Indicador {k + 1}: «{p['label']}» debe estar entre {p['min']} y {p['max']}")
            params[p["key"]] = v
        item = {"id": iid, "type": ind["type"], "params": params}
        if ind.get("tf") in ALL_TFS:
            item["tf"] = ind["tf"]  # temporalidad propia del indicador (en estrategias: una mayor que la de la estrategia)
        clean.append(item)
    return clean


def indicators_warmup(indicators: list[dict]) -> int:
    longest = 1
    for ind in indicators:
        for k, v in ind["params"].items():
            if type(v) is int:
                longest = max(longest, int(v))
        if ind["type"] == "macd":
            longest = max(longest, int(ind["params"]["slow"]) + int(ind["params"]["signal"]))
    return max(300, 10 * longest)


# --- indicadores y señales ------------------------------------------------------------------------
def warmup_bars(cfg: StrategyConfig) -> int:
    """Velas previas al inicio para que los indicadores ya estén «calientes» (como en TradingView)."""
    longest = cfg.atr_length
    for ind in cfg.indicators:
        if ind.get("tf"):
            continue  # se calienta con sus propias velas (ver load_htf)
        for k, v in ind["params"].items():
            if type(v) is int:
                longest = max(longest, int(v))
        if ind["type"] == "macd":
            longest = max(longest, int(ind["params"]["slow"]) + int(ind["params"]["signal"]))
    return max(500, 10 * longest)


def compute_indicator(ind: dict, bars: dict) -> dict[str, np.ndarray]:
    t, p = ind["type"], ind["params"]
    if t in ("ema", "sma"):
        fn = {"ema": ta.ema, "sma": ta.sma}[t]
        return {"valor": fn(ta.source(bars, p["source"]), p["length"])}
    if t == "rsi":
        r = ta.rsi(ta.source(bars, p["source"]), p["length"])
        nan = np.full(r.shape[0], np.nan)
        mt, ml = p.get("ma_type", "ninguna"), int(p.get("ma_length", 14))
        out = {"valor": r, "media": nan, "bb_superior": nan, "bb_inferior": nan}
        if mt in ("sma", "sma_bb"):
            out["media"] = ta.sma(r, ml)
        elif mt == "ema":
            out["media"] = ta.ema(r, ml)
        elif mt == "smma":
            out["media"] = ta.rma(r, ml)
        elif mt == "wma":
            out["media"] = ta.wma(r, ml)
        elif mt == "vwma":
            out["media"] = ta.vwma(r, bars["volume"], ml)
        if mt == "sma_bb":
            dev = float(p.get("bb_mult", 2.0)) * ta.stdev(r, ml)
            out["bb_superior"] = out["media"] + dev
            out["bb_inferior"] = out["media"] - dev
        return out
    if t == "bb":
        b, u, lo = ta.bb(ta.source(bars, p["source"]), p["length"], p["mult"])
        return {"media": b, "superior": u, "inferior": lo}
    if t == "macd":
        m, s, h = ta.macd(ta.source(bars, p["source"]), p["fast"], p["slow"], p["signal"])
        return {"macd": m, "senal": s, "histograma": h}
    if t == "stoch":
        k, d = ta.stoch(bars, p["k_length"], p["k_smooth"], p["d_length"])
        return {"k": k, "d": d}
    if t == "atr":
        return {"valor": ta.atr(bars, p["length"])}
    if t == "vwap":
        return {"valor": ta.vwap(bars, p["source"])}
    if t == "adx":
        plus, minus, a = ta.adx(bars, p["di_length"], p["adx_smoothing"])
        return {"adx": a, "di_mas": plus, "di_menos": minus}
    if t == "divergencia":
        r = ta.rsi(ta.source(bars, p["source"]), p["length"])
        m = ta.ema(r, int(p["ma_length"]))
        # Cierre (por defecto): la divergencia compara los cierres; con «mechas», los mínimos / máximos.
        mechas = p.get("price_source", "cierre") == "mechas"
        ph, pl = (bars["high"], bars["low"]) if mechas else (bars["close"], bars["close"])
        trend, d_up, d_dn, ev = ta.rsi_divergences(ph, pl, r, m, p["pivot"], p["max_range"], p["wait"],
                                                   exit_mode={"contraria": 0, "cruce": 1, "cruce_vuelve": 2, "precio": 3}[p.get("exit_mode", "contraria")],
                                                   close=bars["close"])
        return {"valor": r, "media": m, "tendencia": trend, "div_alcista": d_up, "div_bajista": d_dn, "_eventos": ev}
    if t == "volumen":
        v = np.asarray(bars["volume"], dtype=np.float64)
        return {"valor": v, "media": ta.sma(v, p["ma_length"])}
    raise ValueError(f"Indicador desconocido: {t}")


def active_lines(ind: dict) -> list[list[str]]:
    """Líneas que el indicador produce con sus parámetros (p. ej. el RSI sin suavizado no tiene media)."""
    lines = INDICATORS[ind["type"]]["lines"]
    if ind["type"] == "rsi":
        mt = ind["params"].get("ma_type", "ninguna")
        drop = {"media", "bb_superior", "bb_inferior"} if mt == "ninguna" else (
            set() if mt == "sma_bb" else {"bb_superior", "bb_inferior"})
        lines = [ln for ln in lines if ln[0] not in drop]
    return lines


def align_htf(time_ms: np.ndarray, tf_ms: int, htf_time_ms: np.ndarray, htf_ms: int,
              values: np.ndarray) -> np.ndarray:
    """Valor de una temporalidad mayor en cada vela del gráfico, sin mirar el futuro.

    Cada vela recibe el valor de la última vela mayor ya CERRADA al cierre de esa vela
    (como request.security de TradingView sin lookahead): el RSI de 1 h cambia solo una vez por hora.
    """
    j = np.searchsorted(np.asarray(htf_time_ms) + htf_ms, np.asarray(time_ms) + tf_ms, "right") - 1
    out = np.full(np.asarray(time_ms).shape[0], np.nan)
    ok = j >= 0
    out[ok] = np.asarray(values, dtype=np.float64)[j[ok]]
    return out


def htf_list(cfg: StrategyConfig) -> list[str]:
    """Temporalidades mayores que usan los indicadores de la estrategia (por ejemplo la tendencia del diario)."""
    return sorted({ind["tf"] for ind in cfg.indicators if ind.get("tf")}, key=lambda tf: TF_MS[tf])


def htf_warmup(cfg: StrategyConfig, tf: str) -> int:
    return indicators_warmup([ind for ind in cfg.indicators if ind.get("tf") == tf])


def load_htf(repo: Repo, cfg: StrategyConfig, start_ms: int, end_ms: int) -> dict[str, dict]:
    """Velas de cada temporalidad mayor (con su calentamiento) para los indicadores que la usan."""
    out = {}
    for tf in htf_list(cfg):
        data = repo.store.load_range("um", cfg.symbol, derived_kind(tf), start_ms - htf_warmup(cfg, tf) * TF_MS[tf], end_ms)
        if data is None or not data["time"].shape[0]:
            raise ValueError(f"No hay velas de {tf} descargadas para los indicadores en {tf}. Descárgalas en «Datos».")
        b = {k: np.ascontiguousarray(data[k], dtype=np.float64) for k in ("open", "high", "low", "close", "volume")}
        b["time"] = np.ascontiguousarray(data["time"], dtype=np.int64)
        out[tf] = b
    return out


def compute_indicators(cfg: StrategyConfig, bars: dict, htf: dict | None = None) -> dict[str, dict[str, np.ndarray]]:
    """Indicadores en la temporalidad de la estrategia. Los de una temporalidad mayor se calculan con sus velas y cada
    vela de la estrategia ve el valor de la última vela mayor ya cerrada (sin mirar el futuro)."""
    out = {}
    for ind in cfg.indicators:
        tf = ind.get("tf")
        if not tf:
            out[ind["id"]] = compute_indicator(ind, bars)
            continue
        hb = (htf or {}).get(tf)
        if hb is None:
            raise ValueError(f"Faltan las velas de {tf} para el indicador {ind['id']}")
        lines = compute_indicator(ind, hb)
        out[ind["id"]] = {k: align_htf(bars["time"], TF_MS[cfg.timeframe], hb["time"], TF_MS[tf], v)
                          for k, v in lines.items() if not k.startswith("_")}
    return out


def _operand(op: dict, bars: dict, inds: dict, n: int) -> np.ndarray:
    if op["kind"] == "num":
        return np.full(n, op["value"])
    if op["kind"] == "price":
        if op["field"] == "volume":
            return np.asarray(bars["volume"], dtype=np.float64)
        return ta.source(bars, op["field"])
    return inds[op["ind"]][op["line"]]


def eval_condition(c: dict, bars: dict, inds: dict, n: int) -> np.ndarray:
    a = _operand(c["left"], bars, inds, n)
    b = _operand(c["right"], bars, inds, n)
    with np.errstate(invalid="ignore"):
        if c["op"] == "mayor":
            out = a > b
        elif c["op"] == "menor":
            out = a < b
        elif c["op"] == "cruza_arriba":
            out = ta.crossover(a, b)
        elif c["op"] == "cruza_abajo":
            out = ta.crossunder(a, b)
        else:  # entre (en cualquier orden de los límites)
            b2 = _operand(c["right2"], bars, inds, n)
            lo, hi = np.minimum(b, b2), np.maximum(b, b2)
            out = (a >= lo) & (a <= hi)
    return np.asarray(out, dtype=bool)


def eval_group(grp: dict, bars: dict, inds: dict, n: int) -> np.ndarray:
    if not grp["conds"]:
        return np.zeros(n, dtype=bool)
    parts = [eval_condition(c, bars, inds, n) for c in grp["conds"]]
    if grp["logic"] == "y":
        return np.logical_and.reduce(parts)
    return np.logical_or.reduce(parts)


def build_signals(cfg: StrategyConfig, bars: dict, inds: dict | None = None, htf: dict | None = None) -> np.ndarray:
    """Bits por vela, calculados con datos hasta el cierre de esa vela: 1/2 entrada/salida long, 4/8 short."""
    n = bars["time"].shape[0]
    if inds is None:
        inds = compute_indicators(cfg, bars, htf)
    sig = np.zeros(n, dtype=np.int8)
    for bit, g in ((1, "long_entry"), (2, "long_exit"), (4, "short_entry"), (8, "short_exit"), (16, "long_add"),
                   (32, "short_add")):
        if bit >= 16 and cfg.dca_steps and not cfg.rules[g]["conds"]:
            sig |= np.int8(bit)  # tabla de recompras sin regla: recompra solo por distancia
            continue
        sig |= np.where(eval_group(cfg.rules[g], bars, inds, n), bit, 0).astype(np.int8)
    return sig


def load_bars(repo: Repo, cfg: StrategyConfig, start_ms: int, end_ms: int) -> dict | None:
    kind = "klines_1m" if cfg.timeframe == "1m" else derived_kind(cfg.timeframe)
    data = repo.store.load_range("um", cfg.symbol, kind, start_ms, end_ms)
    if data is None or not data["time"].shape[0]:
        return None
    out = {k: np.ascontiguousarray(data[k], dtype=np.float64) for k in ("open", "high", "low", "close", "volume")}
    out["time"] = np.ascontiguousarray(data["time"], dtype=np.int64)
    return out


def dca_cover(cfg: StrategyConfig) -> float | None:
    """Caída (en % desde la entrada inicial) que aguanta un long sin liquidarse con todas las recompras de
    la tabla hechas a su precio. None si no hay tabla."""
    if not cfg.dca_steps or cfg.size_mode == "doge":
        return None
    lev, mmr = cfg.leverage, cfg.mmr_pct / 100
    if cfg.dca_margin_mode == "pct":
        cap = 1.0
        m0 = (cfg.size_value / 100 if cfg.size_mode == "pct" else cfg.size_value / cfg.capital) * cap
        ms = [s["margin"] / 100 for s in cfg.dca_steps]
    else:
        m0 = cfg.size_value * cfg.capital / 100 if cfg.size_mode == "pct" else cfg.size_value
        ms = [s["margin"] for s in cfg.dca_steps]
    q = m0 * lev
    val = m0 * lev
    mar = m0
    for m, s in zip(ms, cfg.dca_steps):
        p = 1 - s["dist_pct"] / 100
        q += m * lev / p
        val += m * lev
        mar += m
    lp = (val - mar) / (q * (1 - mmr))
    return max(0.0, (1 - lp) * 100)


# --- simulación -------------------------------------------------------------------------------------
def _params(cfg: StrategyConfig, start_ms: int, end_ms: int) -> np.ndarray:
    prm = np.zeros(K.P_SIZE)
    prm[K.P_MAKER] = cfg.fee_maker_pct / 100
    prm[K.P_TAKER] = cfg.fee_taker_pct / 100
    prm[K.P_SLIP] = cfg.slippage_pct / 100
    prm[K.P_LEV] = cfg.leverage
    prm[K.P_MMR] = cfg.mmr_pct / 100
    prm[K.P_SMODE] = SIZE_MODES[cfg.size_mode]
    prm[K.P_SVAL] = cfg.size_value / 100 if cfg.size_mode == "pct" else cfg.size_value
    prm[K.P_QSTEP] = cfg.qty_step
    for m, pm, pv in (("sl", K.P_SLM, K.P_SLV), ("tp", K.P_TPM, K.P_TPV), ("trail", K.P_TRM, K.P_TRV),
                      ("be", K.P_BEM, K.P_BEV)):
        mode = DIST_MODES[getattr(cfg, f"{m}_mode")]
        prm[pm] = mode
        v = getattr(cfg, f"{m}_value")
        prm[pv] = v / 100 if mode == 1 else v
    if cfg.dca_steps:
        prm[K.P_DCAMODE] = 1
        prm[K.P_DCAORD] = 1.0 if cfg.dca_order == "limite" else 0.0
        prm[K.P_DCAPCT] = 1.0 if cfg.dca_margin_mode == "pct" else 0.0
        prm[K.P_DCAN] = len(cfg.dca_steps)
        for k, st_ in enumerate(cfg.dca_steps):
            prm[K.P_STEPM + k] = st_["margin"] / 100 if cfg.dca_margin_mode == "pct" else st_["margin"]
            prm[K.P_STEPD + k] = st_["dist_pct"] / 100
    else:
        prm[K.P_DCAN] = cfg.dca_max
        prm[K.P_DCAS] = cfg.dca_size_pct / 100
        prm[K.P_DCAM] = cfg.dca_mult
        prm[K.P_DCAD] = cfg.dca_min_dist_pct / 100
    prm[K.P_TPMAKER] = 1.0 if cfg.tp_limit else 0.0
    prm[K.P_CROSS] = cfg.tick if (cfg.tp_limit and cfg.tp_fill == "cruce") else 0.0
    prm[K.P_ALONG] = 1.0 if cfg.direction in ("ambos", "long") else 0.0
    prm[K.P_ASHORT] = 1.0 if cfg.direction in ("ambos", "short") else 0.0
    prm[K.P_START] = start_ms
    prm[K.P_END] = end_ms
    prm[K.P_MINNOT] = cfg.min_notional
    prm[K.P_FUND] = 1.0 if cfg.funding else 0.0
    prm[K.P_TFMS] = TF_MS[cfg.timeframe]
    return prm


def month_cache(repo: Repo, cfg: StrategyConfig, tt: np.ndarray, end_ms: int, use_1s: bool = False,
                cancelled=None, progress=None) -> list:
    """Datos finos de todos los meses ya cargados, para correr muchas variantes sin volver a leer el disco."""
    out = []
    months = _months(int(tt[0]), end_ms)
    for mi, month in enumerate(months):
        if cancelled and cancelled():
            raise Cancelled()
        if progress:
            progress(mi / max(len(months), 1), f"Cargando {month}")
        m0, m1 = month_bounds_ms(month)
        md = load_month(repo, cfg.symbol, month, max(m0, int(tt[0])), min(m1, end_ms), use_1s=use_1s)
        out.append((month, m0, m1, md))
    return out


def run_strategy(repo: Repo, cfg: StrategyConfig, progress=None, cancelled=None, bars: dict | None = None,
                 months_data: list | None = None, htf: dict | None = None) -> dict:
    """Corre el backtest. `bars` y `months_data` permiten pasar los datos ya cargados (optimizador, pruebas)."""
    t_start = time.perf_counter()
    cfg.validate()
    tf_ms = TF_MS[cfg.timeframe]
    start_ms, end_ms = cfg.start_ms(), cfg.end_ms()
    end_ms = min(end_ms, (int(time.time() * 1000) // DAY_MS + 1) * DAY_MS)
    if end_ms <= start_ms:
        raise ValueError("La fecha de inicio está en el futuro")
    if progress and months_data is None:
        progress(0.0, "Calculando indicadores…")
    if bars is None:
        bars = load_bars(repo, cfg, start_ms - warmup_bars(cfg) * tf_ms, end_ms)
    no_data = "No hay velas descargadas en ese rango de fechas. Descárgalas en la pestaña «Datos»."
    if bars is None:
        raise ValueError(no_data)
    tt = bars["time"]
    k0, k1 = (int(x) for x in np.searchsorted(tt, [start_ms, end_ms]))
    if k1 <= k0:
        raise ValueError(no_data)
    warm_have = k0
    if htf is None and htf_list(cfg):
        htf = load_htf(repo, cfg, int(tt[0]), end_ms)
    inds = compute_indicators(cfg, bars, htf)
    sig = build_signals(cfg, bars, inds)
    need_atr = "atr" in (cfg.sl_mode, cfg.tp_mode, cfg.trail_mode, cfg.be_mode)
    atrv = ta.atr(bars, cfg.atr_length) if need_atr else np.full(tt.shape[0], np.nan)

    prm = _params(cfg, start_ms, end_ms)
    st = K.new_state(cfg.capital)
    n = tt.shape[0]
    trades = np.zeros((k1 - k0 + 2, K.T_NCOL))
    eq_close = np.full(n, np.nan)
    eq_low = np.full(n, np.nan)
    eq_side = np.zeros(n, np.int8)
    fi0 = np.zeros(n, np.int64)
    fi1 = np.zeros(n, np.int64)

    fund = repo.store.load_range("um", cfg.symbol, "funding", start_ms, end_ms) if repo is not None else None
    if fund is not None and fund["time"].shape[0]:
        frt = np.ascontiguousarray(fund["time"], dtype=np.int64)
        frr = np.ascontiguousarray(fund["rate"], dtype=np.float64)
    else:
        frt, frr = np.zeros(0, np.int64), np.zeros(0)
    frm = np.full(frt.shape[0], np.nan)
    st[K.S_FP] = int(np.searchsorted(frt, tt[k0]))

    o, h, lo, c = bars["open"], bars["high"], bars["low"], bars["close"]
    bars_1s = bars_1m = 0
    days_1s: set[int] = set()
    days_1m: set[int] = set()
    no_mark_days: list[int] = []
    has_mark_any = False
    empty_i, empty_f = np.zeros(0, np.int64), np.zeros(0)

    def source():
        if months_data is not None:
            for month, m0, m1, md in months_data:
                yield month, m0, m1, (lambda md=md: md)
            return
        for month in _months(int(tt[k0]), end_ms):
            m0, m1 = month_bounds_ms(month)
            yield month, m0, m1, (lambda month=month, m0=m0, m1=m1: load_month(
                repo, cfg.symbol, month, int(tt[max(k0, int(np.searchsorted(tt, m0)))]), min(m1, end_ms),
                use_1s=cfg.use_1s) if repo is not None else None)

    n_months = len(months_data) if months_data is not None else len(_months(int(tt[k0]), end_ms))
    for mi, (month, m0, m1, get_md) in enumerate(source()):
        if cancelled and cancelled():
            raise Cancelled()
        if progress and months_data is None:
            progress(0.05 + 0.9 * mi / n_months, f"Mes {month} ({mi + 1} de {n_months})")
        a = max(k0, int(np.searchsorted(tt, m0)))
        b = min(k1, int(np.searchsorted(tt, m1)))
        if b <= a:
            continue
        md = get_md()
        if md is not None:
            fi0[a:b] = np.searchsorted(md.t, tt[a:b])
            fi1[a:b] = np.searchsorted(md.t, tt[a:b] + tf_ms)
            bars_1s += md.n1s
            bars_1m += md.n1m
            dmask = md.f1s != 0
            days_1s.update(np.unique(md.t[dmask] // DAY_MS).tolist())
            days_1m.update(np.unique(md.t[~dmask] // DAY_MS).tolist())
            has_mark_any = has_mark_any or md.mt.shape[0] > 0
            no_mark_days.extend(md.no_mark_days)
            if frt.shape[0] and md.mt.shape[0]:
                sel = np.nonzero((frt >= m0) & (frt < m1))[0]
                if sel.shape[0]:
                    minute = (frt[sel] // 60_000) * 60_000
                    j = np.searchsorted(md.mt, minute)
                    ok = (j < md.mt.shape[0]) & (md.mt[np.minimum(j, md.mt.shape[0] - 1)] == minute)
                    frm[sel[ok]] = md.mo[j[ok]]
            ft, fo, fh, fl, fc, f1s, mt, mh, ml = md.t, md.o, md.h, md.l, md.c, md.f1s, md.mt, md.mh, md.ml
        else:
            fi0[a:b] = 0
            fi1[a:b] = 0
            ft, fo, fh, fl, fc, f1s = empty_i, empty_f, empty_f, empty_f, empty_f, np.zeros(0, np.int8)
            mt, mh, ml = empty_i, empty_f, empty_f
        st[K.S_MP] = 0
        K.run_bars(tt, o, h, lo, c, sig, atrv, fi0, fi1, ft, fo, fh, fl, fc, f1s, mt, mh, ml,
                   frt, frr, frm, prm, st, trades, eq_close, eq_low, eq_side, a, b)

    last = k1 - 1
    open_at_end = None
    if st[K.S_SIDE] != 0:
        open_at_end = {"side": "long" if st[K.S_SIDE] > 0 else "short", "qty": float(st[K.S_QTY]),
                       "entry": float(st[K.S_ENTRY]), "unrealized": float(K.equity(st, c[last]) - st[K.S_CASH])}
        if cfg.close_at_end:
            K.close_at_end(st, prm, float(c[last]), float(tt[last] + tf_ms), last, trades)
            eq_low[last] = min(eq_low[last], st[K.S_CASH])
            eq_close[last] = st[K.S_CASH]
            eq_side[last] = 0
    tr = trades[: int(st[K.S_NT])]
    if progress and months_data is None:
        progress(0.97, "Calculando resultados…")
    coverage = {"bars_1s": bars_1s, "bars_1m": bars_1m, "days_1s": len(days_1s), "days_1m": len(days_1m - days_1s)}
    return _build_result(cfg, bars, k0, k1, tr, eq_close, eq_low, eq_side, st, open_at_end, coverage,
                         (has_mark_any, no_mark_days), warm_have, time.perf_counter() - t_start)


# --- métricas -------------------------------------------------------------------------------------------
def _bars_held(tr: np.ndarray) -> np.ndarray:
    """Velas que duró cada operación (la salida por señal ocurre en la apertura: esa vela no cuenta)."""
    at_open = np.isin(tr[:, K.T_REASON], (K.R_SIGNAL, K.R_REVERSE))
    return tr[:, K.T_XI] - tr[:, K.T_EI] + np.where(at_open, 0, 1)


def _side_stats(tr: np.ndarray, capital: float) -> dict:
    pnl = tr[:, K.T_PNL] if tr.shape[0] else np.zeros(0)
    wins = pnl[pnl > 0]
    losses = pnl[pnl <= 0]
    gp = float(wins.sum())
    gl = float(-losses.sum())
    n = int(pnl.shape[0])
    avg_win = float(wins.mean()) if wins.shape[0] else 0.0
    avg_loss = float(-losses.mean()) if losses.shape[0] else 0.0
    bars = _bars_held(tr) if n else np.zeros(0)
    return {
        "trades": n,
        "wins": int(wins.shape[0]),
        "losses": int(losses.shape[0]),
        "win_rate": wins.shape[0] / n * 100 if n else None,
        "net": float(pnl.sum()),
        "net_pct": float(pnl.sum()) / capital * 100,
        "gross_profit": gp,
        "gross_loss": gl,
        "profit_factor": (gp / gl if gl > 0 else None),
        "avg_trade": float(pnl.mean()) if n else None,
        "avg_win": avg_win if wins.shape[0] else None,
        "avg_loss": avg_loss if losses.shape[0] else None,
        "win_loss_ratio": (avg_win / avg_loss if avg_loss > 0 and wins.shape[0] else None),
        "largest_win": float(wins.max()) if wins.shape[0] else None,
        "largest_loss": float(-losses.min()) if losses.shape[0] else None,
        "avg_bars": float(bars.mean()) if n else None,
        "fees": float(tr[:, K.T_FEES].sum()) if n else 0.0,
        "funding": float(tr[:, K.T_FUND].sum()) if n else 0.0,
    }


def _monthly_ratios(t_ms: np.ndarray, eq: np.ndarray) -> tuple[float | None, float | None]:
    """Sharpe y Sortino con rendimientos mensuales (como TradingView, sin tasa libre de riesgo)."""
    if eq.shape[0] < 2:
        return None, None
    month = (t_ms.astype("datetime64[ms]").astype("datetime64[M]")).astype(np.int64)
    last = np.r_[np.nonzero(np.diff(month))[0], eq.shape[0] - 1]
    me = np.r_[eq[0], eq[last]]
    with np.errstate(divide="ignore", invalid="ignore"):
        r = me[1:] / me[:-1] - 1
    r = r[np.isfinite(r)]
    if r.shape[0] < 2:
        return None, None
    sd = r.std(ddof=1)
    sharpe = float(r.mean() / sd) if sd > 0 else None
    down = np.minimum(r, 0)
    dd = math.sqrt(float((down ** 2).mean()))
    sortino = float(r.mean() / dd) if dd > 0 else None
    return sharpe, sortino


def _build_result(cfg, bars, k0, k1, tr, eq_close, eq_low, eq_side, st, open_at_end, coverage, mark_info, warm_have, elapsed):
    cap = cfg.capital
    tt = bars["time"][k0:k1]
    ec = eq_close[k0:k1]
    el = eq_low[k0:k1]
    es = eq_side[k0:k1]
    final = float(ec[-1])
    pnl = final - cap
    peak = np.maximum.accumulate(np.maximum(ec, cap))
    peak_prev = np.r_[cap, peak[:-1]]  # el mínimo dentro de la vela se compara con el máximo anterior
    peak_low = np.maximum(peak_prev, 0)
    dd = peak_low - np.minimum(el, ec)
    with np.errstate(divide="ignore", invalid="ignore"):
        dd_pct = np.where(peak_low > 0, dd / peak_low * 100, 0.0)
    max_dd = float(dd.max()) if dd.shape[0] else 0.0
    max_dd_pct = float(dd_pct.max()) if dd.shape[0] else 0.0
    trough = np.minimum.accumulate(np.minimum(ec, cap))
    runup = float((ec - trough).max()) if ec.shape[0] else 0.0
    first_open = float(bars["open"][k0])
    last_close = float(bars["close"][k1 - 1])
    days = max((float(tt[-1]) + TF_MS[cfg.timeframe] - float(tt[0])) / DAY_MS, 1 / 24)
    sharpe, sortino = _monthly_ratios(tt, ec)
    longs = tr[tr[:, K.T_SIDE] > 0] if tr.shape[0] else tr
    shorts = tr[tr[:, K.T_SIDE] < 0] if tr.shape[0] else tr
    bh_pct = (last_close / first_open - 1) * 100
    in_market = float((es != 0).mean() * 100) if es.shape[0] else 0.0
    # la peor caída en contra dentro de una operación (desde la entrada hasta el peor precio que tocó)
    worst_adv = worst_idx = None
    if tr.shape[0]:
        with np.errstate(divide="ignore", invalid="ignore"):
            adv = tr[:, K.T_SIDE] * (tr[:, K.T_EP] - tr[:, K.T_WORST]) / tr[:, K.T_EP] * 100
        adv = np.where(np.isfinite(adv), adv, 0.0)
        worst_idx = int(np.argmax(adv))
        worst_adv = max(0.0, float(adv[worst_idx]))
    safe_lev = None
    if worst_adv is not None:
        # margen aislado: se liquida cuando la caída en contra ≈ 1/apalancamiento − margen de mantenimiento
        safe_lev = max(1, int(1 / (worst_adv / 100 + cfg.mmr_pct / 100 + cfg.fee_taker_pct / 100 * 2)))
    reasons = {}
    for code, name in REASONS.items():
        cnt = int((tr[:, K.T_REASON] == code).sum()) if tr.shape[0] else 0
        if cnt:
            reasons[name] = cnt

    summary = {
        "initial": cap,
        "final": final,
        "pnl": pnl,
        "pnl_pct": pnl / cap * 100,
        "profitable": pnl > 0,
        "apr_pct": pnl / cap * 100 * 365 / days,
        "days": days,
        "start_time": int(tt[0] // 1000),
        "end_time": int((tt[-1] + TF_MS[cfg.timeframe]) // 1000),
        "start_price": first_open,
        "end_price": last_close,
        "buy_hold_pct": bh_pct,
        "buy_hold_pnl": cap * bh_pct / 100,
        "max_dd": max_dd,
        "max_dd_pct": max_dd_pct,
        "max_runup": runup,
        "worst_adverse_pct": worst_adv,
        "worst_adverse_trade": None if worst_idx is None else worst_idx + 1,
        "worst_adverse_time": None if worst_idx is None else int(tr[worst_idx, K.T_ET] // 1000),
        "safe_leverage": safe_lev,
        "sharpe": sharpe,
        "sortino": sortino,
        "time_in_market_pct": in_market,
        "fees": float(st[K.S_FEES]),
        "funding": float(st[K.S_FUND]),
        "liquidations": int(st[K.S_LIQS]),
        "rebuys": int(st[K.S_ADDS]),
        "rebuys_skipped": int(st[K.S_ADDSKIP]),
        "rebuys_reduced": int(st[K.S_ADDCUT]),
        "trades_with_rebuys": int((tr[:, K.T_ADDS] > 0).sum()) if tr.shape[0] else 0,
        "max_rebuys": int(tr[:, K.T_ADDS].max()) if tr.shape[0] else 0,
        "max_margin": float(tr[:, K.T_MARGIN].max()) if tr.shape[0] else 0.0,
        "skipped_entries": int(st[K.S_SKIP]),
        "ambiguous_exits": int(st[K.S_AMBIG]),
        "open_at_end": open_at_end,
        "closed_at_end": bool(cfg.close_at_end and open_at_end is not None),
        "exit_reasons": reasons,
        "all": _side_stats(tr, cap),
        "long": _side_stats(longs, cap),
        "short": _side_stats(shorts, cap),
        "bars": int(k1 - k0),
        **coverage,
        "elapsed_s": round(elapsed, 2),
    }

    warnings = []
    if cfg.dca_max > 0 and not cfg.dca_steps and not (cfg.rules["long_add"]["conds"] or cfg.rules["short_add"]["conds"]):
        warnings.append("Activaste recompras pero no pusiste ninguna regla de recompra: no se hizo ninguna.")
    if cfg.dca_steps and cfg.sl_mode == "pct" and cfg.sl_value <= cfg.dca_steps[0]["dist_pct"]:
        warnings.append(f"El stop loss ({cfg.sl_value:g} %) está antes que la primera recompra "
                        f"({cfg.dca_steps[0]['dist_pct']:g} %): la operación se cierra antes de recomprar. Pon el "
                        f"stop más lejos que la última recompra o quítalo.")
    cover = dca_cover(cfg)
    if cover is not None:
        summary["dca_cover_pct"] = round(cover, 2)
    if warm_have < 50:
        warnings.append("Hay pocas velas antes de la fecha de inicio: los indicadores de las primeras velas pueden "
                        "diferir un poco de TradingView. Descarga datos de unos días antes del inicio.")
    if coverage["bars_1m"] and coverage["bars_1s"]:
        warnings.append(f"{coverage['days_1m']} día(s) sin velas de 1 s: ahí el SL/TP dentro de la vela se resolvió con velas de 1 m.")
    elif not coverage["bars_1s"] and cfg.use_1s:
        warnings.append("No hay velas de 1 s en este periodo: el SL/TP dentro de la vela se resolvió con velas de 1 m.")
    if summary["ambiguous_exits"]:
        warnings.append(f"{summary['ambiguous_exits']} operación(es) tocaron el SL y el TP en la misma vela de 1 m sin datos de 1 s: "
                        "se asumió que primero tocó el stop (regla conservadora). Están marcadas en la lista.")
    if summary["skipped_entries"]:
        warnings.append(f"{summary['skipped_entries']} entrada(s) no se hicieron: la orden quedaba por debajo de "
                        f"{cfg.min_notional:.0f} USDT (mínimo de Binance) o no alcanzaba el capital.")
    if summary["rebuys_reduced"]:
        warnings.append(f"{summary['rebuys_reduced']} recompra(s) se hicieron con menos margen del pedido: no alcanzaba "
                        "el capital libre y se usó lo que quedaba.")
    if summary["rebuys_skipped"]:
        warnings.append(f"{summary['rebuys_skipped']} recompra(s) no se hicieron: sin capital libre suficiente para "
                        f"una orden de {cfg.min_notional:.0f} USDT (mínimo de Binance).")
    has_mark_any, no_mark_days = mark_info
    if summary["liquidations"]:
        warnings.append(f"La estrategia fue liquidada {summary['liquidations']} vez/veces (margen aislado).")
    if cfg.sl_mode == "pct" and cfg.leverage > 1:
        liq_dist = (1 - (1 - 1 / cfg.leverage) / (1 - cfg.mmr_pct / 100)) * 100
        if cfg.sl_value >= liq_dist:
            warnings.append(f"El stop loss ({cfg.sl_value:g} %) está más lejos que la liquidación (≈{liq_dist:.1f} % con "
                            f"×{cfg.leverage:g}): la posición se liquida antes de llegar al stop. Usa un stop más cerca "
                            f"o menos apalancamiento.")
    if st[K.S_NOMARK] and not has_mark_any:
        warnings.append("No hay velas de precio de marca: la liquidación se estimó con el último precio.")
    elif no_mark_days and st[K.S_NOMARK]:
        warnings.append(f"Faltan las velas de precio de marca de {len(no_mark_days)} día(s) ({_day_ranges(no_mark_days)}): "
                        "ahí la liquidación se estimó con el último precio.")
    gaps = np.diff(tt) > TF_MS[cfg.timeframe] * 1.5 if tt.shape[0] > 1 else np.zeros(0, bool)
    if gaps.any():
        warnings.append(f"Hay {int(gaps.sum())} hueco(s) en las velas de {cfg.timeframe} del periodo (días sin datos).")

    # curva de capital (como mucho ~5000 puntos)
    step = max(1, math.ceil(ec.shape[0] / 5000))
    idx = np.arange(0, ec.shape[0], step)
    lastj = np.minimum(idx + step - 1, ec.shape[0] - 1)
    e_t = tt[idx]
    e_c = ec[lastj]
    e_dd = -np.maximum.reduceat(dd_pct, idx)
    e_bh = cap * bars["close"][k0:k1][lastj] / first_open
    return {
        "config": cfg.to_dict(),
        "summary": summary,
        "warnings": warnings,
        "equity": {
            "time": (e_t // 1000).astype(np.int64).tolist(),
            "equity": np.round(e_c, 6).tolist(),
            "drawdown_pct": np.round(e_dd, 4).tolist(),
            "buy_hold": np.round(e_bh, 6).tolist(),
        },
        "_trades": tr,
    }


def trade_rows(tr: np.ndarray, offset: int = 0, limit: int | None = None, tf_ms: int = 60_000):
    """Filas de la lista de operaciones (tabla y CSV)."""
    n = tr.shape[0]
    end = n if limit is None else min(n, offset + limit)
    cum = np.cumsum(tr[:, K.T_PNL]) if n else np.zeros(0)
    for j in range(offset, end):
        r = tr[j]
        side = int(r[K.T_SIDE])
        q, ep, xp = float(r[K.T_QTY]), float(r[K.T_EP]), float(r[K.T_XP])
        margin = float(r[K.T_MARGIN])
        best, worst = float(r[K.T_BEST]), float(r[K.T_WORST])
        flags = int(r[K.T_FLAGS])
        notes = []
        if flags & K.FLAG_AMBIG:
            notes.append("SL y TP en la misma vela de 1 m: se asumió el SL primero")
        if flags & K.FLAG_PATH:
            notes.append("trailing resuelto con velas de 1 m (recorrido supuesto)")
        if flags & K.FLAG_MARK_EST:
            notes.append("liquidación sin precio de marca")
        yield {
            "n": j + 1,
            "side": "long" if side > 0 else "short",
            "entry_time": int(r[K.T_ET] // 1000),
            "entry_price": ep,
            "exit_time": int(r[K.T_XT] // 1000),
            "exit_price": xp,
            "qty": q,
            "value": q * ep,
            "margin": margin,
            "adds": int(r[K.T_ADDS]) if r.shape[0] > K.T_ADDS else 0,
            "first_entry_price": float(r[K.T_EP0]) if r.shape[0] > K.T_EP0 and r[K.T_EP0] else ep,
            "pnl": float(r[K.T_PNL]),
            "pnl_pct": float(r[K.T_PNL]) / margin * 100 if margin else None,
            "fees": float(r[K.T_FEES]),
            "funding": float(r[K.T_FUND]),
            "runup": side * q * (best - ep),
            "drawdown": min(0.0, side * q * (worst - ep)),
            "bars": int(_bars_held(tr[j:j + 1])[0]),
            "reason": REASONS.get(int(r[K.T_REASON]), "?"),
            "cum_pnl": float(cum[j]),
            "flagged": bool(flags),
            "notes": "; ".join(notes),
        }


OVERLAY_TYPES = ("ema", "sma", "bb", "vwap")


def chart_window(repo: Repo, cfg: StrategyConfig, trades: np.ndarray | None, center_ms: int | None, limit: int = 600) -> dict:
    """Velas de la temporalidad de la estrategia alrededor de un momento, con sus indicadores y operaciones."""
    tf_ms = TF_MS[cfg.timeframe]
    limit = max(50, min(int(limit), 5000))
    end_ms = min(cfg.end_ms(), (int(time.time() * 1000) // DAY_MS + 1) * DAY_MS)
    if center_ms is not None:
        end_ms = max(cfg.start_ms() + limit * tf_ms, min(end_ms, center_ms + limit // 2 * tf_ms))
    start_ms = end_ms - limit * tf_ms
    bars = load_bars(repo, cfg, start_ms - warmup_bars(cfg) * tf_ms, end_ms)
    if bars is None:
        return {"available": False}
    k = int(np.searchsorted(bars["time"], start_ms))
    if k >= bars["time"].shape[0]:
        return {"available": False}
    inds = compute_indicators(cfg, bars, load_htf(repo, cfg, int(bars["time"][0]), end_ms) if htf_list(cfg) else None)

    def clean(a):
        a = np.asarray(a[k:], dtype=np.float64)
        return [None if not math.isfinite(v) else round(float(v), 10) for v in a]

    lines = []
    for ind in cfg.indicators:
        spec = INDICATORS[ind["type"]]
        for key, label in spec["lines"]:
            if key in ("tendencia", "div_alcista", "div_bajista"):
                continue  # valores 1/−1: se usan en las reglas, no se dibujan junto al RSI
            lines.append({"ind": ind["id"], "type": ind["type"], "line": key, "label": f"{ind['id']} {label}",
                          "overlay": ind["type"] in OVERLAY_TYPES, "values": clean(inds[ind["id"]][key])})
    t = bars["time"][k:]
    out_tr = []
    if trades is not None and trades.shape[0]:
        sel = np.nonzero((trades[:, K.T_XT] >= t[0]) & (trades[:, K.T_ET] < end_ms))[0]
        for j in sel[:2000]:
            r = trades[j]
            out_tr.append({"n": int(j + 1), "side": "long" if r[K.T_SIDE] > 0 else "short",
                           "entry_time": int(r[K.T_ET] // 1000), "entry_price": float(r[K.T_EP]),
                           "exit_time": int(r[K.T_XT] // 1000), "exit_price": float(r[K.T_XP]),
                           "reason": REASONS.get(int(r[K.T_REASON]), "?"), "pnl": float(r[K.T_PNL])})
    return {"available": True, "tf": cfg.timeframe, "time": (t // 1000).tolist(),
            "open": bars["open"][k:].tolist(), "high": bars["high"][k:].tolist(), "low": bars["low"][k:].tolist(),
            "close": bars["close"][k:].tolist(), "lines": lines, "trades": out_tr}
