"""Log pane: a live view of everything the system does (``Setup.log`` records)."""

from __future__ import annotations

import html
import logging
import time

from PySide6 import QtGui, QtWidgets

COLORS = {"info": None, "warning": "#b26a00", "error": "#b3261e"}
_HIDDEN = {"t", "action", "level", "source"}


def format_record(rec: dict) -> str:
    t = time.strftime("%H:%M:%S", time.localtime(rec.get("t", time.time())))
    src = rec.get("source")
    details = "  ".join(f"{k}={v}" for k, v in rec.items() if k not in _HIDDEN)
    return f"{t}  {'[' + src + ']  ' if src else ''}{rec.get('action', '')}  {details}".rstrip()


class _ToSetupLog(logging.Handler):
    """Forwards Python ``logging`` messages from the drivers to the setup's log feed."""

    def __init__(self, setup):
        super().__init__(logging.INFO)
        self.setup = setup

    def emit(self, record):
        level = "error" if record.levelno >= logging.ERROR else (
            "warning" if record.levelno >= logging.WARNING else "info")
        try:
            self.setup.log(record.name, level=level, persist=False, message=record.getMessage())
        except Exception:
            pass


class LogPane(QtWidgets.QWidget):
    def __init__(self, setup, parent=None):
        super().__init__(parent)
        self.setup = setup
        self._seq = 0
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 4)
        bar = QtWidgets.QHBoxLayout()
        self.filter = QtWidgets.QComboBox()
        self.filter.addItems(["All", "Warnings and errors", "Errors"])
        self.follow = QtWidgets.QCheckBox("Follow")
        self.follow.setChecked(True)
        clear = QtWidgets.QPushButton("Clear")
        bar.addWidget(QtWidgets.QLabel("Show"))
        bar.addWidget(self.filter)
        bar.addWidget(self.follow)
        bar.addStretch(1)
        self.path_lbl = QtWidgets.QLabel()
        self.path_lbl.setStyleSheet("color: gray")
        bar.addWidget(self.path_lbl)
        bar.addWidget(clear)
        lay.addLayout(bar)
        self.text = QtWidgets.QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMaximumBlockCount(5000)
        self.text.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
        lay.addWidget(self.text)
        clear.clicked.connect(self.text.clear)
        self.filter.currentIndexChanged.connect(self._reload)
        self._handler = _ToSetupLog(setup)
        logging.getLogger("chattct").addHandler(self._handler)
        self.refresh_path()

    def refresh_path(self):
        self.path_lbl.setText(f"also saved to {self.setup.data_dir / 'actions.jsonl'}")

    def close_handler(self):
        logging.getLogger("chattct").removeHandler(self._handler)

    def _wanted(self, rec: dict) -> bool:
        lvl = rec.get("level", "info")
        i = self.filter.currentIndex()
        return i == 0 or (i == 1 and lvl != "info") or (i == 2 and lvl == "error")

    def _append(self, rec: dict) -> None:
        line = html.escape(format_record(rec))
        color = COLORS.get(rec.get("level", "info"))
        self.text.appendHtml(f'<span style="color:{color}">{line}</span>' if color else line)

    def _reload(self):
        self.text.clear()
        self._seq = 0
        self.poll()

    def poll(self):
        self.refresh_path()
        new = self.setup.log_since(self._seq)
        if not new:
            return
        sb = self.text.verticalScrollBar()
        at_end = sb.value() >= sb.maximum() - 2
        for seq, rec in new:
            if self._wanted(rec):
                self._append(rec)
        self._seq = new[-1][0]
        if self.follow.isChecked() and at_end:
            sb.setValue(sb.maximum())
