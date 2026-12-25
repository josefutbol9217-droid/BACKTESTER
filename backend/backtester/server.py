"""API interna (FastAPI) + archivos de la interfaz."""

from __future__ import annotations

import platform
import sys
import threading
import time

import numpy as np
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api_data import router as data_router
from .api_backtest import router as backtest_router, shutdown_backtest
from .api_chart import router as chart_router
from .api_live import router as live_router
from .api_data import shutdown_service
from .config import load_config
from .paths import app_state_dir, frontend_dist
from .winenv import dotnet_release, os_description, webview2_version


class AppState:
    """Estado compartido entre el lanzador y la API."""

    def __init__(self) -> None:
        self.mode = "desarrollo"  # "ventana", "navegador" o "desarrollo"
        self.mode_reason: str | None = None
        self.last_heartbeat: float | None = None
        self.lock = threading.Lock()


def _grid_selftest() -> bool:
    """Compila y ejecuta el núcleo del bot de grid con un recorrido de precio conocido."""
    from .engine import grid_kernel as K

    n = 40
    c = 0.1 + 0.01 * np.sin(np.arange(n) / 3.0)
    o = np.concatenate([[0.1], c[:-1]])
    t = np.arange(n, dtype=np.int64) * 60_000
    prm = np.zeros(K.P_SIZE)
    prm[K.P_Q], prm[K.P_MARGIN], prm[K.P_END_T] = 100.0, 1000.0, 1e18
    prm[K.P_TRIGGER] = prm[K.P_STOP_LO] = prm[K.P_STOP_HI] = np.nan
    st = K.new_state()
    levels = np.linspace(0.09, 0.11, 11)
    fb = [np.zeros(1000), np.zeros(1000), np.zeros(1000), np.zeros(1000, np.int8), np.zeros(1000, np.int32), np.zeros(1000)]
    eb = [np.zeros(100) for _ in range(5)]
    e64, ef = np.zeros(0, np.int64), np.zeros(0)
    i, nf, _ = K.run_chunk(t, o, np.maximum(o, c), np.minimum(o, c), c, e64, ef, ef, e64, ef, ef,
                           levels, prm, st, np.zeros(10, np.int8), *fb, *eb, 0)
    return i == n and nf > 10 and st[K.S_CYCLES] > 0


def _strategy_selftest() -> bool:
    """Compila y ejecuta los indicadores y el motor de estrategias con velas inventadas."""
    from .engine.strategy import StrategyConfig, run_strategy

    n = 3000
    k = np.arange(n)
    c = 0.1 * np.exp(0.05 * np.sin(k / 40.0))
    o = np.concatenate([[c[0]], c[:-1]])
    bars = {"time": 1704067200000 + k.astype(np.int64) * 900_000, "open": o, "high": np.maximum(o, c) * 1.001,
            "low": np.minimum(o, c) * 0.999, "close": c, "volume": np.ones(n)}
    cfg = StrategyConfig(start="2024-01-01", end="2024-02-28", sl_mode="pct", sl_value=1, trail_mode="atr", trail_value=2)
    res = run_strategy(None, cfg, bars=bars)
    return res["summary"]["all"]["trades"] > 5


def _numba_selftest() -> dict:
    """Compila y ejecuta una función con Numba para comprobar que funciona en esta PC."""
    t0 = time.perf_counter()
    try:
        import numba

        @numba.njit(cache=False)
        def _ema(x, n):
            out = np.empty_like(x)
            a = 2.0 / (n + 1.0)
            out[0] = x[0]
            for i in range(1, x.shape[0]):
                out[i] = a * x[i] + (1.0 - a) * out[i - 1]
            return out

        x = np.random.default_rng(0).standard_normal(1_000_000).cumsum()
        _ema(x[:10], 5)
        compile_s = time.perf_counter() - t0
        t1 = time.perf_counter()
        _ema(x, 200)
        run_ms = (time.perf_counter() - t1) * 1000
        return {
            "ok": True,
            "version": numba.__version__,
            "compile_s": round(compile_s, 3),
            "ema_1m_rows_ms": round(run_ms, 2),
        }
    except Exception as exc:  # pragma: no cover - depende de la PC
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def demo_candles(n: int = 3000, seed: int = 7) -> dict:
    """Velas de prueba (paseo aleatorio) de 5 minutos, con precios parecidos a DOGE."""
    rng = np.random.default_rng(seed)
    step = 300
    end = int(time.time()) // step * step
    times = end - step * np.arange(n)[::-1]
    rets = rng.normal(0, 0.0025, n)
    close = 0.38 * np.exp(np.cumsum(rets))
    open_ = np.concatenate(([close[0]], close[:-1]))
    spread = np.abs(rng.normal(0, 0.0018, n)) * close
    high = np.maximum(open_, close) + spread
    low = np.minimum(open_, close) - np.abs(rng.normal(0, 0.0018, n)) * close
    volume = rng.gamma(2.0, 1.5e6, n)
    r = lambda a: np.round(a, 5).tolist()  # noqa: E731
    return {
        "time": times.tolist(),
        "open": r(open_),
        "high": r(high),
        "low": r(low),
        "close": r(close),
        "volume": np.round(volume).tolist(),
    }


def create_app(state: AppState | None = None) -> FastAPI:
    state = state or AppState()
    app = FastAPI(title="Backtester", version=__version__)
    app.state.bt = state
    app.include_router(data_router)
    app.include_router(backtest_router)
    app.include_router(chart_router)
    app.include_router(live_router)
    app.add_event_handler("shutdown", shutdown_backtest)
    app.add_event_handler("shutdown", shutdown_service)

    from . import symbols as sym

    cache = app_state_dir() / "monedas_binance.json"
    sym.load_cache(cache)

    def _refresh_symbols():
        threading.Thread(target=sym.refresh_from_binance, args=(cache,), daemon=True, name="monedas").start()

    app.add_event_handler("startup", _refresh_symbols)

    @app.get("/api/symbols")
    def symbols_list():
        """Monedas disponibles y sus reglas (tick, paso de cantidad, orden mínima, margen de mantenimiento)."""
        return {"symbols": sym.all_specs()}

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__}

    @app.post("/api/heartbeat")
    def heartbeat():
        with state.lock:
            state.last_heartbeat = time.monotonic()
        return {"ok": True}

    @app.get("/api/diagnostics")
    def diagnostics():
        cfg = load_config()
        rel = dotnet_release()
        return {
            "app_version": __version__,
            "python": sys.version.split()[0],
            "python_bits": 64 if sys.maxsize > 2**32 else 32,
            "os": os_description(),
            "numpy": np.__version__,
            "numba": _numba_selftest(),
            "webview2": webview2_version(),
            "dotnet_release": rel,
            "mode": state.mode,
            "mode_reason": state.mode_reason,
            "frozen": bool(getattr(sys, "frozen", False)),
            "data_dir": cfg.data_dir,
            "second_source": cfg.second_source,
            "config_dir": str(app_state_dir()),
            "machine": platform.machine(),
        }

    @app.get("/api/selftest")
    def selftest():
        """Ejercita las funciones de Numba del gestor de datos (usado por la prueba del .exe)."""
        from .data.bars import resample, trades_to_seconds

        t = np.arange(0, 600_000, 250, dtype=np.int64)
        p = 0.1 + np.sin(t / 1e5)
        sec = trades_to_seconds(t, p, np.ones_like(p))
        m1 = resample(sec, 60_000)
        ok_data = int(sec["time"].shape[0]) == 600 and int(m1["time"].shape[0]) == 10
        return {"ok": bool(ok_data and _grid_selftest() and _strategy_selftest())}

    @app.get("/api/demo/candles")
    def candles(n: int = 3000):
        n = max(10, min(n, 20000))
        return demo_candles(n)

    dist = frontend_dist()
    if (dist / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                return JSONResponse({"detail": "No encontrado"}, status_code=404)
            candidate = (dist / path).resolve()
            if path and candidate.is_file() and dist.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(dist / "index.html")
    else:

        @app.get("/", include_in_schema=False)
        def no_ui():
            return JSONResponse(
                {"error": "La interfaz no está compilada. Ejecuta: cd frontend && npm run build"},
                status_code=503,
            )

    return app

