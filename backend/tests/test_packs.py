import zipfile
from datetime import date

import numpy as np
import pytest

from backtester.data import sync as sync_mod
from backtester.data.packs import PackError, build_month_pack, find_packs, import_pack, pack_status
from backtester.data.service import DataService
from fakebinance import FakeBinance

TODAY = date(2024, 3, 5)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(sync_mod, "RETRY_BASE_DELAY", 0.001)


def test_build_and_import_roundtrip(tmp_path, monkeypatch):
    fake = FakeBinance()
    cloud = DataService(tmp_path / "nube")
    cloud.start_sync("DOGEUSDT", ["klines_1m"], date(2023, 12, 1), date(2024, 1, 31), today=TODAY,
                     transport=fake.transport()).wait(60)
    out = tmp_path / "paquetes"
    p_dec = build_month_pack(cloud.repo, "DOGEUSDT", "klines_1m", "2023-12", out)
    p_jan = build_month_pack(cloud.repo, "DOGEUSDT", "klines_1m", "2024-01", out)
    assert build_month_pack(cloud.repo, "DOGEUSDT", "klines_1m", "2024-02", out) is None  # incompleto

    monkeypatch.setenv("BACKTESTER_DOWNLOADS", str(out))
    pc = DataService(tmp_path / "pc")
    listed = pc.list_packs()
    assert [p["month"] for p in listed] == ["2023-12", "2024-01"] and not any(p["imported"] for p in listed)
    job = pc.start_import()
    job.wait(60)
    assert job.snapshot()["state"] == "terminado" and job.snapshot()["failed_files"] == 0
    assert all(p["imported"] for p in pc.list_packs())

    a = cloud.repo.store.load_range("um", "DOGEUSDT", "klines_1m")
    b = pc.repo.store.load_range("um", "DOGEUSDT", "klines_1m")
    for k in a:
        assert np.array_equal(a[k], b[k])
    st = dict(pc.repo.index.all_days("um/DOGEUSDT/klines_1m"))
    assert st["2023-12-01"] == "missing" and st["2023-12-20"] == "ok" and st["2024-01-31"] == "ok"
    # las temporalidades derivadas también se generan
    assert pc.repo.store.months("um", "DOGEUSDT", "klines_1h") == ["2023-12", "2024-01"]
    # y la descarga ya no vuelve a pedir esos meses
    fake.requests.clear()
    pc.start_sync("DOGEUSDT", ["klines_1m"], date(2023, 12, 1), date(2024, 1, 31), today=TODAY,
                  transport=fake.transport()).wait(30)
    assert fake.requests == []
    cloud.close(); pc.close()


def test_damaged_pack_is_rejected(tmp_path):
    fake = FakeBinance()
    cloud = DataService(tmp_path / "nube")
    cloud.start_sync("DOGEUSDT", ["klines_1m"], date(2024, 1, 1), date(2024, 1, 31), today=TODAY,
                     transport=fake.transport()).wait(60)
    p = build_month_pack(cloud.repo, "DOGEUSDT", "klines_1m", "2024-01", tmp_path / "out")
    bad = tmp_path / "out" / "malo.btpack.zip"
    with zipfile.ZipFile(p) as src, zipfile.ZipFile(bad, "w") as dst:
        for n in src.namelist():
            data = src.read(n)
            if n == "close.npy":
                data = data[:-8] + b"\x00" * 8
            dst.writestr(n, data)
    pc = DataService(tmp_path / "pc")
    with pytest.raises(PackError, match="dañada"):
        import_pack(pc.repo, bad)
    assert pc.repo.index.all_days("um/DOGEUSDT/klines_1m") == []
    (tmp_path / "out" / "basura.btpack.zip").write_bytes(b"no soy un zip")
    names = {s["file"]: s for s in (pack_status(pc.repo, f) for f in find_packs([tmp_path / "out"]))}
    assert "error" in names["basura.btpack.zip"]
    cloud.close(); pc.close()
