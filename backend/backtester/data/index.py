"""Índice SQLite de lo descargado: estado por día y estadísticas por mes.

Estados por día:
  ok       descargado del archivo de Binance y verificado con su CHECKSUM
  api      completado con la API pública (día completo; se reemplaza por el archivo cuando exista)
  partial  día en curso tomado de la API (se vuelve a pedir en cada actualización)
  missing  Binance no tiene ese día (por ejemplo, antes de que el par se listara)
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS days (
    dataset TEXT NOT NULL,
    day     TEXT NOT NULL,
    status  TEXT NOT NULL,
    source  TEXT,
    updated TEXT,
    PRIMARY KEY (dataset, day)
);
CREATE TABLE IF NOT EXISTS months (
    dataset  TEXT NOT NULL,
    month    TEXT NOT NULL,
    rows     INTEGER,
    first_ms INTEGER,
    last_ms  INTEGER,
    gaps     INTEGER,
    gap_bars INTEGER,
    dups     INTEGER,
    bytes    INTEGER,
    updated  TEXT,
    PRIMARY KEY (dataset, month)
);
CREATE TABLE IF NOT EXISTS log (
    ts      TEXT,
    dataset TEXT,
    item    TEXT,
    level   TEXT,
    msg     TEXT
);
"""

DONE_STATUSES = ("ok", "missing")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Index:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._con = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30)
        self._con.execute("PRAGMA journal_mode=WAL")
        self._con.execute("PRAGMA synchronous=NORMAL")
        self._con.executescript(SCHEMA)
        self._con.commit()

    def close(self) -> None:
        with self._lock:
            self._con.close()

    # --- días ---------------------------------------------------------------
    def day_status(self, dataset: str, start_day: str, end_day: str) -> dict[str, str]:
        with self._lock:
            rows = self._con.execute(
                "SELECT day, status FROM days WHERE dataset=? AND day BETWEEN ? AND ?",
                (dataset, start_day, end_day),
            ).fetchall()
        return dict(rows)

    def day_sources(self, dataset: str, start_day: str, end_day: str) -> dict[str, str]:
        with self._lock:
            rows = self._con.execute(
                "SELECT day, source FROM days WHERE dataset=? AND day BETWEEN ? AND ?",
                (dataset, start_day, end_day),
            ).fetchall()
        return dict(rows)

    def set_days(self, dataset: str, days: list[str], status: str, source: str) -> None:
        now = _now()
        with self._lock:
            self._con.executemany(
                "INSERT INTO days(dataset, day, status, source, updated) VALUES (?,?,?,?,?) "
                "ON CONFLICT(dataset, day) DO UPDATE SET status=excluded.status, "
                "source=excluded.source, updated=excluded.updated",
                [(dataset, d, status, source, now) for d in days],
            )
            self._con.commit()

    def first_ok_day(self, dataset: str) -> str | None:
        """Primer día con datos (los «no existe» anteriores son de antes del listado)."""
        with self._lock:
            row = self._con.execute(
                "SELECT MIN(day) FROM days WHERE dataset=? AND status IN ('ok', 'api', 'partial')", (dataset,)
            ).fetchone()
        return row[0] if row else None

    def all_days(self, dataset: str) -> list[tuple[str, str]]:
        with self._lock:
            return self._con.execute(
                "SELECT day, status FROM days WHERE dataset=? ORDER BY day", (dataset,)
            ).fetchall()

    def delete_days(self, dataset: str, start_day: str | None = None, end_day: str | None = None) -> None:
        with self._lock:
            if start_day is None:
                self._con.execute("DELETE FROM days WHERE dataset=?", (dataset,))
            else:
                self._con.execute(
                    "DELETE FROM days WHERE dataset=? AND day BETWEEN ? AND ?", (dataset, start_day, end_day)
                )
            self._con.commit()

    # --- meses ----------------------------------------------------------------
    def set_month(self, dataset: str, month: str, **stats) -> None:
        """Guarda estadísticas del mes. `dups` se acumula (duplicados encontrados al descargar)."""
        cols = ["rows", "first_ms", "last_ms", "gaps", "gap_bars", "dups", "bytes"]
        vals = [stats.get(c) for c in cols]
        with self._lock:
            self._con.execute(
                f"INSERT INTO months(dataset, month, {', '.join(cols)}, updated) "
                f"VALUES (?,?,{','.join('?' * len(cols))},?) "
                "ON CONFLICT(dataset, month) DO UPDATE SET "
                + ", ".join(
                    f"{c}=COALESCE(months.dups, 0) + COALESCE(excluded.dups, 0)" if c == "dups" else f"{c}=excluded.{c}"
                    for c in cols
                )
                + ", updated=excluded.updated",
                (dataset, month, *vals, _now()),
            )
            self._con.commit()

    def add_dups(self, dataset: str, month: str, dups: int) -> None:
        if not dups:
            return
        with self._lock:
            self._con.execute(
                "UPDATE months SET dups = COALESCE(dups, 0) + ? WHERE dataset=? AND month=?",
                (dups, dataset, month),
            )
            self._con.commit()

    def months(self, dataset: str) -> list[dict]:
        with self._lock:
            cur = self._con.execute("SELECT * FROM months WHERE dataset=? ORDER BY month", (dataset,))
            names = [d[0] for d in cur.description]
            return [dict(zip(names, r)) for r in cur.fetchall()]

    def delete_months(self, dataset: str, months: list[str] | None = None) -> None:
        with self._lock:
            if months is None:
                self._con.execute("DELETE FROM months WHERE dataset=?", (dataset,))
            else:
                self._con.executemany(
                    "DELETE FROM months WHERE dataset=? AND month=?", [(dataset, m) for m in months]
                )
            self._con.commit()

    def datasets(self) -> list[str]:
        with self._lock:
            rows = self._con.execute(
                "SELECT DISTINCT dataset FROM days UNION SELECT DISTINCT dataset FROM months"
            ).fetchall()
        return sorted(r[0] for r in rows)

    # --- registro ---------------------------------------------------------------
    def log(self, dataset: str, item: str, level: str, msg: str) -> None:
        with self._lock:
            self._con.execute(
                "INSERT INTO log(ts, dataset, item, level, msg) VALUES (?,?,?,?,?)",
                (_now(), dataset, item, level, msg),
            )
            self._con.commit()

    def recent_log(self, limit: int = 100) -> list[dict]:
        with self._lock:
            cur = self._con.execute("SELECT * FROM log ORDER BY rowid DESC LIMIT ?", (limit,))
            names = [d[0] for d in cur.description]
            return [dict(zip(names, r)) for r in cur.fetchall()]
