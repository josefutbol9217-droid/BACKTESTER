"""Prueba en vivo de una estrategia en la cuenta DEMO de Binance Futuros (dinero de prueba).

Seguridad:
  * Solo habla con el servidor de demostración de Binance (DEMO_BASE). La dirección está fija en el
    código y no se puede cambiar desde la interfaz: las claves de una cuenta real no funcionan ahí,
    así que este módulo NUNCA puede operar con dinero real.
  * Las claves de la cuenta demo se guardan solo en esta PC (carpeta de estado del programa).

Funcionamiento: al cierre de cada vela de la temporalidad de la estrategia se piden las velas a
Binance, se calculan las mismas señales que en el backtest (mismo código) y, si toca, se manda una
orden a mercado, igual que el backtest (que ejecuta en la apertura de la vela siguiente).
El stop loss, el take profit y el trailing los vigila el programa cada pocos segundos con el último
precio y cierran a mercado: funcionan solo mientras el programa está abierto.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import os
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

import httpx
import numpy as np

from . import ta
from .engine.strategy import DIST_MODES, TF_MS, StrategyConfig, build_signals, htf_list, htf_warmup, warmup_bars
from .paths import app_state_dir

log = logging.getLogger("backtester.live")

DEMO_BASE = "https://demo-fapi.binance.com"  # Binance Futuros «Demo Trading»: dinero de prueba
KLINES_MAX = 1500
CHECK_EVERY_S = 5.0
BAR_DELAY_MS = 3000  # se espera un poco tras el cierre de la vela para que Binance la tenga cerrada
MAX_LOG = 300


class LiveError(Exception):
    pass


def _is_demo(base: str) -> bool:
    host = base.split("//", 1)[-1].split("/", 1)[0]
    return host.startswith("demo-") or host.startswith("testnet.")


# --- claves ------------------------------------------------------------------------------------
def _keys_path():
    return app_state_dir() / "binance_demo.json"


def load_keys() -> dict | None:
    p = _keys_path()
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if d.get("api_key") and d.get("api_secret"):
            return d
    except (OSError, ValueError):
        pass
    return None


def save_keys(api_key: str, api_secret: str) -> None:
    api_key, api_secret = api_key.strip(), api_secret.strip()
    if not (20 <= len(api_key) <= 128 and 20 <= len(api_secret) <= 128):
        raise LiveError("La clave o el secreto no tienen el largo esperado. Cópialos de nuevo desde Binance Demo.")
    p = _keys_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"api_key": api_key, "api_secret": api_secret}), encoding="utf-8")
    os.replace(tmp, p)


def delete_keys() -> None:
    _keys_path().unlink(missing_ok=True)


# --- cliente de la API demo ---------------------------------------------------------------------
ERROR_HINTS = {
    -2014: "La clave API no es válida para la cuenta demo (¿la copiaste de la cuenta real o con espacios?).",
    -2015: "Clave API rechazada: debe ser una clave creada en Binance Demo Trading, con permiso de futuros.",
    -1021: "La hora de la PC está desfasada; el programa la corrige sola, vuelve a intentar.",
    -2019: "No hay margen suficiente en la cuenta demo.",
    -4164: "La orden es menor que el mínimo de Binance (5 USDT de valor; 20 en ETH y 100 en BTC). Sube el margen o el apalancamiento.",
}


class DemoClient:
    def __init__(self, api_key: str, api_secret: str, base: str = DEMO_BASE, transport=None):
        if not _is_demo(base):  # defensa extra: nunca el servidor real
            raise LiveError("Este módulo solo puede usar el servidor de demostración de Binance.")
        self.base = base
        self.key = api_key
        self.secret = api_secret.encode()
        self.offset = 0
        self.http = httpx.Client(base_url=base, timeout=15.0, transport=transport,
                                 headers={"X-MBX-APIKEY": api_key})

    def close(self):
        self.http.close()

    def _check(self, r: httpx.Response):
        try:
            data = r.json()
        except ValueError:
            data = None
        if r.status_code >= 400 or (isinstance(data, dict) and isinstance(data.get("code"), int) and data["code"] < 0):
            code = data.get("code") if isinstance(data, dict) else None
            msg = data.get("msg") if isinstance(data, dict) else r.text[:200]
            hint = ERROR_HINTS.get(code, "")
            raise LiveError(f"Binance demo respondió {code or r.status_code}: {msg}. {hint}".strip())
        return data

    def public(self, path: str, **params):
        return self._check(self.http.get(path, params=params))

    def sync_time(self):
        t = self.public("/fapi/v1/time")["serverTime"]
        self.offset = int(t) - int(time.time() * 1000)

    def signed(self, method: str, path: str, **params):
        params = {k: v for k, v in params.items() if v is not None}
        params["timestamp"] = int(time.time() * 1000) + self.offset
        params["recvWindow"] = 10000
        q = urlencode(params)
        sig = hmac.new(self.secret, q.encode(), hashlib.sha256).hexdigest()
        url = f"{path}?{q}&signature={sig}"
        for attempt in range(2):
            r = self.http.request(method, url)
            try:
                return self._check(r)
            except LiveError as exc:
                if attempt == 0 and "-1021" in str(exc):
                    self.sync_time()
                    params["timestamp"] = int(time.time() * 1000) + self.offset
                    q = urlencode(params)
                    sig = hmac.new(self.secret, q.encode(), hashlib.sha256).hexdigest()
                    url = f"{path}?{q}&signature={sig}"
                    continue
                raise
        raise LiveError("Sin respuesta de Binance demo")

    # consultas
    def balance_usdt(self) -> dict:
        for b in self.signed("GET", "/fapi/v2/balance"):
            if b.get("asset") == "USDT":
                return {"balance": float(b["balance"]), "available": float(b["availableBalance"])}
        return {"balance": 0.0, "available": 0.0}

    def position(self, symbol: str) -> dict:
        rows = self.signed("GET", "/fapi/v2/positionRisk", symbol=symbol)
        amt = entry = mark = upnl = liq = 0.0
        lev = None
        for p in rows:
            if p.get("symbol") == symbol and p.get("positionSide", "BOTH") == "BOTH":
                amt, entry, mark = float(p["positionAmt"]), float(p["entryPrice"]), float(p["markPrice"])
                upnl, liq = float(p.get("unRealizedProfit", 0)), float(p.get("liquidationPrice", 0))
                lev = p.get("leverage")
        return {"qty": amt, "entry": entry, "mark": mark, "upnl": upnl, "liq": liq, "leverage": lev}

    def hedge_mode(self) -> bool:
        return bool(self.signed("GET", "/fapi/v1/positionSide/dual").get("dualSidePosition"))

    def rules(self, symbol: str) -> dict:
        info = self.public("/fapi/v1/exchangeInfo")
        for s in info.get("symbols", []):
            if s["symbol"] == symbol:
                out = {"step": 1.0, "min_qty": 0.0, "min_notional": 5.0, "tick": 0.00001}
                for f in s.get("filters", []):
                    if f["filterType"] == "MARKET_LOT_SIZE":
                        out["step"] = float(f["stepSize"]) or out["step"]
                        out["min_qty"] = float(f["minQty"])
                    elif f["filterType"] == "MIN_NOTIONAL":
                        out["min_notional"] = float(f.get("notional", 5))
                    elif f["filterType"] == "PRICE_FILTER":
                        out["tick"] = float(f["tickSize"])
                return out
        raise LiveError(f"{symbol} no existe en Binance demo")

    def last_price(self, symbol: str) -> float:
        return float(self.public("/fapi/v1/ticker/price", symbol=symbol)["price"])

    def klines(self, symbol: str, interval: str, count: int) -> dict:
        """Últimas `count` velas (incluida la que está en curso), de la más vieja a la más nueva."""
        rows: list = []
        end = None
        while len(rows) < count:
            lim = min(KLINES_MAX, count - len(rows))
            page = self.public("/fapi/v1/klines", symbol=symbol, interval=interval, limit=lim, endTime=end)
            if not page:
                break
            rows = page + rows
            if len(page) < lim:
                break
            end = int(page[0][0]) - 1
        a = np.array([[float(x) for x in r[:7]] for r in rows]) if rows else np.zeros((0, 7))
        return {"time": a[:, 0].astype(np.int64), "open": a[:, 1], "high": a[:, 2], "low": a[:, 3],
                "close": a[:, 4], "volume": a[:, 5], "close_time": a[:, 6].astype(np.int64)}

    # órdenes
    def setup(self, symbol: str, leverage: int):
        try:
            self.signed("POST", "/fapi/v1/marginType", symbol=symbol, marginType="ISOLATED")
        except LiveError as exc:
            if "-4046" not in str(exc):  # «No need to change margin type»: ya estaba aislado
                raise
        self.signed("POST", "/fapi/v1/leverage", symbol=symbol, leverage=int(leverage))

    def market(self, symbol: str, side: str, qty: float, reduce_only: bool = False) -> dict:
        r = self.signed("POST", "/fapi/v1/order", symbol=symbol, side=side, type="MARKET",
                        quantity=_fmt_qty(qty), reduceOnly="true" if reduce_only else None,
                        newOrderRespType="RESULT")
        return {"qty": float(r.get("executedQty") or qty), "price": float(r.get("avgPrice") or 0) or None,
                "id": r.get("orderId")}


def _fmt_qty(q: float) -> str:
    s = f"{q:.8f}".rstrip("0").rstrip(".")
    return s or "0"


# --- decisión (la misma del motor del backtest) -------------------------------------------------
def target_side(side: int, s: int, along: bool, ashort: bool) -> int:
    """Lado deseado tras las señales al cierre de una vela (copia de signal_kernel.run_bars)."""
    if side > 0:
        if (s & 4) and ashort:
            return -1
        if s & 2:
            return 0
        return side
    if side < 0:
        if (s & 1) and along:
            return 1
        if s & 8:
            return 0
        return side
    el = bool(s & 1) and along
    es = bool(s & 4) and ashort
    if el and not es:
        return 1
    if es and not el:
        return -1
    return 0


def distance(mode: str, value: float, price: float, atr: float) -> float | None:
    m = DIST_MODES.get(mode, 0)
    if m == 1:
        return price * value / 100
    if m == 2:
        return value
    if m == 3:
        return value * atr if atr == atr else None
    return None


def _now_ms() -> int:
    return int(time.time() * 1000)


def _iso(ms: int | float | None) -> str | None:
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# --- el bot ------------------------------------------------------------------------------------
class LiveRunner:
    def __init__(self, client: DemoClient, cfg: StrategyConfig, strategy_id: str, margin: float, leverage: int,
                 clock=time.time, sleep=None, capital: float | None = None):
        self.c = client
        self.cfg = cfg
        self.sid = strategy_id
        self.symbol = cfg.symbol
        self.margin = float(margin)
        self.leverage = int(leverage)
        # con «capital asignado», el tamaño de la entrada y de las recompras sale de la estrategia (como en el
        # backtest) sobre ese capital más lo ganado/perdido por el bot; si no, cada entrada usa `margin` USDT
        self.capital = float(capital) if capital else None
        self.tf = cfg.timeframe
        self.tf_ms = TF_MS[self.tf]
        self.along = cfg.direction in ("ambos", "long")
        self.ashort = cfg.direction in ("ambos", "short")
        self.warm = warmup_bars(cfg) + 5
        self.clock = clock
        self._stop = threading.Event()
        self._sleep = sleep or self._stop.wait
        self._thread: threading.Thread | None = None
        self.lock = threading.Lock()
        self.rules = {"step": 1.0, "min_qty": 0.0, "min_notional": 5.0, "tick": 0.00001}
        # estado
        self.state = "detenido"
        self.message = ""
        self.started = None
        self.last_bar = None  # tiempo (ms) de la última vela cerrada ya evaluada
        self.last_signal = None
        self.next_check = None
        self.pos = {"side": 0, "qty": 0.0, "entry": None, "opened": None, "sl": None, "tp": None,
                    "trail_d": None, "ext": None, "trail": None}
        self.price = None
        self.account: dict = {}
        self.trades: list[dict] = []
        self.events: list[dict] = []

    # registro
    def event(self, text: str, level: str = "info"):
        with self.lock:
            self.events.append({"t": _iso(self.clock() * 1000), "level": level, "text": text})
            del self.events[:-MAX_LOG]
        log.info("demo: %s", text)

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "state": self.state, "message": self.message, "strategy_id": self.sid, "strategy": self.cfg.name,
                "symbol": self.symbol, "timeframe": self.tf, "margin": self.margin, "leverage": self.leverage,
                "capital": self.capital, "capital_now": self.capital_now() if self.capital is not None else None,
                "direction": self.cfg.direction, "started": _iso(self.started), "last_bar": _iso(self.last_bar),
                "last_signal": self.last_signal, "next_check": _iso(self.next_check), "price": self.price,
                "position": dict(self.pos, opened=_iso(self.pos["opened"])), "account": dict(self.account),
                "trades": list(self.trades[-200:]), "events": list(self.events[-150:]), "server": DEMO_BASE,
            }

    # arranque
    def prepare(self):
        """Revisa la cuenta antes de empezar (lanza LiveError con un mensaje claro si algo falta)."""
        self.c.sync_time()
        if self.c.hedge_mode():
            raise LiveError("La cuenta demo está en modo cobertura (Hedge). Cámbiala a «Modo unidireccional» "
                            "(One-way) en Binance Demo → Futuros → Preferencias, y vuelve a intentar.")
        self.rules = self.c.rules(self.symbol)
        p = self.c.position(self.symbol)
        if abs(p["qty"]) > 0:
            raise LiveError(f"Ya hay una posición abierta de {p['qty']} {self.symbol} en la cuenta demo. "
                            "Ciérrala (botón «Cerrar posición») antes de arrancar.")
        price = self.c.last_price(self.symbol)
        qty = self._qty(price)
        if self.capital is not None and (qty <= 0 or qty * price < self.rules["min_notional"]):
            raise LiveError(f"Con el tamaño de la estrategia sobre {self.capital:g} USDT la entrada sería de "
                            f"{qty * price:.2f} USDT de posición: no llega al mínimo de Binance "
                            f"({self.rules['min_notional']:g} USDT). Asigna más capital o sube el apalancamiento.")
        if qty <= 0 or qty * price < self.rules["min_notional"]:
            need = self.rules["min_notional"] / self.leverage
            raise LiveError(f"Con {self.margin:g} USDT × {self.leverage} = {self.margin * self.leverage:g} USDT de "
                            f"posición, no llega al mínimo de Binance ({self.rules['min_notional']:g} USDT). "
                            f"Usa al menos {math.ceil(need * 100) / 100:g} USDT de margen con ese apalancamiento.")
        bal = self.c.balance_usdt()
        need_bal = self.capital if self.capital is not None else self.margin
        if bal["available"] < need_bal:
            raise LiveError(f"La cuenta demo tiene {bal['available']:.2f} USDT disponibles y pediste {need_bal:g}.")
        self.c.setup(self.symbol, self.leverage)
        self.account = bal
        self.price = price

    def capital_now(self) -> float:
        return (self.capital or 0.0) + sum(t["pnl"] for t in self.trades)

    def entry_margin(self) -> float:
        if self.capital is None:
            return self.margin
        cfg = self.cfg
        cap = self.capital_now()
        if cfg.size_mode == "pct":
            m = cap * cfg.size_value / 100
        elif cfg.size_mode == "usdt":
            m = cfg.size_value
        else:
            return -1.0  # cantidad fija de DOGE
        return min(m, cap / (1 + self.leverage * cfg.fee_taker_pct / 100))

    def _qty(self, price: float) -> float:
        step = self.rules["step"]
        m = self.entry_margin()
        q = self.cfg.size_value if m < 0 else m * self.leverage / price
        q = math.floor(q / step + 1e-9) * step
        return round(q, 8)

    def start(self):
        self.prepare()
        self.started = self.clock() * 1000
        self.state = "corriendo"
        self.message = ""
        # la vela que está cerrando ahora ya «pasó»: se empieza a operar desde la próxima señal
        now = int(self.clock() * 1000)
        self.last_bar = (now // self.tf_ms - 1) * self.tf_ms
        if self.capital is not None:
            self.event(f"Iniciado: «{self.cfg.name}» en {self.symbol} {self.tf}, capital asignado {self.capital:g} USDT "
                       f"× {self.leverage}, tamaño y recompras como en la estrategia. Cuenta DEMO.")
        else:
            self.event(f"Iniciado: «{self.cfg.name}» en {self.symbol} {self.tf}, margen {self.margin:g} USDT × "
                       f"{self.leverage} (posición ≈ {self.margin * self.leverage:g} USDT). Cuenta DEMO.")
        self._thread = threading.Thread(target=self._loop, name="demo-bot", daemon=True)
        self._thread.start()

    def stop(self, close: bool = False):
        self._stop.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(timeout=20)
        if close:
            self.close_position("detenido por ti")
        self.state = "detenido"
        self.event("Detenido." + (" Posición cerrada." if close else ""))

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # bucle
    def _loop(self):
        fails = 0
        while not self._stop.is_set():
            try:
                self.tick()
                fails = 0
                if self.state == "reintentando":
                    self.state = "corriendo"
                    self.message = ""
            except LiveError as exc:
                fails += 1
                self.state = "reintentando"
                self.message = str(exc)
                self.event(str(exc), "error")
            except httpx.HTTPError as exc:
                fails += 1
                self.state = "reintentando"
                self.message = f"Sin conexión con Binance demo ({type(exc).__name__}). Se reintenta solo."
                if fails in (1, 10) or fails % 60 == 0:
                    self.event(self.message, "error")
            except Exception as exc:  # pragma: no cover - errores inesperados quedan en el registro
                log.exception("demo")
                fails += 1
                self.state = "reintentando"
                self.message = f"Error inesperado: {exc}"
                self.event(self.message, "error")
            self._sleep(CHECK_EVERY_S if fails == 0 else min(60.0, CHECK_EVERY_S * (fails + 1)))

    def tick(self):
        """Una vuelta: vigila SL/TP/trailing y, si cerró una vela nueva, evalúa las señales."""
        now = int(self.clock() * 1000)
        closed = (now - BAR_DELAY_MS) // self.tf_ms * self.tf_ms - self.tf_ms  # apertura de la última vela cerrada
        self.next_check = (closed + 2 * self.tf_ms) + BAR_DELAY_MS
        self.price = self.c.last_price(self.symbol)
        self._sync_position()
        self._check_stops(self.price)
        if closed > (self.last_bar or 0):
            self._on_bar(closed)
        if int(self.clock()) % 60 < CHECK_EVERY_S:
            self.account = self.c.balance_usdt()

    def _sync_position(self):
        """La posición real de Binance manda: si se liquidó o la cerraste a mano, se ajusta."""
        p = self.c.position(self.symbol)
        qty = p["qty"]
        with self.lock:
            self.account.update({"upnl": p["upnl"], "liq": p["liq"], "mark": p["mark"]})
        if self.pos["side"] != 0 and abs(qty) == 0:
            self.event("La posición ya no existe en Binance (¿liquidada o cerrada a mano?).", "aviso")
            self._record_exit(self.price, "cerrada fuera del programa")
        elif self.pos["side"] == 0 and abs(qty) > 0:
            side = 1 if qty > 0 else -1
            self.event(f"Hay una posición de {qty} que el programa no abrió: se adopta.", "aviso")
            self._set_open(side, abs(qty), p["entry"], None)

    def _on_bar(self, bar_open: int):
        bars = self.c.klines(self.symbol, self.tf, self.warm + 2)
        if not bars["time"].shape[0]:
            raise LiveError("Binance demo no devolvió velas")
        ok = bars["close_time"] < int(self.clock() * 1000)  # solo velas ya cerradas
        b = {k: v[ok] for k, v in bars.items() if k != "close_time"}
        if not b["time"].shape[0] or int(b["time"][-1]) < bar_open:
            return  # todavía no está cerrada en Binance: se revisa en la próxima vuelta
        n = b["time"].shape[0]
        htf = {}
        now_ms = int(self.clock() * 1000)
        cache = self.__dict__.setdefault("_htf_cache", {})
        for tf in htf_list(self.cfg):  # indicadores en una temporalidad mayor (p. ej. la tendencia del diario)
            got = cache.get(tf)
            if got is None or now_ms >= got[0]:  # se vuelve a pedir solo cuando cierra una vela nueva de esa temporalidad
                hk = self.c.klines(self.symbol, tf.lower() if tf == "1D" else tf, htf_warmup(self.cfg, tf) + 2)
                hok = hk["close_time"] < now_ms
                hb = {k: v[hok] for k, v in hk.items() if k != "close_time"}
                nxt = int(hk["close_time"][-1]) + 1 if hk["time"].shape[0] else now_ms + TF_MS[tf]
                got = cache[tf] = (nxt if nxt > now_ms else now_ms + 60_000, hb)
            htf[tf] = got[1]
        sig = build_signals(self.cfg, b, htf=htf)
        s = int(sig[-1])
        self.last_bar = int(b["time"][-1])
        names = [nm for bit, nm in ((1, "entrada long"), (2, "salida long"), (4, "entrada short"), (8, "salida short"),
                                    (16, "recompra long"), (32, "recompra short")) if s & bit]
        self.last_signal = {"bar": _iso(self.last_bar), "close": float(b["close"][-1]), "signals": names}
        side = self.pos["side"]
        tgt = target_side(side, s, self.along, self.ashort)
        atr = ta.atr(b, self.cfg.atr_length)[-1] if n else np.nan
        if tgt == side:
            p = self.pos
            steps = self.cfg.dca_steps
            n_max = len(steps) if steps else self.cfg.dca_max
            limit_mode = bool(steps) and self.cfg.dca_order == "limite"  # esas se revisan con cada precio
            if (side != 0 and not limit_mode and p.get("n_add", 0) < n_max and not p.get("no_room")
                    and s & (16 if side > 0 else 32)):
                close = float(b["close"][-1])
                if steps:
                    far = side * (p["first_entry"] - close) >= p["first_entry"] * steps[p["n_add"]]["dist_pct"] / 100
                else:
                    far = side * (p["last_fill"] - close) >= p["last_fill"] * self.cfg.dca_min_dist_pct / 100
                if far:
                    self.add_to_position(float(atr))
            return
        if side != 0:
            self.close_position("señal de salida" if tgt == 0 else "señal contraria (reversa)")
        if tgt != 0:
            self.open_position(tgt, float(atr))

    # órdenes
    def open_position(self, side: int, atr: float = float("nan")):
        price = self.c.last_price(self.symbol)
        qty = self._qty(price)
        if qty <= 0 or qty * price < self.rules["min_notional"]:
            self.event(f"No se abrió: {qty} DOGE a {price} no llega al mínimo de Binance.", "aviso")
            return
        eq0 = 0.0
        if self.cfg.dca_margin_mode == "pct":
            eq0 = self.capital_now() if self.capital is not None else self.c.balance_usdt().get("balance", 0.0)
        r = self.c.market(self.symbol, "BUY" if side > 0 else "SELL", qty)
        px = r["price"] or price
        self._set_open(side, r["qty"], px, atr)
        self.pos["eq0"] = eq0
        p = self.pos
        extra = []
        if p["sl"]:
            extra.append(f"SL {p['sl']:.5f}")
        if p["tp"]:
            extra.append(f"TP {p['tp']:.5f}")
        if p["trail"]:
            extra.append(f"trailing {p['trail']:.5f}")
        self.event(f"Abierta {'LONG' if side > 0 else 'SHORT'} {r['qty']:g} {self.symbol} a {px:.5f}"
                   + (f" ({', '.join(extra)})" if extra else ""), "orden")

    def add_to_position(self, atr: float = float("nan")):
        """Recompra (DCA): suma a la posición; SL/TP/break-even pasan a calcularse desde el precio promedio."""
        p = self.pos
        side = p["side"]
        price = self.c.last_price(self.symbol)
        if self.cfg.dca_steps:
            margin = self.cfg.dca_steps[p["n_add"]]["margin"]
            if self.cfg.dca_margin_mode == "pct":
                margin = margin / 100 * p.get("eq0", 0.0)
        else:
            margin = p["base_margin"] * self.cfg.dca_size_pct / 100 * self.cfg.dca_mult ** p["n_add"]
        step = self.rules["step"]
        bal = self.c.balance_usdt()
        room = bal["available"] / (1 + self.leverage * self.cfg.fee_taker_pct / 100) * 0.98
        if margin > room:
            self.event(f"La recompra pedía {margin:.2f} USDT de margen y hay {bal['available']:.2f} libres: "
                       "se usa lo que queda.", "aviso")
            margin = room
        qty = round(math.floor(margin * self.leverage / price / step + 1e-9) * step, 8)
        if qty <= 0 or qty * price < self.rules["min_notional"]:
            self.event(f"Recompra omitida: {qty} DOGE a {price} no llega al mínimo de Binance.", "aviso")
            p["no_room"] = True
            return
        r = self.c.market(self.symbol, "BUY" if side > 0 else "SELL", qty)
        px = r["price"] or price
        q0 = p["qty"]
        avg = (q0 * p["entry"] + r["qty"] * px) / (q0 + r["qty"])
        keep = {k: p.get(k) for k in ("opened", "base_margin", "first_entry", "ext", "trail", "trail_d", "be_on", "sl", "eq0")}
        n_add = p["n_add"] + 1
        self._set_open(side, q0 + r["qty"], avg, atr)
        np_ = self.pos
        np_.update(opened=keep["opened"], base_margin=keep["base_margin"], first_entry=keep["first_entry"], eq0=keep["eq0"],
                   n_add=n_add, last_fill=px, ext=keep["ext"], trail=keep["trail"], trail_d=keep["trail_d"])
        if keep["be_on"]:
            np_.update(be_on=True, be_trig=None, sl=keep["sl"])
        self.event(f"Recompra #{n_add}: {r['qty']:g} {self.symbol} a {px:.5f} · precio promedio {avg:.5f}"
                   + (f" · SL {np_['sl']:.5f}" if np_["sl"] else "") + (f" · TP {np_['tp']:.5f}" if np_["tp"] else ""), "orden")

    def _set_open(self, side: int, qty: float, px: float, atr: float | None):
        cfg = self.cfg
        a = atr if atr is not None else float("nan")
        d_sl = distance(cfg.sl_mode, cfg.sl_value, px, a)
        d_tp = distance(cfg.tp_mode, cfg.tp_value, px, a)
        d_tr = distance(cfg.trail_mode, cfg.trail_value, px, a)
        d_be = distance(cfg.be_mode, cfg.be_value, px, a)
        self.pos = {"side": side, "qty": qty, "entry": px, "opened": self.clock() * 1000,
                    "sl": px - side * d_sl if d_sl else None, "tp": px + side * d_tp if d_tp else None,
                    "trail_d": d_tr, "ext": px, "trail": (px - side * d_tr) if d_tr else None,
                    "be_trig": px + side * d_be if d_be else None, "be_on": False,
                    "n_add": 0, "last_fill": px, "first_entry": px, "base_margin": qty * px / self.leverage}

    def _check_stops(self, price: float):
        p = self.pos
        side = p["side"]
        if side == 0 or price is None:
            return
        steps = self.cfg.dca_steps
        if steps and self.cfg.dca_order == "limite":
            # recompras «límite»: en la cuenta demo se compran en cuanto el precio llega a su distancia
            while (p.get("n_add", 0) < len(steps) and not p.get("no_room") and p.get("first_entry")
                   and side * (p["first_entry"] - price) >= p["first_entry"] * steps[p["n_add"]]["dist_pct"] / 100):
                n0 = p.get("n_add", 0)
                self.add_to_position()
                p = self.pos
                if p.get("n_add", 0) == n0:
                    break
        if p["trail_d"]:
            if (price - p["ext"]) * side > 0:
                p["ext"] = price
                if self.cfg.trail_mode == "pct":
                    p["trail"] = price * (1 - side * self.cfg.trail_value / 100)
                else:
                    p["trail"] = price - side * p["trail_d"]
        if p.get("be_trig") is not None and (price - p["be_trig"]) * side >= 0:
            be = p["entry"] * (1 + side * (2 * self.cfg.fee_taker_pct / 100 + self.cfg.slippage_pct / 100))
            if p["sl"] is None or (be - p["sl"]) * side > 0:
                p["sl"] = be
                p["be_on"] = True
                self.event(f"Stop movido a break-even ({be:.5f}).", "info")
            p["be_trig"] = None
        hit = None
        if p["sl"] is not None and (price - p["sl"]) * side <= 0:
            hit = "break-even" if p.get("be_on") else "stop loss"
        elif p["trail"] is not None and (price - p["trail"]) * side <= 0:
            hit = "trailing stop"
        elif p["tp"] is not None and (price - p["tp"]) * side >= 0:
            hit = "take profit"
        if hit:
            self.close_position(hit)

    def close_position(self, reason: str):
        p = self.c.position(self.symbol)
        qty = p["qty"]
        if abs(qty) == 0:
            if self.pos["side"] != 0:
                self._record_exit(self.price, reason)
            return
        r = self.c.market(self.symbol, "SELL" if qty > 0 else "BUY", abs(qty), reduce_only=True)
        px = r["price"] or self.c.last_price(self.symbol)
        if self.pos["side"] == 0:
            self.pos.update(side=1 if qty > 0 else -1, qty=abs(qty), entry=p["entry"])
        self._record_exit(px, reason)
        self.event(f"Cerrada {abs(qty):g} {self.symbol} a {px:.5f} ({reason}).", "orden")

    def _record_exit(self, px: float | None, reason: str):
        p = self.pos
        if p["side"] != 0 and p["entry"]:
            exit_px = px or p["entry"]
            pnl = p["side"] * p["qty"] * (exit_px - p["entry"])
            with self.lock:
                self.trades.append({"side": "long" if p["side"] > 0 else "short", "qty": p["qty"],
                                    "entry": p["entry"], "exit": exit_px, "opened": _iso(p["opened"]),
                                    "closed": _iso(self.clock() * 1000), "pnl": round(pnl, 6),
                                    "pnl_pct": round(pnl / (p["qty"] * p["entry"] / self.leverage) * 100, 3),
                                    "reason": reason, "adds": p.get("n_add", 0)})
        self.pos = {"side": 0, "qty": 0.0, "entry": None, "opened": None, "sl": None, "tp": None,
                    "trail_d": None, "ext": None, "trail": None}


# --- manejo global (un solo bot a la vez) -----------------------------------------------------
_runner: LiveRunner | None = None
_lock = threading.Lock()


def _history_path():
    return app_state_dir() / "demo_historial.json"


def current() -> LiveRunner | None:
    return _runner


def save_history():
    r = _runner
    if r is None:
        return
    snap = r.snapshot()
    try:
        _history_path().write_text(json.dumps({"trades": snap["trades"], "events": snap["events"][-100:]},
                                              ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def last_history() -> dict:
    try:
        return json.loads(_history_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"trades": [], "events": []}


def start(cfg: StrategyConfig, strategy_id: str, margin: float, leverage: int, transport=None,
          capital: float | None = None) -> LiveRunner:
    global _runner
    keys = load_keys()
    if not keys:
        raise LiveError("Primero guarda las claves de tu cuenta de Binance Demo Trading.")
    if capital is not None and not 1 <= float(capital) <= 1_000_000:
        raise LiveError("El capital asignado debe estar entre 1 y 1 000 000 USDT (de prueba).")
    if capital is None and not 0.5 <= float(margin) <= 100000:
        raise LiveError("El margen debe estar entre 0,5 y 100 000 USDT (de prueba).")
    if not 1 <= int(leverage) <= 125:
        raise LiveError("El apalancamiento debe estar entre 1 y 125.")
    with _lock:
        if _runner is not None and _runner.running:
            raise LiveError("Ya hay una estrategia corriendo en la cuenta demo. Detenla primero.")
        client = DemoClient(keys["api_key"], keys["api_secret"], transport=transport)
        r = LiveRunner(client, cfg, strategy_id, margin, leverage, capital=capital)
        r.start()
        _runner = r
    return r


def stop(close: bool) -> None:
    r = _runner
    if r is None:
        return
    r.stop(close)
    save_history()


def client_from_keys(transport=None) -> DemoClient:
    keys = load_keys()
    if not keys:
        raise LiveError("Primero guarda las claves de tu cuenta de Binance Demo Trading.")
    return DemoClient(keys["api_key"], keys["api_secret"], transport=transport)
