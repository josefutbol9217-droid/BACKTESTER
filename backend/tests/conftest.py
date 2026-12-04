import pytest


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    """Cada prueba usa su propia carpeta de configuración."""
    monkeypatch.setenv("BACKTESTER_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("HOME", str(tmp_path / "user"))


@pytest.fixture(autouse=True)
def _no_real_github(monkeypatch):
    """Ninguna prueba llama a la API real de GitHub: por defecto «no hay paquetes en la nube»."""
    import httpx

    from backtester.data import cloud

    monkeypatch.setattr(cloud, "DEFAULT_TRANSPORT", httpx.MockTransport(lambda req: httpx.Response(404)))
