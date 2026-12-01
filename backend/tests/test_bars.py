import numpy as np

from backtester.data.bars import gaps, merge_bars, normalize_time_ms, resample, trades_to_seconds


def naive_resample(t, o, h, l, c, v, step):
    out = {}
    for i in range(len(t)):
        b = t[i] - t[i] % step
        if b not in out:
            out[b] = [o[i], h[i], l[i], c[i], v[i]]
        else:
            r = out[b]
            r[1] = max(r[1], h[i]); r[2] = min(r[2], l[i]); r[3] = c[i]; r[4] += v[i]
    return out


def random_bars(n=5000, step=60_000, seed=1, holes=True):
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.int64) * step + 1_700_000_000_000 - 1_700_000_000_000 % 86_400_000
    if holes:
        t = np.sort(rng.choice(t, size=n // 2, replace=False))
    c = 0.1 + rng.normal(0, 0.001, t.shape[0]).cumsum()
    o = c + rng.normal(0, 0.0005, t.shape[0])
    return {"time": t, "open": o, "high": np.maximum(o, c) + 0.001, "low": np.minimum(o, c) - 0.001,
            "close": c, "volume": rng.random(t.shape[0]) * 100}


def test_resample_matches_naive_for_all_timeframes():
    b = random_bars()
    for minutes in (3, 5, 15, 30, 60, 120, 240, 1440):
        step = minutes * 60_000
        r = resample(b, step)
        exp = naive_resample(*(b[k] for k in ("time", "open", "high", "low", "close", "volume")), step)
        assert list(r["time"]) == list(exp)
        for i, t in enumerate(r["time"]):
            e = exp[int(t)]
            assert (r["open"][i], r["high"][i], r["low"][i], r["close"][i]) == tuple(e[:4])
            assert abs(r["volume"][i] - e[4]) < 1e-9


def test_daily_candles_start_at_utc_midnight():
    b = random_bars(holes=False)
    r = resample(b, 86_400_000)
    assert np.all(r["time"] % 86_400_000 == 0)


def test_trades_to_seconds_and_chunk_merge_is_chunk_independent():
    rng = np.random.default_rng(3)
    t = np.sort(rng.integers(0, 600_000, 20_000)).astype(np.int64)
    p = 0.2 + rng.normal(0, 1e-4, t.shape[0]).cumsum()
    q = rng.random(t.shape[0])
    whole = trades_to_seconds(t, p, q)
    assert np.all(np.diff(whole["time"]) > 0) and np.all(whole["time"] % 1000 == 0)
    i = len(whole["time"]) // 2
    s0 = whole["time"][i]
    sel = (t >= s0) & (t < s0 + 1000)
    assert whole["open"][i] == p[sel][0] and whole["close"][i] == p[sel][-1]
    assert whole["high"][i] == p[sel].max() and abs(whole["volume"][i] - q[sel].sum()) < 1e-12
    for cut in (7, 1000, 4321, 9999):
        parts = [trades_to_seconds(t[a:a + cut], p[a:a + cut], q[a:a + cut]) for a in range(0, t.shape[0], cut)]
        merged = merge_bars(parts, 1000)
        for k in whole:
            np.testing.assert_allclose(merged[k], whole[k], rtol=0, atol=1e-12)


def test_time_unit_detection():
    ms = np.array([1759276800000, 1759276801000])
    assert np.array_equal(normalize_time_ms(ms * 1000), ms)  # microsegundos (spot desde 2025)
    assert np.array_equal(normalize_time_ms(ms), ms)
    assert np.array_equal(normalize_time_ms(ms * 1_000_000), ms)


def test_gaps():
    t = np.array([0, 60_000, 120_000, 600_000, 660_000], dtype=np.int64)
    g0, g1 = gaps(t, 60_000)
    assert list(g0) == [180_000] and list(g1) == [600_000]
