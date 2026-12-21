"""Joystick-style stage control: a spring-return XY pad, a Z lever and the jog logic."""

from __future__ import annotations

import math
import time

from PySide6 import QtCore, QtGui, QtWidgets

DEADZONE = 0.06
LEAD_S = 0.3  # commanded target runs this far ahead of the virtual position


def speed_curve(d: float) -> float:
    """Map a deflection in -1..1 to a fraction of the maximum speed (fine control near center)."""
    a = abs(d)
    if a < DEADZONE:
        return 0.0
    f = (a - DEADZONE) / (1 - DEADZONE)
    return math.copysign(f * f, d)


class SpringPad(QtWidgets.QWidget):
    """A knob that follows the mouse while pressed and springs back to the center.

    ``dims=2`` is the XY pad (deflection x right, y up); ``dims=1`` is a vertical lever (y up).
    """

    released = QtCore.Signal()

    def __init__(self, dims: int = 2, parent=None):
        super().__init__(parent)
        self.dims = dims
        self.value = (0.0, 0.0)
        self._held = False
        if dims == 2:
            self.setMinimumSize(150, 150)
        else:
            self.setMinimumSize(44, 150)
            self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Expanding)
        self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)

    def sizeHint(self):
        return QtCore.QSize(170, 170) if self.dims == 2 else QtCore.QSize(48, 170)

    # geometry ------------------------------------------------------------------
    def _area(self) -> QtCore.QRectF:
        r = QtCore.QRectF(self.rect()).adjusted(4, 4, -4, -4)
        if self.dims == 2:
            side = min(r.width(), r.height())
            return QtCore.QRectF(r.center().x() - side / 2, r.center().y() - side / 2, side, side)
        return r

    def _knob_r(self) -> float:
        a = self._area()
        return (min(a.width(), a.height()) * 0.16) if self.dims == 2 else a.width() * 0.42

    def _set_from(self, pos: QtCore.QPointF):
        a, k = self._area(), self._knob_r()
        c = a.center()
        if self.dims == 2:
            rad = a.width() / 2 - k
            dx, dy = (pos.x() - c.x()) / rad, -(pos.y() - c.y()) / rad
            n = math.hypot(dx, dy)
            if n > 1:
                dx, dy = dx / n, dy / n
            self.value = (dx, dy)
        else:
            half = a.height() / 2 - k
            dy = max(-1.0, min(1.0, -(pos.y() - c.y()) / half))
            self.value = (0.0, dy)
        self.update()

    # events ----------------------------------------------------------------------
    def mousePressEvent(self, ev):
        self._held = True
        self.setCursor(QtCore.Qt.CursorShape.ClosedHandCursor)
        self._set_from(ev.position())

    def mouseMoveEvent(self, ev):
        if self._held:
            self._set_from(ev.position())

    def mouseReleaseEvent(self, ev):
        self._held = False
        self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
        self.value = (0.0, 0.0)
        self.update()
        self.released.emit()

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        a, k = self._area(), self._knob_r()
        c = a.center()
        pal = self.palette()
        base, mid, hl = pal.color(QtGui.QPalette.ColorRole.Base), pal.color(QtGui.QPalette.ColorRole.Mid), \
            pal.color(QtGui.QPalette.ColorRole.Highlight)
        p.setPen(QtGui.QPen(mid, 1.5))
        p.setBrush(base)
        if self.dims == 2:
            p.drawEllipse(a)
            p.setPen(QtGui.QPen(mid, 1, QtCore.Qt.PenStyle.DashLine))
            p.drawLine(QtCore.QPointF(a.left() + 6, c.y()), QtCore.QPointF(a.right() - 6, c.y()))
            p.drawLine(QtCore.QPointF(c.x(), a.top() + 6), QtCore.QPointF(c.x(), a.bottom() - 6))
            p.drawEllipse(c, a.width() * DEADZONE / 2 + k * 0.2, a.width() * DEADZONE / 2 + k * 0.2)
            rad = a.width() / 2 - k
            kc = QtCore.QPointF(c.x() + self.value[0] * rad, c.y() - self.value[1] * rad)
        else:
            p.drawRoundedRect(a, a.width() / 2, a.width() / 2)
            p.setPen(QtGui.QPen(mid, 1, QtCore.Qt.PenStyle.DashLine))
            p.drawLine(QtCore.QPointF(a.left() + 4, c.y()), QtCore.QPointF(a.right() - 4, c.y()))
            half = a.height() / 2 - k
            kc = QtCore.QPointF(c.x(), c.y() - self.value[1] * half)
        p.setPen(QtGui.QPen(hl.darker(130), 1.5))
        knob = QtGui.QColor(hl)
        knob.setAlpha(220 if self._held else 150)
        p.setBrush(knob)
        p.drawEllipse(kc, k, k)
        p.end()


class Jogger:
    """Turns joystick deflections into continuous stage motion.

    Each axis keeps a virtual position that advances at the requested speed; the
    controller is sent a target slightly ahead of it, re-sent only when it runs
    low or the direction changes, and the axis is stopped when the stick is
    released. Targets are clamped to the travel limits and speeds to the axis'
    configured ``speed_mm_s``.
    """

    def __init__(self, setup):
        self.setup = setup
        self._state: dict[str, dict] = {}  # axis -> {"virt", "sent", "v", "start"}
        self._last_t: float | None = None

    @property
    def active(self) -> bool:
        return bool(self._state)

    def update(self, velocities_um_s: dict[str, float], now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        dt = 0.0 if self._last_t is None else min(now - self._last_t, 0.5)
        self._last_t = now
        stage = self.setup.stage
        for axis, v in velocities_um_s.items():
            if axis not in stage.axes:
                continue
            st = self._state.get(axis)
            if v == 0.0:
                if st is not None:
                    self._finish(axis)
                continue
            ax = stage[axis]
            vcap = ax.speed_mm_s * 1000.0  # never faster than the axis' configured speed
            v = max(-vcap, min(vcap, v))
            if st is None:
                if self.setup.jobs.current() is not None:
                    raise RuntimeError("a job is running; cancel it before jogging")
                p = ax.position_um
                st = self._state[axis] = {"virt": p, "sent": None, "v": 0.0, "start": p}
            st["virt"] = self._clamp(ax, st["virt"] + v * dt)
            target = self._clamp(ax, st["virt"] + v * LEAD_S)
            reversed_ = st["v"] * v < 0
            low = st["sent"] is None or abs(st["sent"] - st["virt"]) < abs(v) * LEAD_S * 0.5
            faster = abs(v) > abs(st["v"]) * 1.3 or abs(v) < abs(st["v"]) / 1.3
            if (reversed_ or low or faster) and target != st["sent"]:
                ax.move_to(target, speed_mm_s=abs(v) / 1000.0, wait=False)
                st["sent"], st["v"] = target, v

    def stop_all(self) -> None:
        for axis in list(self._state):
            self._finish(axis)
        self._last_t = None

    def _finish(self, axis: str) -> None:
        st = self._state.pop(axis)
        ax = self.setup.stage[axis]
        try:
            ax.stop()
        finally:
            self.setup.log("jog", axis=axis, from_um=round(st["start"], 2),
                           to_um=round(ax.position_um, 2), source="gui")
        if not self._state:
            self._last_t = None

    @staticmethod
    def _clamp(ax, x: float) -> float:
        if ax.min_um is not None:
            x = max(x, ax.min_um)
        if ax.max_um is not None:
            x = min(x, ax.max_um)
        return x
