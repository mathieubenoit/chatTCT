"""Bias supplies (source-meters). Voltage is always ramped and limited."""

from __future__ import annotations

import abc
import math
import threading
import time
from dataclasses import dataclass

from ..errors import ConfigError, DeviceError, DeviceNotFound, ChatTCTError


class BiasLimitError(ChatTCTError):
    """Requested voltage is outside the configured safe range."""


@dataclass
class BiasReading:
    voltage_v: float
    current_a: float
    output_on: bool
    in_compliance: bool = False


class BiasSource(abc.ABC):
    """Common logic: limits and ramping. Backends implement the raw ``_`` methods."""

    def __init__(self, max_abs_v: float = 100.0, ramp_step_v: float = 5.0,
                 ramp_delay_s: float = 0.25, compliance_a: float = 1e-4):
        if max_abs_v <= 0:
            raise ConfigError("max_abs_v must be positive")
        self.max_abs_v = max_abs_v
        self.ramp_step_v = abs(ramp_step_v)
        self.ramp_delay_s = ramp_delay_s
        self.compliance_a = compliance_a
        self._lock = threading.RLock()
        self._abort = threading.Event()

    # backend hooks
    @abc.abstractmethod
    def _set_voltage(self, volts: float) -> None: ...
    @abc.abstractmethod
    def _get_set_voltage(self) -> float: ...
    @abc.abstractmethod
    def _output(self, on: bool) -> None: ...
    @abc.abstractmethod
    def _set_compliance(self, amps: float) -> None: ...
    @abc.abstractmethod
    def measure(self) -> BiasReading: ...

    def configure(self) -> None:
        self._set_compliance(self.compliance_a)

    def check(self, volts: float) -> None:
        if not math.isfinite(volts) or abs(volts) > self.max_abs_v:
            raise BiasLimitError(f"{volts} V outside the allowed +/-{self.max_abs_v} V")

    def ramp_to(self, volts: float, step_v: float | None = None, delay_s: float | None = None,
                on_step=None) -> BiasReading:
        """Ramp from the present set value to ``volts``. ``abort()`` stops it where it is."""
        self.check(volts)
        step = abs(step_v or self.ramp_step_v)
        delay = self.ramp_delay_s if delay_s is None else delay_s
        self._abort.clear()
        with self._lock:
            v = self._get_set_voltage()
            while abs(volts - v) > 1e-9:
                if self._abort.is_set():
                    break
                v = v + max(-step, min(step, volts - v))
                self._set_voltage(v)
                if delay:
                    time.sleep(delay)
                reading = self.measure()
                if on_step:
                    on_step(reading)
                if reading.in_compliance:
                    raise DeviceError(
                        f"bias hit compliance at {v} V ({reading.current_a:.3e} A); ramp stopped"
                    )
            return self.measure()

    def abort(self) -> None:
        self._abort.set()

    def output(self, on: bool) -> None:
        with self._lock:
            if not on and abs(self._get_set_voltage()) > self.ramp_step_v:
                self.ramp_to(0.0)
            self._output(on)

    def safe_off(self) -> None:
        """Ramp to 0 V and switch the output off."""
        self.ramp_to(0.0)
        self._output(False)

    def close(self) -> None:
        pass


def open_visa(resource: str, visa_library: str = "", what: str = "instrument", timeout_ms: int = 10_000):
    """Open a VISA resource with newline terminations (GPIB, USB-TMC, LAN or serial)."""
    try:
        import pyvisa
    except ImportError as exc:  # pragma: no cover
        raise DeviceNotFound("the 'pyvisa' package is needed: pip install pyvisa") from exc
    try:
        inst = pyvisa.ResourceManager(visa_library).open_resource(resource)
    except Exception as exc:
        raise DeviceNotFound(f"cannot open {what} {resource}: {exc}") from exc
    inst.timeout = timeout_ms
    inst.read_termination = "\n"
    inst.write_termination = "\n"
    return inst


class Keithley2400(BiasSource):
    """Keithley 2400-series source-meter (2410 etc.) over SCPI with PyVISA.

    ``resource``: a VISA resource string, e.g. ``GPIB0::24::INSTR`` (linux-gpib),
    ``ASRL/dev/ttyUSB0::INSTR`` (RS-232) or a Prologix ``TCPIP``/``ASRL`` address.
    """

    def __init__(self, resource: str, inst=None, visa_library: str = "", **kw):
        super().__init__(**kw)
        self.inst = inst if inst is not None else open_visa(resource, visa_library, "bias supply")
        self.idn = self.inst.query("*IDN?").strip()
        self._setv = 0.0
        self._init()

    def _init(self) -> None:
        w = self.inst.write
        w(":SOUR:FUNC VOLT")
        w(":SOUR:VOLT:MODE FIXED")
        w(":SENS:FUNC 'CURR:DC'")
        w(":SENS:CURR:RANG:AUTO ON")
        w(":FORM:ELEM VOLT,CURR")
        self._set_compliance(self.compliance_a)
        self._setv = float(self.inst.query(":SOUR:VOLT:LEV:IMM:AMPL?"))
        self.check(self._setv)  # refuse to take over a supply already beyond the limit

    def _set_voltage(self, volts: float) -> None:
        self.inst.write(f":SOUR:VOLT:LEV {volts:.4f}")
        self._setv = volts

    def _get_set_voltage(self) -> float:
        return self._setv

    def _output(self, on: bool) -> None:
        self.inst.write(f":OUTP {'ON' if on else 'OFF'}")

    def _set_compliance(self, amps: float) -> None:
        self.inst.write(f":SENS:CURR:PROT {amps:.3e}")

    def output_on(self) -> bool:
        return self.inst.query(":OUTP?").strip() in ("1", "ON")

    def measure(self) -> BiasReading:
        on = self.output_on()
        if not on:
            return BiasReading(self._setv, 0.0, False)
        v, i = (float(x) for x in self.inst.query(":READ?").split(",")[:2])
        tripped = self.inst.query(":SENS:CURR:PROT:TRIP?").strip() == "1"
        return BiasReading(v, i, True, tripped)

    def close(self) -> None:
        self.inst.close()


class SimBias(BiasSource):
    """Simulated supply: a resistor in parallel with a diode-like leakage."""

    def __init__(self, leakage_a_per_v: float = 1e-9, **kw):
        kw.setdefault("ramp_delay_s", 0.0)
        super().__init__(**kw)
        self.v = 0.0
        self.on = False
        self.leak = leakage_a_per_v
        self.history: list[float] = []

    def _set_voltage(self, volts: float) -> None:
        self.v = volts
        self.history.append(volts)

    def _get_set_voltage(self) -> float:
        return self.v

    def _output(self, on: bool) -> None:
        self.on = on

    def _set_compliance(self, amps: float) -> None:
        self.compliance_a = amps

    def measure(self) -> BiasReading:
        i = self.v * self.leak if self.on else 0.0
        return BiasReading(self.v, i, self.on, abs(i) >= self.compliance_a)


def build_bias(cfg: dict) -> BiasSource:
    """Build the bias supply, wrapped with a separate ammeter if ``[bias.ammeter]`` names one."""
    supply = _build_supply(cfg)
    am = cfg.get("ammeter") or {}
    if am.get("backend") and am["backend"] != "none":
        from .electrometer import Ammeter, MeteredBias

        if am["backend"] not in AMMETERS:
            supply.close()
            raise ConfigError(f"unknown ammeter backend '{am['backend']}' (use {', '.join(AMMETERS)})")
        if not am.get("resource"):
            supply.close()
            raise ConfigError("bias.ammeter: 'resource' (VISA address) is required")
        try:
            meter = Ammeter(am["resource"], visa_library=am.get("visa_library", ""),
                            zero_correct=am.get("zero_correct", True), nplc=am.get("nplc"))
        except Exception:
            supply.close()
            raise
        return MeteredBias(supply, meter)
    return supply


def _build_supply(cfg: dict) -> BiasSource:
    kw = {k: cfg[k] for k in ("max_abs_v", "ramp_step_v", "ramp_delay_s", "compliance_a") if k in cfg}
    backend = cfg.get("backend", "sim")
    if backend == "sim":
        return SimBias(**kw)
    if backend not in BACKENDS:
        raise ConfigError(f"unknown bias backend '{backend}' (use {', '.join(BACKENDS)})")
    if not cfg.get("resource"):
        raise ConfigError("bias: 'resource' (VISA address) is required")
    common = {"visa_library": cfg.get("visa_library", "")}
    if backend in ("keithley2400", "keithley2410"):
        return Keithley2400(cfg["resource"], **common, **kw)
    if backend == "keithley2600":
        from .keithley2600 import Keithley2600

        return Keithley2600(cfg["resource"], channel=cfg.get("channel", "a"), **common, **kw)
    if backend == "keithley6517":
        from .electrometer import Keithley6517

        return Keithley6517(cfg["resource"], **common, **kw)
    raise ConfigError(f"bias backend '{backend}' is not available")


# backend name -> description (for the GUI and error messages)
BACKENDS = {
    "keithley2400": "Keithley 2400 series SourceMeter (2400/2410/2420..., SCPI)",
    "keithley2600": "Keithley 2600 series SourceMeter (2601B-2657A, TSP)",
    "keithley6517": "Keithley 6517A/B electrometer, built-in 1000 V source",
    "sim": "Simulator",
}

# separate current meters (``[bias.ammeter] backend = ...``); all use the same SCPI subset
AMMETERS = {
    "keithley6514": "Keithley 6514 electrometer",
    "keithley6485": "Keithley 6485/6487 picoammeter",
    "keithley6517": "Keithley 6517A/B electrometer (current only)",
}


__all__ = ["AMMETERS", "BACKENDS", "BiasLimitError", "BiasReading", "BiasSource", "Keithley2400", "SimBias", "build_bias", "open_visa"]
