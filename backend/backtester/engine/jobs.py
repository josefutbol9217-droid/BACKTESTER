"""Backtest en segundo plano con progreso y cancelación."""

from __future__ import annotations

import logging
import threading
import time
import uuid

from ..data.repo import Repo
from .bots import save_result
from .grid import Cancelled, run_grid

log = logging.getLogger(__name__)


class BacktestJob:
    def __init__(self, repo: Repo, bot_id: str, cfg, runner=run_grid, saver=save_result, kind: str = "grid"):
        self.id = uuid.uuid4().hex[:8]
        self.kind = kind
        self.runner = runner
        self.saver = saver
        self.repo = repo
        self.bot_id = bot_id
        self.cfg = cfg
        self.state = "corriendo"
        self.progress = 0.0
        self.message = "Preparando…"
        self.error: str | None = None
        self.started = time.time()
        self.finished: float | None = None
        self._cancel = False
        self._thread: threading.Thread | None = None

    def start_background(self) -> None:
        self._thread = threading.Thread(target=self.run, name=f"backtest-{self.id}", daemon=True)
        self._thread.start()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def cancel(self) -> None:
        self._cancel = True

    def _progress(self, frac: float, msg: str) -> None:
        self.progress = frac
        self.message = msg

    def run(self) -> None:
        try:
            result = self.runner(self.repo, self.cfg, progress=self._progress, cancelled=lambda: self._cancel)
            self.saver(self.bot_id, result)
            self.state, self.progress, self.message = "terminado", 1.0, "Listo"
        except Cancelled:
            self.state, self.message = "cancelado", "Cancelado"
        except ValueError as exc:
            self.state, self.error, self.message = "error", str(exc), str(exc)
        except Exception as exc:  # pragma: no cover - errores inesperados
            log.exception("Error en el backtest")
            self.state, self.error, self.message = "error", f"Error inesperado: {exc}", f"Error inesperado: {exc}"
        self.finished = time.time()

    def snapshot(self) -> dict:
        return {
            "id": self.id,
            "bot_id": self.bot_id,
            "kind": self.kind,
            "state": self.state,
            "progress": round(self.progress, 4),
            "message": self.message,
            "error": self.error,
            "elapsed_s": round((self.finished or time.time()) - self.started, 1),
        }
