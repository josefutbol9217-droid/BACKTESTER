"""Descarga «solo lo que falta»: planificación, descarga verificada, conversión y reanudación.

Reglas:
- Meses ya terminados → archivo mensual (si faltan más de 7 días del mes); si no, archivos diarios.
- Días recientes que el archivo de Binance aún no publicó → API pública.
- El día de hoy → API (se marca «parcial» y se vuelve a pedir en cada actualización).
- Cada ZIP se verifica con su .CHECKSUM (SHA-256) antes de convertirlo; luego se borra.
- Las descargas a medias quedan como .part y se retoman con HTTP Range.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import logging
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import numpy as np

from .. import __version__
from .bars import normalize_time_ms
from .datasets import DATASETS, DAY_MS, FAPI_BASE, SPOT_API_BASE, Dataset
from .parse import read_zip
from .repo import Repo, days_between, days_with_data
from .store import month_bounds_ms

log = logging.getLogger("backtester.sync")

MONTHLY_MIN_DAYS = 8  # con 8 o más días faltantes en un mes cerrado, conviene el archivo mensual
API_RECENT_DAYS = 3  # días que pueden faltar en el archivo y se completan con la API
MAX_RETRIES = 6
CHUNK = 256 * 1024
RETRY_BASE_DELAY = 1.0

# Solo para pruebas: transporte HTTP simulado que usan los trabajos creados sin `transport`.
DEFAULT_TRANSPORT: httpx.AsyncBaseTransport | None = None


class Cancelled(Exception):
    pass


class NotFound(Exception):
    pass


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


@dataclass
class Task:
    ds: Dataset
    symbol: str
    source: str  # "monthly", "daily" o "api"
    period: str  # AAAA-MM, AAAA-MM-DD o "AAAA-MM-DD..AAAA-MM-DD"
    days: list[str]
    url: str | None = None
    size: int | None = None
    need: list[str] | None = None  # días que de verdad faltaban (si es distinto de `days`)

    @property
    def name(self) -> str:
        return self.url.rsplit("/", 1)[-1] if self.url else f"API {self.ds.kind} {self.period}"


# --------------------------------------------------------------------------------------
# Planificación
# --------------------------------------------------------------------------------------
# días marcados «no existe» porque faltaban en un archivo mensual (o en un paquete hecho con él):
# Binance a veces omite días en el mensual que sí están en los diarios.
RECHECK_SOURCES = ("monthly", "paquete")
RECHECK_RECENT_DAYS = 10


def plan_dataset(repo: Repo, ds: Dataset, symbol: str, start: date, end: date, today: date) -> list[Task]:
    end = min(end, today)
    if end < start:
        return []
    status = repo.index.day_status(ds.key(symbol), start.isoformat(), end.isoformat())
    sources = repo.index.day_sources(ds.key(symbol), start.isoformat(), end.isoformat())
    first = repo.index.first_ok_day(ds.key(symbol)) or "9999"
    need: list[str] = []
    recheck: list[str] = []
    for d in days_between(start, end):
        st = status.get(d)
        recent = (today - date.fromisoformat(d)).days <= RECHECK_RECENT_DAYS  # Binance publica con retraso
        if (st == "missing" and ds.has_daily and first < d < today.isoformat()
                and (sources.get(d) in RECHECK_SOURCES or recent)):
            recheck.append(d)  # faltaba en el archivo mensual: se busca su archivo diario una vez
            continue
        if st in ("ok", "missing"):
            continue
        if st == "api" and (today - date.fromisoformat(d)).days < 2:
            continue  # todavía no tiene sentido buscarlo en el archivo
        need.append(d)
    if not need:
        return [Task(ds, symbol, "daily", d, [d], ds.daily_url(symbol, d)) for d in recheck]

    by_month: dict[str, list[str]] = {}
    for d in need:
        by_month.setdefault(d[:7], []).append(d)

    tasks: list[Task] = []
    current_month = today.isoformat()[:7]
    for month, mdays in by_month.items():
        if month < current_month and (len(mdays) >= MONTHLY_MIN_DAYS or not ds.has_daily):
            m0, m1 = month_bounds_ms(month)
            last = date.fromisoformat(str(np.datetime64(m1 - DAY_MS, "ms").astype("datetime64[D]")))
            all_days = days_between(date.fromisoformat(f"{month}-01"), min(last, today))
            tasks.append(Task(ds, symbol, "monthly", month, all_days, ds.monthly_url(symbol, month), need=mdays))
            continue
        past = [d for d in mdays if d < today.isoformat()]
        if ds.has_daily:
            tasks.extend(Task(ds, symbol, "daily", d, [d], ds.daily_url(symbol, d)) for d in past)
        elif past and ds.api:
            tasks.append(Task(ds, symbol, "api", f"{past[0]}..{past[-1]}", past))
        if today.isoformat() in mdays and ds.api:
            tasks.append(Task(ds, symbol, "api", f"{today}..{today}", [today.isoformat()]))
    tasks.extend(Task(ds, symbol, "daily", d, [d], ds.daily_url(symbol, d)) for d in recheck)
    return tasks


def fallback_for_missing(task: Task, today: date) -> list[Task]:
    """Qué hacer cuando un archivo no existe en data.binance.vision."""
    ds = task.ds
    if task.source == "monthly":
        need = task.need or task.days
        if ds.has_daily:
            out = [Task(ds, task.symbol, "daily", d, [d], ds.daily_url(task.symbol, d)) for d in need if d < today.isoformat()]
            if today.isoformat() in need and ds.api:
                out.append(Task(ds, task.symbol, "api", f"{today}..{today}", [today.isoformat()]))
            return out
        recent = [d for d in need if (today - date.fromisoformat(d)).days <= 40]
        if recent and ds.api:
            return [Task(ds, task.symbol, "api", f"{recent[0]}..{recent[-1]}", recent)]
        return []
    if task.source == "daily" and ds.api:
        if (today - date.fromisoformat(task.days[0])).days <= API_RECENT_DAYS:
            return [Task(ds, task.symbol, "api", f"{task.days[0]}..{task.days[-1]}", task.days)]
    return []


# --------------------------------------------------------------------------------------
# Trabajo de descarga
# --------------------------------------------------------------------------------------
@dataclass
class DatasetStats:
    files: int = 0
    bytes: int = 0
    download_s: float = 0.0
    convert_s: float = 0.0
    rows: int = 0
    disk_bytes: int = 0


@dataclass
class Progress:
    state: str = "preparando"  # preparando, descargando, pausado, cancelado, terminado, error
    message: str = ""
    total_files: int = 0
    done_files: int = 0
    failed_files: int = 0
    missing_files: int = 0
    total_bytes: int = 0
    done_bytes: int = 0
    speed_bps: float = 0.0
    eta_s: float | None = None
    current: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    per_dataset: dict[str, DatasetStats] = field(default_factory=dict)
    started: float = field(default_factory=time.time)
    finished: float | None = None


class SyncJob:
    def __init__(
        self,
        repo: Repo,
        symbol: str,
        kinds: list[str],
        start: date,
        end: date,
        *,
        today: date | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        max_concurrency: int = 3,
    ):
        unknown = [k for k in kinds if k not in DATASETS]
        if unknown:
            raise ValueError(f"Tipos de datos desconocidos: {unknown}")
        self.id = uuid.uuid4().hex[:8]
        self.repo = repo
        self.symbol = symbol.upper()
        self.kinds = kinds
        self.start = start
        self.end = end
        self.today = today or utc_today()
        self.transport = transport or DEFAULT_TRANSPORT
        self.max_concurrency = max_concurrency
        self.progress = Progress()
        self._lock = threading.Lock()
        self._cancel = False
        self._paused = False
        self._daily_retry: list[Task] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._run_event: asyncio.Event | None = None
        self._thread: threading.Thread | None = None
        self._speed_window: deque[tuple[float, int]] = deque()
        self._converter = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="convert")
        self.download_dir = repo.root / "_descargas"

    # --- control ------------------------------------------------------------------------
    def start_background(self) -> None:
        self._thread = threading.Thread(target=self.run, name=f"sync-{self.id}", daemon=True)
        self._thread.start()

    def run(self) -> None:
        try:
            asyncio.run(self._main())
        except Exception as exc:  # pragma: no cover - errores inesperados
            log.exception("Error en la descarga")
            with self._lock:
                self.progress.state = "error"
                self.progress.message = f"{type(exc).__name__}: {exc}"
        finally:
            self._converter.shutdown(wait=True)
            with self._lock:
                self.progress.finished = time.time()
                self.progress.current = []

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def pause(self) -> None:
        self._paused = True
        self._set_state("pausado")
        if self._loop and self._run_event:
            self._loop.call_soon_threadsafe(self._run_event.clear)

    def resume(self) -> None:
        self._paused = False
        self._set_state("descargando")
        if self._loop and self._run_event:
            self._loop.call_soon_threadsafe(self._run_event.set)

    def cancel(self) -> None:
        self._cancel = True
        if self._loop and self._run_event:
            self._loop.call_soon_threadsafe(self._run_event.set)

    def snapshot(self) -> dict:
        with self._lock:
            p = self.progress
            return {
                "id": self.id,
                "symbol": self.symbol,
                "kinds": self.kinds,
                "start": self.start.isoformat(),
                "end": self.end.isoformat(),
                "state": "pausado" if self._paused and p.state in ("preparando", "descargando") else p.state,
                "message": p.message,
                "total_files": p.total_files,
                "done_files": p.done_files,
                "failed_files": p.failed_files,
                "missing_files": p.missing_files,
                "total_bytes": p.total_bytes,
                "done_bytes": p.done_bytes,
                "speed_bps": round(p.speed_bps),
                "eta_s": None if p.eta_s is None else round(p.eta_s),
                "current": list(p.current),
                "errors": p.errors[-20:],
                "elapsed_s": round((p.finished or time.time()) - p.started, 1),
                "per_dataset": {
                    k: {
                        "files": s.files,
                        "bytes": s.bytes,
                        "download_s": round(s.download_s, 2),
                        "convert_s": round(s.convert_s, 2),
                        "rows": s.rows,
                        "disk_bytes": s.disk_bytes,
                    }
                    for k, s in p.per_dataset.items()
                },
            }

    # --- internos -----------------------------------------------------------------------
    def _set_state(self, state: str, message: str | None = None) -> None:
        with self._lock:
            if self.progress.state in ("cancelado", "terminado", "error") and state != "error":
                return
            self.progress.state = state
            if message is not None:
                self.progress.message = message

    def _stats(self, kind: str) -> DatasetStats:
        return self.progress.per_dataset.setdefault(kind, DatasetStats())

    def _add_bytes(self, n: int) -> None:
        now = time.monotonic()
        with self._lock:
            self.progress.done_bytes += n
            self._speed_window.append((now, n))
            while self._speed_window and now - self._speed_window[0][0] > 5:
                self._speed_window.popleft()
            span = max(now - self._speed_window[0][0], 0.5) if self._speed_window else 1
            self.progress.speed_bps = sum(b for _, b in self._speed_window) / span
            remaining = max(self.progress.total_bytes - self.progress.done_bytes, 0)
            self.progress.eta_s = remaining / self.progress.speed_bps if self.progress.speed_bps > 0 else None

    async def _checkpoint(self) -> None:
        if self._cancel:
            raise Cancelled()
        if self._run_event is not None and not self._run_event.is_set():
            await self._run_event.wait()
            if self._cancel:
                raise Cancelled()

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._run_event = asyncio.Event()
        if not self._paused:
            self._run_event.set()
        self.download_dir.mkdir(parents=True, exist_ok=True)

        tasks: list[Task] = []
        for kind in self.kinds:
            tasks += plan_dataset(self.repo, DATASETS[kind], self.symbol, self.start, self.end, self.today)

        limits = httpx.Limits(max_connections=8, max_keepalive_connections=8)
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30.0, read=90.0),
            follow_redirects=True,
            limits=limits,
            headers={"User-Agent": f"Backtester/{__version__}"},
            transport=self.transport,
        ) as client:
            self._client = client
            try:
                await self._run_tasks(tasks)
            except Cancelled:
                self._set_state("cancelado", "Cancelado. Lo descargado se conservó; al volver se retoma.")
                return
            if self.progress.state == "terminado":
                return

        p = self.progress
        if p.failed_files:
            self._set_state("terminado", f"Terminado con {p.failed_files} archivo(s) con error. Vuelve a intentarlo.")
        else:
            self._set_state("terminado", "Listo: datos descargados y verificados.")

    async def _run_tasks(self, tasks: list[Task]) -> None:
        self._set_state("preparando", "Revisando qué archivos faltan…")
        archive, api = await self._resolve_sizes(tasks)
        with self._lock:
            self.progress.total_files = len(archive) + len(api)
            self.progress.total_bytes = sum(t.size or 0 for t in archive)
        if not archive and not api:
            self._set_state("terminado", "Ya tenías todo: no faltaba nada.")
            return
        self._set_state("pausado" if self._paused else "descargando", "")
        sem = asyncio.Semaphore(self.max_concurrency)

        async def guarded(t: Task):
            async with sem:
                await self._checkpoint()
                await self._do_archive(t)

        results = await asyncio.gather(*(guarded(t) for t in archive), return_exceptions=True)
        for r in results:
            if isinstance(r, Cancelled):
                raise r
        # días que faltaban dentro de los archivos mensuales: se completan con los diarios
        while self._daily_retry:
            with self._lock:
                retry, self._daily_retry = self._daily_retry, []
            more, more_api = await self._resolve_sizes(retry)
            api += more_api
            with self._lock:
                self.progress.total_files += len(more) + len(more_api)
                self.progress.total_bytes += sum(t.size or 0 for t in more)
            results = await asyncio.gather(*(guarded(t) for t in more), return_exceptions=True)
            for r in results:
                if isinstance(r, Cancelled):
                    raise r
        for t in api:
            await self._checkpoint()
            await self._do_api(t)

    async def _resolve_sizes(self, tasks: list[Task]) -> tuple[list[Task], list[Task]]:
        """Pregunta el tamaño de cada archivo (HEAD) y resuelve los que no existen."""
        archive: list[Task] = []
        api: list[Task] = [t for t in tasks if t.source == "api"]
        pending = [t for t in tasks if t.source != "api"]
        sem = asyncio.Semaphore(8)

        async def head(t: Task):
            async with sem:
                return t, await self._head(t.url)

        while pending:
            results = await asyncio.gather(*(head(t) for t in pending))
            pending = []
            for t, size in results:
                if size is not None:
                    t.size = size
                    archive.append(t)
                    continue
                extra = fallback_for_missing(t, self.today)
                if extra:
                    pending += [x for x in extra if x.source != "api"]
                    api += [x for x in extra if x.source == "api"]
                else:
                    self.repo.index.set_days(t.ds.key(t.symbol), t.days, "missing", t.source)
                    self.repo.index.log(t.ds.key(t.symbol), t.name, "info", "No existe en Binance")
                    with self._lock:
                        self.progress.missing_files += 1
        archive.sort(key=lambda t: (t.ds.kind, t.period))
        return archive, api

    async def _request(self, method: str, url: str, **kw) -> httpx.Response:
        delay = RETRY_BASE_DELAY
        for attempt in range(MAX_RETRIES):
            await self._checkpoint()
            try:
                r = await self._client.request(method, url, **kw)
                if r.status_code in (429, 418) or r.status_code >= 500:
                    raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r) from None
                return r
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                if attempt == MAX_RETRIES - 1:
                    raise
                wait = delay
                if isinstance(exc, httpx.HTTPStatusError):
                    wait = float(exc.response.headers.get("Retry-After", delay))
                log.warning("Reintento %s en %.0fs: %s", url, wait, exc)
                await asyncio.sleep(min(wait, 60))
                delay = min(delay * 2, 60)
        raise RuntimeError("inalcanzable")

    async def _head(self, url: str) -> int | None:
        r = await self._request("HEAD", url)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return int(r.headers.get("Content-Length", 0)) or 0

    async def _do_archive(self, t: Task) -> None:
        key = t.ds.key(t.symbol)
        with self._lock:
            self.progress.current.append(t.name)
        try:
            ok = False
            for attempt in range(3):
                try:
                    zip_path, dl_s, got = await self._download_verified(t)
                    ok = True
                    break
                except ChecksumError as exc:
                    self.repo.index.log(key, t.name, "warning", str(exc))
                    log.warning("%s (intento %d)", exc, attempt + 1)
            if not ok:
                raise RuntimeError(f"{t.name}: el CHECKSUM no coincide después de 3 intentos")
            t0 = time.monotonic()
            loop = asyncio.get_running_loop()
            rows, disk = await loop.run_in_executor(self._converter, self._convert, t, zip_path)
            conv_s = time.monotonic() - t0
            zip_path.unlink(missing_ok=True)
            with self._lock:
                s = self._stats(t.ds.kind)
                s.files += 1
                s.bytes += got
                s.download_s += dl_s
                s.convert_s += conv_s
                s.rows += rows
                s.disk_bytes += disk
                self.progress.done_files += 1
        except Cancelled:
            raise
        except Exception as exc:
            log.exception("Fallo en %s", t.name)
            self.repo.index.log(key, t.name, "error", str(exc))
            with self._lock:
                self.progress.failed_files += 1
                self.progress.errors.append(f"{t.name}: {exc}")
        finally:
            with self._lock:
                if t.name in self.progress.current:
                    self.progress.current.remove(t.name)

    async def _download_verified(self, t: Task) -> tuple[Path, float, int]:
        r = await self._request("GET", t.url + ".CHECKSUM")
        r.raise_for_status()
        expected = r.text.strip().split()[0].lower()

        part = self.download_dir / (t.name + ".part")
        final = self.download_dir / t.name
        t0 = time.monotonic()
        got = 0
        for attempt in range(MAX_RETRIES):
            have = part.stat().st_size if part.exists() else 0
            if t.size and have > t.size:
                part.unlink()
                have = 0
            if have and attempt == 0:
                self._add_bytes(have)  # lo que ya estaba de una sesión anterior
            if t.size and have == t.size:
                break
            headers = {"Range": f"bytes={have}-"} if have else {}
            try:
                await self._checkpoint()
                async with self._client.stream("GET", t.url, headers=headers) as resp:
                    if resp.status_code == 404:
                        raise NotFound(t.url)
                    if have and resp.status_code == 200:
                        part.unlink(missing_ok=True)  # el servidor no admite Range: desde cero
                        self._add_bytes(-have)
                        have = 0
                    elif resp.status_code not in (200, 206):
                        resp.raise_for_status()
                    with open(part, "ab") as f:
                        async for chunk in resp.aiter_bytes(CHUNK):
                            f.write(chunk)
                            got += len(chunk)
                            self._add_bytes(len(chunk))
                            await self._checkpoint()
                break
            except httpx.TransportError as exc:
                if attempt == MAX_RETRIES - 1:
                    raise
                log.warning("Descarga cortada (%s), se retoma: %s", exc, t.name)
                await asyncio.sleep(min(RETRY_BASE_DELAY * 2**attempt, 30))

        digest = await asyncio.get_running_loop().run_in_executor(None, _sha256, part)
        if digest != expected:
            size = part.stat().st_size
            part.unlink(missing_ok=True)
            self._add_bytes(-size)
            raise ChecksumError(f"{t.name}: CHECKSUM incorrecto")
        part.replace(final)
        return final, time.monotonic() - t0, got

    def _convert(self, t: Task, zip_path: Path) -> tuple[int, int]:
        cols, dups = read_zip(t.ds.parser, zip_path)
        days = t.days
        if t.source == "monthly" and t.ds.has_daily:
            present = days_with_data(cols["time"])
            absent = [d for d in t.days if d not in present and d < self.today.isoformat()]
            if absent:  # el mensual no trae esos días: se piden sus archivos diarios
                days = [d for d in t.days if d in present]
                with self._lock:
                    self._daily_retry += [Task(t.ds, t.symbol, "daily", d, [d], t.ds.daily_url(t.symbol, d)) for d in absent]
        disk = self.repo.ingest(t.ds, t.symbol, cols, days, "ok", t.source, dups=dups)
        return int(cols["time"].shape[0]), disk

    # --- API pública --------------------------------------------------------------------
    async def _do_api(self, t: Task) -> None:
        key = t.ds.key(t.symbol)
        with self._lock:
            self.progress.current.append(t.name)
        try:
            d0 = date.fromisoformat(t.days[0])
            d1 = date.fromisoformat(t.days[-1])
            start_ms = int(np.datetime64(d0.isoformat(), "ms").astype(np.int64))
            end_ms = int(np.datetime64((d1 + timedelta(days=1)).isoformat(), "ms").astype(np.int64))
            t0 = time.monotonic()
            cols = await self._fetch_api(t.ds, t.symbol, start_ms, end_ms)
            dl_s = time.monotonic() - t0
            today_s = self.today.isoformat()
            full_days = [d for d in t.days if d != today_s]
            loop = asyncio.get_running_loop()
            disk = 0
            if full_days:
                sel = cols["time"] < int(np.datetime64(today_s, "ms").astype(np.int64))
                disk += await loop.run_in_executor(
                    self._converter,
                    lambda: self.repo.ingest(t.ds, t.symbol, {k: v[sel] for k, v in cols.items()}, full_days, "api", "api"),
                )
                cols = {k: v[~sel] for k, v in cols.items()}
            if today_s in t.days:
                disk += await loop.run_in_executor(
                    self._converter,
                    lambda: self.repo.ingest(t.ds, t.symbol, cols, [today_s], "partial", "api"),
                )
            with self._lock:
                s = self._stats(t.ds.kind)
                s.files += 1
                s.download_s += dl_s
                s.disk_bytes += disk
                self.progress.done_files += 1
        except Cancelled:
            raise
        except Exception as exc:
            msg = str(exc)
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (451, 403):
                msg = "La API de Binance no está disponible desde tu ubicación o red."
            log.warning("API %s: %s", t.name, msg)
            self.repo.index.log(key, t.name, "error", msg)
            with self._lock:
                self.progress.failed_files += 1
                self.progress.errors.append(f"{t.name}: {msg}")
        finally:
            with self._lock:
                if t.name in self.progress.current:
                    self.progress.current.remove(t.name)

    async def _fetch_api(self, ds: Dataset, symbol: str, start_ms: int, end_ms: int) -> dict[str, np.ndarray]:
        now_ms = int(time.time() * 1000)
        if ds.api == "funding":
            rows: list = []
            cur = start_ms
            while cur < end_ms:
                r = await self._request(
                    "GET",
                    f"{FAPI_BASE}/fapi/v1/fundingRate",
                    params={"symbol": symbol, "startTime": cur, "endTime": end_ms - 1, "limit": 1000},
                )
                r.raise_for_status()
                batch = r.json()
                if not batch:
                    break
                rows += batch
                cur = int(batch[-1]["fundingTime"]) + 1
                if len(batch) < 1000:
                    break
            t = np.array([int(x["fundingTime"]) for x in rows], np.int64)
            rate = np.array([float(x["fundingRate"]) for x in rows], np.float64)
            return {"time": t, "rate": rate}

        if ds.api == "klines":
            url, interval, limit = f"{FAPI_BASE}/fapi/v1/klines", "1m", 1500
        elif ds.api == "mark":
            url, interval, limit = f"{FAPI_BASE}/fapi/v1/markPriceKlines", "1m", 1500
        elif ds.api == "spot_klines":
            url, interval, limit = f"{SPOT_API_BASE}/api/v3/klines", "1s", 1000
        else:
            raise ValueError(f"{ds.kind} no se puede pedir a la API")
        rows = []
        cur = start_ms
        while cur < end_ms:
            await self._checkpoint()
            r = await self._request(
                "GET",
                url,
                params={"symbol": symbol, "interval": interval, "startTime": cur, "endTime": end_ms - 1, "limit": limit},
            )
            r.raise_for_status()
            batch = r.json()
            if not batch:
                break
            rows += batch
            cur = int(batch[-1][0]) + 1
            if len(batch) < limit:
                break
            await asyncio.sleep(0.15)  # respeta los límites de Binance
        rows = [x for x in rows if int(x[6]) < now_ms]  # descarta la vela que sigue abierta
        arr = np.array([[float(v) for v in x[1:6]] for x in rows], np.float64).reshape(-1, 5)
        t = np.array([int(x[0]) for x in rows], np.int64)
        return {
            "time": normalize_time_ms(t),
            "open": arr[:, 0],
            "high": arr[:, 1],
            "low": arr[:, 2],
            "close": arr[:, 3],
            "volume": arr[:, 4],
        }


class ChecksumError(Exception):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()
