"""Backtester de escritorio estilo TradingView."""

__version__ = "0.10.0"
APP_NAME = "Backtester"

# Caché de Numba en una carpeta escribible (en el programa instalado, la carpeta
# del programa es de solo lectura).
import os as _os
import sys as _sys

if getattr(_sys, "frozen", False) and "NUMBA_CACHE_DIR" not in _os.environ:
    _base = _os.environ.get("LOCALAPPDATA") or _os.path.expanduser("~")
    _os.environ["NUMBA_CACHE_DIR"] = _os.path.join(_base, APP_NAME, "numba_cache")
