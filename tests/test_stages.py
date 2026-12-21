import struct

import pytest

from chattct.stages import LimitError, build_stage
from chattct.stages import usmc as U


def test_usmc_state_parse():
    data = struct.pack("<iH", -1234, 300) + bytes([0b0010_0011, 0b0100_0001, 0b1000_0000]) + struct.pack("<H", 2400)
    s = U.parse_state(data)
    assert s.position == -1234 and s.temperature_raw == 300
    assert s.m1 and s.m2 and s.reset and not s.loft
    assert s.run and s.trailer1 and not s.trailer2
    assert s.working and not s.usb_power
    assert s.voltage_raw == 2400


def test_usmc_goto_setup_splits_destpos():
    v, i, data = U.goto_setup(0x00012345, steps_per_s=1000)
    assert i == 0x2345 and v == 0x0001
    period = struct.unpack("<H", data[:2])[0]
    assert period == U.timer_period(1000) == 65536 - 2000
    assert data[2] == 0b0001_0011  # M1, M2, slow start


def test_usmc_goto_negative_position():
    v, i, _ = U.goto_setup(-1, 100)
    assert (v, i) == (0xFFFF, 0xFFFF)


def test_usmc_mode_power_bit_and_swap():
    m = U.UsmcMode(power_off=True)
    p = m.pack()
    assert p[0] & 0b100
    v, i, data = m.setup()
    assert v == (p[0] << 8) | p[1]
    assert i == (p[2] << 8) | p[3]
    assert len(data) == 3


def test_sim_stage_moves_and_limits():
    stage = build_stage({"backend": "sim",
                         "x": {"min_um": -100, "max_um": 100},
                         "y": {}, "z": {"enabled": False}})
    assert set(stage.axes) == {"x", "y"}
    stage.move_to(x=50, y=-20)
    assert stage.position() == {"x": 50, "y": -20}
    stage.move_by(x=10)
    assert stage.position()["x"] == 60
    with pytest.raises(LimitError):
        stage.move_to(x=200)
    assert stage.position()["x"] == 60


def test_sim_home_sets_zero():
    stage = build_stage({"x": {}})
    stage["x"].move_to(500)
    stage["x"].home()
    assert stage["x"].position_um == 0
