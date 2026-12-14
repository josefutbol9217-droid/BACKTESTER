from datetime import date

import numpy as np
import pytest

from backtester.data import sync as sync_mod
from backtester.data.datasets import DATASETS
from backtester.data.service import DataService
from backtester.data.store import Store
from fakebinance import FakeBinance, day_ms, kline_rows

TODAY = date(2024, 3, 5)


@pytest.fixture(autouse=True)
def fast_retries(monkeypatch):
    monkeypatch.setattr(sync_mod, "RETRY_BASE_DELAY", 0.001)


@pytest.fixture
def fake():
    return FakeBinance()


@pytest.fixture
def svc(tmp_path):
    s = DataService(tmp_path / "datos")
    yield s
    s.close()


def run(svc, fake, kinds, start, end, **kw):
    job = svc.start_sync("DOGEUSDT", kinds, start, end, today=TODAY, transport=fake.transport(), **kw)
    job.wait(60)
    assert not job.running
    return job.snapshot()


def statuses(svc, kind="klines_1m"):
    return dict(svc.repo.index.all_days(DATASETS[kind].key("DOGEUSDT")))


def test_first_download_uses_monthly_daily_and_api(svc, fake):
    snap = run(svc, fake, ["klines_1m"], date(2024, 1, 1), TODAY)
    assert snap["state"] == "terminado", snap
    assert snap["failed_files"] == 0
    gets = fake.zip_gets()
    assert "DOGEUSDT-1m-2024-01.zip" in gets and "DOGEUSDT-1m-2024-02.zip" in gets
    assert {"DOGEUSDT-1m-2024-03-01.zip", "DOGEUSDT-1m-2024-03-02.zip", "DOGEUSDT-1m-2024-03-03.zip"} <= set(gets)
    st = statuses(svc)
    assert st["2024-01-15"] == "ok" and st["2024-03-03"] == "ok"
    assert st["2024-03-04"] == "api"  # aún no está en el archivo → API
    assert st["2024-03-05"] == "partial"  # hoy
    inv = svc.inventory("DOGEUSDT")
    k = next(d for d in inv["datasets"] if d["kind"] == "klines_1m")
    assert k["ranges"] == [["2024-01-01", "2024-03-05"]]
    assert k["gaps"] == 0 and k["dups"] == 0
    d5 = next(d for d in k["derived"] if d["tf"] == "5m")
    assert d5["rows"] == k["rows"] // 5


def test_second_run_downloads_nothing(svc, fake):
    run(svc, fake, ["klines_1m"], date(2024, 1, 1), date(2024, 3, 3))
    fake.requests.clear()
    snap = run(svc, fake, ["klines_1m"], date(2024, 1, 1), date(2024, 3, 3))
    assert snap["message"].startswith("Ya tenías todo")
    assert fake.requests == []


def test_extending_range_downloads_only_the_missing_part(svc, fake):
    run(svc, fake, ["klines_1m"], date(2024, 1, 1), date(2024, 2, 29))
    fake.requests.clear()
    snap = run(svc, fake, ["klines_1m"], date(2023, 12, 1), date(2024, 2, 29))
    assert snap["state"] == "terminado"
    assert fake.zip_gets() == ["DOGEUSDT-1m-2023-12.zip"]
    st = statuses(svc)
    assert st["2023-12-01"] == "missing"  # antes de que el par existiera
    assert st["2023-12-15"] == "ok"


def test_monthly_not_published_falls_back_to_needed_days_only(svc, fake):
    fake2 = FakeBinance(last_monthly="2024-01")  # febrero aún sin archivo mensual
    run(svc, fake2, ["klines_1m"], date(2024, 2, 10), date(2024, 2, 29))
    gets = fake2.zip_gets()
    assert "DOGEUSDT-1m-2024-02-09.zip" not in gets
    assert len(gets) == 20 and all(g.startswith("DOGEUSDT-1m-2024-02-") for g in gets)


def test_bad_checksum_is_retried_then_reported(svc, fake):
    fake.corrupt["DOGEUSDT-1m-2024-01.zip"] = 1
    snap = run(svc, fake, ["klines_1m"], date(2024, 1, 1), date(2024, 1, 31))
    assert snap["failed_files"] == 0
    assert statuses(svc)["2024-01-10"] == "ok"

    fake.corrupt["DOGEUSDT-1m-2024-02.zip"] = 99
    snap = run(svc, fake, ["klines_1m"], date(2024, 2, 1), date(2024, 2, 29))
    assert snap["failed_files"] == 1
    assert "2024-02-10" not in statuses(svc)  # sigue faltando: se reintentará la próxima vez


def test_partial_download_is_resumed_with_range(svc, fake):
    url = next(u for u in fake.files if u.endswith("DOGEUSDT-1m-2024-01.zip"))
    body = fake.files[url]
    dl = svc.data_dir / "_descargas"
    dl.mkdir(parents=True)
    (dl / "DOGEUSDT-1m-2024-01.zip.part").write_bytes(body[: len(body) // 2])
    snap = run(svc, fake, ["klines_1m"], date(2024, 1, 1), date(2024, 1, 31))
    assert snap["failed_files"] == 0
    ranges = [h.get("range") for m, u, h in fake.requests if m == "GET" and u == url]
    assert ranges == [f"bytes={len(body) // 2}-"]
    assert statuses(svc)["2024-01-31"] == "ok"
    assert not any(dl.iterdir())  # el ZIP se borra después de convertirlo


def test_pause_then_cancel_keeps_nothing_broken(svc, fake):
    job = sync_mod.SyncJob(svc.repo, "DOGEUSDT", ["klines_1m"], date(2024, 1, 1), date(2024, 2, 29),
                           today=TODAY, transport=fake.transport())
    job.pause()
    job.start_background()
    import time

    for _ in range(200):
        if job.snapshot()["state"] == "pausado" and job.snapshot()["total_files"]:
            break
        time.sleep(0.01)
    assert job.snapshot()["state"] == "pausado"
    job.cancel()
    job.wait(10)
    assert job.snapshot()["state"] == "cancelado"
    snap = run(svc, fake, ["klines_1m"], date(2024, 1, 1), date(2024, 2, 29))
    assert snap["state"] == "terminado" and snap["failed_files"] == 0


def test_api_restricted_gives_clear_message(svc, fake):
    fake.api_status = 451
    snap = run(svc, fake, ["klines_1m"], date(2024, 3, 4), TODAY)
    assert snap["failed_files"] == 2
    assert any("no está disponible desde tu ubicación" in e for e in snap["errors"])


def test_funding_monthly_and_current_month_from_api(svc, fake):
    snap = run(svc, fake, ["funding"], date(2024, 2, 1), TODAY)
    assert snap["failed_files"] == 0, snap
    data = svc.repo.store.load_range("um", "DOGEUSDT", "funding")
    assert data["time"].shape[0] == 29 * 3 + 5 * 3  # febrero + 1-5 marzo (el simulador entrega todo el día de hoy)
    assert np.all(np.diff(data["time"]) == 8 * 3_600_000)


def test_real_gaps_are_detected_but_not_undownloaded_ranges(svc, fake):
    gap_start = day_ms(date(2024, 1, 10)) + 600 * 60_000
    fake.gap_minutes = {gap_start + i * 60_000 for i in range(10)}
    fake.rebuild()
    run(svc, fake, ["klines_1m"], date(2024, 1, 1), date(2024, 1, 31))
    run(svc, fake, ["klines_1m"], date(2024, 3, 1), date(2024, 3, 3))  # hueco de descarga en febrero
    k = next(d for d in svc.inventory("DOGEUSDT")["datasets"] if d["kind"] == "klines_1m")
    assert k["gaps"] == 1 and k["gap_bars"] == 10
    gl = svc.gap_list("DOGEUSDT", "klines_1m")
    assert gl == [{"start_ms": gap_start, "end_ms": gap_start + 600_000, "bars": 10}]


def test_archive_replaces_api_data_later(svc, fake):
    fake2 = FakeBinance(last_daily=date(2024, 3, 2))
    run(svc, fake2, ["klines_1m"], date(2024, 3, 3), date(2024, 3, 3))
    assert statuses(svc)["2024-03-03"] == "api"
    # dos días después el archivo ya lo tiene y se reemplaza
    job = svc.start_sync("DOGEUSDT", ["klines_1m"], date(2024, 3, 3), date(2024, 3, 3),
                         today=date(2024, 3, 6), transport=fake.transport())
    job.wait(30)
    assert statuses(svc)["2024-03-03"] == "ok"


def test_delete_and_verify(svc, fake):
    run(svc, fake, ["klines_1m"], date(2024, 1, 1), date(2024, 2, 29))
    assert svc.repo.verify("klines_1m", "DOGEUSDT")["ok"]
    svc.repo.delete("klines_1m", "DOGEUSDT", date(2024, 1, 1), date(2024, 1, 31))
    st = statuses(svc)
    assert "2024-01-05" not in st and st["2024-02-05"] == "ok"
    assert svc.repo.store.months("um", "DOGEUSDT", "klines_5m") == ["2024-02"]


def test_candles_endpoint_data(svc, fake):
    run(svc, fake, ["klines_1m"], date(2024, 1, 1), date(2024, 1, 31))
    c = svc.candles("DOGEUSDT", "1h", limit=24)
    assert len(c["time"]) == 24 and c["time"][-1] == (day_ms(date(2024, 2, 1)) - 3_600_000) // 1000
    rows = kline_rows(day_ms(date(2024, 1, 31)) + 23 * 3_600_000, day_ms(date(2024, 2, 1)))
    assert c["open"][-1] == rows[0][1] and c["close"][-1] == rows[-1][4]
    assert c["high"][-1] == max(r[2] for r in rows)


def test_store_recovers_interrupted_swap(tmp_path):
    st = Store(tmp_path)
    cols = {"time": np.arange(3, dtype=np.int64), "close": np.ones(3)}
    st.write_month("um", "X", "k", "2024-01", cols)
    d = st.month_dir("um", "X", "k", "2024-01")
    d.rename(d.parent / ".old-2024-01-abcd1234")  # corte justo en medio del intercambio
    (d.parent / ".tmp-2024-01-ffff").mkdir()
    st.recover()
    assert st.months("um", "X", "k") == ["2024-01"]
    assert np.array_equal(st.read_month("um", "X", "k", "2024-01")["time"], cols["time"])
    assert not any(p.name.startswith(".") for p in d.parent.iterdir())


def test_days_missing_inside_monthly_file_come_from_daily_files(svc, fake):
    """Binance a veces omite días en el archivo mensual que sí tiene en los diarios."""
    from datetime import timedelta

    from fakebinance import BASE, make_zip

    rows = []
    d = date(2024, 1, 1)
    while d.month == 1:
        if d != date(2024, 1, 10):
            rows += kline_rows(day_ms(d), day_ms(d) + 86_400_000)
        d += timedelta(days=1)
    fake.files[f"{BASE}/monthly/klines/DOGEUSDT/1m/DOGEUSDT-1m-2024-01.zip"] = make_zip("DOGEUSDT-1m-2024-01.zip", rows, None)
    snap = run(svc, fake, ["klines_1m"], date(2024, 1, 1), date(2024, 1, 31))
    assert snap["state"] == "terminado", snap
    assert "DOGEUSDT-1m-2024-01-10.zip" in fake.zip_gets()
    assert statuses(svc)["2024-01-10"] == "ok"
    inv = svc.inventory("DOGEUSDT")
    k = next(x for x in inv["datasets"] if x["kind"] == "klines_1m")
    assert k["ranges"] == [["2024-01-01", "2024-01-31"]]


def test_days_marked_missing_by_old_monthly_are_rechecked_once(svc, fake):
    key = DATASETS["klines_1m"].key("DOGEUSDT")
    run(svc, fake, ["klines_1m"], date(2024, 1, 1), date(2024, 1, 31))
    # como lo dejaban las versiones anteriores (o un paquete de la nube): día marcado «no existe»
    svc.repo.index.set_days(key, ["2024-01-10"], "missing", "paquete")
    svc.repo.index.set_days(key, ["2023-12-01"], "missing", "paquete")  # antes del listado: de verdad no existe
    fake.requests.clear()
    snap = run(svc, fake, ["klines_1m"], date(2023, 12, 1), date(2024, 1, 31))
    assert snap["state"] == "terminado", snap
    st = statuses(svc)
    assert st["2024-01-10"] == "ok" and st["2023-12-01"] == "missing"
    # ya revisados: la siguiente vez no se vuelve a preguntar
    fake.requests.clear()
    run(svc, fake, ["klines_1m"], date(2023, 12, 1), date(2024, 1, 31))
    assert not any("2024-01-10" in u or "2023-12-01" in u for _, u, _ in fake.requests)


def test_recent_day_not_yet_published_is_rechecked(svc, fake):
    key = DATASETS["klines_1m"].key("DOGEUSDT")
    run(svc, fake, ["klines_1m"], date(2024, 2, 20), date(2024, 2, 28))
    svc.repo.index.set_days(key, ["2024-03-01"], "missing", "daily")  # el diario aún no estaba publicado
    run(svc, fake, ["klines_1m"], date(2024, 3, 1), date(2024, 3, 1))
    assert statuses(svc)["2024-03-01"] == "ok"
