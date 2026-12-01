"""Entrypoint for ``python -m src`` and for running the ``src`` folder directly.

Both forms start the same application and work from any working directory.
"""
from __future__ import annotations
import sys
from pathlib import Path

if __package__:
    from .main import main
else:
    # Run as a plain script/folder: put the project root first so ``src`` is importable.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from src.main import main

if __name__=='__main__':main()
