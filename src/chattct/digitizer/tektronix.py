"""Tektronix 4/5/6 Series MSO oscilloscopes (MSO44/46, MSO54-58, MSO64/66/68, LPD64) as digitizer.

Connect over LAN (``TCPIP0::<ip>::inst0::INSTR`` or ``...::hislip0::INSTR``) or USB
(``USB0::0x0699::...::INSTR``) with PyVISA. Averaging runs in the scope
(``ACQuire:MODe AVErage`` with a single sequence), which is much faster than reading
every trigger. Vertical and horizontal settings are left as set on the scope unless
``setup_commands`` in the config sends them.
"""

from __future__ import annotations

import time

import numpy as np

from ..errors import DeviceError
from . import Digitizer, TriggerConfig, Waveforms


class TektronixMSO(Digitizer):
    def __init__(self, resource: str, channels=(1,), inst=None, visa_library: str = "",
                 trigger: TriggerConfig | None = None, configure_trigger: bool = False,
                 setup_commands: list[str] | None = None, timeout_ms: int = 10_000):
        super().__init__(channels)
        if inst is None:
            from ..bias import open_visa

            inst = open_visa(resource, visa_library, "oscilloscope", timeout_ms)
        self.inst = inst
        self.idn = self.inst.query("*IDN?").strip()
        w = self.inst.write
        w("HEADer OFF")
        w("VERBose OFF")
        w("DATa:ENCdg SRIBinary")  # signed integers, least significant byte first
        w("WFMOutpre:BYT_Nr 2")
        for ch in self.channels:
            w(f"DISplay:GLObal:CH{ch}:STATE ON")
        for cmd in setup_commands or []:
            w(cmd)
        self.trigger = trigger or TriggerConfig()
        if configure_trigger:
            self.set_trigger(self.trigger)
        self.inst.query("*OPC?")

    def set_trigger(self, trig: TriggerConfig) -> None:
        src = "AUXiliary" if trig.source.lower() == "ext" else trig.source.upper()
        w = self.inst.write
        w("TRIGger:A:TYPe EDGE")
        w(f"TRIGger:A:EDGE:SOUrce {src}")
        w(f"TRIGger:A:EDGE:SLOpe {'FALL' if trig.negative_edge else 'RISe'}")
        w(f"TRIGger:A:LEVel:{src} {trig.level_v:.4f}")
        self.trigger = trig
        self.set_trigger_mode(trig.mode)

    def set_trigger_mode(self, mode: str, auto_ms: int | None = None) -> None:
        """normal: wait for triggers; auto and software: the scope's own Auto mode."""
        super().set_trigger_mode(mode, auto_ms)
        self.inst.write(f"TRIGger:A:MODe {'NORMal' if mode == 'normal' else 'AUTO'}")

    def info(self) -> dict:
        q = self.inst.query
        return {"backend": "tektronix", "idn": self.idn,
                "record_length": int(float(q("HORizontal:RECOrdlength?"))),
                "sample_rate_gs": float(q("HORizontal:MODe:SAMPLERate?")) / 1e9,
                "trigger": self.trigger.__dict__}

    def _acquire_one(self, timeout_ms: int, soft: bool = False):  # unused; see acquire()
        return None

    def _run_sequence(self, n_average: int, timeout_s: float) -> None:
        w = self.inst.write
        if n_average > 1:
            w("ACQuire:MODe AVErage")
            w(f"ACQuire:NUMAVg {int(n_average)}")
        else:
            w("ACQuire:MODe SAMple")
        w("ACQuire:STOPAfter SEQuence")
        w("ACQuire:STATE RUN")
        deadline = time.monotonic() + timeout_s
        while self.inst.query("ACQuire:STATE?").strip() not in ("0", "OFF"):
            if time.monotonic() > deadline:
                w("ACQuire:STATE STOP")
                raise DeviceError(f"scope: no complete acquisition within {timeout_s:.0f} s (trigger?)")
            time.sleep(0.02)

    def _read_channel(self, ch: int, n: int) -> tuple[np.ndarray, np.ndarray]:
        w, q = self.inst.write, self.inst.query
        w(f"DATa:SOUrce CH{ch}")
        w("DATa:STARt 1")
        w(f"DATa:STOP {n}")
        xinc, xzero = float(q("WFMOutpre:XINcr?")), float(q("WFMOutpre:XZEro?"))
        ymult, yoff, yzero = (float(q(f"WFMOutpre:{k}?")) for k in ("YMUlt", "YOFf", "YZEro"))
        raw = np.asarray(self.inst.query_binary_values("CURVe?", datatype="h", is_big_endian=False,
                                                       container=np.array), dtype=np.float64)
        volts = (raw - yoff) * ymult + yzero
        t_ns = (xzero + xinc * np.arange(len(raw))) * 1e9
        return t_ns, volts * 1e3

    def acquire(self, n_average: int = 1, timeout_ms: int = 2000, max_timeouts: int = 10) -> Waveforms:
        """One acquisition sequence averaged by the scope, then all channels read out."""
        with self._lock:
            # allow the same total wait as the DRS4 path: max_timeouts x timeout_ms, at least 10 s
            self._run_sequence(n_average, max(10.0, max_timeouts * timeout_ms / 1000.0))
            n = int(float(self.inst.query("HORizontal:RECOrdlength?")))
            waves, t = {}, None
            for ch in self.channels:
                t, waves[ch] = self._read_channel(ch, n)
            return Waveforms(t, waves, max(1, int(n_average)), 0, {"scope": self.idn})

    def close(self) -> None:
        try:
            self.inst.write("ACQuire:STOPAfter RUNSTop")  # give the scope back running
            self.inst.write("ACQuire:STATE RUN")
        finally:
            self.inst.close()
