"""Servidor simulado de data.binance.vision y de la API de futuros (para pruebas sin internet)."""

from __future__ import annotations

import hashlib
import io
import zipfile
from datetime import date, timedelta

import httpx
import numpy as np

DAY_MS = 86_400_000
BASE = "https://data.binance.vision/data/futures/um"


def day_ms(d: date) -> int:
    return int(np.datetime64(d.isoformat(), "ms").astype(np.int64))


def price_at(t_ms: int) -> float:
    """Precio determinista para cada minuto (permite comprobar resultados)."""
    m = t_ms // 60_000
    return round(0.1 + 0.01 * np.sin(m / 97.0) + 0.0001 * (m % 7), 6)


def kline_rows(start_ms: int, end_ms: int, skip: set[int] | None = None) -> list[list]:
    rows = []
    for t in range(start_ms, end_ms, 60_000):
        if skip and t in skip:
            continue
        o = price_at(t)
        c = price_at(t + 60_000)
        h = max(o, c) + 0.0002
        lo = min(o, c) - 0.0002
        v = float(1000 + (t // 60_000) % 50)
        rows.append([t, o, h, lo, c, v, t + 59_999, v * o, 10, v / 2, v * o / 2, 0])
    return rows


def make_zip(name: str, rows: list[list], header: str | None) -> bytes:
    lines = ([header] if header else []) + [",".join(str(x) for x in r) for r in rows]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(name.replace(".zip", ".csv"), "\n".join(lines) + "\n")
    return buf.getvalue()


KLINE_HEADER = "open_time,open,high,low,close,volume,close_time,quote_volume,count,taker_buy_volume,taker_buy_quote_volume,ignore"


class FakeBinance:
    """Archivo: velas 1m de DOGEUSDT desde 2023-12-15; mensuales hasta 2024-02 y diarios hasta 2024-03-03."""

    def __init__(self, listing=date(2023, 12, 15), last_daily=date(2024, 3, 3), last_monthly="2024-02"):
        self.files: dict[str, bytes] = {}
        self.requests: list[tuple[str, str, dict]] = []
        self.corrupt: dict[str, int] = {}  # nombre → cuántas veces entregar contenido dañado
        self.api_status = 200
        self.gap_minutes: set[int] = set()
        self.listing = listing
        self.last_daily = last_daily
        self.last_monthly = last_monthly
        self._build()

    _cache: dict = {}

    def _build(self):
        key = (self.listing, self.last_daily, self.last_monthly, tuple(sorted(self.gap_minutes)))
        if key not in FakeBinance._cache:
            self._build_files()
            FakeBinance._cache[key] = dict(self.files)
        self.files = dict(FakeBinance._cache[key])

    def _build_files(self):
        d = self.listing
        months: dict[str, list] = {}
        while d <= self.last_daily:
            s = day_ms(d)
            rows = kline_rows(s, s + DAY_MS, self.gap_minutes)
            name = f"DOGEUSDT-1m-{d.isoformat()}.zip"
            self.files[f"{BASE}/daily/klines/DOGEUSDT/1m/{name}"] = make_zip(name, rows, KLINE_HEADER)
            months.setdefault(d.isoformat()[:7], []).extend(rows)
            d += timedelta(days=1)
        for m, rows in months.items():
            if m <= self.last_monthly:
                name = f"DOGEUSDT-1m-{m}.zip"
                # los mensuales antiguos de Binance no traen encabezado
                self.files[f"{BASE}/monthly/klines/DOGEUSDT/1m/{name}"] = make_zip(name, rows, None)
                fr = []
                d0 = date.fromisoformat(f"{m}-01")
                while d0.isoformat()[:7] == m:
                    for h in (0, 8, 16):
                        fr.append([day_ms(d0) + h * 3_600_000, 8, 0.0001])
                    d0 += timedelta(days=1)
                fname = f"DOGEUSDT-fundingRate-{m}.zip"
                self.files[f"{BASE}/monthly/fundingRate/DOGEUSDT/{fname}"] = make_zip(
                    fname, fr, "calc_time,funding_interval_hours,last_funding_rate"
                )

    def rebuild(self):
        self.files.clear()
        self._build()

    def zip_gets(self) -> list[str]:
        return [u.rsplit("/", 1)[-1] for m, u, _ in self.requests if m == "GET" and u.endswith(".zip")]

    # --- transporte -------------------------------------------------------------------
    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url).split("?")[0]
        self.requests.append((request.method, url, dict(request.headers)))
        if url.startswith("https://fapi.binance.com"):
            return self._api(request, url)
        if url.endswith(".CHECKSUM"):
            body = self.files.get(url[: -len(".CHECKSUM")])
            if body is None:
                return httpx.Response(404)
            name = url.rsplit("/", 1)[-1][: -len(".CHECKSUM")]
            return httpx.Response(200, text=f"{hashlib.sha256(body).hexdigest()}  {name}\n")
        body = self.files.get(url)
        if body is None:
            return httpx.Response(404)
        name = url.rsplit("/", 1)[-1]
        if request.method == "HEAD":
            return httpx.Response(200, headers={"Content-Length": str(len(body))})
        if self.corrupt.get(name, 0) > 0:
            self.corrupt[name] -= 1
            body = body[:-10] + b"\x00" * 10
        rng = request.headers.get("Range")
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
            return httpx.Response(206, content=body[start:])
        return httpx.Response(200, content=body)

    def _api(self, request: httpx.Request, url: str) -> httpx.Response:
        if self.api_status != 200:
            return httpx.Response(self.api_status, json={"code": 0, "msg": "restricted"})
        q = dict(request.url.params)
        start, end = int(q["startTime"]), int(q["endTime"]) + 1
        if url.endswith("/fapi/v1/klines"):
            rows = kline_rows(start, end)[: int(q.get("limit", 1500))]
            return httpx.Response(200, json=[[r[0], *map(str, r[1:6]), r[6]] + ["0"] * 5 for r in rows])
        if url.endswith("/fapi/v1/fundingRate"):
            out = []
            t = start - start % (8 * 3_600_000)
            while t < end:
                if t >= start:
                    out.append({"symbol": "DOGEUSDT", "fundingTime": t, "fundingRate": "0.00010000"})
                t += 8 * 3_600_000
            return httpx.Response(200, json=out)
        return httpx.Response(404)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)
