"""Simulated digitizer producing TCT-like current pulses."""

from __future__ import annotations

from typing import Callable

import numpy as np

from . import Digitizer

N = 1024


def tct_pulse(t_ns: np.ndarray, amplitude_mv: float, t0_ns: float = 60.0, rise_ns: float = 0.4,
              width_ns: float = 3.0) -> np.ndarray:
    """A fast-rise, exponentially decaying negative pulse."""
    x = t_ns - t0_ns
    pulse = np.where(x > 0, (1 - np.exp(-x / rise_ns)) * np.exp(-x / width_ns), 0.0)
    # analytic peak of (1 - e^-x/r) e^-x/w, so the minimum equals -amplitude_mv
    xp = rise_ns * np.log((rise_ns + width_ns) / rise_ns)
    peak = (1 - np.exp(-xp / rise_ns)) * np.exp(-xp / width_ns)
    return -amplitude_mv * pulse / peak


class SimDigitizer(Digitizer):
    """``signal``: callable returning the pulse amplitude in mV for the current setup state."""

    def __init__(self, channels=(1,), signal: Callable[[], float] | None = None,
                 noise_mv: float = 1.0, frequency_ghz: float = 5.0, seed: int | None = 1):
        super().__init__(channels)
        self.signal = signal or (lambda: 50.0)
        self.noise_mv = noise_mv
        self.frequency_ghz = frequency_ghz
        self.rng = np.random.default_rng(seed)
        self.t = np.arange(N) / frequency_ghz
        self.events = 0

    def info(self) -> dict:
        return {"backend": "sim", "frequency_ghz": self.frequency_ghz}

    def _acquire_one(self, timeout_ms: int, soft: bool = False):
        amp = 0.0 if soft else float(self.signal())  # a software trigger misses the pulse
        clean = tct_pulse(self.t, amp)
        self.events += 1
        waves = {ch: clean * (1.0 if ch == self.channels[0] else 0.3)
                 + self.rng.normal(0, self.noise_mv, N) for ch in self.channels}
        return self.t.copy(), waves
