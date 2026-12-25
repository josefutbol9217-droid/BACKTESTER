"""Bot de grid de futuros: configuración, carga de datos mes a mes y resultados."""

from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import date, datetime, timezone

import numpy as np

from ..data.datasets import DATASETS
from ..data.repo import Repo
from ..data.store import month_bounds_ms
from ..symbols import spec
from . import grid_kernel as K

DAY_MS = 86_400_000
MIN_NOTIONAL = 5.0  # USDT: orden mínima de Binance en futuros

MODES = {"neutral": 0, "long": 1, "short": 2}
SPACINGS = ("aritmetica", "geometrica")
FILL_MODES = ("cruce", "toque")
STOP_SOURCES = ("ultimo", "marca")
KIND_NAMES = {K.F_GRID: "grid", K.F_OPEN: "apertura", K.F_STOP: "tope", K.F_LIQ: "liquidacion", K.F_END: "cierre_final"}
STOP_REASONS = {0: None, 1: "Se detuvo al tocar el tope inferior", 2: "Se detuvo al tocar el tope superior", 3: "LIQUIDADO"}


class Cancelled(Exception):
    pass


@dataclass
class GridConfig:
    name: str = "Mi grid"
    symbol: str = "DOGEUSDT"
    start: str = "2024-01-01"
    end: str = "2024-12-31"
    lower: float = 0.06
    upper: float = 0.2
    grids: int = 50
    spacing: str = "aritmetica"
    direction: str = "neutral"
    investment: float = 1000.0  # USDT de margen
    leverage: float = 3.0
    trigger_price: float | None = None  # arranca cuando el precio toca este valor
    stop_low: float | None = None  # se detiene y cierra todo si el precio baja a este valor
    stop_high: float | None = None  # … o si sube a este valor
    stop_source: str = "ultimo"  # «ultimo» o «marca»
    fee_maker_pct: float = 0.02
    fee_taker_pct: float = 0.05
    slippage_pct: float = 0.02  # solo para órdenes a mercado
    fill_mode: str = "cruce"
    tick: float = 0.00001
    qty_step: float = 1.0
    # Cantidad por orden, como Binance: coef × inversión × apalancamiento ÷ suma de los precios de los niveles.
    # 0,8 reproduce la cantidad que muestra Binance; qty_override permite poner la cantidad exacta.
    qty_coef: float = 0.8
    qty_override: float | None = None
    mmr_pct: float = 0.65  # margen de mantenimiento (DOGEUSDT, primer nivel; comprobado con Binance)
    min_notional: float | None = None  # orden mínima en USDT; None = la de la moneda (symbols.py)
    close_at_end: bool = True
    # Long/short: abrir a mercado la posición inicial al crear el bot (opción de Binance). Por defecto no.
    open_initial: bool = False
    notes: str = ""
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict) -> GridConfig:
        known = {f.name for f in fields(cls)}
        d = dict(d)
        if "qty_coef" not in d and d.get("mmr_pct") == 0.5:
            d["mmr_pct"] = 0.65  # bots guardados con v0.2.x: el 0,5 % era el valor por defecto anterior
        sp = spec(d.get("symbol", "DOGEUSDT"))
        for k in ("tick", "qty_step", "mmr_pct"):  # lo que no venga, según la moneda
            if d.get(k) is None:
                d[k] = sp[k]
        cfg = cls(**{k: v for k, v in d.items() if k in known})
        cfg.validate()
        return cfg

    def to_dict(self) -> dict:
        return asdict(self)

    def validate(self) -> None:
        def num(name, lo=None, hi=None, allow_none=False):
            v = getattr(self, name)
            if v is None or v == "":
                if allow_none:
                    setattr(self, name, None)
                    return
                raise ValueError(f"Falta el valor de «{name}»")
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
        for d in ("start", "end"):
            try:
                date.fromisoformat(getattr(self, d))
            except (TypeError, ValueError):
                raise ValueError(f"Fecha inválida en «{d}»") from None
        if self.end < self.start:
            raise ValueError("La fecha final es anterior a la inicial")
        num("lower", 0)
        num("upper", 0)
        if not self.lower > 0 or self.upper <= self.lower:
            raise ValueError("El precio superior debe ser mayor que el inferior (y ambos mayores que 0)")
        try:
            self.grids = int(self.grids)
        except (TypeError, ValueError):
            raise ValueError("La cantidad de grids debe ser un número entero") from None
        if not 2 <= self.grids <= 1000:
            raise ValueError("La cantidad de grids debe estar entre 2 y 1000")
        if self.spacing not in SPACINGS:
            raise ValueError("Espaciado inválido")
        if self.direction not in MODES:
            raise ValueError("Dirección inválida (neutral, long o short)")
        num("investment", 1)
        num("leverage", 1, 125)
        num("trigger_price", 0, allow_none=True)
        num("stop_low", 0, allow_none=True)
        num("stop_high", 0, allow_none=True)
        if self.stop_low is not None and self.stop_low >= self.upper:
            raise ValueError("El tope inferior debe estar por debajo del precio superior del grid")
        if self.stop_high is not None and self.stop_high <= self.lower:
            raise ValueError("El tope superior debe estar por encima del precio inferior del grid")
        if self.stop_source not in STOP_SOURCES:
            raise ValueError("Fuente de los topes inválida")
        num("fee_maker_pct", -1, 5)
        num("fee_taker_pct", -1, 5)
        num("slippage_pct", 0, 10)
        num("tick", 1e-12)
        num("qty_step", 0)
        num("qty_coef", 0.01, 1)
        num("qty_override", 0, allow_none=True)
        if self.qty_override == 0:
            self.qty_override = None
        num("mmr_pct", 0, 50)
        if self.fill_mode not in FILL_MODES:
            raise ValueError("Modo de llenado inválido")
        self.close_at_end = bool(self.close_at_end)
        self.open_initial = bool(self.open_initial)

    def levels(self) -> np.ndarray:
        n = self.grids
        if self.spacing == "aritmetica":
            lv = np.linspace(self.lower, self.upper, n + 1)
        else:
            lv = self.lower * (self.upper / self.lower) ** (np.arange(n + 1) / n)
        lv = np.round(np.round(lv / self.tick) * self.tick, 12)
        if np.any(np.diff(lv) <= 0):
            raise ValueError("El rango es muy angosto para tantos grids (dos niveles quedan en el mismo precio)")
        return lv

    def start_ms(self) -> int:
        return _day_ms(self.start)

    def end_ms(self) -> int:
        return _day_ms(self.end) + DAY_MS  # la fecha final se incluye completa


def _day_ms(s: str) -> int:
    d = date.fromisoformat(s)
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)


def _months(start_ms: int, end_ms: int) -> list[str]:
    d0 = datetime.fromtimestamp(start_ms / 1000, timezone.utc)
    d1 = datetime.fromtimestamp((end_ms - 1) / 1000, timezone.utc)
    out, y, m = [], d0.year, d0.month
    while (y, m) <= (d1.year, d1.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _day_index(t_ms: np.ndarray) -> np.ndarray:
    return t_ms // DAY_MS


def _iso_day_to_index(day: str) -> int:
    return _day_ms(day) // DAY_MS


def grid_estimates(cfg: GridConfig, price: float | None = None) -> dict:
    """Números para mostrar mientras se arma el bot (no necesitan datos)."""
    lv = cfg.levels()
    steps = np.diff(lv)
    # Como Binance: con los niveles sin redondear al tick, y cortando (no redondeando) a 2 decimales.
    n = cfg.grids
    raw = (np.linspace(cfg.lower, cfg.upper, n + 1) if cfg.spacing == "aritmetica"
           else cfg.lower * (cfg.upper / cfg.lower) ** (np.arange(n + 1) / n))
    # Ganancia neta de comprar en un nivel y vender en el siguiente, con la comisión sobre cada precio:
    # (venta × (1 − f) − compra × (1 + f)) ÷ compra.
    f = cfg.fee_maker_pct / 100
    ratio = raw[1:] / raw[:-1]
    pct = np.floor((ratio * (1 - f) - (1 + f)) * 100 * 100 + 1e-9) / 100
    fees = 0.0
    out = {
        "levels": lv.tolist() if lv.shape[0] <= 1001 else None,
        "step_min": float(steps.min()),
        "step_max": float(steps.max()),
        "profit_pct_min": float(pct.min() - fees),
        "profit_pct_max": float(pct.max() - fees),
    }
    p = price or (cfg.lower + cfg.upper) / 2
    q = _qty(cfg, p)
    out.update({"ref_price": p, "qty_per_grid": q, "notional_per_order": q * p})
    if q > 0:
        out["liquidation"] = estimate_liquidation(cfg, lv, q, p)
    return out


def estimate_liquidation(cfg: GridConfig, levels: np.ndarray, q: float, p0: float) -> dict:
    """Precio de liquidación estimado de un bot de grid al crearlo (como el que muestra Binance).

    No es la fórmula de una orden normal: el margen es TODA la inversión y la posición va
    creciendo a medida que el precio va en contra y se llenan las órdenes del grid. Se calcula
    caminando el precio hacia abajo (y hacia arriba) desde el arranque, nivel por nivel, sin rebotes.
    """
    n = levels.shape[0] - 1
    k = int(np.argmin(np.abs(levels - p0)))  # el nivel más cercano queda sin orden
    n1 = n - k
    no_init = cfg.direction != "neutral" and not cfg.open_initial
    b = q * n1 if (cfg.direction == "neutral" or no_init) else {"long": 0.0, "short": q * n}[cfg.direction]
    pos0 = q * n1 - b
    mmr = cfg.mmr_pct / 100
    # Igual que la pantalla de Binance: sin comisiones ni deslizamiento.
    entry = p0

    def walk(down: bool):
        pos, avg, real = pos0, entry if pos0 else 0.0, 0.0
        fees = 0.0
        if down:
            fills = [float(levels[i]) for i in range(n - n1 - 1, -1, -1)]  # compras, de arriba hacia abajo
        else:
            fills = [float(levels[i]) for i in range(n - n1 + 1, n + 1)]  # ventas, de abajo hacia arriba
        if no_init and (down == (cfg.direction == "short")):
            fills = []  # sin posición inicial, ese lado no tiene órdenes
        prev = p0
        for nxt in fills + [0.0 if down else math.inf]:
            m = cfg.investment + real - fees
            if down and pos > 0:
                lp = (pos * avg - m) / (pos * (1 - mmr))
                if nxt <= lp <= prev:
                    return lp, pos
            elif not down and pos < 0:
                s = -pos
                lp = (m + s * avg) / (s * (1 + mmr))
                if prev <= lp <= nxt:
                    return lp, pos
            if nxt in (0.0, math.inf):
                return None, pos
            d = q if down else -q  # se llena la orden del grid en nxt
            if pos == 0 or (pos > 0) == (d > 0):
                avg = (avg * abs(pos) + nxt * abs(d)) / (abs(pos) + abs(d))
                pos += d
            else:
                real += min(abs(d), abs(pos)) * (nxt - avg) * (1 if pos > 0 else -1)
                pos += d
                if abs(pos) < 1e-12:
                    pos, avg = 0.0, 0.0
                elif (pos > 0) != (pos - d > 0):
                    avg = nxt
            prev = nxt
        return None, pos

    # Lo que muestra Binance al crear el bot (comprobado con tres capturas): supone que se llenan
    # TODAS las órdenes en contra a su precio (en long, todas las compras de abajo), pero no cuenta
    # la posición que se abre al arrancar. Si con eso no alcanza a perder el margen, muestra 0.
    buys = levels[:n - n1]  # niveles con compra (debajo del nivel que queda sin orden)
    sells = levels[n - n1 + 1:]  # niveles con venta
    bz = {"down": None, "up": None}
    if cfg.direction in ("long", "neutral") and buys.shape[0]:
        pos = q * buys.shape[0]
        bz["down"] = max((q * float(buys.sum()) - cfg.investment) / (pos * (1 - mmr)), 0.0)
    if cfg.direction in ("short", "neutral") and sells.shape[0]:
        pos = q * sells.shape[0]
        bz["up"] = (cfg.investment + q * float(sells.sum())) / (pos * (1 + mmr))
    out = {"binance": bz, "initial_position": pos0}
    for key, down in (("down", True), ("up", False)):
        lp, pos = walk(down)
        out[key] = None if lp is None else {"price": lp, "pct": (lp / p0 - 1) * 100, "position": pos}
    return out


def _qty(cfg: GridConfig, price: float | None = None) -> float:
    """Cantidad por orden (en la moneda). No depende del precio de arranque: usa la suma de los niveles."""
    if cfg.qty_override:
        return float(cfg.qty_override)
    q = cfg.qty_coef * cfg.investment * cfg.leverage / float(np.sum(cfg.levels()))
    if cfg.qty_step > 0:
        q = round(math.floor(q / cfg.qty_step + 1e-9) * cfg.qty_step, 10)
    return q


# --- carga de datos -------------------------------------------------------------------------
class MonthData:
    __slots__ = ("t", "o", "h", "l", "c", "f1s", "n1s", "n1m", "d1s", "d1m", "mt", "mh", "ml", "mo", "no_mark_days")


def load_month(repo: Repo, symbol: str, month: str, start_ms: int, end_ms: int, use_1s: bool = True) -> MonthData | None:
    """Velas de un mes: 1 s donde hay, 1 m en los días sin 1 s; más el precio de marca de 1 m."""
    store = repo.store
    s1 = store.read_month("um", symbol, "trades_1s", month, mmap=True) if use_1s else None
    m1 = store.read_month("um", symbol, "klines_1m", month, mmap=True)
    parts = []
    n1s = n1m = d1s = d1m = 0
    days_1s = np.zeros(0, dtype=np.int64)
    if s1 is not None and s1["time"].shape[0]:
        t = s1["time"]
        i0, i1 = np.searchsorted(t, [start_ms, end_ms])
        if i1 > i0:
            parts.append({k: np.asarray(s1[k][i0:i1]) for k in ("time", "open", "high", "low", "close")})
            parts[-1]["f1s"] = np.ones(i1 - i0, np.int8)
            n1s = int(i1 - i0)
            d1s = int(np.unique(_day_index(np.asarray(t[i0:i1]))).shape[0])
        m0, m_end = month_bounds_ms(month)
        st = repo.index.day_status(DATASETS["trades_1s"].key(symbol), _iso(m0), _iso(m_end - 1))
        days_1s = np.array(sorted(_iso_day_to_index(d) for d, s in st.items() if s in ("ok", "partial", "api")), dtype=np.int64)
    if m1 is not None and m1["time"].shape[0]:
        t = m1["time"]
        i0, i1 = np.searchsorted(t, [start_ms, end_ms])
        if i1 > i0:
            tt = np.asarray(t[i0:i1])
            keep = ~np.isin(_day_index(tt), days_1s) if days_1s.shape[0] else np.ones(tt.shape[0], bool)
            if keep.any():
                parts.append({k: np.asarray(m1[k][i0:i1])[keep] for k in ("time", "open", "high", "low", "close")})
                parts[-1]["f1s"] = np.zeros(int(keep.sum()), np.int8)
                n1m = int(keep.sum())
                d1m = int(np.unique(_day_index(tt[keep])).shape[0])
    if not parts:
        return None
    md = MonthData()
    if len(parts) == 1:
        cols = parts[0]
    else:
        cols = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
        order = np.argsort(cols["time"], kind="stable")
        cols = {k: v[order] for k, v in cols.items()}
    md.t = np.ascontiguousarray(cols["time"], dtype=np.int64)
    md.o = np.ascontiguousarray(cols["open"], dtype=np.float64)
    md.h = np.ascontiguousarray(cols["high"], dtype=np.float64)
    md.l = np.ascontiguousarray(cols["low"], dtype=np.float64)
    md.c = np.ascontiguousarray(cols["close"], dtype=np.float64)
    md.f1s = np.ascontiguousarray(cols["f1s"], dtype=np.int8)
    md.n1s, md.n1m, md.d1s, md.d1m = n1s, n1m, d1s, d1m
    mk = store.read_month("um", symbol, "mark_1m", month, mmap=True)
    if mk is not None and mk["time"].shape[0]:
        md.mt = np.ascontiguousarray(mk["time"], dtype=np.int64)
        md.mh = np.ascontiguousarray(mk["high"], dtype=np.float64)
        md.ml = np.ascontiguousarray(mk["low"], dtype=np.float64)
        md.mo = np.ascontiguousarray(mk["open"], dtype=np.float64)
    else:
        md.mt = np.zeros(0, np.int64)
        md.mh = md.ml = md.mo = np.zeros(0, np.float64)
    bar_days = np.unique(_day_index(md.t))
    md.no_mark_days = bar_days[~np.isin(bar_days, np.unique(_day_index(md.mt)))].tolist()
    return md


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).date().isoformat()


def price_at(repo: Repo, symbol: str, ms: int) -> float | None:
    """Precio de apertura de la primera vela desde ms (lectura liviana, para la vista previa)."""
    month = _months(ms, ms + 1)[0]
    for kind in ("klines_1m", "trades_1s"):
        for m in (month, _months(ms + 32 * DAY_MS, ms + 32 * DAY_MS + 1)[0]):
            d = repo.store.read_month("um", symbol, kind, m, mmap=True)
            if d is None:
                continue
            j = int(np.searchsorted(d["time"], ms))
            if j < d["time"].shape[0]:
                return float(d["open"][j])
    return None


def _first_price(repo: Repo, symbol: str, months: list[str], start_ms: int, end_ms: int) -> float | None:
    for month in months:
        md = load_month(repo, symbol, month, start_ms, end_ms)
        if md is not None and md.t.shape[0]:
            return float(md.o[0])
    return None


# --- ejecución ----------------------------------------------------------------------------------
FILL_CAP = 200_000
EQ_CAP = 20_000


def run_grid(repo: Repo, cfg: GridConfig, progress=None, cancelled=None) -> dict:
    """Corre el backtest completo. progress(fracción, texto) y cancelled() son opcionales."""
    t_start = time.perf_counter()
    cfg.validate()
    symbol = cfg.symbol
    start_ms, end_ms = cfg.start_ms(), cfg.end_ms()
    now_ms = int(time.time() * 1000)
    end_ms = min(end_ms, (now_ms // DAY_MS + 1) * DAY_MS)  # nada después de hoy
    if end_ms <= start_ms:
        raise ValueError("La fecha de inicio está en el futuro")
    months = _months(start_ms, end_ms)
    levels = cfg.levels()

    p_ref = cfg.trigger_price or _first_price(repo, symbol, months, start_ms, end_ms)
    if p_ref is None:
        raise ValueError("No hay velas descargadas en ese rango de fechas. Descárgalas en la pestaña «Datos».")
    q = _qty(cfg, p_ref)
    if q <= 0:
        raise ValueError("La inversión es muy chica para tantos grids: cada orden quedaría en 0 DOGE")

    prm = np.zeros(K.P_SIZE)
    prm[K.P_Q] = q
    prm[K.P_MODE] = MODES[cfg.direction]
    prm[K.P_MAKER] = cfg.fee_maker_pct / 100
    prm[K.P_TAKER] = cfg.fee_taker_pct / 100
    prm[K.P_CROSS] = cfg.tick if cfg.fill_mode == "cruce" else 0.0
    prm[K.P_TRIGGER] = np.nan if cfg.trigger_price is None else cfg.trigger_price
    prm[K.P_STOP_LO] = np.nan if cfg.stop_low is None else cfg.stop_low
    prm[K.P_STOP_HI] = np.nan if cfg.stop_high is None else cfg.stop_high
    prm[K.P_SLIP] = cfg.slippage_pct / 100
    prm[K.P_MMR] = cfg.mmr_pct / 100
    prm[K.P_MARGIN] = cfg.investment
    prm[K.P_START_T] = start_ms
    prm[K.P_END_T] = end_ms
    prm[K.P_STOP_MARK] = 1.0 if cfg.stop_source == "marca" else 0.0
    prm[K.P_OPEN_INIT] = 1.0 if cfg.open_initial else 0.0

    st = K.new_state()
    st[K.S_PEAK] = cfg.investment
    k_levels = levels.copy()
    lastside = np.zeros(cfg.grids, dtype=np.int8)

    fund = repo.store.load_range("um", symbol, "funding", start_ms, end_ms)
    if fund is not None and fund["time"].shape[0]:
        ft = np.ascontiguousarray(fund["time"], dtype=np.int64)
        fr = np.ascontiguousarray(fund["rate"], dtype=np.float64)
    else:
        ft = np.zeros(0, np.int64)
        fr = np.zeros(0, np.float64)
    fm = np.full(ft.shape[0], np.nan)

    buf_f = [np.zeros(FILL_CAP, np.float64), np.zeros(FILL_CAP, np.float64), np.zeros(FILL_CAP, np.float64),
             np.zeros(FILL_CAP, np.int8), np.zeros(FILL_CAP, np.int32), np.zeros(FILL_CAP, np.float64)]
    buf_e = [np.zeros(EQ_CAP, np.float64) for _ in range(5)]
    fills_parts: list[list[np.ndarray]] = []
    eq_parts: list[list[np.ndarray]] = []
    bars_1s = bars_1m = days_1s = days_1m = 0
    days_no_data: list[str] = []
    last_t = last_c = None
    has_mark_any = False
    no_mark_days: list[int] = []

    for mi, month in enumerate(months):
        if cancelled and cancelled():
            raise Cancelled()
        if progress:
            progress(mi / len(months), f"Mes {month} ({mi + 1} de {len(months)})")
        md = load_month(repo, symbol, month, start_ms, end_ms)
        if md is None:
            days_no_data.append(month)
            continue
        bars_1s += md.n1s
        bars_1m += md.n1m
        days_1s += md.d1s
        days_1m += md.d1m
        has_mark_any = has_mark_any or md.mt.shape[0] > 0
        no_mark_days.extend(md.no_mark_days)
        # precio de marca en cada funding de este mes
        if ft.shape[0] and md.mt.shape[0]:
            m0, m1 = month_bounds_ms(month)
            sel = np.nonzero((ft >= m0) & (ft < m1))[0]
            if sel.shape[0]:
                minute = (ft[sel] // 60_000) * 60_000
                j = np.searchsorted(md.mt, minute)
                ok = (j < md.mt.shape[0]) & (md.mt[np.minimum(j, md.mt.shape[0] - 1)] == minute)
                fm[sel[ok]] = md.mo[j[ok]]
        st[K.S_MI] = 0
        i = 0
        n = md.t.shape[0]
        while i < n:
            i, nf, ne = K.run_chunk(md.t, md.o, md.h, md.l, md.c, md.mt, md.mh, md.ml, ft, fr, fm,
                                    k_levels, prm, st, lastside, *buf_f, *buf_e, i)
            if nf:
                fills_parts.append([b[:nf].copy() for b in buf_f])
            if ne:
                eq_parts.append([b[:ne].copy() for b in buf_e])
            if cancelled and cancelled():
                raise Cancelled()
        if st[K.S_LAST_T] == st[K.S_LAST_T]:
            last_t, last_c = int(st[K.S_LAST_T]), float(st[K.S_PREVC])
        elif n:
            last_t, last_c = int(md.t[-1]), float(md.c[-1])
        if st[K.S_STOPPED] != 0:
            break

    if st[K.S_STARTED] == 0:
        if last_t is None:
            raise ValueError("No hay velas descargadas en ese rango de fechas. Descárgalas en la pestaña «Datos».")
        msg = "El precio nunca tocó el precio de activación: el bot no llegó a arrancar." if cfg.trigger_price else "El bot no llegó a arrancar."
        raise ValueError(msg)

    unreal_end = st[K.S_POS] * (last_c - st[K.S_AVG]) if last_c is not None else 0.0
    pos_before_close = float(st[K.S_POS])
    avg_before_close = float(st[K.S_AVG])
    if cfg.close_at_end and st[K.S_STOPPED] == 0 and st[K.S_POS] != 0 and last_t is not None:
        nf = K.close_at_end(st, prm, float(last_t), last_c, *buf_f)
        if nf:
            fills_parts.append([b[:nf].copy() for b in buf_f])
        st[K.S_HCLOSE] = K._equity(st, prm, last_c)
        st[K.S_HPOS] = st[K.S_POS]
    ne = K.flush_hour(st, *buf_e)
    if ne:
        eq_parts.append([b[:ne].copy() for b in buf_e])

    fills = _concat(fills_parts, 6)
    eq = _concat(eq_parts, 5)
    final_equity = float(eq[1][-1]) if eq[0].shape[0] else cfg.investment
    if st[K.S_STOPPED] == 3:
        final_equity = 0.0

    return _build_result(cfg, levels, q, st, fills, eq, final_equity, (bars_1s, bars_1m, days_1s, days_1m), (has_mark_any, no_mark_days),
                         pos_before_close, avg_before_close, unreal_end, last_t, last_c, days_no_data,
                         time.perf_counter() - t_start)


def _day_ranges(days: list[int], limit: int = 4) -> str:
    """[19700, 19701, 19705] → «01/12/2023–02/12/2023, 06/12/2023»."""
    days = sorted(set(days))
    rng: list[list[int]] = []
    for d in days:
        if rng and d == rng[-1][1] + 1:
            rng[-1][1] = d
        else:
            rng.append([d, d])
    fmt = lambda d: datetime.fromtimestamp(d * 86400, timezone.utc).strftime("%d/%m/%Y")  # noqa: E731
    txt = ", ".join(fmt(a) if a == b else f"{fmt(a)}–{fmt(b)}" for a, b in rng[:limit])
    return txt + (f" y {len(rng) - limit} tramo(s) más" if len(rng) > limit else "")


def _concat(parts, ncols):
    if not parts:
        return [np.zeros(0) for _ in range(ncols)]
    return [np.concatenate([p[k] for p in parts]) for k in range(ncols)]


def _build_result(cfg, levels, q, st, fills, eq, final_equity, coverage, mark_info,
                  pos_end, avg_end, unreal_end, last_t, last_c, months_no_data, elapsed):
    bars_1s, bars_1m, days_1s, days_1m = coverage
    has_mark_any, no_mark_days = mark_info
    inv = cfg.investment
    pnl = final_equity - inv
    start_t = float(st[K.S_START_T])
    end_t = float(st[K.S_STOP_T]) if st[K.S_STOPPED] != 0 else float(last_t)
    days = max((end_t - start_t) / DAY_MS, 1 / 24)
    start_p = float(st[K.S_START_P])
    ft, fp, fq, fk, fs, fr = fills
    total_bars = bars_1s + bars_1m
    warnings = []
    notional = q * float(levels[0])
    if notional < cfg.min_notional:
        warnings.append(
            f"Cada orden vale ≈ {notional:.2f} USDT en el nivel más bajo: Binance exige al menos {cfg.min_notional:.0f} USDT por orden. "
            "Sube la inversión o baja la cantidad de grids."
        )
    if bars_1m and bars_1s:
        warnings.append(f"{days_1m} de {days_1s + days_1m} días se simularon con velas de 1 m (faltan las velas de 1 s de esos días).")
    elif bars_1m:
        warnings.append("Todo el recorrido se simuló con velas de 1 m: descarga las velas de 1 s para más precisión.")
    if st[K.S_MARK_EST] > 0 and not has_mark_any:
        warnings.append("No hay velas de precio de marca: la liquidación se estimó con el último precio.")
    elif no_mark_days:
        warnings.append(
            f"Faltan las velas de precio de marca de {len(no_mark_days)} día(s) ({_day_ranges(no_mark_days)}): "
            "ahí la liquidación se estimó con el último precio. Descárgalas en «Datos» (Precio de marca 1m)."
        )
    elif st[K.S_MARK_EST] > 0:
        share = st[K.S_MARK_EST] / max(total_bars, 1) * 100
        warnings.append(
            f"En algunos minutos sueltos Binance no publicó el precio de marca ({share:.2f} % de las velas): "
            "ahí la liquidación se estimó con el último precio."
        )
    if months_no_data:
        warnings.append(f"Meses sin datos: {', '.join(months_no_data)}.")
    if not (levels[0] <= start_p <= levels[-1]):
        warnings.append("El precio de arranque quedó fuera del rango del grid.")

    # curva de capital (se reduce si es muy larga)
    et, ec, emin, epos, epx = eq
    step = max(1, math.ceil(et.shape[0] / 20_000))
    if step > 1:
        idx = np.arange(0, et.shape[0], step)
        last = np.minimum(idx + step - 1, et.shape[0] - 1)
        emin = np.minimum.reduceat(emin, idx)
        et, ec, epos, epx = et[idx], ec[last], epos[last], epx[last]
    peak = np.maximum.accumulate(np.maximum(ec, inv)) if ec.shape[0] else ec
    dd_pct = np.where(peak > 0, (emin - peak) / peak * 100, 0.0) if ec.shape[0] else ec

    grid_mask = fk == K.F_GRID
    summary = {
        "initial": inv,
        "final": final_equity,
        "pnl": pnl,
        "pnl_pct": pnl / inv * 100,
        "profitable": pnl > 0,
        "apr_pct": pnl / inv * 100 * 365 / days,
        "days": days,
        "start_time": int(start_t // 1000),
        "end_time": int(end_t // 1000),
        "start_price": start_p,
        "end_price": last_c,
        "price_change_pct": (last_c / start_p - 1) * 100 if start_p else None,
        "grid_profit": float(st[K.S_GP]),
        "cycles": int(st[K.S_CYCLES]),
        "cycles_per_day": float(st[K.S_CYCLES]) / days,
        "grid_fills": int(grid_mask.sum()),
        "fees": float(st[K.S_FEES]),
        "funding": float(st[K.S_FUND]),
        "realized": float(st[K.S_REAL]),
        "max_dd": float(st[K.S_MAXDD]),
        "max_dd_pct": float(st[K.S_MAXDD_PCT]) * 100,
        "max_position": float(st[K.S_MAXPOS]),
        "position_end": pos_end,
        "avg_price_end": avg_end,
        "unrealized_end": unreal_end,
        "closed_at_end": bool(cfg.close_at_end and st[K.S_STOPPED] == 0),
        "qty_per_grid": q,
        "est_liquidation": estimate_liquidation(cfg, levels, q, start_p) if q > 0 and start_p else None,
        "stop_reason": STOP_REASONS[int(st[K.S_STOPPED])],
        "liquidated": int(st[K.S_STOPPED]) == 3,
        "liquidation_price": None if math.isnan(st[K.S_LIQ_P]) else float(st[K.S_LIQ_P]),
        "bars_1s": bars_1s,
        "bars_1m": bars_1m,
        "days_1s": days_1s,
        "days_1m": days_1m,
        "mark_estimated_bars": int(st[K.S_MARK_EST]),
        "elapsed_s": round(elapsed, 2),
    }
    return {
        "config": cfg.to_dict(),
        "levels": levels.tolist(),
        "summary": summary,
        "warnings": warnings,
        "equity": {
            "time": (et // 1000).astype(np.int64).tolist(),
            "equity": np.round(ec, 6).tolist(),
            "low": np.round(emin, 6).tolist(),
            "drawdown_pct": np.round(dd_pct, 4).tolist(),
            "position": np.round(epos, 6).tolist(),
            "price": epx.tolist(),
        },
        "_fills": {"time": ft, "price": fp, "qty": fq, "kind": fk, "slot": fs, "realized": fr},
    }


def fills_rows(fills: dict, offset: int = 0, limit: int | None = None):
    """Filas de la lista de operaciones (para la tabla y el CSV)."""
    n = fills["time"].shape[0]
    end = n if limit is None else min(n, offset + limit)
    for j in range(offset, end):
        qty = float(fills["qty"][j])
        price = float(fills["price"][j])
        yield {
            "n": j + 1,
            "time": int(fills["time"][j] // 1000),
            "kind": KIND_NAMES[int(fills["kind"][j])],
            "side": "compra" if qty > 0 else "venta",
            "price": price,
            "qty": abs(qty),
            "value": abs(qty) * price,
            "grid": int(fills["slot"][j]) + 1 if fills["slot"][j] >= 0 else None,
            "realized": float(fills["realized"][j]),
        }
