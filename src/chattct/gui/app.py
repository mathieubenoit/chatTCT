"""Main window: instrument panels, live waveform, set-up routines and scans."""

from __future__ import annotations

import sys
import threading
import time

import numpy as np

from PySide6 import QtCore, QtGui, QtWidgets
import pyqtgraph as pg

from ..analysis import pulse_metrics
from ..digitizer import TRIGGER_MODES
from ..scan import ScanSpec, find_edge, find_signal, focus, run_scan
from ..setup import ConfirmationRequired, Setup
from .init_tab import InitTab, WorkingFolder
from .joystick import Jogger, SpringPad, speed_curve
from .log_pane import LogPane
from .mcp_tab import McpTab
from .scan_map import ScanMap

FREQS = [50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000, 200000]


def _spin(lo, hi, val, dec=1, step=1.0, suffix=""):
    s = QtWidgets.QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    s.setValue(val)
    if suffix:
        s.setSuffix(" " + suffix)
    s.setKeyboardTracking(False)
    return s


def _ispin(lo, hi, val):
    s = QtWidgets.QSpinBox()
    s.setRange(lo, hi)
    s.setValue(val)
    return s


class LiveAcquisition:
    """Background loop that keeps ``setup.last`` fresh while no job is running."""

    def __init__(self, setup: Setup):
        self.setup = setup
        self.averages = 20
        self.running = False
        self._thread: threading.Thread | None = None
        self.error: str | None = None

    def start(self):
        if self.running:
            return
        self.running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self.running = False

    def _loop(self):
        while self.running:
            if self.setup.jobs.current() is not None:
                time.sleep(0.2)
                continue
            try:
                self.setup.last = self.setup.digitizer.acquire(self.averages)
                self.error = None
            except Exception as exc:
                self.error = str(exc)
                time.sleep(0.5)


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, setup: Setup):
        super().__init__()
        self.setup = setup
        self.live = LiveAcquisition(setup)
        title = "ChatTCT" + (" (SIMULATION)" if setup.simulated else "")
        self.setWindowTitle(title)
        self.resize(1300, 820)

        self.setCentralWidget(self._build_tabs())
        self.inst_dock = QtWidgets.QDockWidget("Instruments")
        self.inst_dock.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        self.inst_dock.setWidget(self._build_instruments())
        self.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, self.inst_dock)
        self.init_tab.changed.connect(self._instruments_changed)

        self.log_pane = LogPane(setup)
        log_dock = QtWidgets.QDockWidget("Log")
        log_dock.setObjectName("log")
        log_dock.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetMovable
                             | QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        log_dock.setWidget(self.log_pane)
        self.addDockWidget(QtCore.Qt.DockWidgetArea.BottomDockWidgetArea, log_dock)
        self.resizeDocks([log_dock], [170], QtCore.Qt.Orientation.Vertical)
        self._last_refresh_error = None
        self._last_wf = None

        self.progress = QtWidgets.QProgressBar()
        self.progress.setMaximumWidth(260)
        self.job_label = QtWidgets.QLabel("idle")
        self.cancel_btn = QtWidgets.QPushButton("Cancel job")
        self.cancel_btn.clicked.connect(lambda: self.setup.jobs.cancel())
        sb = self.statusBar()
        sb.addPermanentWidget(self.job_label)
        sb.addPermanentWidget(self.progress)
        sb.addPermanentWidget(self.cancel_btn)

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(250)
        self._last_job_id = None
        self.refresh()

    # ---------------------------------------------------------------- instruments
    def _axes(self) -> list[str]:
        if self.setup.connected("stage"):
            return list(self.setup.stage.axes)
        sc = self.setup.cfg["stage"]
        return [a for a in "xyz" if isinstance(sc.get(a), dict) and sc[a].get("enabled", True) is not False]

    def _instruments_changed(self):
        if getattr(self, "jogger", None):
            self.jogger.stop_all()
        old = self.inst_dock.widget()
        self.inst_dock.setWidget(self._build_instruments())
        if old is not None:
            old.deleteLater()
        self.fe_axis.clear()
        self.fe_axis.addItems(self._axes())
        if self.setup.connected("digitizer"):
            self.trig_mode.blockSignals(True)
            self.trig_mode.setCurrentText(self.setup.digitizer.trigger.mode)
            self.trig_mode.blockSignals(False)
            t = self.setup.digitizer.trigger
            for wdg, setter, val in ((self.trig_src, "setCurrentText", t.source),
                                     (self.trig_level, "setValue", t.level_v),
                                     (self.trig_falling, "setChecked", t.negative_edge),
                                     (self.trig_delay, "setValue", int(t.delay_ns))):
                wdg.blockSignals(True)
                getattr(wdg, setter)(val)
                wdg.blockSignals(False)
        self.refresh()

    def _build_instruments(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)

        safe = QtWidgets.QPushButton("SAFE STATE")
        safe.setToolTip("Cancel jobs, stop stage, ramp bias to 0 V, laser off")
        safe.setStyleSheet("QPushButton{background:#b3261e;color:white;font-weight:bold;padding:8px}")
        safe.clicked.connect(lambda: self._do(lambda: self.setup.safe_state(source="gui")))
        lay.addWidget(safe)

        # laser
        g = QtWidgets.QGroupBox("Laser")
        f = QtWidgets.QFormLayout(g)
        self.freq = QtWidgets.QComboBox()
        self.freq.addItems([f"{x:g}" for x in FREQS])
        self.freq.setEditable(True)
        self.freq.setCurrentText(f"{self.setup.cfg['laser']['default_frequency_hz']:g}")
        f.addRow("Frequency [Hz]", self.freq)
        row = QtWidgets.QHBoxLayout()
        on = QtWidgets.QPushButton("On")
        on.clicked.connect(lambda: self._do(lambda: self.setup.laser_on(float(self.freq.currentText()), source="gui")))
        off = QtWidgets.QPushButton("Off")
        off.clicked.connect(lambda: self._do(lambda: self.setup.laser_off(source="gui")))
        row.addWidget(on)
        row.addWidget(off)
        f.addRow(row)
        self.dac = _spin(0, 3300, 1650, 0, 10, "mV")
        self.dac.valueChanged.connect(lambda v: self._do(lambda: self.setup.laser_dac(v, source="gui")))
        f.addRow("DAC", self.dac)
        self.laser_lbl = QtWidgets.QLabel()
        f.addRow(self.laser_lbl)
        lay.addWidget(g)

        # bias
        g = QtWidgets.QGroupBox("Bias")
        f = QtWidgets.QFormLayout(g)
        mx = float(self.setup.cfg["bias"]["max_abs_v"])
        self.bias_set = _spin(-mx, mx, 0, 1, 5, "V")
        f.addRow("Target", self.bias_set)
        row = QtWidgets.QHBoxLayout()
        apply_ = QtWidgets.QPushButton("Ramp to target")
        apply_.clicked.connect(self._apply_bias)
        boff = QtWidgets.QPushButton("Off")
        boff.clicked.connect(lambda: self._bg("bias off", lambda j: self.setup.bias_off(source="gui")))
        row.addWidget(apply_)
        row.addWidget(boff)
        f.addRow(row)
        self.bias_lbl = QtWidgets.QLabel()
        f.addRow(self.bias_lbl)
        lay.addWidget(g)

        # stage
        g = QtWidgets.QGroupBox("Stage [um]")
        glay = QtWidgets.QVBoxLayout(g)
        glay.addLayout(self._build_joystick())
        grid = QtWidgets.QGridLayout()
        glay.addLayout(grid)
        self.pos_lbl = {}
        self.goto = {}
        self.step = _spin(0.1, 10000, 10, 1, 1)
        grid.addWidget(QtWidgets.QLabel("Step"), 0, 0)
        grid.addWidget(self.step, 0, 1, 1, 3)
        axes = self._axes()
        for r, axis in enumerate(axes, start=1):
            grid.addWidget(QtWidgets.QLabel(axis.upper()), r, 0)
            lbl = QtWidgets.QLabel("-")
            lbl.setMinimumWidth(80)
            self.pos_lbl[axis] = lbl
            grid.addWidget(lbl, r, 1)
            for c, sgn in ((2, -1), (3, 1)):
                b = QtWidgets.QPushButton("-" if sgn < 0 else "+")
                b.setMaximumWidth(32)
                b.clicked.connect(lambda _=False, a=axis, s=sgn: self._move(relative=True,
                                                                           **{a: s * self.step.value()}))
                grid.addWidget(b, r, c)
            sp = _spin(-1e6, 1e6, 0, 1, 10)
            self.goto[axis] = sp
            grid.addWidget(sp, r, 4)
            gb = QtWidgets.QPushButton("Go")
            gb.clicked.connect(lambda _=False, a=axis: self._move(**{a: self.goto[a].value()}))
            grid.addWidget(gb, r, 5)
            hb = QtWidgets.QPushButton("Home")
            hb.clicked.connect(lambda _=False, a=axis: self._bg(f"home {a}", lambda j: self.setup.home(a, source="gui")))
            grid.addWidget(hb, r, 6)
        stop = QtWidgets.QPushButton("Stop")
        stop.clicked.connect(lambda: self._do(lambda: self.setup.stop_stage(source="gui")))
        grid.addWidget(stop, len(axes) + 1, 0, 1, 7)
        lay.addWidget(g)
        lay.addStretch(1)
        return w

    def _build_joystick(self) -> QtWidgets.QLayout:
        """Spring-return XY pad and Z lever: the further you push, the faster the stage moves."""
        row = QtWidgets.QHBoxLayout()
        self.pad = SpringPad(2)
        self.pad.setToolTip("Drag to move X/Y; speed grows with the distance from the center. Release to stop.")
        self.zlever = SpringPad(1)
        self.zlever.setToolTip("Drag up/down to move Z. Release to stop.")
        for pad in (self.pad, self.zlever):
            pad.released.connect(self._jog_tick)
        col = QtWidgets.QVBoxLayout()
        col.addWidget(self.pad, 1)
        cap = QtWidgets.QLabel("X / Y")
        cap.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        col.addWidget(cap)
        row.addLayout(col, 1)
        col = QtWidgets.QVBoxLayout()
        col.addWidget(self.zlever, 1, QtCore.Qt.AlignmentFlag.AlignHCenter)
        cap = QtWidgets.QLabel("Z")
        cap.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        col.addWidget(cap)
        row.addLayout(col)
        opts = QtWidgets.QFormLayout()
        self.jog_vmax = QtWidgets.QComboBox()
        for v in (10, 50, 200, 1000, 5000):
            self.jog_vmax.addItem(f"{v} um/s", v)
        self.jog_vmax.setCurrentIndex(2)
        self.jog_vmax.setToolTip("Speed at full deflection")
        opts.addRow("Max speed", self.jog_vmax)
        self.jog_flip = {}
        flips = QtWidgets.QHBoxLayout()
        for a in "xyz":
            cb = QtWidgets.QCheckBox(a)
            cb.setToolTip(f"Reverse the {a} direction (to match the camera or the bench)")
            self.jog_flip[a] = cb
            flips.addWidget(cb)
        opts.addRow("Flip", flips)
        row.addLayout(opts)
        if not hasattr(self, "jogger"):
            self.jogger = Jogger(self.setup)
            self.jog_timer = QtCore.QTimer(self)
            self.jog_timer.timeout.connect(self._jog_tick)
            self.jog_timer.start(100)
        return row

    def _jog_tick(self):
        if not self.setup.connected("stage"):
            return
        (dx, dy), (_, dz) = self.pad.value, self.zlever.value
        vmax = float(self.jog_vmax.currentData())
        vel = {}
        for a, d in (("x", dx), ("y", dy), ("z", dz)):
            v = vmax * speed_curve(d)
            vel[a] = -v if self.jog_flip[a].isChecked() else v
        if not self.jogger.active and not any(vel.values()):
            return
        try:
            self.jogger.update(vel)
        except Exception as exc:
            self.jogger.stop_all()
            self.statusBar().showMessage(f"jog: {exc}", 4000)

    # ---------------------------------------------------------------- tabs
    def _build_tabs(self) -> QtWidgets.QWidget:
        tabs = QtWidgets.QTabWidget()
        self.init_tab = InitTab(self.setup)
        tabs.addTab(self.init_tab, "Init")
        tabs.addTab(self._tab_waveform(), "Waveform")
        tabs.addTab(self._tab_routines(), "Set-up routines")
        tabs.addTab(self._tab_scan(), "Scan")
        self.mcp_tab = McpTab(self.setup)
        tabs.addTab(self.mcp_tab, "MCP")
        return tabs

    def _tab_waveform(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        row = QtWidgets.QHBoxLayout()
        self.live_btn = QtWidgets.QPushButton("Start live")
        self.live_btn.setCheckable(True)
        self.live_btn.toggled.connect(self._toggle_live)
        self.live_avg = _ispin(1, 10000, 20)
        self.live_avg.valueChanged.connect(lambda v: setattr(self.live, "averages", v))
        row.addWidget(self.live_btn)
        row.addWidget(QtWidgets.QLabel("Averages"))
        row.addWidget(self.live_avg)
        row.addWidget(QtWidgets.QLabel("Trigger"))
        self.trig_mode = QtWidgets.QComboBox()
        for mode, tip in TRIGGER_MODES.items():
            self.trig_mode.addItem(mode)
            self.trig_mode.setItemData(self.trig_mode.count() - 1, tip, QtCore.Qt.ItemDataRole.ToolTipRole)
        self.trig_mode.setToolTip("normal: wait for a trigger; auto: read out anyway after a short wait; "
                                  "software: never wait (baseline only)")
        self.trig_mode.setCurrentText(self.setup.cfg.get("digitizer", {}).get("trigger", {}).get("mode", "normal"))
        self.trig_mode.currentTextChanged.connect(self._set_trigger_mode)
        row.addWidget(self.trig_mode)
        row.addStretch(1)
        self.metrics_lbl = QtWidgets.QLabel()
        row.addWidget(self.metrics_lbl)
        lay.addLayout(row)
        lay.addLayout(self._trigger_row())
        self.wave_plot = pg.PlotWidget(labels={"bottom": "time [ns]", "left": "amplitude [mV]"})
        self.wave_plot.addLegend()
        self.wave_curves = {}  # created when a channel first shows up
        lay.addWidget(self.wave_plot)
        return w

    def _tab_routines(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(w)
        forms = QtWidgets.QVBoxLayout()

        g = QtWidgets.QGroupBox("Find signal (x-y raster)")
        f = QtWidgets.QFormLayout(g)
        self.fs = {k: _spin(-1e5, 1e5, v, 0, 50) for k, v in
                   (("x_min", -1000), ("x_max", 1000), ("y_min", -1000), ("y_max", 1000), ("step", 200))}
        for k, s in self.fs.items():
            f.addRow(k, s)
        b = QtWidgets.QPushButton("Run")
        b.clicked.connect(lambda: self._bg("find signal", lambda j: find_signal(
            self.setup, (self.fs["x_min"].value(), self.fs["x_max"].value()),
            (self.fs["y_min"].value(), self.fs["y_max"].value()), self.fs["step"].value(), 20, job=j)))
        f.addRow(b)
        forms.addWidget(g)

        g = QtWidgets.QGroupBox("Find edge")
        f = QtWidgets.QFormLayout(g)
        self.fe_axis = QtWidgets.QComboBox()
        self.fe_axis.addItems(self._axes())
        f.addRow("axis", self.fe_axis)
        self.fe = {k: _spin(-1e5, 1e5, v, 1, 1) for k, v in (("start", -100), ("stop", 100), ("step", 2))}
        for k, s in self.fe.items():
            f.addRow(k, s)
        b = QtWidgets.QPushButton("Run")
        b.clicked.connect(lambda: self._bg("find edge", lambda j: find_edge(
            self.setup, self.fe_axis.currentText(), self.fe["start"].value(), self.fe["stop"].value(),
            self.fe["step"].value(), 50, job=j)))
        f.addRow(b)
        forms.addWidget(g)

        g = QtWidgets.QGroupBox("Focus (edge along x at each z)")
        f = QtWidgets.QFormLayout(g)
        self.fc = {k: _spin(-1e5, 1e5, v, 1, 10) for k, v in
                   (("z_start", -500), ("z_stop", 500), ("z_step", 100),
                    ("edge_start", -50), ("edge_stop", 50), ("edge_step", 2))}
        for k, s in self.fc.items():
            f.addRow(k, s)
        b = QtWidgets.QPushButton("Run")
        b.clicked.connect(lambda: self._bg("focus", lambda j: focus(
            self.setup, self.fc["z_start"].value(), self.fc["z_stop"].value(), self.fc["z_step"].value(),
            "x", self.fc["edge_start"].value(), self.fc["edge_stop"].value(), self.fc["edge_step"].value(),
            50, job=j)))
        f.addRow(b)
        forms.addWidget(g)
        forms.addStretch(1)
        lay.addLayout(forms)

        right = QtWidgets.QVBoxLayout()
        self.routine_plot = pg.PlotWidget()
        self.routine_img = pg.ImageView()
        self.routine_img.hide()
        self.routine_text = QtWidgets.QPlainTextEdit()
        self.routine_text.setReadOnly(True)
        self.routine_text.setMaximumHeight(160)
        right.addWidget(self.routine_plot, 3)
        right.addWidget(self.routine_img, 3)
        right.addWidget(self.routine_text, 1)
        lay.addLayout(right, 1)
        return w

    def _tab_scan(self):
        w = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(w)
        g = QtWidgets.QGroupBox("Grid scan")
        f = QtWidgets.QFormLayout(g)
        self.sc = {}
        for k, v, isint in (("x0_um", 0, False), ("dx_um", 10, False), ("nx", 11, True),
                            ("y0_um", 0, False), ("dy_um", 10, False), ("ny", 1, True),
                            ("z0_um", 0, False), ("dz_um", 10, False), ("nz", 1, True),
                            ("averages", 100, True)):
            s = _ispin(1, 100000, v) if isint else _spin(-1e5, 1e5, v, 2, 1)
            self.sc[k] = s
            f.addRow(k, s)
        self.sc_bias = QtWidgets.QLineEdit()
        self.sc_bias.setPlaceholderText("e.g. -50, -100, -150 (empty = keep)")
        f.addRow("bias [V]", self.sc_bias)
        self.sc_sample = QtWidgets.QLineEdit()
        f.addRow("sample", self.sc_sample)
        self.sc_comment = QtWidgets.QLineEdit()
        self.sc_comment.setPlaceholderText("saved in the scan's metadata")
        f.addRow("comment", self.sc_comment)
        self.sc_folder = WorkingFolder(self.setup, compact=True)
        f.addRow("save in", self.sc_folder)
        self.sc_snake = QtWidgets.QCheckBox("snake ordering")
        self.sc_snake.setChecked(True)
        f.addRow(self.sc_snake)
        b = QtWidgets.QPushButton("Start scan")
        b.clicked.connect(self._start_scan)
        f.addRow(b)
        lay.addWidget(g)
        g.setMaximumWidth(300)
        self.scan_map = ScanMap()
        self.scan_map.move_requested.connect(self._map_move)
        self._live_seen = None
        lay.addWidget(self.scan_map, 1)
        return w

    # ---------------------------------------------------------------- actions
    def _error(self, exc: Exception):
        self.setup.log("error", level="error", persist=False, source="gui",
                       message=f"{type(exc).__name__}: {exc}")
        QtWidgets.QMessageBox.warning(self, "ChatTCT", f"{type(exc).__name__}: {exc}")

    def _do(self, fn):
        try:
            fn()
        except Exception as exc:
            self._error(exc)
        self.refresh()

    def _bg(self, name, fn):
        try:
            self.setup.jobs.start(name, fn)
        except Exception as exc:
            self._error(exc)

    def _move(self, relative=False, **targets):
        self._bg("move", lambda j: self.setup.move(source="gui", relative=relative, **targets))

    def _apply_bias(self):
        v = self.bias_set.value()
        confirm = False
        if abs(v) > self.setup.cfg["safety"]["confirm_above_v"]:
            ans = QtWidgets.QMessageBox.question(self, "Confirm high voltage",
                                                 f"Ramp the bias to {v:.1f} V?")
            if ans != QtWidgets.QMessageBox.StandardButton.Yes:
                return
            confirm = True
        self._bg("bias", lambda j: self.setup.set_bias(v, confirm=confirm, source="gui"))

    def _start_scan(self):
        try:
            bias = [float(x) for x in self.sc_bias.text().replace(";", ",").split(",") if x.strip()] or None
            spec = ScanSpec(**{k: s.value() for k, s in self.sc.items()}, bias_v=bias,
                            sample=self.sc_sample.text(), comment=self.sc_comment.text(), snake=self.sc_snake.isChecked())
        except Exception as exc:
            return self._error(exc)
        confirmed = False
        if bias and max(abs(b) for b in bias) > self.setup.cfg["safety"]["confirm_above_v"]:
            ans = QtWidgets.QMessageBox.question(self, "Confirm high voltage",
                                                 f"The scan goes up to {max(bias, key=abs)} V. Continue?")
            if ans != QtWidgets.QMessageBox.StandardButton.Yes:
                return
            confirmed = True
        self._bg("scan", lambda j: run_scan(self.setup, spec, job=j, confirmed=confirmed))

    def _map_move(self, targets: dict):
        targets = {a: v for a, v in targets.items() if a in self._axes()}
        if self.setup.jobs.current() is not None:
            return self.statusBar().showMessage("a job is running; cannot move the stage", 3000)
        self._move(**targets)

    def _trigger_row(self) -> QtWidgets.QLayout:
        """Trigger source/level/edge/delay, applied immediately, and the time-axis view."""
        tc = self.setup.cfg.get("digitizer", {}).get("trigger", {})
        row = QtWidgets.QHBoxLayout()
        self.trig_src = QtWidgets.QComboBox()
        self.trig_src.addItems(["ext", "ch1", "ch2", "ch3", "ch4"])
        self.trig_src.setCurrentText(tc.get("source", "ext"))
        self.trig_level = _spin(-0.5, 0.5, tc.get("level_v", -0.05), 3, 0.005, "V")
        self.trig_falling = QtWidgets.QCheckBox("falling")
        self.trig_falling.setChecked(tc.get("negative_edge", True))
        self.trig_delay = QtWidgets.QSpinBox()
        self.trig_delay.setRange(0, 1000)
        self.trig_delay.setSuffix(" ns")
        self.trig_delay.setValue(int(tc.get("delay_ns", 150)))
        self.trig_delay.setKeyboardTracking(False)
        self.trig_delay.setToolTip("Moves the pulse along the time axis (DRS4: where the 200 ns window sits)")
        self.trig_src.currentTextChanged.connect(lambda v: self._set_trigger(trigger_source=v))
        self.trig_level.valueChanged.connect(lambda v: self._set_trigger(level_v=v))
        self.trig_falling.toggled.connect(lambda v: self._set_trigger(negative_edge=v))
        self.trig_delay.valueChanged.connect(lambda v: self._set_trigger(delay_ns=v))
        for label, wdg in (("Trigger source", self.trig_src), ("level", self.trig_level),
                           (None, self.trig_falling), ("delay", self.trig_delay)):
            if label:
                row.addWidget(QtWidgets.QLabel(label))
            row.addWidget(wdg)
        row.addSpacing(20)
        row.addWidget(QtWidgets.QLabel("Time view"))
        self.view_win = QtWidgets.QComboBox()
        self.view_win.addItems(["full", "5 ns", "10 ns", "20 ns", "50 ns", "100 ns"])
        self.view_win.setCurrentText("20 ns")
        self.view_win.setToolTip("Zoom the time axis around the pulse; the metrics use the same window. "
                                 "Mouse wheel / drag on the plot also zooms; 'full' resets.")
        self.view_win.currentTextChanged.connect(lambda _v: self._apply_view(force=True))
        row.addWidget(self.view_win)
        row.addStretch(1)
        return row

    def _set_trigger(self, **kw):
        if not self.setup.connected("digitizer"):
            trig = self.setup.cfg.setdefault("digitizer", {}).setdefault("trigger", {})
            trig.update({{"trigger_source": "source"}.get(k, k): v for k, v in kw.items()})
            return
        try:
            self.setup.set_trigger(source="gui", **kw)
        except Exception as exc:
            self._error(exc)

    def _view_window(self, wf):
        """(t0, t1) of the zoomed view around the pulse, or None for the full record."""
        text = self.view_win.currentText()
        if text == "full" or wf is None:
            return None
        width = float(text.split()[0])
        ch = min(wf.waves_mv)
        m = pulse_metrics(wf.time_ns, wf.waves_mv[ch])
        # follow a clear pulse; with only noise keep the previous center so the view doesn't jump
        if m.snr > 5 or getattr(self, "_view_center", None) is None:
            self._view_center = m.peak_time_ns
        t_first, t_last = float(wf.time_ns[0]), float(wf.time_ns[-1])
        t0 = max(t_first, min(self._view_center - 0.3 * width, t_last - width))
        return t0, t0 + width

    def _apply_view(self, force: bool = False):
        win = self._view_window(self.setup.last)
        vb = self.wave_plot.getViewBox()
        if win is None:
            if force:
                vb.enableAutoRange(x=True, y=True)
            return
        vb.setXRange(*win, padding=0)
        vb.enableAutoRange(y=True)
        vb.setAutoVisible(y=True)

    def _set_trigger_mode(self, mode: str):
        if not self.setup.connected("digitizer"):
            self.setup.cfg.setdefault("digitizer", {}).setdefault("trigger", {})["mode"] = mode
            return
        try:
            self.setup.set_trigger_mode(mode, source="gui")
        except Exception as exc:
            self._error(exc)

    def _toggle_live(self, on: bool):
        self.live_btn.setText("Stop live" if on else "Start live")
        self.live.averages = self.live_avg.value()
        self.live.start() if on else self.live.stop()

    # ---------------------------------------------------------------- refresh
    def _instrument_labels(self):
        """Update the instrument read-outs; each instrument separately, so one failure doesn't hide the rest."""
        s = self.setup
        problems = []
        if s.connected("stage"):
            try:
                pos = s.stage.position()
                for a, lbl in self.pos_lbl.items():
                    lbl.setText(f"{pos[a]:10.1f}" if a in pos else "-")
            except Exception as exc:
                problems.append(f"stage: {exc}")
        else:
            for lbl in self.pos_lbl.values():
                lbl.setText("not connected")
        if s.connected("bias"):
            try:
                r = s.bias.measure()
                self.bias_lbl.setText(f"{r.voltage_v:.1f} V   {r.current_a:.3e} A   "
                                      f"{'ON' if r.output_on else 'off'}"
                                      f"{'  COMPLIANCE' if r.in_compliance else ''}")
            except Exception as exc:
                problems.append(f"bias: {exc}")
        else:
            self.bias_lbl.setText("not connected")
        if s.connected("laser"):
            try:
                st = s.laser.status()
                self.laser_lbl.setText(f"{'PULSING' if st['enabled'] else 'off'}"
                                       + (f" at {st['frequency_hz']:g} Hz" if st["frequency_hz"] else ""))
            except Exception as exc:
                problems.append(f"laser: {exc}")
        else:
            self.laser_lbl.setText("not connected")
        msg = "; ".join(problems) or None
        if msg:
            self.statusBar().showMessage(msg, 3000)
            if msg != self._last_refresh_error:  # log each new problem once, not every refresh
                s.log("refresh_error", level="warning", persist=False, message=msg)
        self._last_refresh_error = msg

    def refresh(self):
        s = self.setup
        self._instrument_labels()

        wf = s.last
        if wf is not None:
            colors = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd"]
            for ch, wave in sorted(wf.waves_mv.items()):
                if ch not in self.wave_curves:
                    self.wave_curves[ch] = self.wave_plot.plot(
                        pen=pg.mkPen(colors[(ch - 1) % 4], width=1.5), name=f"ch{ch}")
                self.wave_curves[ch].setData(wf.time_ns, wave)
            if wf is not self._last_wf:
                self._last_wf = wf
                self._apply_view()
            win = self._view_window(wf)
            m = pulse_metrics(wf.time_ns, wf.waves_mv[min(wf.waves_mv)], window_ns=win)
            rise = f"{m.rise_time_ns:.2f} ns" if m.rise_time_ns else "-"
            forced = f"   ({wf.forced}/{wf.n_averaged} forced)" if wf.forced else ""
            self.metrics_lbl.setText(f"amp {m.amplitude_mv:.1f} mV   charge {m.charge_mv_ns:.1f} mV ns   "
                                     f"rise {rise}   SNR {m.snr:.0f}{forced}")
        if s.live_scan is not self._live_seen:  # a new scan started: show it
            self._live_seen = s.live_scan
            self.scan_map.follow.setChecked(True)
            self.scan_map.set_scan(s.live_scan)
        self.scan_map.update_view()
        if self.live.error:
            self.statusBar().showMessage(f"live: {self.live.error}", 2000)
        self.log_pane.poll()
        self.mcp_tab.refresh()
        self.sc_folder.refresh()
        self.init_tab.folder.refresh()

        job = s.jobs.current()
        if job:
            self.job_label.setText(f"{job.name}: {job.message}")
            self.progress.setValue(int(job.progress * 100))
            self._last_job_id = job.id
        elif self._last_job_id is not None:
            done = s.jobs.get(self._last_job_id)
            self._last_job_id = None
            self.progress.setValue(100 if done.state == "done" else 0)
            self.job_label.setText(f"{done.name}: {done.state}")
            if done.state == "failed":
                self._error(RuntimeError(done.error))
            elif done.state == "done":
                self._show_result(done.name, done.result)

    def _show_result(self, name, res):
        if not isinstance(res, dict):
            return
        text = {k: v for k, v in res.items() if k not in ("scan", "map", "rows", "x_um", "y_um")}
        self.routine_text.setPlainText("\n".join(f"{k}: {v}" for k, v in text.items()))
        if name == "find edge" and "scan" in res:
            self.routine_img.hide()
            self.routine_plot.show()
            self.routine_plot.clear()
            sc = res["scan"]
            self.routine_plot.plot(sc["position_um"], sc["value"], symbol="o")
            if res.get("found"):
                self.routine_plot.addLine(x=res["edge_um"], pen="r")
        elif name == "focus" and "rows" in res:
            self.routine_img.hide()
            self.routine_plot.show()
            self.routine_plot.clear()
            rows = [r for r in res["rows"] if r["width_10_90_um"] is not None]
            self.routine_plot.plot([r["z_um"] for r in rows], [r["width_10_90_um"] for r in rows], symbol="o")
            if res.get("found"):
                self.routine_plot.addLine(x=res["focus_z_um"], pen="r")
        elif name == "find signal" and "map" in res:
            self.routine_plot.hide()
            self.routine_img.show()
            self.routine_img.setImage(np.array(res["map"]).T)


def main(setup: Setup) -> int:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    pg.setConfigOptions(antialias=True, background="w", foreground="k")
    win = MainWindow(setup)
    win.show()
    try:
        return app.exec()
    finally:
        win.live.stop()
        win.log_pane.close_handler()
        win.mcp_tab.shutdown()
        setup.close()
