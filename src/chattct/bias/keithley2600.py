"""Keithley 2600 series SourceMeters (2601B, 2602B, 2611B, 2635B, 2636B, 2657A...) over TSP."""

from __future__ import annotations

from ..errors import ConfigError
from . import BiasReading, BiasSource, open_visa


class Keithley2600(BiasSource):
    """One SMU channel (``a`` or ``b``) as a voltage source with current measurement.

    The 2600s speak TSP (Lua) instead of SCPI: settings are assignments such as
    ``smua.source.levelv = -50`` and values are read with ``print(...)``.
    """

    def __init__(self, resource: str, channel: str = "a", inst=None, visa_library: str = "", **kw):
        super().__init__(**kw)
        channel = channel.lower()
        if channel not in ("a", "b"):
            raise ConfigError("keithley2600: channel must be 'a' or 'b'")
        self.smu = f"smu{channel}"
        self.inst = inst if inst is not None else open_visa(resource, visa_library, "bias supply")
        self.idn = self.inst.query("*IDN?").strip()
        self._setv = 0.0
        self._init()

    def _q(self, expr: str) -> str:
        return self.inst.query(f"print({expr})").strip()

    def _init(self) -> None:
        s, w = self.smu, self.inst.write
        w(f"{s}.source.func = {s}.OUTPUT_DCVOLTS")
        w(f"{s}.source.autorangev = {s}.AUTORANGE_ON")
        w(f"{s}.measure.autorangei = {s}.AUTORANGE_ON")
        self._set_compliance(self.compliance_a)
        self._setv = float(self._q(f"{s}.source.levelv"))
        self.check(self._setv)  # refuse to take over a supply already beyond the limit

    def _set_voltage(self, volts: float) -> None:
        self.inst.write(f"{self.smu}.source.levelv = {volts:.4f}")
        self._setv = volts

    def _get_set_voltage(self) -> float:
        return self._setv

    def _output(self, on: bool) -> None:
        s = self.smu
        self.inst.write(f"{s}.source.output = {s}.OUTPUT_{'ON' if on else 'OFF'}")

    def _set_compliance(self, amps: float) -> None:
        self.inst.write(f"{self.smu}.source.limiti = {amps:.3e}")

    def output_on(self) -> bool:
        return float(self._q(f"{self.smu}.source.output")) > 0.5

    def measure(self) -> BiasReading:
        if not self.output_on():
            return BiasReading(self._setv, 0.0, False)
        i, v = (float(x) for x in self._q(f"{self.smu}.measure.iv()").split()[:2])
        tripped = self._q(f"{self.smu}.source.compliance").lower() == "true"
        return BiasReading(v, i, True, tripped)

    def close(self) -> None:
        self.inst.close()
