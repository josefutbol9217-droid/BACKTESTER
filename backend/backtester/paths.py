"""Rutas del programa: recursos empaquetados, configuración, registros y datos."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import APP_NAME


def is_frozen() -> bool:
    """True cuando corre empaquetado con PyInstaller."""
    return getattr(sys, "frozen", False)


def resource_dir() -> Path:
    """Carpeta con los recursos de solo lectura (interfaz compilada, ícono)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]


def frontend_dist() -> Path:
    if is_frozen():
        return resource_dir() / "frontend_dist"
    return resource_dir() / "frontend" / "dist"


def _documents_dir() -> Path:
    """Carpeta «Documentos» real del usuario (respeta redirecciones en Windows)."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            # CSIDL_PERSONAL = 5 (Mis documentos), SHGFP_TYPE_CURRENT = 0
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
                return Path(buf.value)
        except Exception:
            pass
    return Path.home() / "Documents"


def app_state_dir() -> Path:
    """Configuración y registros (no los datos de mercado)."""
    override = os.environ.get("BACKTESTER_HOME")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP_NAME
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP_NAME.lower()
    base.mkdir(parents=True, exist_ok=True)
    return base


def log_dir() -> Path:
    d = app_state_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_data_dir() -> Path:
    return _documents_dir() / APP_NAME / "data"


def downloads_dir() -> Path:
    """Carpeta «Descargas» del usuario (en Windows en español se llama Downloads en disco)."""
    override = os.environ.get("BACKTESTER_DOWNLOADS")
    return Path(override) if override else Path.home() / "Downloads"
