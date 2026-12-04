"""Descarga de los paquetes preparados en la nube (GitHub Releases «datos-…») e importación.

Flujo del botón «Descargar / actualizar datos»:
  1. Paquetes de la nube para los meses completos que falten (rápido: ya vienen convertidos).
  2. Binance para lo que quede (el mes en curso y cualquier mes que no esté en la nube).
"""

from __future__ import annotations

import calendar
import concurrent.futures
import re
import threading
import time
import uuid
from datetime import date
from pathlib import Path

import httpx

from .. import __version__
from .datasets import DATASETS
from .packs import PACK_SUFFIX, import_pack
from .repo import Repo
from .sync import SyncJob, utc_today

GITHUB_API = "https://api.github.com"
DEFAULT_CLOUD_REPO = "josefutbol9217-droid/BACKTESTER"
CHUNK = 256 * 1024

# Solo para pruebas: transporte HTTP simulado para la API de GitHub.
DEFAULT_TRANSPORT: httpx.BaseTransport | None = None


def release_tag(symbol: str, kind: str) -> str:
    return f"datos-{symbol}-{kind}"


def _month_complete(repo: Repo, key: str, month: str) -> bool:
    n = calendar.monthrange(int(month[:4]), int(month[5:]))[1]
    st = repo.index.day_status(key, f"{month}-01", f"{month}-{n:02d}")
    return len(st) == n and all(s in ("ok", "missing") for s in st.values())


class _Cancelled(Exception):
    pass


class CloudJob:
    def __init__(
        self,
        repo: Repo,
        symbol: str,
        kinds: list[str],
        start: date,
        end: date,
        *,
        cloud_repo: str = DEFAULT_CLOUD_REPO,
        then_sync: bool = True,
        today: date | None = None,
        transport: httpx.BaseTransport | None = None,
        sync_transport: httpx.AsyncBaseTransport | None = None,
        max_concurrency: int = 3,
    ):
        self.id = uuid.uuid4().hex[:8]
        self.repo = repo
        self.symbol = symbol.upper()
        self.kinds = kinds
        self.start = start
        self.end = end
        self.cloud_repo = cloud_repo
        self.then_sync = then_sync
        self.today = today or utc_today()
        self.transport = transport or DEFAULT_TRANSPORT
        self.sync_transport = sync_transport
        self.max_concurrency = max_concurrency
        self.download_dir = repo.root / "_importar"
        self._lock = threading.Lock()
        self._cancel = False
        self._resume = threading.Event()
        self._resume.set()
        self._thread: threading.Thread | None = None
        self.sub: SyncJob | None = None
        # progreso de la fase «nube»
        self.state = "preparando"
        self.message = "Buscando paquetes en la nube…"
        self.total_files = 0
        self.done_files = 0
        self.failed_files = 0
        self.total_bytes = 0
        self.done_bytes = 0
        self.current: list[str] = []
        self.errors: list[str] = []
        self.cloud_summary = ""
        self.started = time.time()
        self.finished: float | None = None
        self._speed: list[tuple[float, int]] = []

    # --- control ----------------------------------------------------------------------------
    def start_background(self) -> None:
        self._thread = threading.Thread(target=self.run, name=f"cloud-{self.id}", daemon=True)
        self._thread.start()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def pause(self) -> None:
        self._resume.clear()
        if self.sub:
            self.sub.pause()

    def resume(self) -> None:
        self._resume.set()
        if self.sub:
            self.sub.resume()

    def cancel(self) -> None:
        self._cancel = True
        self._resume.set()
        if self.sub:
            self.sub.cancel()

    # --- ejecución ---------------------------------------------------------------------------
    def run(self) -> None:
        try:
            self._run_cloud()
        except _Cancelled:
            self.state, self.message = "cancelado", "Cancelado. Lo descargado se conservó; al volver se retoma."
            self.finished = time.time()
            return
        except Exception as exc:  # pragma: no cover - errores inesperados
            self.errors.append(f"Nube: {exc}")
        if self._cancel:
            self.state, self.message = "cancelado", "Cancelado. Lo descargado se conservó; al volver se retoma."
            self.finished = time.time()
            return
        if self.then_sync:
            self.sub = SyncJob(
                self.repo, self.symbol, self.kinds, self.start, self.end,
                today=self.today, transport=self.sync_transport,
            )
            if not self._resume.is_set():
                self.sub.pause()
            self.sub.run()
        else:
            self.state = "terminado"
        self.finished = time.time()

    def _checkpoint(self) -> None:
        if self._cancel:
            raise _Cancelled()
        if not self._resume.is_set():
            self.state = "pausado"
            self._resume.wait()
            if self._cancel:
                raise _Cancelled()
            self.state = "descargando"

    def _client(self) -> httpx.Client:
        return httpx.Client(
            transport=self.transport,
            follow_redirects=True,
            timeout=httpx.Timeout(30.0, read=120.0),
            headers={"User-Agent": f"Backtester/{__version__}", "Accept": "application/vnd.github+json"},
        )

    def _run_cloud(self) -> None:
        first_month = self.start.isoformat()[:7]
        last_month = self.end.isoformat()[:7]
        current_month = self.today.isoformat()[:7]
        wanted: list[tuple[str, dict]] = []
        unavailable: list[str] = []
        with self._client() as client:
            for kind in self.kinds:
                r = client.get(f"{GITHUB_API}/repos/{self.cloud_repo}/releases/tags/{release_tag(self.symbol, kind)}")
                if r.status_code == 404:
                    unavailable.append(kind)
                    continue
                r.raise_for_status()
                key = DATASETS[kind].key(self.symbol)
                pat = re.compile(rf"^{re.escape(self.symbol)}-{re.escape(kind)}-(\d{{4}}-\d{{2}}){re.escape(PACK_SUFFIX)}$")
                for a in r.json().get("assets", []):
                    m = pat.match(a["name"])
                    if not m:
                        continue
                    month = m.group(1)
                    if first_month <= month <= last_month and month < current_month and not _month_complete(self.repo, key, month):
                        wanted.append((kind, a))

            if len(unavailable) == len(self.kinds):
                self.cloud_summary = "No encontré datos en la nube (¿el repositorio es público?): se descarga todo desde Binance."
            elif unavailable:
                self.cloud_summary = f"Sin paquetes en la nube para: {', '.join(unavailable)}."
            if not wanted:
                self.state = "terminado"
                self.message = self.cloud_summary or "La nube no tenía nada nuevo para ti."
                return

            wanted.sort(key=lambda x: x[1]["name"])
            self.total_files = len(wanted)
            self.total_bytes = sum(a["size"] for _, a in wanted)
            self.state = "descargando" if self._resume.is_set() else "pausado"
            self.message = ""
            self.download_dir.mkdir(parents=True, exist_ok=True)
            import_lock = threading.Lock()

            def work(item: tuple[str, dict]) -> None:
                kind, asset = item
                name = asset["name"]
                with self._lock:
                    self.current.append(name)
                try:
                    path = self._download(client, asset)
                    with import_lock:
                        self._checkpoint()
                        import_pack(self.repo, path)
                    path.unlink(missing_ok=True)
                    with self._lock:
                        self.done_files += 1
                except _Cancelled:
                    raise
                except Exception as exc:
                    with self._lock:
                        self.failed_files += 1
                        self.errors.append(f"{name}: {exc}")
                finally:
                    with self._lock:
                        if name in self.current:
                            self.current.remove(name)

            with concurrent.futures.ThreadPoolExecutor(self.max_concurrency) as pool:
                futures = [pool.submit(work, it) for it in wanted]
                for f in concurrent.futures.as_completed(futures):
                    exc = f.exception()
                    if isinstance(exc, _Cancelled):
                        self._cancel = True
                        raise exc
        self.state = "terminado"
        n = self.done_files
        self.message = f"Nube: {n} paquete(s) importado(s)." + (f" {self.failed_files} con error." if self.failed_files else "")
        if self.cloud_summary:
            self.message += " " + self.cloud_summary

    def _add_bytes(self, n: int) -> None:
        now = time.monotonic()
        with self._lock:
            self.done_bytes += n
            self._speed.append((now, n))
            self._speed = [(t, b) for t, b in self._speed if now - t <= 5]

    def _download(self, client: httpx.Client, asset: dict) -> Path:
        final = self.download_dir / asset["name"]
        part = final.with_name(final.name + ".part")
        size = int(asset["size"])
        for attempt in range(6):
            have = part.stat().st_size if part.exists() else 0
            if have > size:
                part.unlink()
                have = 0
            if attempt == 0 and have:
                self._add_bytes(have)
            if have == size:
                break
            headers = {"Range": f"bytes={have}-"} if have else {}
            try:
                with client.stream("GET", asset["browser_download_url"], headers=headers) as resp:
                    if resp.status_code == 404:
                        raise RuntimeError("el paquete ya no está en la nube")
                    if have and resp.status_code == 200:
                        part.unlink(missing_ok=True)
                        self._add_bytes(-have)
                    elif resp.status_code not in (200, 206):
                        resp.raise_for_status()
                    with open(part, "ab") as f:
                        for chunk in resp.iter_bytes(CHUNK):
                            f.write(chunk)
                            self._add_bytes(len(chunk))
                            self._checkpoint()
                break
            except httpx.TransportError:
                if attempt == 5:
                    raise
                time.sleep(min(2**attempt, 30))
        part.replace(final)
        return final

    # --- progreso -------------------------------------------------------------------------------
    def _state(self) -> str:
        st = self.state
        # Entre el paso 1 y el paso 2 la tarea todavía no terminó.
        if st == "terminado" and self.then_sync and self.finished is None:
            st = "descargando"
        if not self._resume.is_set() and st in ("descargando", "preparando"):
            st = "pausado"
        return st

    def snapshot(self) -> dict:
        if self.sub is not None:
            snap = self.sub.snapshot()
            snap["phase"] = "Paso 2 de 2: lo más reciente, desde Binance"
            cloud = f"Nube: {self.done_files} paquete(s) importado(s)." if self.total_files else self.cloud_summary
            if cloud:
                snap["message"] = (snap["message"] + " " if snap["message"] else "") + f"({cloud})"
            snap["errors"] = (self.errors + snap["errors"])[-20:]
            snap["elapsed_s"] = round((self.finished or time.time()) - self.started, 1)
            return snap
        with self._lock:
            now = time.monotonic()
            span = max(now - self._speed[0][0], 0.5) if self._speed else 1
            speed = sum(b for _, b in self._speed) / span if self._speed else 0
            remaining = max(self.total_bytes - self.done_bytes, 0)
            return {
                "id": self.id,
                "kind_of_job": "cloud",
                "phase": "Paso 1 de 2: paquetes de la nube" if self.then_sync else "Paquetes de la nube",
                "symbol": self.symbol,
                "kinds": self.kinds,
                "start": self.start.isoformat(),
                "end": self.end.isoformat(),
                "state": self._state(),
                "message": self.message,
                "total_files": self.total_files,
                "done_files": self.done_files,
                "failed_files": self.failed_files,
                "missing_files": 0,
                "total_bytes": self.total_bytes,
                "done_bytes": self.done_bytes,
                "speed_bps": round(speed),
                "eta_s": round(remaining / speed) if speed > 0 else None,
                "current": list(self.current),
                "errors": self.errors[-20:],
                "elapsed_s": round((self.finished or time.time()) - self.started, 1),
                "per_dataset": {},
            }
