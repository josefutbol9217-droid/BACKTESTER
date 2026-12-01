"""Compara el resampling propio (desde 1m) con las velas oficiales de Binance.

Uso:  python -m backtester.tools.validate_resample DOGEUSDT 2024-01 2025-06
"""

from __future__ import annotations

import hashlib
import sys
import tempfile
from pathlib import Path

import httpx
import numpy as np

from ..data.bars import resample
from ..data.datasets import official_klines_url
from ..data.parse import read_klines_zip

CHECK = {"5m": 5, "15m": 15, "1h": 60, "4h": 240, "1d": 1440}


def _get(client: httpx.Client, url: str, dest: Path) -> Path:
    r = client.get(url)
    r.raise_for_status()
    dest.write_bytes(r.content)
    expected = client.get(url + ".CHECKSUM").text.split()[0]
    if hashlib.sha256(r.content).hexdigest() != expected:
        raise RuntimeError(f"CHECKSUM incorrecto: {url}")
    return dest


def compare(mine: dict, official: dict) -> dict:
    t_m, t_o = mine["time"], official["time"]
    common, im, io = np.intersect1d(t_m, t_o, return_indices=True)
    rep = {
        "rows_mine": int(t_m.shape[0]),
        "rows_official": int(t_o.shape[0]),
        "only_mine": int(t_m.shape[0] - common.shape[0]),
        "only_official": int(t_o.shape[0] - common.shape[0]),
    }
    for c in ("open", "high", "low", "close", "volume"):
        a, b = mine[c][im], official[c][io]
        diff = np.abs(a - b)
        tol = 1e-9 * np.maximum(1.0, np.abs(b))
        rep[f"{c}_mismatch"] = int((diff > tol).sum())
        rep[f"{c}_maxdiff"] = float(diff.max()) if diff.shape[0] else 0.0
    return rep


def validate(symbol: str, months: list[str]) -> list[dict]:
    out = []
    with tempfile.TemporaryDirectory() as td, httpx.Client(timeout=120, follow_redirects=True) as client:
        tmp = Path(td)
        for month in months:
            base, _ = read_klines_zip(_get(client, official_klines_url(symbol, "1m", month), tmp / "1m.zip"))
            for interval, minutes in CHECK.items():
                off, _ = read_klines_zip(_get(client, official_klines_url(symbol, interval, month), tmp / f"{interval}.zip"))
                rep = compare(resample(base, minutes * 60_000), off)
                rep.update(month=month, interval=interval)
                out.append(rep)
    return out


def main(argv: list[str]) -> int:
    symbol, months = argv[0], argv[1:]
    bad = 0
    for r in validate(symbol, months):
        ok = all(r[f"{c}_mismatch"] == 0 for c in ("open", "high", "low", "close", "volume")) and not (
            r["only_mine"] or r["only_official"]
        )
        bad += not ok
        print(
            f"{r['month']} {r['interval']:>3}: {'OK ' if ok else 'DIF'} filas {r['rows_mine']}/{r['rows_official']} "
            f"solo-mías {r['only_mine']} solo-oficiales {r['only_official']} | "
            + " ".join(f"{c}:{r[c + '_mismatch']}" for c in ("open", "high", "low", "close", "volume"))
            + f" | vol máx dif {r['volume_maxdiff']:.6g}"
        )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
