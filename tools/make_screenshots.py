"""Render the GUI screenshots in docs/images with simulated instruments.

    QT_QPA_PLATFORM=offscreen python tools/make_screenshots.py [OUT_DIR]

Runs a small simulated grid scan so the Scan tab has a map, then saves one PNG
per tab. Needs the "gui" extra (PySide6, pyqtgraph).
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtWidgets  # noqa: E402

from chattct import gui  # noqa: E402
from chattct.config import load_config  # noqa: E402
from chattct.scan import ScanSpec, run_scan  # noqa: E402
from chattct.setup import Setup  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/images")
    out.mkdir(parents=True, exist_ok=True)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    data = Path(tempfile.mkdtemp(prefix="chattct-data-"))
    s = Setup(load_config(overrides={"setup": {"simulate": True, "data_dir": str(data)}}))
    s.laser_on(1000, source="gui")
    s.set_bias(-100, source="gui")
    run_scan(s, ScanSpec(x0_um=-60, dx_um=10, nx=43, y0_um=-2100, dy_um=10, ny=21,
                         averages=4, sample="demo"))
    s.move(x=60, y=-1990, source="gui")
    s.acquire(20)

    w = gui.MainWindow(s)
    w.resize(1500, 950)
    w.show()
    tabs = w.findChild(QtWidgets.QTabWidget)
    names = {"Init": "gui-init.png", "Waveform": "gui-waveform.png",
             "Set-up routines": "gui-routines.png", "Scan": "gui-scan.png", "MCP": "gui-mcp.png"}
    for i in range(tabs.count()):
        tabs.setCurrentIndex(i)
        for _ in range(5):
            w.refresh()
            app.processEvents()
            QtCore.QThread.msleep(50)
        name = names.get(tabs.tabText(i))
        if name:
            w.grab().save(str(out / name))
            print("wrote", out / name)
    w.close()
    s.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
