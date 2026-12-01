"""Clustriva for Windows without a console window.

Start it with pythonw.exe (double-click this file where .pyw is associated with pythonw, or run
`pythonw Clustriva.pyw`). It never opens a terminal. Errors go to a dialog and to a bounded log file in the
state folder. Developer runs still use run_windows.bat or `python -m src`.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src import windows_app  # noqa: E402

if __name__ == '__main__':
    windows_app.start(sys.argv[1:])
