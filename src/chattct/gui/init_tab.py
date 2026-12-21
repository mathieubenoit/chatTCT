"""Init tab: pick the instruments, find them on the buses, connect them, save the config."""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from ..bias import AMMETERS, BACKENDS as BIAS_BACKENDS
from ..config import load_config, save_config
from ..digitizer import BACKENDS as DIGITIZER_BACKENDS
from ..setup import INSTRUMENTS, Setup

DEFAULT_CONFIG = "~/.config/chattct/setup.toml"


# ------------------------------------------------------------------ small field helpers
class Field:
    """A widget bound to a config key (dotted for sub-tables, e.g. ``trigger.level_v``)."""

    def __init__(self, key: str, widget: QtWidgets.QWidget, scale: float = 1.0, default=None):
        self.key, self.widget, self.scale, self.default = key, widget, scale, default

    def get(self):
        w = self.widget
        if isinstance(w, QtWidgets.QComboBox):
            return w.currentData() if w.currentData() is not None else w.currentText().strip()
        if isinstance(w, QtWidgets.QDoubleSpinBox):
            return w.value() / self.scale
        if isinstance(w, QtWidgets.QSpinBox):
            return w.value()
        if isinstance(w, QtWidgets.QCheckBox):
            return w.isChecked()
        if isinstance(w, QtWidgets.QLineEdit):
            return w.text().strip()
        if isinstance(w, ChannelBoxes):
            return w.channels()
        raise TypeError(type(w))

    def set(self, value):
        if value is None:
            return
        w = self.widget
        if isinstance(w, QtWidgets.QComboBox):
            i = w.findData(value)
            if i < 0:
                i = w.findText(str(value))
            if i >= 0:
                w.setCurrentIndex(i)
            elif w.isEditable():
                w.setEditText(str(value))
        elif isinstance(w, QtWidgets.QDoubleSpinBox):
            w.setValue(float(value) * self.scale)
        elif isinstance(w, QtWidgets.QSpinBox):
            w.setValue(int(value))
        elif isinstance(w, QtWidgets.QCheckBox):
            w.setChecked(bool(value))
        elif isinstance(w, QtWidgets.QLineEdit):
            w.setText(str(value))
        elif isinstance(w, ChannelBoxes):
            w.set_channels(value)


class ChannelBoxes(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.boxes = {}
        for ch in (1, 2, 3, 4):
            b = QtWidgets.QCheckBox(f"ch{ch}")
            self.boxes[ch] = b
            lay.addWidget(b)
        lay.addStretch(1)

    def channels(self) -> list[int]:
        return [c for c, b in self.boxes.items() if b.isChecked()] or [1]

    def set_channels(self, chans):
        for c, b in self.boxes.items():
            b.setChecked(c in chans)


def _combo(items, editable=False):
    c = QtWidgets.QComboBox()
    for item in items:
        if isinstance(item, tuple):
            c.addItem(item[1], item[0])
        else:
            c.addItem(str(item), item)
    c.setEditable(editable)
    return c


def _dspin(lo, hi, dec=2, step=1.0, suffix=""):
    s = QtWidgets.QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    if suffix:
        s.setSuffix(" " + suffix)
    return s


def _set(d: dict, dotted: str, value) -> None:
    *parents, last = dotted.split(".")
    for p in parents:
        d = d.setdefault(p, {})
    d[last] = value


def _get(d: dict, dotted: str):
    for p in dotted.split("."):
        if not isinstance(d, dict) or p not in d:
            return None
        d = d[p]
    return d


class WorkingFolder(QtWidgets.QWidget):
    """Shows the working folder (scans, metadata, action log) with a button to change it."""

    def __init__(self, setup: Setup, compact: bool = False):
        super().__init__()
        self.setup = setup
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        if not compact:
            lay.addWidget(QtWidgets.QLabel("Working folder"))
        self.edit = QtWidgets.QLineEdit()
        self.edit.setToolTip("Scans (.h5), their metadata (.json) and the action log are saved here")
        self.edit.editingFinished.connect(lambda: self.apply(self.edit.text()))
        browse = QtWidgets.QPushButton("Change..." if compact else "Browse...")
        browse.clicked.connect(self.browse)
        lay.addWidget(self.edit, 1)
        lay.addWidget(browse)
        self.refresh()

    def refresh(self):
        if not self.edit.hasFocus():
            self.edit.setText(str(self.setup.data_dir))

    def browse(self):
        path = QtWidgets.QFileDialog.getExistingDirectory(self, "Working folder", str(self.setup.data_dir))
        if path:
            self.apply(path)

    def apply(self, path: str):
        path = path.strip()
        if not path or Path(path).expanduser() == self.setup.data_dir:
            return self.refresh()
        try:
            self.setup.set_data_dir(path, source="gui")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "ChatTCT", str(exc))
        self.refresh()


# ------------------------------------------------------------------ one box per instrument
class InstrumentBox(QtWidgets.QGroupBox):
    def __init__(self, name: str, title: str, tab: "InitTab"):
        super().__init__(title)
        self.name, self.tab = name, tab
        self.fields: list[Field] = []
        outer = QtWidgets.QVBoxLayout(self)
        self.form = QtWidgets.QFormLayout()
        outer.addLayout(self.form)
        self.extra = QtWidgets.QVBoxLayout()
        outer.addLayout(self.extra)
        row = QtWidgets.QHBoxLayout()
        self.state = QtWidgets.QLabel()
        self.state.setWordWrap(True)
        self.state.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        connect = QtWidgets.QPushButton("Connect")
        connect.clicked.connect(lambda: tab.connect(self.name))
        disconnect = QtWidgets.QPushButton("Disconnect")
        disconnect.clicked.connect(lambda: tab.disconnect(self.name))
        row.addWidget(self.state, 1)
        row.addWidget(connect)
        row.addWidget(disconnect)
        outer.addLayout(row)

    def add(self, key, label, widget, scale=1.0, tip="", default=None):
        """``default``: shown when the config doesn't set this key (the driver's own default)."""
        if tip:
            widget.setToolTip(tip)
        self.fields.append(Field(key, widget, scale, default))
        self.form.addRow(label, widget)
        return widget

    def field(self, key: str) -> QtWidgets.QWidget:
        return next(f.widget for f in self.fields if f.key == key)

    def load(self, cfg: dict):
        for f in self.fields:
            v = _get(cfg, f.key)
            f.set(f.default if v is None else v)

    def values(self, base: dict) -> dict:
        out = copy.deepcopy(base)
        for f in self.fields:
            _set(out, f.key, f.get())
        return out

    def show_state(self, conn: dict):
        if conn["connected"]:
            self.state.setText(f'<span style="color:#1b7f3b">&#9679;</span> connected ({conn["backend"]})')
        elif conn["error"]:
            self.state.setText(f'<span style="color:#b3261e">&#9679;</span> {conn["error"]}')
        else:
            self.state.setText('<span style="color:gray">&#9679;</span> not connected')


class StageBox(InstrumentBox):
    """Stage: a common backend plus one row per axis."""

    COLS = ("on", "backend", "address", "scale", "invert", "min_um", "max_um", "speed_mm_s")

    def __init__(self, tab):
        super().__init__("stage", "Stage", tab)
        self.add("backend", "Controllers", _combo([("usmc", "Standa 8SMC1-USBhF (uSMC)"),
                                                   ("ximc", "Standa 8SMC4/5 (XIMC)"),
                                                   ("sim", "Simulator")]))
        grid = QtWidgets.QGridLayout()
        heads = ["Axis", "On", "Backend", "Serial (uSMC) or URI (XIMC)", "units/mm or um/step",
                 "Invert", "Min [um]", "Max [um]", "Speed [mm/s]"]
        for c, h in enumerate(heads):
            lbl = QtWidgets.QLabel(h)
            lbl.setStyleSheet("color: gray")
            grid.addWidget(lbl, 0, c)
        self.rows: dict[str, dict] = {}
        for r, axis in enumerate("xyz", start=1):
            w = {"on": QtWidgets.QCheckBox(),
                 "backend": _combo([(None, "same"), ("usmc", "uSMC"), ("ximc", "XIMC"), ("sim", "sim")]),
                 "address": _combo([""], editable=True),
                 "scale": _dspin(0.001, 1e6, 3, 1),
                 "invert": QtWidgets.QCheckBox(),
                 "min_um": _dspin(-1e6, 1e6, 1, 100),
                 "max_um": _dspin(-1e6, 1e6, 1, 100),
                 "speed_mm_s": _dspin(0.001, 100, 3, 0.1)}
            w["address"].setMinimumWidth(190)
            grid.addWidget(QtWidgets.QLabel(axis.upper()), r, 0)
            for c, k in enumerate(self.COLS, start=1):
                grid.addWidget(w[k], r, c)
            self.rows[axis] = w
        self.extra.addLayout(grid)

    def _axis_backend(self, axis: str) -> str:
        b = self.rows[axis]["backend"].currentData()
        return b or self.fields[0].get()

    def load(self, cfg):
        super().load(cfg)
        for axis, w in self.rows.items():
            a = cfg.get(axis) or {}
            w["on"].setChecked(bool(cfg.get(axis)) and a.get("enabled", True) is not False)
            Field("", w["backend"]).set(a.get("backend"))
            if not a.get("backend"):
                w["backend"].setCurrentIndex(0)
            be = a.get("backend") or cfg.get("backend")
            Field("", w["address"]).set(a.get("uri") if be == "ximc" else a.get("serial", ""))
            w["scale"].setValue(a.get("um_per_step", 2.5) if be == "ximc" else a.get("units_per_mm", 3200.0))
            w["invert"].setChecked(bool(a.get("invert", False)))
            for k in ("min_um", "max_um", "speed_mm_s"):
                if k in a:
                    w[k].setValue(a[k])

    def values(self, base):
        out = super().values(base)
        for axis, w in self.rows.items():
            a = dict(out.get(axis) or {})
            a["enabled"] = w["on"].isChecked()
            b = w["backend"].currentData()
            if b:
                a["backend"] = b
            else:
                a.pop("backend", None)
            be = self._axis_backend(axis)
            addr = w["address"].currentText().strip()
            if be == "ximc":
                a["uri"] = addr
                a["um_per_step"] = w["scale"].value()
            elif be == "usmc":
                a["serial"] = addr
                a["units_per_mm"] = w["scale"].value()
            a["invert"] = w["invert"].isChecked()
            for k in ("min_um", "max_um", "speed_mm_s"):
                a[k] = w[k].value()
            out[axis] = a
        return out

    def offer(self, found: dict):
        for axis, w in self.rows.items():
            be = self._axis_backend(axis)
            items = found.get(be)
            if not isinstance(items, list):
                continue
            cur = w["address"].currentText()
            w["address"].clear()
            w["address"].addItem("")
            for it in items:
                w["address"].addItem(str(it["uri"]) if isinstance(it, dict) and "uri" in it else str(it))
            w["address"].setEditText(cur)


class InitTab(QtWidgets.QWidget):
    """Select, find and connect the instruments; load and save the configuration file."""

    changed = QtCore.Signal()  # an instrument was connected or disconnected

    def __init__(self, setup: Setup):
        super().__init__()
        self.setup = setup
        self._found: dict | None = None
        self._searching = False
        outer = QtWidgets.QVBoxLayout(self)

        bar = QtWidgets.QHBoxLayout()
        self.find_btn = QtWidgets.QPushButton("Find devices")
        self.find_btn.setToolTip("Look for the laser, stage controllers, VISA instruments and DRS4 boards")
        self.find_btn.clicked.connect(self.find_devices)
        all_btn = QtWidgets.QPushButton("Connect all")
        all_btn.clicked.connect(self.connect_all)
        load_btn = QtWidgets.QPushButton("Load config...")
        load_btn.clicked.connect(self.load_file)
        save_btn = QtWidgets.QPushButton("Save config...")
        save_btn.clicked.connect(self.save_file)
        self.path_lbl = QtWidgets.QLabel()
        self.path_lbl.setStyleSheet("color: gray")
        for b in (self.find_btn, all_btn, load_btn, save_btn):
            bar.addWidget(b)
        bar.addWidget(self.path_lbl, 1)
        outer.addLayout(bar)
        self.folder = WorkingFolder(setup)
        outer.addWidget(self.folder)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        body = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(body)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        self.boxes: dict[str, InstrumentBox] = {}
        lb = InstrumentBox("laser", "Laser", self)
        lb.add("backend", "Device", _combo([("hid", "Particulars laser (USB HID c251:2201)"), ("sim", "Simulator")]))
        lb.add("serial", "Serial", _combo([""], editable=True), tip="empty = the first laser found")
        lb.add("temp_sensor", "Temperature sensor", _combo(["LM35", "MCP9700"]))
        lb.add("default_frequency_hz", "Default rate", _dspin(43, 500000, 0, 100, "Hz"))
        self.boxes["laser"] = lb

        bb = InstrumentBox("bias", "Bias supply", self)
        bb.add("backend", "Device", _combo(list(BIAS_BACKENDS.items())))
        self.visa_combos = [bb.add("resource", "VISA address", _combo([""], editable=True),
                                   tip="e.g. GPIB0::24::INSTR, TCPIP0::192.168.1.20::inst0::INSTR "
                                       "or ASRL/dev/ttyUSB0::INSTR")]
        bb.add("channel", "SMU channel", _combo(["a", "b"]), default="a", tip="Keithley 2600 only")
        bb.add("visa_library", "VISA library", QtWidgets.QLineEdit(),
               tip="empty = default; '@py' for pyvisa-py")
        bb.add("max_abs_v", "Hard limit |V|", _dspin(1, 1100, 1, 10, "V"))
        bb.add("compliance_a", "Compliance", _dspin(0.001, 100000, 3, 10, "uA"), scale=1e6)
        bb.add("ramp_step_v", "Ramp step", _dspin(0.1, 100, 1, 1, "V"))
        bb.add("ramp_delay_s", "Ramp delay", _dspin(0, 10, 2, 0.05, "s"), default=0.25)
        bb.add("ammeter.backend", "Separate ammeter",
               _combo([("none", "none (the supply measures the current)")] + list(AMMETERS.items())),
               default="none", tip="An electrometer/picoammeter in series with the sensor")
        self.visa_combos.append(bb.add("ammeter.resource", "Ammeter address", _combo([""], editable=True)))
        self.boxes["bias"] = bb

        db = InstrumentBox("digitizer", "Digitizer", self)
        db.add("backend", "Device", _combo(list(DIGITIZER_BACKENDS.items())))
        self.visa_combos.append(db.add("resource", "Scope address", _combo([""], editable=True),
                                       tip="Tektronix only, e.g. TCPIP0::192.168.1.30::inst0::INSTR"))
        db.add("channels", "Channels", ChannelBoxes())
        db.add("frequency_ghz", "Sampling", _dspin(0.7, 5.12, 2, 0.1, "GS/s"), default=5.0)
        db.add("range_center_v", "Range center", _dspin(-0.5, 0.5, 2, 0.05, "V"), default=0.0)
        db.add("configure_trigger", "Set scope trigger", QtWidgets.QCheckBox(), default=False,
               tip="Tektronix: apply the trigger below at connect (otherwise keep the scope's own)")
        db.add("trigger.source", "Trigger source", _combo(["ext", "ch1", "ch2", "ch3", "ch4"]), default="ext")
        db.add("trigger.level_v", "Trigger level", _dspin(-0.5, 0.5, 3, 0.01, "V"), default=-0.05)
        db.add("trigger.negative_edge", "Falling edge", QtWidgets.QCheckBox(), default=True)
        delay = QtWidgets.QSpinBox()
        delay.setRange(0, 1000)
        delay.setSuffix(" ns")
        db.add("trigger.delay_ns", "Trigger delay", delay, default=150)
        db.add("trigger.mode", "Trigger mode", _combo(["normal", "auto", "software"]), default="normal",
               tip="normal: wait for a trigger; auto: read out anyway after the auto wait; "
                   "software: never wait (baseline only, useful with no signal yet)")
        auto = QtWidgets.QSpinBox()
        auto.setRange(1, 10000)
        auto.setSuffix(" ms")
        db.add("trigger.auto_ms", "Auto wait", auto, default=100)
        self.boxes["digitizer"] = db

        self.boxes["stage"] = StageBox(self)

        grid.addWidget(lb, 0, 0)
        grid.addWidget(bb, 0, 1)
        grid.addWidget(self.boxes["stage"], 1, 0, 1, 2)
        grid.addWidget(db, 2, 0)
        self.found_text = QtWidgets.QPlainTextEdit()
        self.found_text.setReadOnly(True)
        self.found_text.setPlaceholderText("Press 'Find devices' to list what is plugged in.")
        fbox = QtWidgets.QGroupBox("Devices found")
        QtWidgets.QVBoxLayout(fbox).addWidget(self.found_text)
        grid.addWidget(fbox, 2, 1)
        grid.setRowStretch(3, 1)

        self.load_from_setup()
        self._timer = QtCore.QTimer(self)
        self._timer.timeout.connect(self._poll_search)
        self._timer.start(300)

    # ------------------------------------------------------------- config <-> widgets
    def load_from_setup(self):
        for name, box in self.boxes.items():
            box.load(self.setup.cfg[name])
        self.path_lbl.setText(f"config: {self.setup.config_path or '(none: defaults)'}")
        self.refresh_states()

    def refresh_states(self):
        conns = self.setup.connections()
        for name, box in self.boxes.items():
            box.show_state(conns[name])

    def section(self, name: str) -> dict:
        return self.boxes[name].values(self.setup.cfg[name])

    # ------------------------------------------------------------- actions
    def _warn(self, text: str):
        QtWidgets.QMessageBox.warning(self, "ChatTCT", text)

    def connect(self, name: str, quiet: bool = False) -> bool:
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        try:
            self.setup.connect(name, self.section(name), source="gui")
            ok = True
        except Exception as exc:
            ok = False
            if not quiet:
                self._warn(f"Could not connect the {name}:\n{type(exc).__name__}: {exc}")
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.refresh_states()
        self.changed.emit()
        return ok

    def disconnect(self, name: str):
        if self.setup.jobs.current() is not None:
            return self._warn("A job is running; cancel it first.")
        self.setup.disconnect(name, source="gui")
        self.refresh_states()
        self.changed.emit()

    def connect_all(self):
        failed = [n for n in INSTRUMENTS if not self.connect(n, quiet=True)]
        if failed:
            self._warn("Not connected: " + ", ".join(
                f"{n} ({self.setup.connection_errors.get(n, '?')})" for n in failed))

    def find_devices(self):
        if self._searching:
            return
        self._searching = True
        self.find_btn.setEnabled(False)
        self.find_btn.setText("Searching...")
        self.setup.log("find_devices", source="gui")

        def work():
            try:
                self._found = self.setup.find_devices()
            except Exception as exc:
                self._found = {"error": str(exc)}
            self._searching = False

        threading.Thread(target=work, daemon=True).start()

    def _poll_search(self):
        if self._found is None or self._searching:
            return
        found, self._found = self._found, None
        self.find_btn.setEnabled(True)
        self.find_btn.setText("Find devices")
        self.found_text.setPlainText(json.dumps(found, indent=2, default=str))
        self.setup.log("devices_found", persist=False,
                       summary={k: (len(v) if isinstance(v, list) else "n/a") for k, v in found.items()})
        lasers = found.get("laser")
        if isinstance(lasers, list):
            self._fill(self.boxes["laser"].field("serial"), [d["serial"] for d in lasers])
        visa = found.get("visa")
        if isinstance(visa, list):
            for combo in self.visa_combos:
                self._fill(combo, visa, keep_empty=True)
        self.boxes["stage"].offer(found)

    @staticmethod
    def _fill(combo: QtWidgets.QComboBox, items, keep_empty: bool = False):
        cur = combo.currentText()
        combo.clear()
        combo.addItem("")
        for it in items:
            combo.addItem(str(it))
        combo.setEditText(cur if cur or keep_empty else (str(items[0]) if items else ""))

    def load_file(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Load configuration",
                                                        str(Path(DEFAULT_CONFIG).expanduser().parent),
                                                        "TOML (*.toml)")
        if not path:
            return
        try:
            cfg = load_config(path)
        except Exception as exc:
            return self._warn(str(exc))
        for name in INSTRUMENTS:
            self.setup.cfg[name] = cfg[name]
        for key in ("safety", "setup", "sim"):
            self.setup.cfg[key] = cfg[key]
        self.setup.config_path = path
        self.setup.log("config_loaded", path=path, source="gui")
        self.load_from_setup()

    def save_file(self):
        start = self.setup.config_path or str(Path(DEFAULT_CONFIG).expanduser())
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save configuration", start, "TOML (*.toml)")
        if not path:
            return
        cfg = copy.deepcopy(self.setup.cfg)
        for name in INSTRUMENTS:
            cfg[name] = self.section(name)
        cfg["setup"]["simulate"] = False  # per-instrument backends say what is simulated
        try:
            save_config(cfg, path)
        except Exception as exc:
            return self._warn(str(exc))
        self.setup.config_path = path
        self.setup.log("config_saved", path=path, source="gui")
        self.path_lbl.setText(f"config: {path}")
