"""Scan map: a live 2D image (or 1D curve) of a scan's max amplitude or integral."""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtWidgets

from ..scan import LiveScan

DIM = {"z": 1, "y": 2, "x": 3}  # axis -> dimension of the (bias, z, y, x) arrays
QUANTITIES = [("amplitude", "Max amplitude |mV|"), ("charge", "Integral (charge) [mV ns]")]


def plane_axes(spec) -> tuple[str, ...]:
    """The scanned axes to draw: two for a map (x-y preferred), one for a line scan."""
    n = {"x": spec.nx, "y": spec.ny, "z": spec.nz}
    moving = [a for a in "xyz" if n[a] > 1]
    if len(moving) >= 2:
        return ("x", "y") if {"x", "y"} <= set(moving) else tuple(moving[:2])
    return tuple(moving) or ("x",)


def extract(live: LiveScan, quantity: str, channel: int, axes: tuple[str, ...],
            bias_index: int = 0, fixed: dict | None = None) -> np.ndarray:
    """Slice the live arrays: result indexed [h] or [h, v] in the order of ``axes``."""
    data = live.amplitude_mv[channel] if quantity == "amplitude" else live.charge_mv_ns[channel]
    idx: list = [bias_index, 0, 0, 0]
    for a, d in DIM.items():
        idx[d] = slice(None) if a in axes else (fixed or {}).get(a, 0)
    arr = data[tuple(idx)]
    # remaining dims are in (z, y, x) order; reorder to the requested axes order
    remaining = [a for a in ("z", "y", "x") if a in axes]
    arr = np.transpose(arr, [remaining.index(a) for a in axes])
    return np.abs(arr) if quantity == "amplitude" else arr


class ScanMap(QtWidgets.QWidget):
    move_requested = QtCore.Signal(dict)  # stage targets in um

    def __init__(self, parent=None):
        super().__init__(parent)
        self.live: LiveScan | None = None
        self._drawn = None
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        bar = QtWidgets.QHBoxLayout()
        self.quantity = QtWidgets.QComboBox()
        for key, label in QUANTITIES:
            self.quantity.addItem(label, key)
        self.channel = QtWidgets.QComboBox()
        self.bias_idx = QtWidgets.QComboBox()
        self.slice_lbl = QtWidgets.QLabel("")
        self.slice_idx = QtWidgets.QSpinBox()
        self.follow = QtWidgets.QCheckBox("Follow scan")
        self.follow.setChecked(True)
        self.follow.setToolTip("Show the bias and slice currently being measured")
        open_btn = QtWidgets.QPushButton("Open scan...")
        open_btn.clicked.connect(self._open)
        for w in (QtWidgets.QLabel("Show"), self.quantity, QtWidgets.QLabel("Channel"), self.channel,
                  QtWidgets.QLabel("Bias"), self.bias_idx, self.slice_lbl, self.slice_idx, self.follow):
            bar.addWidget(w)
        bar.addStretch(1)
        bar.addWidget(open_btn)
        lay.addLayout(bar)
        self.info = QtWidgets.QLabel("No scan yet. Double-click the map to move the stage there.")
        self.info.setStyleSheet("color: gray")
        lay.addWidget(self.info)

        self.plot = pg.PlotWidget()
        self.plot.setAspectLocked(False)
        self.image = pg.ImageItem(axisOrder="col-major")
        self.image.setColorMap(pg.colormap.get("viridis"))
        self.plot.addItem(self.image)
        self.colorbar = pg.ColorBarItem(colorMap=pg.colormap.get("viridis"), interactive=False, width=14)
        self.colorbar.setImageItem(self.image, insert_in=self.plot.getPlotItem())
        self.curve = self.plot.plot(pen=pg.mkPen("#1f77b4", width=1.5), symbol="o", symbolSize=5)
        self.marker = pg.ScatterPlotItem(size=12, pen=pg.mkPen("r", width=2), brush=None, symbol="s")
        self.plot.addItem(self.marker)
        self.plot.scene().sigMouseClicked.connect(self._clicked)
        lay.addWidget(self.plot, 1)

        for w in (self.quantity, self.channel, self.bias_idx):
            w.currentIndexChanged.connect(self._force)
        self.slice_idx.valueChanged.connect(self._force)

    # ----------------------------------------------------------------- data
    def set_scan(self, live: LiveScan | None):
        if live is self.live:
            return
        self.live = live
        self._drawn = None
        if live is None:
            return
        spec = live.spec
        for combo, items in ((self.channel, [str(c) for c in live.channels]),
                             (self.bias_idx, [f"{v:g} V" for v in (spec.bias_v or [])] or ["as set"])):
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(items)
            combo.blockSignals(False)
        axes = plane_axes(spec)
        third = [a for a in "zyx" if a not in axes and getattr(spec, f"n{a}") > 1]
        self._third = third[0] if third else None
        self.slice_lbl.setVisible(self._third is not None)
        self.slice_idx.setVisible(self._third is not None)
        if self._third:
            n = getattr(spec, f"n{self._third}")
            self.slice_lbl.setText(f"{self._third} index")
            self.slice_idx.blockSignals(True)
            self.slice_idx.setRange(0, n - 1)
            self.slice_idx.blockSignals(False)
        self.update_view()

    def _force(self, *_):
        self._drawn = None
        self.update_view()

    def _open(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Open scan", "", "HDF5 (*.h5)")
        if path:
            try:
                self.follow.setChecked(False)
                self.set_scan(LiveScan.from_file(path))
            except Exception as exc:
                QtWidgets.QMessageBox.warning(self, "ChatTCT", f"Cannot read {path}: {exc}")

    # ----------------------------------------------------------------- drawing
    def update_view(self):
        live = self.live
        if live is None:
            return
        if self.follow.isChecked() and live.last_index is not None:
            b, z, y, x = live.last_index
            for combo, i in ((self.bias_idx, b),):
                if combo.currentIndex() != i and i < combo.count():
                    combo.blockSignals(True)
                    combo.setCurrentIndex(i)
                    combo.blockSignals(False)
            if self._third:
                self.slice_idx.blockSignals(True)
                self.slice_idx.setValue({"z": z, "y": y, "x": x}[self._third])
                self.slice_idx.blockSignals(False)
        key = (live.points_done, self.quantity.currentIndex(), self.channel.currentIndex(),
               self.bias_idx.currentIndex(), self.slice_idx.value())
        if key == self._drawn:
            return
        self._drawn = key
        spec = live.spec
        axes = plane_axes(spec)
        fixed = {self._third: self.slice_idx.value()} if self._third else {}
        ch = live.channels[max(self.channel.currentIndex(), 0)]
        q = self.quantity.currentData()
        arr = extract(live, q, ch, axes, max(self.bias_idx.currentIndex(), 0), fixed)
        unit = "|mV|" if q == "amplitude" else "mV ns"
        self.info.setText(f"{live.path}   {live.points_done}/{spec.n_points} points   "
                          f"double-click to move the stage there")
        coords = [live.axes_um[a] for a in axes]
        self.plot.setLabel("bottom", f"{axes[0]} [um]")
        if len(axes) == 1:
            self.image.hide()
            self.colorbar.hide()
            self.curve.show()
            self.curve.setData(coords[0], np.nan_to_num(arr, nan=np.nan))
            self.plot.setLabel("left", unit)
        else:
            self.curve.hide()
            self.image.show()
            self.colorbar.show()
            h, v = coords
            img = arr
            if len(h) > 1 and h[1] < h[0]:
                img, h = img[::-1, :], h[::-1]
            if len(v) > 1 and v[1] < v[0]:
                img, v = img[:, ::-1], v[::-1]
            dh = (h[1] - h[0]) if len(h) > 1 else 1.0
            dv = (v[1] - v[0]) if len(v) > 1 else 1.0
            finite = img[np.isfinite(img)]
            lo, hi = (float(finite.min()), float(finite.max())) if finite.size else (0.0, 1.0)
            if hi <= lo:
                hi = lo + 1e-9
            self.image.setImage(np.nan_to_num(img, nan=lo), autoLevels=False, levels=(lo, hi))
            self.image.setRect(QtCore.QRectF(h[0] - dh / 2, v[0] - dv / 2, dh * len(h), dv * len(v)))
            self.colorbar.setLevels((lo, hi))
            self.plot.setLabel("left", f"{axes[1]} [um]")
            self.colorbar.axis.setLabel(unit)
        self._draw_marker(axes)

    def _draw_marker(self, axes):
        live = self.live
        if live.last_index is None or live.points_done >= live.spec.n_points:
            self.marker.setData([], [])
            return
        _, z, y, x = live.last_index
        pos = {"x": x, "y": y, "z": z}
        pts = [live.axes_um[a][pos[a]] for a in axes]
        if len(axes) == 1:
            arr = extract(live, self.quantity.currentData(), live.channels[0], axes)
            val = arr[pos[axes[0]]]
            pts.append(float(val) if np.isfinite(val) else 0.0)
        self.marker.setData([pts[0]], [pts[1]])

    # ----------------------------------------------------------------- click to move
    def _clicked(self, ev):
        if not ev.double() or self.live is None:
            return
        p = self.plot.getPlotItem().vb.mapSceneToView(ev.scenePos())
        spec = self.live.spec
        axes = plane_axes(spec)
        scan_xyz = {"x": spec.x0_um, "y": spec.y0_um, "z": spec.z0_um}
        if self._third:
            scan_xyz[self._third] = self.live.axes_um[self._third][self.slice_idx.value()]
        values = (p.x(), p.y())
        for a, val in zip(axes, values[: len(axes)]):
            grid = self.live.axes_um[a]
            scan_xyz[a] = float(grid[np.argmin(np.abs(grid - val))])  # snap to the nearest scan point
        sx, sy, sz = spec.to_stage(scan_xyz["x"], scan_xyz["y"], scan_xyz["z"])
        targets = {"x": sx, "y": sy}
        if spec.nz > 1 or "z" in axes:
            targets["z"] = sz
        self.move_requested.emit({k: round(v, 3) for k, v in targets.items()})
