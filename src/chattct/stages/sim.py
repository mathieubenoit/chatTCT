"""Simulated axis that moves in (scaled) real time."""

from __future__ import annotations

import time

from .base import Axis, AxisStatus


class SimAxis(Axis):
    def __init__(self, name: str, position_um: float = 0.0, time_scale: float = 0.0,
                 lower_switch_um: float | None = None, **kw):
        """``time_scale``: 0 = moves complete instantly, 1 = real speed."""
        super().__init__(name, **kw)
        self._start = position_um
        self._target = position_um
        self._t0 = 0.0
        self._duration = 0.0
        self._offset = 0.0
        self.time_scale = time_scale
        self.powered = False
        self.lower_switch_um = lower_switch_um
        self.moves: list[float] = []

    def _now_pos(self) -> float:
        if self._duration <= 0:
            return self._target
        f = min(1.0, (time.monotonic() - self._t0) / self._duration)
        return self._start + (self._target - self._start) * f

    def _move_to(self, position_um: float, speed_mm_s: float) -> None:
        self.powered = True
        raw_target = position_um - self._offset
        if self.lower_switch_um is not None:
            raw_target = max(raw_target, self.lower_switch_um)
        self._start = self._now_pos()
        self._target = raw_target
        self._t0 = time.monotonic()
        dist_mm = abs(self._target - self._start) / 1000.0
        self._duration = self.time_scale * dist_mm / max(speed_mm_s, 1e-9)
        self.moves.append(position_um)

    def status(self) -> AxisStatus:
        raw = self._now_pos()
        moving = self._duration > 0 and time.monotonic() - self._t0 < self._duration
        at_lower = self.lower_switch_um is not None and raw <= self.lower_switch_um
        return AxisStatus(position_um=raw + self._offset, moving=moving, powered=self.powered,
                          at_lower_limit=at_lower)

    def stop(self) -> None:
        self._target = self._now_pos()
        self._duration = 0.0

    def set_position(self, position_um: float) -> None:
        self._offset = position_um - self._now_pos()

    def power(self, on: bool) -> None:
        self.powered = on

    def home(self, timeout_s: float = 120.0) -> None:
        self._move_to(-1e9, self.speed_mm_s)
        self.wait(timeout_s)
        self.set_position(0.0)
