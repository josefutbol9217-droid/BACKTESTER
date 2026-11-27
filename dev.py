"""Modo desarrollo con un solo comando:  python dev.py

Arranca la API en http://127.0.0.1:8765 y la interfaz de Vite (con recarga en caliente)
en http://localhost:5173. Ctrl+C cierra los dos.
"""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
env = dict(os.environ, PYTHONPATH=str(ROOT / "backend"))

npm = shutil.which("npm") or shutil.which("npm.cmd")
if not npm:
    sys.exit("No se encontró npm. Instala Node.js 20.")
if not (ROOT / "frontend" / "node_modules").exists():
    subprocess.check_call([npm, "install"], cwd=ROOT / "frontend")

procs = [
    subprocess.Popen([sys.executable, "-m", "backtester.main", "--no-open", "--port", "8765"], env=env),
    subprocess.Popen([npm, "run", "dev"], cwd=ROOT / "frontend"),
]
print("\n  Interfaz:  http://localhost:5173\n  API:       http://127.0.0.1:8765/api/health\n")
try:
    while all(p.poll() is None for p in procs):
        time.sleep(0.5)
except KeyboardInterrupt:
    pass
finally:
    for p in procs:
        p.terminate()
