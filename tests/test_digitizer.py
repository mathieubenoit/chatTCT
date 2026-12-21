import numpy as np
import pytest

from chattct.digitizer import TriggerConfig, build_digitizer
from chattct.digitizer.sim import SimDigitizer
from chattct.errors import ConfigError, DeviceError


def test_trigger_masks():
    assert TriggerConfig(source="ext").mask() == 0x10
    assert TriggerConfig(source="ch3").mask() == 0x04


def test_sim_average_reduces_noise():
    d = build_digitizer({"backend": "sim", "channels": [1, 2], "noise_mv": 5.0},
                        sim_signal=lambda: 40.0)
    one = d.acquire(1)
    many = d.acquire(200)
    assert many.n_averaged == 200
    baseline = slice(0, 200)
    assert np.std(many.channel(1)[baseline]) < np.std(one.channel(1)[baseline]) / 5
    assert many.channel(1).min() == pytest.approx(-40, abs=3)


class FakeMSO64:
    """Enough of a 6 Series MSO: an averaging sequence and a 2-byte CURVe? block."""

    def __init__(self, n=500):
        self.writes, self.n, self.state, self.polls = [], n, "0", 0

    def write(self, cmd):
        self.writes.append(cmd)
        if cmd == "ACQuire:STATE RUN":
            self.state, self.polls = "1", 0

    def query(self, cmd):
        if cmd == "ACQuire:STATE?":
            self.polls += 1
            if self.polls > 2:
                self.state = "0"
            return self.state
        return {"*IDN?": "TEKTRONIX,MSO64,C012345,CF:91.1CT FV:1.40", "*OPC?": "1",
                "HORizontal:RECOrdlength?": str(self.n), "HORizontal:MODe:SAMPLERate?": "25.0E+9",
                "WFMOutpre:XINcr?": "40.0E-12", "WFMOutpre:XZEro?": "-5.0E-9",
                "WFMOutpre:YMUlt?": "1.0E-5", "WFMOutpre:YOFf?": "100", "WFMOutpre:YZEro?": "0"}[cmd]

    def query_binary_values(self, cmd, datatype, is_big_endian, container):
        assert cmd == "CURVe?" and datatype == "h" and not is_big_endian
        raw = np.full(self.n, 100, dtype=np.int16)
        raw[200:210] = -5900  # a -60 mV pulse
        return container(raw)

    def close(self):
        pass


def test_tektronix_scope_averages_in_hardware():
    from chattct.digitizer import TriggerConfig
    from chattct.digitizer.tektronix import TektronixMSO

    scope = TektronixMSO("fake", channels=(1, 2), inst=FakeMSO64(), configure_trigger=True,
                         trigger=TriggerConfig(source="ext", level_v=-0.03))
    assert "TRIGger:A:EDGE:SOUrce AUXiliary" in scope.inst.writes
    wf = scope.acquire(64)
    assert "ACQuire:NUMAVg 64" in scope.inst.writes and wf.n_averaged == 64
    assert wf.time_ns[0] == pytest.approx(-5.0) and wf.time_ns[1] - wf.time_ns[0] == pytest.approx(0.04)
    assert wf.channel(2).min() == pytest.approx(-60.0) and wf.channel(1)[0] == pytest.approx(0.0)
    assert scope.info()["sample_rate_gs"] == 25.0


class _NoSignal(SimDigitizer):
    """Never triggers on its own, like a DRS4 waiting on a dead external trigger."""

    def __init__(self):
        super().__init__(channels=(1,))
        self.calls = []

    def _acquire_one(self, timeout_ms, soft=False):
        self.calls.append((timeout_ms, soft))
        return super()._acquire_one(timeout_ms, soft) if soft else None


def test_normal_mode_times_out_without_trigger():
    d = _NoSignal()
    with pytest.raises(DeviceError, match="trigger mode"):
        d.acquire(5, timeout_ms=10, max_timeouts=2)


def test_software_mode_never_waits():
    d = _NoSignal()
    d.set_trigger_mode("software")
    wf = d.acquire(5, timeout_ms=10)
    assert wf.n_averaged == 5 and wf.forced == 5
    assert all(soft for _, soft in d.calls)


def test_auto_mode_forces_after_short_wait():
    d = _NoSignal()
    d.set_trigger_mode("auto", auto_ms=7)
    wf = d.acquire(3, timeout_ms=2000)
    assert wf.forced == 3
    assert d.calls[:2] == [(7, False), (2000, True)]


def test_auto_mode_uses_real_triggers():
    d = SimDigitizer(channels=(1,))
    d.set_trigger_mode("auto")
    assert d.acquire(4).forced == 0


def test_bad_trigger_mode():
    with pytest.raises(ConfigError):
        TriggerConfig(mode="free")
    with pytest.raises(ConfigError):
        SimDigitizer().set_trigger_mode("free")


def test_setup_set_trigger_mode():
    from chattct.setup import Setup

    s = Setup.from_file(None, simulate=True)
    r = s.set_trigger_mode("software", source="test")
    assert r["mode"] == "software" and s.cfg["digitizer"]["trigger"]["mode"] == "software"
    m = s.acquire(3)
    assert m["forced_triggers"] == 3 and m["trigger_mode"] == "software"


def test_setup_set_trigger_keeps_mode():
    from chattct.setup import Setup

    s = Setup.from_file(None, simulate=True)
    s.set_trigger_mode("auto", source="test")
    r = s.set_trigger("CH3", level_v=0.02, negative_edge=False, source="test")
    assert r["source"] == "ch3" and r["level_v"] == 0.02 and r["mode"] == "auto"
    assert s.cfg["digitizer"]["trigger"]["source"] == "ch3"
    with pytest.raises(ConfigError):
        s.set_trigger("ch9", source="test")
