"""Waveform figures of merit used by scans, routines and the MCP server."""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np


@dataclass
class PulseMetrics:
    baseline_mv: float
    noise_mv: float
    amplitude_mv: float  # signed peak relative to baseline
    peak_time_ns: float
    charge_mv_ns: float  # integral of the baseline-subtracted signal in the window
    rise_time_ns: float | None  # 10-90 %
    snr: float

    def as_dict(self) -> dict:
        return asdict(self)


def pulse_metrics(t_ns: np.ndarray, w_mv: np.ndarray, baseline_ns: tuple[float, float] | None = None,
                  window_ns: tuple[float, float] | None = None, polarity: int = 0) -> PulseMetrics:
    """``polarity``: -1 negative pulses, +1 positive, 0 = whichever is larger."""
    t = np.asarray(t_ns, float)
    w = np.asarray(w_mv, float)
    if baseline_ns is None:
        bmask = t < t[0] + 0.2 * (t[-1] - t[0])
    else:
        bmask = (t >= baseline_ns[0]) & (t < baseline_ns[1])
    base = float(np.mean(w[bmask]))
    noise = float(np.std(w[bmask])) or 1e-12
    s = w - base
    wmask = np.ones_like(t, bool) if window_ns is None else (t >= window_ns[0]) & (t <= window_ns[1])
    sw = s[wmask]
    tw = t[wmask]
    if polarity == 0:
        polarity = -1 if abs(sw.min()) > abs(sw.max()) else 1
    i = int(np.argmin(sw) if polarity < 0 else np.argmax(sw))
    amp = float(sw[i])
    charge = float(np.trapezoid(sw, tw)) if hasattr(np, "trapezoid") else float(np.trapz(sw, tw))
    rise = None
    if abs(amp) > 3 * noise:
        lo, hi = 0.1 * amp, 0.9 * amp
        before = sw[: i + 1] * polarity
        try:
            j10 = np.where(before <= abs(lo))[0][-1]
            j90 = j10 + np.where(before[j10:] >= abs(hi))[0][0]
            rise = float(_interp_cross(tw, before, j90, abs(hi)) - _interp_cross(tw, before, j10, abs(lo)))
        except IndexError:
            rise = None
    return PulseMetrics(base, noise, amp, float(tw[i]), charge, rise, abs(amp) / noise)


def _interp_cross(t, y, j, level):
    if j + 1 >= len(y) or y[j + 1] == y[j]:
        return t[j]
    return t[j] + (level - y[j]) * (t[j + 1] - t[j]) / (y[j + 1] - y[j])
