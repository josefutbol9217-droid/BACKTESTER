"""Descarga y empaqueta datos por mes (se usa en la nube, en GitHub Actions).

Uso:  python -m backtester.tools.build_packs DOGEUSDT trades_1s 2024-01 2026-11 salida/
"""

from __future__ import annotations

import calendar
import sys
import tempfile
from datetime import date
from pathlib import Path

from ..data.datasets import DATASETS
from ..data.packs import build_month_pack
from ..data.service import DataService


def months_between(a: str, b: str) -> list[str]:
    y, m = int(a[:4]), int(a[5:])
    out = []
    while f"{y:04d}-{m:02d}" <= b:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def main(argv: list[str]) -> int:
    symbol, kind, first, last, out = argv[0].upper(), argv[1], argv[2], argv[3], Path(argv[4])
    work = Path(argv[5]) if len(argv) > 5 else Path(tempfile.mkdtemp(prefix="btpack-"))
    svc = DataService(work)
    failed = 0
    for month in months_between(first, last):
        y, m = int(month[:4]), int(month[5:])
        start, end = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
        job = svc.start_sync(symbol, [kind], start, end)
        job.wait()
        snap = job.snapshot()
        pack = build_month_pack(svc.repo, symbol, kind, month, out)
        if pack is None:
            failed += 1
            print(f"{month}: INCOMPLETO — {snap['message']} {snap['errors'][:3]}", flush=True)
        else:
            mb = pack.stat().st_size / 1e6
            print(f"{month}: {pack.name} {mb:.1f} MB ({snap['elapsed_s']} s)", flush=True)
        # libera espacio: el paquete ya tiene los datos
        svc.repo.store.delete_months(DATASETS[kind].market, symbol, kind, [month])
    svc.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
