from datetime import date

import httpx
import numpy as np
import pytest

from backtester.data import sync as sync_mod
from backtester.data.cloud import CloudJob
from backtester.data.packs import build_month_pack
from backtester.data.service import DataService
from fakebinance import FakeBinance

TODAY = date(2024, 3, 5)
REPO = "dueno/repo"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(sync_mod, "RETRY_BASE_DELAY", 0.001)


class FakeGitHub:
    def __init__(self, packs):
        self.files = {p.name: p.read_bytes() for p in packs}
        self.requests: list[str] = []
        self.cut_once: set[str] = set()  # entregar solo la mitad la primera vez

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.requests.append(path)
        if path == f"/repos/{REPO}/releases/tags/datos-DOGEUSDT-klines_1m":
            return httpx.Response(200, json={"assets": [
                {"name": n, "size": len(b), "browser_download_url": f"https://github.com/dl/{n}"}
                for n, b in self.files.items()
            ] + [{"name": "otra-cosa.txt", "size": 1, "browser_download_url": "https://github.com/dl/x"}]})
        if path.startswith("/dl/"):
            name = path[4:]
            data = self.files.get(name)
            if data is None:
                return httpx.Response(404)
            rng = req.headers.get("Range")
            if rng:
                start = int(rng.split("=")[1].rstrip("-"))
                return httpx.Response(206, content=data[start:])
            if name in self.cut_once:
                self.cut_once.discard(name)
                raise httpx.ReadError("corte simulado")
            return httpx.Response(200, content=data)
        return httpx.Response(404)

    def transport(self):
        return httpx.MockTransport(self.handler)


@pytest.fixture(scope="module")
def packs(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("nube")
    fake = FakeBinance()
    cloud = DataService(tmp / "datos")
    cloud.start_sync("DOGEUSDT", ["klines_1m"], date(2023, 12, 1), date(2024, 1, 31), today=TODAY,
                     transport=fake.transport()).wait(60)
    out = tmp / "paquetes"
    paths = [build_month_pack(cloud.repo, "DOGEUSDT", "klines_1m", m, out) for m in ("2023-12", "2024-01")]
    ref = cloud.repo.store.load_range("um", "DOGEUSDT", "klines_1m")
    cloud.close()
    return paths, ref


def test_cloud_then_binance(tmp_path, packs):
    paths, ref = packs
    gh = FakeGitHub(paths)
    fake = FakeBinance()
    svc = DataService(tmp_path / "pc")
    job = svc.start_sync("DOGEUSDT", ["klines_1m", "funding"], date(2023, 12, 1), date(2024, 3, 3), today=TODAY,
                         use_cloud=True, cloud_repo=REPO, cloud_transport=gh.transport(), transport=fake.transport())
    job.wait(120)
    snap = job.snapshot()
    assert snap["state"] == "terminado", snap
    assert snap["phase"].startswith("Paso 2")
    assert "Nube: 2 paquete(s)" in snap["message"]
    # Binance no volvió a bajar los meses que llegaron de la nube
    kl = [p for _, p, _ in fake.requests if "klines" in p]
    assert kl and not any("2023-12" in p or "2024-01" in p for p in kl)
    got = svc.repo.store.load_range("um", "DOGEUSDT", "klines_1m")
    n = ref["time"].shape[0]
    assert np.array_equal(got["time"][:n], ref["time"])
    assert got["time"].shape[0] > n  # también llegó febrero/marzo desde Binance
    assert not list((tmp_path / "pc" / "_importar").glob("*.btpack.zip*"))
    # segunda vez: nada nuevo en la nube
    gh.requests.clear()
    job = svc.start_sync("DOGEUSDT", ["klines_1m"], date(2023, 12, 1), date(2024, 1, 31), today=TODAY,
                         use_cloud=True, cloud_repo=REPO, cloud_transport=gh.transport(), transport=fake.transport())
    job.wait(60)
    assert not any(r.startswith("/dl/") for r in gh.requests)
    svc.close()


def test_cloud_download_resumes_after_cut(tmp_path, packs, monkeypatch):
    paths, _ = packs
    import backtester.data.cloud as cloud_mod
    monkeypatch.setattr(cloud_mod.time, "sleep", lambda s: None)
    gh = FakeGitHub(paths)
    gh.cut_once = {p.name for p in paths}
    svc = DataService(tmp_path / "pc")
    job = CloudJob(svc.repo, "DOGEUSDT", ["klines_1m"], date(2023, 12, 1), date(2024, 1, 31),
                   cloud_repo=REPO, then_sync=False, today=TODAY, transport=gh.transport())
    job.run()
    snap = job.snapshot()
    assert snap["state"] == "terminado" and snap["done_files"] == 2 and snap["failed_files"] == 0, snap
    svc.close()


def test_repo_not_public_falls_back_to_binance(tmp_path):
    fake = FakeBinance()
    svc = DataService(tmp_path / "pc")
    job = svc.start_sync("DOGEUSDT", ["klines_1m"], date(2024, 1, 1), date(2024, 1, 31), today=TODAY,
                         use_cloud=True, cloud_repo=REPO, transport=fake.transport())
    job.wait(60)
    snap = job.snapshot()
    assert snap["state"] == "terminado"
    assert "repositorio es público" in snap["message"]
    assert svc.repo.store.months("um", "DOGEUSDT", "klines_1m") == ["2024-01"]
    svc.close()


def test_no_premature_finished_state(tmp_path):
    svc = DataService(tmp_path / "pc")
    job = CloudJob(svc.repo, "DOGEUSDT", ["klines_1m"], date(2024, 1, 1), date(2024, 1, 31),
                   cloud_repo=REPO, today=TODAY)
    job.state = "terminado"  # paso 1 listo, paso 2 aún no empieza
    assert job.snapshot()["state"] == "descargando"
    job.finished = 1.0
    assert job.snapshot()["state"] == "terminado"
    svc.close()
