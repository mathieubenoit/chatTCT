"""Common stage interface. All positions are in micrometers, speeds in mm/s."""

from __future__ import annotations

import abc
import threading
import time
from dataclasses import dataclass

from ..errors import ConfigError, DeviceError, ChatTCTError

AXES = ("x", "y", "z")


class LimitError(ChatTCTError):
    """A move was refused because it would leave the configured travel range."""


@dataclass
class AxisStatus:
    position_um: float
    moving: bool
    powered: bool
    at_lower_limit: bool = False
    at_upper_limit: bool = False
    temperature_c: float | None = None
    raw: dict | None = None


class Axis(abc.ABC):
    """One motorised axis. Backends implement the ``_``-prefixed raw methods."""

    def __init__(self, name: str, min_um: float | None = None, max_um: float | None = None,
                 speed_mm_s: float = 0.5):
        self.name = name
        self.min_um = min_um
        self.max_um = max_um
        self.speed_mm_s = speed_mm_s
        self._lock = threading.RLock()

    # -- backend hooks ------------------------------------------------------------
    @abc.abstractmethod
    def _move_to(self, position_um: float, speed_mm_s: float) -> None: ...

    @abc.abstractmethod
    def status(self) -> AxisStatus: ...

    @abc.abstractmethod
    def stop(self) -> None: ...

    @abc.abstractmethod
    def set_position(self, position_um: float) -> None:
        """Redefine the current position (no motion)."""

    @abc.abstractmethod
    def power(self, on: bool) -> None: ...

    def home(self, timeout_s: float = 120.0) -> None:
        raise DeviceError(f"axis {self.name}: homing not supported by this backend")

    def close(self) -> None:
        pass

    # -- common logic ---------------------------------------------------------------
    def check_target(self, position_um: float) -> None:
        if self.min_um is not None and position_um < self.min_um:
            raise LimitError(f"axis {self.name}: {position_um} um below limit {self.min_um} um")
        if self.max_um is not None and position_um > self.max_um:
            raise LimitError(f"axis {self.name}: {position_um} um above limit {self.max_um} um")

    @property
    def position_um(self) -> float:
        return self.status().position_um

    def is_moving(self) -> bool:
        return self.status().moving

    def move_to(self, position_um: float, speed_mm_s: float | None = None, wait: bool = True,
                timeout_s: float = 300.0) -> None:
        self.check_target(position_um)
        with self._lock:
            self._move_to(position_um, speed_mm_s or self.speed_mm_s)
        if wait:
            self.wait(timeout_s)

    def move_by(self, delta_um: float, **kwargs) -> None:
        self.move_to(self.position_um + delta_um, **kwargs)

    def wait(self, timeout_s: float = 300.0, poll_s: float = 0.02) -> None:
        deadline = time.monotonic() + timeout_s
        while self.is_moving():
            if time.monotonic() > deadline:
                self.stop()
                raise DeviceError(f"axis {self.name}: move did not finish within {timeout_s} s")
            time.sleep(poll_s)


class Stage3D:
    """Three axes addressed as x, y, z. Missing axes are allowed (e.g. a 2D setup)."""

    def __init__(self, axes: dict[str, Axis]):
        unknown = set(axes) - set(AXES)
        if unknown:
            raise ConfigError(f"unknown axis names: {sorted(unknown)}")
        self.axes = axes

    def __getitem__(self, name: str) -> Axis:
        try:
            return self.axes[name]
        except KeyError:
            raise ConfigError(f"no axis '{name}' configured") from None

    def position(self) -> dict[str, float]:
        return {n: a.position_um for n, a in self.axes.items()}

    def move_to(self, wait: bool = True, **targets: float) -> None:
        """Move several axes at once, e.g. ``move_to(x=100, z=-20)``. Limits are checked first."""
        for name, pos in targets.items():
            self[name].check_target(pos)
        for name, pos in targets.items():
            self[name].move_to(pos, wait=False)
        if wait:
            self.wait()

    def move_by(self, wait: bool = True, **deltas: float) -> None:
        pos = self.position()
        self.move_to(wait=wait, **{n: pos[n] + d for n, d in deltas.items()})

    def wait(self, timeout_s: float = 300.0) -> None:
        for a in self.axes.values():
            a.wait(timeout_s)

    def stop(self) -> None:
        for a in self.axes.values():
            a.stop()

    def power(self, on: bool) -> None:
        for a in self.axes.values():
            a.power(on)

    def status(self) -> dict[str, AxisStatus]:
        return {n: a.status() for n, a in self.axes.items()}

    def close(self) -> None:
        for a in self.axes.values():
            a.close()
