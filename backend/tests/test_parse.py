import zipfile
from pathlib import Path

import numpy as np

from backtester.data.parse import read_aggtrades_zip, read_funding_zip, read_klines_zip

FIX = Path(__file__).parent / "fixtures"


def zipped(tmp_path, name):
    z = tmp_path / (name + ".zip")
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(FIX / name, name)
    return z


def test_klines_with_and_without_header(tmp_path):
    a, _ = read_klines_zip(zipped(tmp_path, "klines_1m_2024_con_encabezado.csv"))
    b, _ = read_klines_zip(zipped(tmp_path, "klines_1m_2020_sin_encabezado.csv"))
    assert a["time"][0] == 1704067200000 and a["open"][0] == 0.08958 and len(a["time"]) == 60
    assert b["time"][0] == 1596240000000 and len(b["time"]) == 60
    for d in (a, b):
        assert np.all(np.diff(d["time"]) == 60_000)


def test_spot_microseconds_are_normalized(tmp_path):
    s, _ = read_klines_zip(zipped(tmp_path, "spot_1s_microsegundos.csv"))
    assert s["time"][0] == 1759276800000
    assert np.all(np.diff(s["time"]) == 1000)


def test_funding(tmp_path):
    f, _ = read_funding_zip(zipped(tmp_path, "funding_con_encabezado.csv"))
    assert f["time"][0] == 1759276800000 and f["rate"][0] == 0.0001
    assert np.all(np.diff(f["time"]) == 8 * 3_600_000)


def test_aggtrades_to_1s_matches_manual(tmp_path):
    bars, _ = read_aggtrades_zip(zipped(tmp_path, "aggtrades_futuros_con_encabezado.csv"), chunk_rows=37)
    raw = np.genfromtxt(FIX / "aggtrades_futuros_con_encabezado.csv", delimiter=",", skip_header=1, usecols=(1, 2, 5))
    p, q, t = raw[:, 0], raw[:, 1], raw[:, 2].astype(np.int64)
    sec = t - t % 1000
    assert list(bars["time"]) == sorted(set(sec.tolist()))
    for i, s in enumerate(bars["time"]):
        m = sec == s
        assert bars["open"][i] == p[m][0] and bars["close"][i] == p[m][-1]
        assert bars["high"][i] == p[m].max() and bars["low"][i] == p[m].min()
        assert abs(bars["volume"][i] - q[m].sum()) < 1e-9


def test_duplicates_removed(tmp_path):
    src = (FIX / "klines_1m_2024_con_encabezado.csv").read_text().splitlines()
    dup = tmp_path / "dup.csv"
    dup.write_text("\n".join(src + src[1:4]) + "\n")
    z = tmp_path / "dup.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(dup, "dup.csv")
    d, dups = read_klines_zip(z)
    assert dups == 3 and len(d["time"]) == 60
