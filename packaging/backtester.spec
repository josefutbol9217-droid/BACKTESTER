# -*- mode: python ; coding: utf-8 -*-
# PyInstaller: genera dist/Backtester/Backtester.exe (modo carpeta, sin consola).
# Ejecutar desde la raíz del repositorio:  pyinstaller packaging/backtester.spec
import glob
import os

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.getcwd())

datas = [
    (os.path.join(ROOT, "frontend", "dist"), "frontend_dist"),
    (os.path.join(ROOT, "packaging", "icon.ico"), "."),
]

# Windows 8.1 sin la actualización KB2999226 no tiene el Universal CRT.
# Si el workflow deja las DLL en packaging/redist/ucrt, se incluyen junto al programa.
binaries = [(p, ".") for p in glob.glob(os.path.join(ROOT, "packaging", "redist", "ucrt", "*.dll"))]

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("backtester")
    + ["webview.platforms.winforms", "webview.platforms.edgechromium", "clr"]
)

a = Analysis(
    [os.path.join(ROOT, "backend", "run.py")],
    pathex=[os.path.join(ROOT, "backend")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "PyQt5", "PySide6", "gi"],
    noarchive=False,
    # El código propio también va como .py: Numba necesita el fuente para guardar su caché.
    module_collection_mode={"backtester": "pyz+py"},
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Backtester",
    icon=os.path.join(ROOT, "packaging", "icon.ico"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Backtester", upx=False)
