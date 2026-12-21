"""The native XIMC driver against a fake 8SMC5 that speaks the serial protocol."""

import struct

import pytest

from chattct.errors import DeviceError
from chattct.stages import build_axis
from chattct.stages.ximc_serial import (
    POSITION,
    STATUS,
    XimcSerialAxis,
    crc16,
    frame,
    serial_path,
)


def _reply(cmd: bytes, data: bytes = b"") -> bytes:
    return cmd + (data + struct.pack("<H", crc16(data)) if data else b"")


class FakeController:
    """Enough of an 8SMC5: position in steps + 1/256 microsteps, a move settings block."""

    REQ = {b"move": 14, b"smov": 26, b"spos": 22}  # data + CRC bytes after the command

    def __init__(self):
        self.pos = (0, 0)
        self.speed = (1000, 0)
        self.running = False
        self.powered = True
        self.sent: list[bytes] = []
        self.out = b""
        self.corrupt_next = False

    # pyserial interface
    def write(self, data: bytes) -> int:
        buf = bytes(data)
        while buf:
            if buf[0] == 0:  # resync zeros
                self.out += b"\x00"
                buf = buf[1:]
                continue
            cmd, buf = buf[:4], buf[4:]
            n = self.REQ.get(cmd, 0)
            body, buf = buf[:n], buf[n:]
            self.sent.append(cmd)
            self.out += self._handle(cmd, body)
        return len(data)

    def read(self, n: int) -> bytes:
        data, self.out = self.out[:n], self.out[n:]
        return data

    def reset_input_buffer(self):
        self.out = b""

    def close(self):
        pass

    def _handle(self, cmd: bytes, body: bytes) -> bytes:
        if body:
            data, crc = body[:-2], struct.unpack("<H", body[-2:])[0]
            if crc16(data) != crc:
                return b"errd"
        if cmd == b"gets":
            payload = STATUS.pack(0, 0x80 if self.running else 0, 3 if self.powered else 1, 0, 0,
                                  self.pos[0], self.pos[1], 0, 0, 0, 0, 0, 0, 0, 253,
                                  0, 0x0002 if self.pos[0] <= -1000 else 0, 10)
            if self.corrupt_next:
                self.corrupt_next = False
                return cmd + payload + b"\x00\x00"
            return _reply(cmd, payload)
        if cmd == b"gpos":
            return _reply(cmd, POSITION.pack(self.pos[0], self.pos[1], 0))
        if cmd == b"gmov":
            return _reply(cmd, struct.pack("<IBHHIBB9x", *self.speed, 500, 500, 0, 0, 0))
        if cmd == b"smov":
            self.speed = struct.unpack_from("<IB", data, 0)
            return cmd
        if cmd == b"move":
            self.pos = struct.unpack_from("<ih", data, 0)
            return cmd
        if cmd == b"spos":
            steps, usteps, _enc, flags = struct.unpack_from("<ihqB", data, 0)
            assert flags & 0x02
            self.pos = (steps, usteps)
            return cmd
        if cmd == b"zero":
            self.pos = (0, 0)
            return cmd
        if cmd == b"pwof":
            self.powered = False
            return cmd
        if cmd in (b"sstp", b"stop", b"home"):
            return cmd
        return b"errc"


@pytest.fixture
def axis():
    fake = FakeController()
    return XimcSerialAxis("x", "xi-com:/dev/tty.usbmodem1", um_per_step=2.5, port=fake), fake


def test_crc_and_frame():
    assert crc16(b"123456789") == 0x4B37  # CRC-16/MODBUS check value
    assert frame("gets") == b"gets"
    f = frame("move", b"\x01\x02")
    assert f[:4] == b"move" and f[4:6] == b"\x01\x02" and struct.unpack("<H", f[6:])[0] == crc16(b"\x01\x02")


def test_serial_path():
    assert serial_path("xi-com:/dev/tty.usbmodem00001") == "/dev/cu.usbmodem00001"
    assert serial_path("xi-com:/dev/ttyACM0") == "/dev/ttyACM0"


def test_move_and_status(axis):
    ax, fake = axis
    ax.move_to(1001.25, speed_mm_s=1.0)
    assert fake.pos == (400, 128)  # 1001.25 um / 2.5 = 400.5 steps
    assert fake.speed == (400, 0)  # 1 mm/s = 400 steps/s
    st = ax.status()
    assert st.position_um == pytest.approx(1001.25)
    assert st.powered and not st.moving and st.temperature_c == pytest.approx(25.3)


def test_speed_written_only_when_changed(axis):
    ax, fake = axis
    ax.move_to(10, speed_mm_s=1.0)
    fake.sent.clear()
    ax.move_to(20, speed_mm_s=1.0)
    assert b"smov" not in fake.sent


def test_negative_position_and_limit_flag(axis):
    ax, fake = axis
    ax.move_to(-2500.0)
    assert fake.pos == (-1000, 0)
    assert ax.status().at_lower_limit


def test_set_position_stop_power(axis):
    ax, fake = axis
    ax.set_position(50.0)
    assert ax.position_um == pytest.approx(50.0)
    ax.stop()
    ax.power(False)
    assert not ax.status().powered


def test_crc_error_and_unknown_command(axis):
    ax, fake = axis
    fake.corrupt_next = True
    with pytest.raises(DeviceError, match="CRC"):
        ax.status()
    with pytest.raises(DeviceError, match="unknown command"):
        ax.link.query("abcd")
    assert ax.status().position_um == 0  # still usable


def test_build_axis_driver_choice(monkeypatch):
    import chattct.stages.ximc as ximc_mod
    import chattct.stages.ximc_serial as ser

    monkeypatch.setattr(ximc_mod, "libximc_usable", lambda: False)
    real = ser.XimcPort

    class FakePort(real):
        def __init__(self, path, port=None):
            super().__init__(path, FakeController())

    monkeypatch.setattr(ser, "XimcPort", FakePort)
    ax = build_axis("x", "ximc", {"uri": "xi-com:/dev/ttyACM0"})
    assert isinstance(ax, XimcSerialAxis)
    with pytest.raises(Exception, match="driver"):
        build_axis("x", "ximc", {"uri": "u", "driver": "bogus"})
