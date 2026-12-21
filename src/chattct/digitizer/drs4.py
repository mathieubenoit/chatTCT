"""PSI DRS4 evaluation board through the ``libchattct_drs4`` shim (see native/drs4).

The shim is ``libchattct_drs4.so`` on Linux, ``libchattct_drs4.dylib`` on macOS and
``chattct_drs4.dll`` on Windows.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import sys
from pathlib import Path

import numpy as np

from ..errors import DeviceError, DeviceNotFound
from . import Digitizer, TriggerConfig

N = 1024


def _library_name() -> str:
    if sys.platform == "win32":
        return "chattct_drs4.dll"
    return "libchattct_drs4.dylib" if sys.platform == "darwin" else "libchattct_drs4.so"


def _find_library(explicit: str | None) -> str:
    name = _library_name()
    candidates = [explicit, os.environ.get("CHATTCT_DRS4_LIB"),
                  str(Path.home() / ".local/lib" / name),
                  str(Path(__file__).resolve().parents[3] / "native/drs4/build" / name),
                  ctypes.util.find_library("chattct_drs4")]
    for c in candidates:
        if c and Path(c).exists():
            return c
    raise DeviceNotFound(
        f"{name} not found: build it in native/drs4 (see docs/installation.md) "
        "or set CHATTCT_DRS4_LIB"
    )


class DRS4(Digitizer):
    def __init__(self, channels=(1,), frequency_ghz: float = 5.0, range_center_v: float = 0.0,
                 trigger: TriggerConfig | None = None, library: str | None = None,
                 calibration_dir: str = "", board: int = 0):
        super().__init__(channels)
        path = _find_library(library)
        if sys.platform == "win32":
            # Let Windows find DLLs placed next to the shim (e.g. libusb-1.0.dll).
            os.add_dll_directory(str(Path(path).resolve().parent))
        lib = ctypes.CDLL(path)
        lib.drs4_last_error.restype = ctypes.c_char_p
        lib.drs4_true_frequency.restype = ctypes.c_double
        lib.drs4_configure.argtypes = [ctypes.c_double, ctypes.c_double, ctypes.c_char_p]
        lib.drs4_set_trigger.argtypes = [ctypes.c_int, ctypes.c_double, ctypes.c_int, ctypes.c_int]
        fp = ctypes.POINTER(ctypes.c_float)
        lib.drs4_acquire.argtypes = [ctypes.c_int, ctypes.c_int, fp, fp]
        self._lib = lib
        n = lib.drs4_open(board)
        if n <= 0:
            raise DeviceNotFound(f"DRS4: {lib.drs4_last_error().decode()}")
        self._t = np.zeros(4 * N, dtype=np.float32)
        self._w = np.zeros(4 * N, dtype=np.float32)
        self.configure(frequency_ghz, range_center_v, calibration_dir)
        self.set_trigger(trigger or TriggerConfig())

    def configure(self, frequency_ghz: float, range_center_v: float = 0.0,
                  calibration_dir: str = "") -> None:
        if not 0.7 <= frequency_ghz <= 5.12:
            raise ValueError("DRS4 sampling rate must be 0.7-5.12 GHz")
        if not -0.5 <= range_center_v <= 0.5:
            raise ValueError("DRS4 range center must be within -0.5..0.5 V")
        self._lib.drs4_configure(frequency_ghz, range_center_v, calibration_dir.encode())
        self.frequency_ghz = frequency_ghz
        self.range_center_v = range_center_v

    def set_trigger(self, trig: TriggerConfig) -> None:
        if abs(trig.level_v) > 0.5:
            raise ValueError("trigger level must be within +/-0.5 V")
        self._lib.drs4_set_trigger(trig.mask(), trig.level_v, int(trig.negative_edge), int(trig.delay_ns))
        self.trigger = trig

    def info(self) -> dict:
        vals = [ctypes.c_int() for _ in range(5)]
        self._lib.drs4_info(*[ctypes.byref(v) for v in vals])
        serial, fw, btype, tcal, vcal = (v.value for v in vals)
        return {"backend": "drs4", "serial": serial, "firmware": fw, "board_type": btype,
                "timing_calibrated": bool(tcal), "voltage_calibrated": bool(vcal),
                "frequency_ghz": self._lib.drs4_true_frequency(),
                "trigger": self.trigger.__dict__}

    def _acquire_one(self, timeout_ms: int, soft: bool = False):
        fp = ctypes.POINTER(ctypes.c_float)
        r = self._lib.drs4_acquire(timeout_ms, int(soft), self._t.ctypes.data_as(fp),
                                   self._w.ctypes.data_as(fp))
        if r < 0:
            raise DeviceError("DRS4 acquisition failed")
        if r == 0:
            return None
        t = self._t.reshape(4, N)
        w = self._w.reshape(4, N)
        return t[self.channels[0] - 1].copy(), {ch: w[ch - 1].copy() for ch in self.channels}

    def close(self) -> None:
        self._lib.drs4_close()
