import pytest

from chattct.bias import BiasLimitError, Keithley2400, SimBias
from chattct.errors import DeviceError


class FakeK2410:
    def __init__(self):
        self.writes = []
        self.v = 0.0
        self.on = False

    def write(self, cmd):
        self.writes.append(cmd)
        if cmd.startswith(":SOUR:VOLT:LEV "):
            self.v = float(cmd.split()[-1])
        if cmd.startswith(":OUTP"):
            self.on = cmd.endswith("ON")

    def query(self, cmd):
        return {
            "*IDN?": "KEITHLEY INSTRUMENTS INC.,MODEL 2410,1234,C33",
            ":SOUR:VOLT:LEV:IMM:AMPL?": f"{self.v}",
            ":OUTP?": "1" if self.on else "0",
            ":READ?": f"{self.v:+.6E},{self.v * 1e-9:+.6E}",
            ":SENS:CURR:PROT:TRIP?": "0",
        }[cmd]

    def close(self):
        pass


def test_keithley_ramps_in_steps_and_limits():
    k = Keithley2400("fake", inst=FakeK2410(), max_abs_v=200, ramp_step_v=10, ramp_delay_s=0)
    k.output(True)
    r = k.ramp_to(-35)
    levels = [w for w in k.inst.writes if w.startswith(":SOUR:VOLT:LEV ")]
    assert [float(w.split()[-1]) for w in levels] == [-10, -20, -30, -35]
    assert r.voltage_v == pytest.approx(-35)
    assert r.current_a == pytest.approx(-35e-9)
    with pytest.raises(BiasLimitError):
        k.ramp_to(-500)
    k.safe_off()
    assert k.inst.v == 0 and not k.inst.on


def test_sim_compliance_stops_ramp():
    b = SimBias(leakage_a_per_v=1e-6, compliance_a=4.5e-5, ramp_step_v=10)
    b.output(True)
    with pytest.raises(DeviceError):
        b.ramp_to(100)
    assert b.v == 50


class FakeTsp:
    """Minimal 2636B: understands the assignments and print() queries the driver sends."""

    def __init__(self):
        self.writes = []
        self.v, self.on, self.limit = 0.0, False, None

    def write(self, cmd):
        self.writes.append(cmd)
        if cmd.startswith("smua.source.levelv = "):
            self.v = float(cmd.split("=")[1])
        elif cmd.startswith("smua.source.output = "):
            self.on = cmd.endswith("ON")
        elif cmd.startswith("smua.source.limiti = "):
            self.limit = float(cmd.split("=")[1])

    def query(self, cmd):
        return {
            "*IDN?": "Keithley Instruments Inc., Model 2636B, 1234, 3.2.2",
            "print(smua.source.levelv)": f"{self.v:.5e}",
            "print(smua.source.output)": "1.00000e+00" if self.on else "0.00000e+00",
            "print(smua.measure.iv())": f"{self.v * 1e-9:.5e}\t{self.v:.5e}",
            "print(smua.source.compliance)": "false",
        }[cmd]

    def close(self):
        pass


def test_keithley2600_tsp():
    from chattct.bias.keithley2600 import Keithley2600

    k = Keithley2600("fake", inst=FakeTsp(), max_abs_v=200, ramp_step_v=25, ramp_delay_s=0,
                     compliance_a=1e-5)
    assert k.inst.limit == pytest.approx(1e-5)
    k.output(True)
    r = k.ramp_to(-60)
    assert [w for w in k.inst.writes if "levelv" in w][-1] == "smua.source.levelv = -60.0000"
    assert r.voltage_v == pytest.approx(-60) and r.current_a == pytest.approx(-60e-9) and r.output_on
    k.safe_off()
    assert k.inst.v == 0 and not k.inst.on


class FakeScpiMeter:
    """6517B / 6514 stand-in: a source (if used) and a current proportional to it."""

    def __init__(self, idn="KEITHLEY INSTRUMENTS INC.,MODEL 6517B,1,A13", current=None):
        self.writes, self.v, self.on, self.idn, self.current = [], 0.0, False, idn, current

    def write(self, cmd):
        self.writes.append(cmd)
        if cmd.startswith(":SOUR:VOLT ") and "RANG" not in cmd:
            self.v = float(cmd.split()[-1])
        elif cmd.startswith(":OUTP"):
            self.on = cmd.endswith("ON")

    def query(self, cmd):
        i = self.current() if self.current else (self.v * 2e-10 if self.on else 0.0)
        return {"*IDN?": self.idn, ":SOUR:VOLT?": f"{self.v:+.4E}", ":OUTP?": "1" if self.on else "0",
                ":READ?": f"{i:+.4E}NADC"}[cmd]

    def close(self):
        pass


def test_keithley6517_source_and_software_compliance():
    from chattct.bias.electrometer import Keithley6517, _first_float

    assert _first_float("+1.2340E-12NADC,+0001.2E+00secs") == pytest.approx(1.234e-12)
    k = Keithley6517("fake", inst=FakeScpiMeter(), max_abs_v=500, ramp_step_v=50, ramp_delay_s=0,
                     compliance_a=1.5e-8)
    assert ":SOUR:VOLT:RANG 1000" in k.inst.writes and k.inst.writes[-1] == ":SYST:ZCH OFF"
    k.output(True)
    r = k.ramp_to(-50)
    assert r.current_a == pytest.approx(-1e-8) and not r.in_compliance
    with pytest.raises(DeviceError):  # -100 V gives 2e-8 A > 1.5e-8 A
        k.ramp_to(-200)
    with pytest.raises(Exception):
        Keithley6517("fake", inst=FakeScpiMeter(), max_abs_v=2000)


def test_separate_ammeter_reports_current():
    from chattct.bias.electrometer import Ammeter, MeteredBias

    meter = Ammeter("fake", inst=FakeScpiMeter("KEITHLEY,MODEL 6485,1,B", current=lambda: 3.2e-12))
    assert ":SYST:ZCOR:ACQ" in meter.inst.writes
    b = MeteredBias(SimBias(ramp_delay_s=0, max_abs_v=100), meter)
    b.output(True)
    r = b.ramp_to(-40)
    assert r.voltage_v == -40 and r.current_a == pytest.approx(3.2e-12)
    b.safe_off()
    assert b.supply.v == 0 and not b.supply.on
