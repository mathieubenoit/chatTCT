"""MCP tab: run the MCP server inside the GUI and watch what the LLM client does."""

from __future__ import annotations

import json
import time

from PySide6 import QtCore, QtGui, QtWidgets


class McpTab(QtWidgets.QWidget):
    COLS = ("Time", "Tool", "Arguments", "Result", "ms")

    def __init__(self, setup):
        super().__init__()
        self.setup = setup
        self.server = None
        self._seq = 0
        self._calls = self._errors = 0
        self._last_call: float | None = None
        self._mcp_jobs: set[int] = set()
        mc = setup.cfg.setdefault("mcp", {"host": "127.0.0.1", "port": 8765, "autostart": False})
        outer = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()

        # server box
        g = QtWidgets.QGroupBox("MCP server")
        f = QtWidgets.QFormLayout(g)
        self.state_lbl = QtWidgets.QLabel()
        self.state_lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        f.addRow("Status", self.state_lbl)
        self.host = QtWidgets.QLineEdit(str(mc.get("host", "127.0.0.1")))
        self.host.setToolTip("127.0.0.1 = this computer only (recommended)")
        f.addRow("Address", self.host)
        self.port = QtWidgets.QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setValue(int(mc.get("port", 8765)))
        f.addRow("Port", self.port)
        self.autostart = QtWidgets.QCheckBox("Start with the GUI")
        self.autostart.setChecked(bool(mc.get("autostart", False)))
        self.autostart.toggled.connect(lambda v: mc.__setitem__("autostart", v))
        f.addRow(self.autostart)
        row = QtWidgets.QHBoxLayout()
        self.start_btn = QtWidgets.QPushButton("Start")
        self.start_btn.clicked.connect(self.toggle)
        row.addWidget(self.start_btn)
        row.addStretch(1)
        f.addRow(row)
        confirm = setup.cfg["safety"].get("mcp_allow_confirm", False)
        lim = setup.cfg["safety"]["confirm_above_v"]
        self.safety_lbl = QtWidgets.QLabel(
            f"The model may set bias up to {lim:g} V on its own" +
            (" and may confirm higher values (safety.mcp_allow_confirm = true)." if confirm
             else "; above that a person must set it here."))
        self.safety_lbl.setWordWrap(True)
        f.addRow("Safety", self.safety_lbl)
        top.addWidget(g, 1)

        # stats box
        g = QtWidgets.QGroupBox("Activity")
        f = QtWidgets.QFormLayout(g)
        self.calls_lbl, self.last_lbl, self.clients_lbl, self.job_lbl = (QtWidgets.QLabel() for _ in range(4))
        f.addRow("Tool calls", self.calls_lbl)
        f.addRow("Last call", self.last_lbl)
        f.addRow("Clients", self.clients_lbl)
        f.addRow("Job started by the model", self.job_lbl)
        top.addWidget(g, 1)

        # how to connect
        g = QtWidgets.QGroupBox("Connect a client")
        v = QtWidgets.QVBoxLayout(g)
        self.howto = QtWidgets.QPlainTextEdit()
        self.howto.setReadOnly(True)
        font = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
        self.howto.setFont(font)
        v.addWidget(self.howto)
        copy = QtWidgets.QPushButton("Copy Claude Code command")
        copy.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(self._claude_code_cmd()))
        v.addWidget(copy)
        top.addWidget(g, 2)
        outer.addLayout(top)

        # call table
        self.table = QtWidgets.QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.table.cellDoubleClicked.connect(self._show_row)
        outer.addWidget(self.table, 1)
        self._rows: list[dict] = []

        if mc.get("autostart"):
            QtCore.QTimer.singleShot(0, self.start)
        self.refresh()

    # ------------------------------------------------------------------ server control
    def _claude_code_cmd(self) -> str:
        return f"claude mcp add --transport http chattct {self._url()}"

    def _url(self) -> str:
        return f"http://{self.host.text().strip() or '127.0.0.1'}:{self.port.value()}/mcp"

    def start(self):
        from ..mcp_server import HttpServer

        mc = self.setup.cfg["mcp"]
        mc["host"], mc["port"] = self.host.text().strip() or "127.0.0.1", self.port.value()
        self.server = HttpServer(self.setup, mc["host"], mc["port"])
        self.server.start()
        if not self.server.running:
            QtWidgets.QMessageBox.warning(self, "ChatTCT", f"MCP server did not start: {self.server.error}")
        self.refresh()

    def stop(self):
        if self.server:
            self.server.stop()
        self.refresh()

    def toggle(self):
        self.stop() if self.server and self.server.running else self.start()

    # ------------------------------------------------------------------ display
    def refresh(self):
        running = bool(self.server and self.server.running)
        if running:
            self.state_lbl.setText(f'<span style="color:#1b7f3b">&#9679;</span> running at {self.server.url}')
        elif self.server and self.server.error:
            self.state_lbl.setText(f'<span style="color:#b3261e">&#9679;</span> {self.server.error}')
        else:
            self.state_lbl.setText('<span style="color:gray">&#9679;</span> stopped')
        self.start_btn.setText("Stop" if running else "Start")
        for w in (self.host, self.port):
            w.setEnabled(not running)
        url = self._url()
        desktop = {"mcpServers": {"chattct": {"command": "npx", "args": ["-y", "mcp-remote", url]}}}
        self.howto.setPlainText(
            "Claude Code (in a terminal):\n"
            f"  {self._claude_code_cmd()}\n\n"
            "Claude Desktop (Settings > Developer > Edit config), needs Node.js:\n"
            + json.dumps(desktop, indent=2) + "\n\n"
            "Start the server here first. While the GUI runs, don't also start `chattct mcp`:\n"
            "both would try to open the same instruments.")
        self._poll_log()
        self.calls_lbl.setText(f"{self._calls}  ({self._errors} failed)")
        self.last_lbl.setText(time.strftime("%H:%M:%S", time.localtime(self._last_call))
                              if self._last_call else "-")
        if self.server and self.server.clients:
            self.clients_lbl.setText(", ".join(
                f"{c} (last {time.strftime('%H:%M:%S', time.localtime(t))})" for c, t in self.server.clients.items()))
        else:
            self.clients_lbl.setText("none yet")
        job = self.setup.jobs.current()
        self.job_lbl.setText(f"{job.name} ({job.progress * 100:.0f}%)" if job and job.id in self._mcp_jobs else "-")

    def _poll_log(self):
        new = self.setup.log_since(self._seq)
        if not new:
            return
        self._seq = new[-1][0]
        for _, rec in new:
            if rec.get("source") == "mcp" and "job" in rec:
                self._mcp_jobs.add(rec["job"])
            if rec.get("action") != "mcp_call":
                continue
            self._calls += 1
            self._errors += 0 if rec.get("ok") else 1
            self._last_call = rec["t"]
            self._add_row(rec)

    def _add_row(self, rec: dict):
        self._rows.append(rec)
        r = self.table.rowCount()
        self.table.insertRow(r)
        vals = (time.strftime("%H:%M:%S", time.localtime(rec["t"])), rec.get("tool", ""),
                rec.get("args", ""), rec.get("result", "") if rec.get("ok") else rec.get("error", ""),
                str(rec.get("ms", "")))
        for c, v in enumerate(vals):
            item = QtWidgets.QTableWidgetItem(str(v))
            if not rec.get("ok"):
                item.setForeground(QtGui.QColor("#b3261e"))
            self.table.setItem(r, c, item)
        if self.table.rowCount() > 2000:
            self.table.removeRow(0)
            self._rows.pop(0)
        self.table.scrollToBottom()

    def _show_row(self, row: int, _col: int):
        rec = self._rows[row]
        QtWidgets.QMessageBox.information(self, f"MCP call: {rec.get('tool')}",
                                          json.dumps(rec, indent=2, default=str))

    def shutdown(self):
        self.stop()
