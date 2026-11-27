"""Lanzador del programa.

1. Arranca la API interna (uvicorn) en segundo plano en 127.0.0.1 con un puerto libre.
2. Abre la interfaz en una ventana propia (pywebview + WebView2).
3. Si la ventana no se puede abrir, usa el navegador predeterminado y cierra el
   servidor cuando la pestaña deja de enviar señales de vida.
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import socket
import sys
import threading
import time
import webbrowser

from . import APP_NAME, __version__
from .paths import log_dir, resource_dir
from .server import AppState, create_app
from .winenv import window_mode_problem

log = logging.getLogger("backtester")

HEARTBEAT_TIMEOUT_S = 45
HEARTBEAT_FIRST_WAIT_S = 180


def setup_logging() -> None:
    # Sin consola (programa con ventana), stdout/stderr son None: se redirigen al registro.
    logfile = log_dir() / "backtester.log"
    if sys.stdout is None or sys.stderr is None:
        stream = open(log_dir() / "salida.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream
    handler = logging.handlers.RotatingFileHandler(
        logfile, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stderr and hasattr(sys.stderr, "isatty") and sys.stderr.isatty():
        root.addHandler(logging.StreamHandler())


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(state: AppState, port: int):
    import uvicorn

    config = uvicorn.Config(
        create_app(state),
        host="127.0.0.1",
        port=port,
        log_config=None,  # usa nuestro logging; evita escribir en una consola inexistente
        access_log=False,
        loop="asyncio",
        http="h11",
        ws="none",
        lifespan="on",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="uvicorn", daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError("No se pudo iniciar el servidor interno")
        time.sleep(0.05)
    return server, thread


def run_window(url: str) -> None:
    import webview

    icon = resource_dir() / "icon.ico"
    webview.create_window(
        f"{APP_NAME} {__version__}",
        url,
        width=1400,
        height=860,
        min_size=(900, 600),
        background_color="#131722",
        text_select=True,
    )
    storage = log_dir().parent / "webview"
    webview.start(
        gui="edgechromium",
        private_mode=False,
        storage_path=str(storage),
        icon=str(icon) if icon.exists() else None,
    )


def wait_browser_session(state: AppState, server) -> None:
    started = time.monotonic()
    while not server.should_exit:
        time.sleep(2)
        with state.lock:
            hb = state.last_heartbeat
        now = time.monotonic()
        if hb is None and now - started > HEARTBEAT_FIRST_WAIT_S:
            log.info("La pestaña nunca se conectó; cerrando.")
            return
        if hb is not None and now - hb > HEARTBEAT_TIMEOUT_S:
            log.info("La pestaña del navegador se cerró; cerrando.")
            return


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=APP_NAME)
    parser.add_argument("--browser", action="store_true", help="abrir en el navegador")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-open", action="store_true", help="solo el servidor (desarrollo)")
    args = parser.parse_args(argv)

    setup_logging()
    log.info("Iniciando %s %s (Python %s)", APP_NAME, __version__, sys.version.split()[0])

    state = AppState()
    port = args.port or free_port()
    server, thread = start_server(state, port)
    url = f"http://127.0.0.1:{port}/"
    log.info("Servidor en %s", url)

    try:
        if args.no_open:
            state.mode = "desarrollo"
            thread.join()
            return 0

        problem = "Elegido por el usuario (--browser)." if args.browser else window_mode_problem()
        if problem is None:
            try:
                state.mode = "ventana"
                run_window(url)
                return 0
            except Exception as exc:
                log.exception("No se pudo abrir la ventana propia")
                problem = f"Error al abrir la ventana: {exc}"

        state.mode = "navegador"
        state.mode_reason = problem
        log.warning("Abriendo en el navegador: %s", problem)
        webbrowser.open(url)
        wait_browser_session(state, server)
        return 0
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        log.info("Programa cerrado")


if __name__ == "__main__":
    if os.environ.get("BACKTESTER_DEBUG"):
        logging.basicConfig(level=logging.DEBUG)
    sys.exit(main())
