"""Digitizers: DRS4 evaluation board, Tektronix 4/5/6 Series scopes, plus a simulator."""

from __future__ import annotations

import abc
import threading
from dataclasses import dataclass, field

import numpy as np

from ..errors import ConfigError

CHANNELS = (1, 2, 3, 4)


@dataclass
class Waveforms:
    """One (possibly averaged) event. ``time_ns`` and each wave have the same length."""

    time_ns: np.ndarray
    waves_mv: dict[int, np.ndarray]
    n_averaged: int = 1
    timeouts: int = 0
    meta: dict = field(default_factory=dict)
    forced: int = 0  # events read out on a software trigger (no real trigger seen)

    def channel(self, ch: int) -> np.ndarray:
        return self.waves_mv[ch]


TRIGGER_MODES = {
    "normal": "wait for a real trigger",
    "auto": "wait up to auto_ms for a trigger, else read out anyway (like a scope's Auto)",
    "software": "never wait: every event is a software trigger (baseline / noise)",
}


@dataclass
class TriggerConfig:
    source: str = "ext"  # ch1..ch4 or ext
    level_v: float = -0.05
    negative_edge: bool = True
    delay_ns: int = 150
    mode: str = "normal"  # see TRIGGER_MODES
    auto_ms: int = 100  # "auto": how long to wait for a real trigger before forcing one

    def __post_init__(self):
        if self.mode not in TRIGGER_MODES:
            raise ConfigError(f"trigger mode must be one of {', '.join(TRIGGER_MODES)}")

    def mask(self) -> int:
        s = self.source.lower()
        if s == "ext":
            return 1 << 4
        if s in ("ch1", "ch2", "ch3", "ch4"):
            return 1 << (int(s[2]) - 1)
        raise ConfigError(f"unknown trigger source '{self.source}'")


class Digitizer(abc.ABC):
    def __init__(self, channels: tuple[int, ...] = (1,)):
        self.channels = tuple(channels)
        self._lock = threading.RLock()
        self.trigger = TriggerConfig()

    @abc.abstractmethod
    def _acquire_one(self, timeout_ms: int, soft: bool = False
                     ) -> tuple[np.ndarray, dict[int, np.ndarray]] | None:
        """One event, or None on trigger timeout. ``soft``: force it with a software trigger."""

    def set_trigger(self, trig: TriggerConfig) -> None:
        """Apply source, level, edge and delay (backends with hardware triggers override this)."""
        trig.mask()  # validates the source
        self.trigger = trig

    def set_trigger_mode(self, mode: str, auto_ms: int | None = None) -> None:
        """Switch between normal, auto and software triggering (no reconnect needed)."""
        if mode not in TRIGGER_MODES:
            raise ConfigError(f"trigger mode must be one of {', '.join(TRIGGER_MODES)}")
        with self._lock:
            self.trigger.mode = mode
            if auto_ms is not None:
                self.trigger.auto_ms = int(auto_ms)

    def _event(self, timeout_ms: int):
        """One event according to the trigger mode: (event or None, forced?)."""
        mode = self.trigger.mode
        if mode == "software":
            return self._acquire_one(timeout_ms, soft=True), True
        if mode == "auto":
            ev = self._acquire_one(min(timeout_ms, self.trigger.auto_ms))
            if ev is not None:
                return ev, False
            return self._acquire_one(timeout_ms, soft=True), True
        return self._acquire_one(timeout_ms), False

    @abc.abstractmethod
    def info(self) -> dict: ...

    def acquire(self, n_average: int = 1, timeout_ms: int = 2000, max_timeouts: int = 10) -> Waveforms:
        """Average ``n_average`` triggered events (time axes are averaged too)."""
        with self._lock:
            t_sum = None
            sums: dict[int, np.ndarray] = {}
            n = timeouts = forced = 0
            while n < n_average:
                ev, soft = self._event(timeout_ms)
                if ev is None:
                    timeouts += 1
                    if timeouts > max_timeouts:
                        break
                    continue
                forced += soft
                t, waves = ev
                t_sum = t.astype(np.float64) if t_sum is None else t_sum + t
                for ch in self.channels:
                    w = waves[ch].astype(np.float64)
                    sums[ch] = w if ch not in sums else sums[ch] + w
                n += 1
            if n == 0:
                from ..errors import DeviceError

                raise DeviceError(f"no trigger within {timeouts} x {timeout_ms} ms "
                                  "(set the trigger mode to auto or software to read out anyway)")
            return Waveforms(t_sum / n, {ch: s / n for ch, s in sums.items()}, n, timeouts,
                             forced=forced)

    def close(self) -> None:
        pass


def build_digitizer(cfg: dict, sim_signal=None) -> Digitizer:
    backend = cfg.get("backend", "sim")
    channels = tuple(cfg.get("channels", [1]))
    if backend == "sim":
        from .sim import SimDigitizer

        return SimDigitizer(channels=channels, signal=sim_signal,
                            noise_mv=cfg.get("noise_mv", 1.0))
    if backend == "drs4":
        from .drs4 import DRS4

        trig = TriggerConfig(**cfg.get("trigger", {}))
        return DRS4(channels=channels, frequency_ghz=cfg.get("frequency_ghz", 5.0),
                    range_center_v=cfg.get("range_center_v", 0.0), trigger=trig,
                    library=cfg.get("library"), calibration_dir=cfg.get("calibration_dir", ""))
    if backend == "tektronix":
        from .tektronix import TektronixMSO

        if not cfg.get("resource"):
            raise ConfigError("digitizer: 'resource' (VISA address of the scope) is required")
        return TektronixMSO(cfg["resource"], channels=channels, visa_library=cfg.get("visa_library", ""),
                            trigger=TriggerConfig(**cfg.get("trigger", {})),
                            configure_trigger=cfg.get("configure_trigger", False),
                            setup_commands=cfg.get("setup_commands"))
    raise ConfigError(f"unknown digitizer backend '{backend}' (use {', '.join(BACKENDS)})")


BACKENDS = {
    "drs4": "PSI DRS4 evaluation board",
    "tektronix": "Tektronix 4/5/6 Series MSO oscilloscope (VISA, LAN or USB)",
    "sim": "Simulator",
}


__all__ = ["BACKENDS", "CHANNELS", "TRIGGER_MODES", "Digitizer", "TriggerConfig", "Waveforms",
           "build_digitizer"]
