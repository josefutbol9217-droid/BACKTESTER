"""Definición de los tipos de datos que se descargan y de dónde salen.

Nada depende de un símbolo fijo: todo recibe `symbol` como parámetro.
"""

from __future__ import annotations

from dataclasses import dataclass

ARCHIVE_BASE = "https://data.binance.vision/data"
FAPI_BASE = "https://fapi.binance.com"
SPOT_API_BASE = "https://api.binance.com"

MINUTE_MS = 60_000
DAY_MS = 86_400_000

# Temporalidades derivadas de las velas de 1m (en minutos).
DERIVED_TFS: dict[str, int] = {
    "3m": 3,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "2h": 120,
    "4h": 240,
    "1D": 1440,
}
ALL_TFS = ["1m", *DERIVED_TFS]


@dataclass(frozen=True)
class Dataset:
    kind: str  # identificador interno
    market: str  # "um" (futuros USDⓈ-M) o "spot"
    label: str
    parser: str  # "klines", "funding" o "aggtrades"
    archive_path: str  # plantilla con {period_type}, {symbol}, {period}
    has_daily: bool
    api: str | None  # "klines", "mark", "funding", "spot_klines" o None
    bar_ms: int | None  # duración de la vela (para detectar huecos); None si no aplica
    dense: bool  # True si hay una fila por cada intervalo (los huecos son anómalos)

    def key(self, symbol: str) -> str:
        return f"{self.market}/{symbol}/{self.kind}"

    def monthly_url(self, symbol: str, month: str) -> str:
        return self._url(symbol, "monthly", month)

    def daily_url(self, symbol: str, day: str) -> str | None:
        return self._url(symbol, "daily", day) if self.has_daily else None

    def _url(self, symbol: str, period_type: str, period: str) -> str:
        path = self.archive_path.format(period_type=period_type, symbol=symbol, period=period)
        return f"{ARCHIVE_BASE}/{path}"


DATASETS: dict[str, Dataset] = {
    d.kind: d
    for d in (
        Dataset(
            kind="klines_1m",
            market="um",
            label="Velas 1m (futuros, base)",
            parser="klines",
            archive_path="futures/um/{period_type}/klines/{symbol}/1m/{symbol}-1m-{period}.zip",
            has_daily=True,
            api="klines",
            bar_ms=MINUTE_MS,
            dense=True,
        ),
        Dataset(
            kind="funding",
            market="um",
            label="Funding rate (cada 8 h)",
            parser="funding",
            archive_path="futures/um/{period_type}/fundingRate/{symbol}/{symbol}-fundingRate-{period}.zip",
            has_daily=False,
            api="funding",
            bar_ms=None,
            dense=False,
        ),
        Dataset(
            kind="trades_1s",
            market="um",
            label="Velas 1s de futuros (desde aggTrades, exactas)",
            parser="aggtrades",
            archive_path="futures/um/{period_type}/aggTrades/{symbol}/{symbol}-aggTrades-{period}.zip",
            has_daily=True,
            api=None,
            bar_ms=1000,
            dense=False,  # solo hay vela en los segundos con operaciones
        ),
        Dataset(
            kind="spot_1s",
            market="spot",
            label="Velas 1s de spot (rápidas, otro mercado)",
            parser="klines",
            archive_path="spot/{period_type}/klines/{symbol}/1s/{symbol}-1s-{period}.zip",
            has_daily=True,
            api="spot_klines",
            bar_ms=1000,
            dense=True,
        ),
        Dataset(
            kind="mark_1m",
            market="um",
            label="Precio de marca 1m (opcional, para liquidaciones)",
            parser="klines",
            archive_path="futures/um/{period_type}/markPriceKlines/{symbol}/1m/{symbol}-1m-{period}.zip",
            has_daily=True,
            api="mark",
            bar_ms=MINUTE_MS,
            dense=True,
        ),
    )
}

SECOND_SOURCE_TO_KIND = {"futures_aggtrades": "trades_1s", "spot": "spot_1s"}


def derived_kind(tf: str) -> str:
    return f"klines_{tf}"


def official_klines_url(symbol: str, interval: str, month: str) -> str:
    """Velas oficiales de otra temporalidad (solo para validar el resampling)."""
    return f"{ARCHIVE_BASE}/futures/um/monthly/klines/{symbol}/{interval}/{symbol}-{interval}-{month}.zip"
