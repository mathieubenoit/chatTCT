"""Qt GUI: instrument panels, live waveform, set-up routines and scans.

``chattct gui`` (add ``--simulate`` to try it without hardware). Hardware work
runs in background threads; the window only polls the shared ``Setup``.
"""

from __future__ import annotations

import os

try:
    from PySide6 import QtCore, QtGui, QtWidgets  # first, so its own error shows (not pyqtgraph's)
    import pyqtgraph as pg
except ImportError as exc:  # pragma: no cover
    missing_pkg = getattr(exc, "name", None) in ("PySide6", "pyqtgraph", "shiboken6")
    if missing_pkg:
        hint = "pip install 'chattct[gui]'"
    elif "undefined symbol" in str(exc) or "Qt_6_PRIVATE_API" in str(exc):
        # a system Qt (/usr/lib, ROOT, conda...) was loaded instead of the one bundled in PySide6
        hint = ("a different Qt6 was loaded instead of PySide6's own copy. Remove other Qt "
                "directories from LD_LIBRARY_PATH (currently "
                f"{os.environ.get('LD_LIBRARY_PATH', '<unset>')!r}), e.g. run:\n"
                "  env -u LD_LIBRARY_PATH chattct gui")
    else:
        # PySide6 is installed but a system library it loads is missing (common on minimal Linux)
        hint = ("install Qt's system libraries, e.g. on Ubuntu/Debian:\n"
                "  sudo apt install libegl1 libgl1 libxkbcommon0 libxkbcommon-x11-0 "
                "libxcb-cursor0 libfontconfig1 libdbus-1-3")
    raise SystemExit(f"cannot start the GUI: {exc}\n{hint}") from exc

from .app import MainWindow, main  # noqa: E402

__all__ = ["MainWindow", "main"]
