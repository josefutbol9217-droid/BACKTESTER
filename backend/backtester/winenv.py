"""Comprobaciones del entorno Windows: WebView2, .NET Framework y versión del sistema."""

from __future__ import annotations

import platform
import sys

WEBVIEW2_CLIENT_KEYS = (
    "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",  # WebView2 Runtime
    "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",  # Beta
    "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}",  # Dev
    "{65C35B14-6C1D-4122-AC46-7148CC9D6497}",  # Canary
)
# pythonnet 3 (usado por pywebview) necesita .NET Framework 4.7.2 o superior.
DOTNET_MIN_RELEASE = 461808


def os_description() -> str:
    if sys.platform == "win32":
        return f"Windows {platform.release()} ({platform.version()}, {platform.machine()})"
    return f"{platform.system()} {platform.release()} ({platform.machine()})"


def webview2_version() -> str | None:
    """Versión instalada del WebView2 Runtime, o None si no está."""
    if sys.platform != "win32":
        return None
    import winreg

    best: tuple[int, ...] | None = None
    best_str = None
    for key in WEBVIEW2_CLIENT_KEYS:
        for hive, sub in (
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{key}"),
            (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{key}"),
            (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{key}"),
        ):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    pv, _ = winreg.QueryValueEx(k, "pv")
            except OSError:
                continue
            try:
                parts = tuple(int(x) for x in str(pv).split("."))
            except ValueError:
                continue
            if parts and parts[0] > 0 and (best is None or parts > best):
                best, best_str = parts, str(pv)
    return best_str


def dotnet_release() -> int | None:
    if sys.platform != "win32":
        return None
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full"
        ) as k:
            rel, _ = winreg.QueryValueEx(k, "Release")
            return int(rel)
    except OSError:
        return None


def window_mode_problem() -> str | None:
    """Motivo por el que no se puede abrir la ventana propia, o None si todo está bien."""
    if sys.platform != "win32":
        return "La ventana propia solo está disponible en Windows."
    rel = dotnet_release()
    if rel is None or rel < DOTNET_MIN_RELEASE:
        return ".NET Framework 4.7.2 o superior no está instalado."
    if webview2_version() is None:
        return "Microsoft Edge WebView2 Runtime no está instalado."
    return None
