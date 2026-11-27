"""Punto de entrada para PyInstaller y para `python backend/run.py`."""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()  # necesario para subprocesos en el .exe (modo código)
    from backtester.main import main

    sys.exit(main())
