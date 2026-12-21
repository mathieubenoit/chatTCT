"""Keithley electrometers and picoammeters.

* 6517A/6517B: electrometer with a built-in +/-1000 V source, usable as the bias supply.
* 6514, 6485/6487, 6517A/B: as a separate, more sensitive current meter next to any
  bias supply (``[bias.ammeter]`` in the config).

All are SCPI. The 6517B source has a fixed resistive current limit rather than a
programmable compliance, so ``compliance_a`` is enforced in software (the ramp stops
when the measured current reaches it).
"""

from __future__ import annotations

from ..errors import ConfigError
from . import BiasReading, BiasSource, open_visa


def _first_float(reply: str) -> float:
    """``+1.234E-12NADC,...`` or ``+1.234E-12`` -> 1.234e-12 (units and extra elements dropped)."""
    tok = reply.strip().split(",")[0]
    num = "".join(ch for ch in tok if ch in "+-.0123456789eE")
    while num and num[-1] in "eE+-":  # trailing letters such as the 'E' of a unit suffix
        num = num[:-1]
    return float(num)


class Keithley6517(BiasSource):
    """6517A/B voltage source with its electrometer measuring the current."""

    def __init__(self, resource: str, inst=None, visa_library: str = "", **kw):
        super().__init__(**kw)
        if self.max_abs_v > 1000:
            raise ConfigError("the 6517 source goes to 1000 V at most: lower bias.max_abs_v")
        self.inst = inst if inst is not None else open_visa(resource, visa_library, "electrometer")
        self.idn = self.inst.query("*IDN?").strip()
        self._setv = 0.0
        self._init()

    def _init(self) -> None:
        w = self.inst.write
        w(":SYST:ZCH ON")
        w(":SENS:FUNC 'CURR'")
        w(":SENS:CURR:RANG:AUTO ON")
        w(":FORM:ELEM READ")
        w(f":SOUR:VOLT:RANG {100 if self.max_abs_v <= 100 else 1000}")
        w(":SOUR:CURR:LIM:STAT ON")  # the instrument's own resistive current limit
        w(":SYST:ZCH OFF")
        self._setv = _first_float(self.inst.query(":SOUR:VOLT?"))
        self.check(self._setv)

    def _set_voltage(self, volts: float) -> None:
        self.inst.write(f":SOUR:VOLT {volts:.3f}")
        self._setv = volts

    def _get_set_voltage(self) -> float:
        return self._setv

    def _output(self, on: bool) -> None:
        self.inst.write(f":OUTP {'ON' if on else 'OFF'}")

    def _set_compliance(self, amps: float) -> None:
        self.compliance_a = amps  # software limit, see the module docstring

    def output_on(self) -> bool:
        return self.inst.query(":OUTP?").strip() in ("1", "ON")

    def measure(self) -> BiasReading:
        on = self.output_on()
        i = _first_float(self.inst.query(":READ?"))
        return BiasReading(self._setv if on else 0.0, i, on, on and abs(i) >= self.compliance_a)

    def close(self) -> None:
        self.inst.close()


class Ammeter:
    """Current-only meter: Keithley 6514, 6485/6487 or 6517A/B (its source unused)."""

    def __init__(self, resource: str, inst=None, visa_library: str = "", zero_correct: bool = True,
                 nplc: float | None = None):
        self.inst = inst if inst is not None else open_visa(resource, visa_library, "ammeter")
        self.idn = self.inst.query("*IDN?").strip()
        w = self.inst.write
        w(":SYST:ZCH ON")
        w(":SENS:FUNC 'CURR'")
        if zero_correct:  # measure and subtract the input offset, as in Keithley's examples
            w(":SENS:CURR:RANG 2e-9")
            w(":INIT")
            w(":SYST:ZCOR:ACQ")
            w(":SYST:ZCOR ON")
        w(":SENS:CURR:RANG:AUTO ON")
        if nplc:
            w(f":SENS:CURR:NPLC {nplc}")
        w(":FORM:ELEM READ")
        w(":SYST:ZCH OFF")

    def read_current(self) -> float:
        return _first_float(self.inst.query(":READ?"))

    def info(self) -> dict:
        return {"idn": self.idn}

    def close(self) -> None:
        try:
            self.inst.write(":SYST:ZCH ON")  # protect the input
        finally:
            self.inst.close()


class MeteredBias(BiasSource):
    """A bias supply whose current reading comes from a separate ammeter.

    Ramping, limits and output control go to the supply; ``measure()`` reports the
    ammeter's current, and the compliance check uses it as well as the supply's own.
    """

    def __init__(self, supply: BiasSource, ammeter: Ammeter):
        super().__init__(max_abs_v=supply.max_abs_v, ramp_step_v=supply.ramp_step_v,
                         ramp_delay_s=supply.ramp_delay_s, compliance_a=supply.compliance_a)
        self.supply, self.ammeter = supply, ammeter
        self.idn = f"{getattr(supply, 'idn', type(supply).__name__)} + {ammeter.idn}"
        self._lock = supply._lock

    def _set_voltage(self, volts: float) -> None:
        self.supply._set_voltage(volts)

    def _get_set_voltage(self) -> float:
        return self.supply._get_set_voltage()

    def _output(self, on: bool) -> None:
        self.supply._output(on)

    def _set_compliance(self, amps: float) -> None:
        self.compliance_a = amps
        self.supply._set_compliance(amps)

    def measure(self) -> BiasReading:
        r = self.supply.measure()
        i = self.ammeter.read_current()
        return BiasReading(r.voltage_v, i, r.output_on,
                           r.in_compliance or (r.output_on and abs(i) >= self.compliance_a))

    def close(self) -> None:
        try:
            self.ammeter.close()
        finally:
            self.supply.close()
