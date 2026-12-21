"""Standa 8SMC4/8SMC5 controllers over their serial protocol, without libximc.

The controllers show up as a USB serial port (``/dev/ttyACM*`` on Linux,
``/dev/cu.usbmodem*`` on macOS, ``COM3`` and so on, on Windows) and speak a simple binary protocol: a 4-letter
command, optional little-endian data, and a CRC-16 (Modbus) of the data. This
driver exists because the ``libximc`` package ships only an Intel library for
macOS, which an Apple Silicon Python cannot load. It uses only ``pyserial``.

Field layouts follow libximc's ``ximc.h`` (status_t, get_position_t, ...) with
the wire sizes of Standa's protocol specification. Positions assume the
controller's default 1/256 microstep mode (``microstep`` in the config).
"""

from __future__ import annotations

import struct
import threading

from ..errors import DeviceError, DeviceNotFound
from .base import Axis, AxisStatus

VID, PID = 0x1CBE, 0x0007

MVCMD_RUNNING = 0x80
PWR_STATE_OFF = 0x01
STATE_RIGHT_EDGE = 0x0001  # GPIOFlags
STATE_LEFT_EDGE = 0x0002

# reply sizes (bytes, including the 4-byte echo and the CRC where data follows)
REPLY_LEN = {"gets": 54, "gpos": 26, "gmov": 30}
ERRORS = {b"errc": "unknown command", b"errd": "data CRC error", b"errv": "value out of range"}

# gets: MoveSts MvCmdSts PWRSts EncSts WindSts CurPosition uCurPosition EncPosition CurSpeed uCurSpeed
#       Ipwr Upwr Iusb Uusb CurT Flags GPIOFlags CmdBufFreeSpace reserved[4]
STATUS = struct.Struct("<5B i h q i h 5h I I B 4x")
POSITION = struct.Struct("<i h q 6x")  # gpos
assert STATUS.size == 48 and POSITION.size == 20


def crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def frame(cmd: str, data: bytes = b"") -> bytes:
    """Bytes to send: command, and data followed by its CRC if there is data."""
    if len(cmd) != 4:
        raise ValueError("XIMC commands are 4 characters")
    out = cmd.encode("ascii")
    if data:
        out += data + struct.pack("<H", crc16(data))
    return out


def serial_path(uri: str) -> str:
    """``xi-com:/dev/tty.usbmodem1`` -> ``/dev/cu.usbmodem1`` (macOS call-out device)."""
    path = uri.split(":", 1)[1] if uri.startswith("xi-com:") else uri
    if path.startswith("/dev/tty.usbmodem"):
        path = "/dev/cu." + path[len("/dev/tty."):]
    return path


def list_ports() -> list[dict]:
    """Serial ports that belong to 8SMC4/5 controllers."""
    from serial.tools import list_ports as lp

    out = []
    for p in lp.comports():
        if p.vid == VID and p.pid == PID:
            out.append({"uri": f"xi-com:{p.device}", "serial": p.serial_number or "",
                        "description": p.description or ""})
    return out


class XimcPort:
    """One controller's serial link: send a command, read and check its reply."""

    def __init__(self, path: str, port=None, timeout_s: float = 1.0):
        if port is None:
            try:
                import serial
            except ImportError as exc:  # pragma: no cover
                raise DeviceNotFound("the 'pyserial' package is needed: pip install pyserial") from exc
            try:
                port = serial.Serial(path, 115200, bytesize=8, parity="N", stopbits=2,
                                     timeout=timeout_s, write_timeout=timeout_s)
            except Exception as exc:
                raise DeviceNotFound(f"cannot open XIMC controller {path}: {exc}") from exc
        self.port = port
        self._lock = threading.Lock()

    def _read(self, n: int) -> bytes:
        data = self.port.read(n)
        if len(data) != n:
            raise DeviceError(f"XIMC: expected {n} bytes, got {len(data)}")
        return data

    def resync(self) -> None:
        """Get back in step after a broken exchange: zeros until the controller answers a zero."""
        self.port.reset_input_buffer()
        self.port.write(bytes(64))
        for _ in range(250):
            b = self.port.read(1)
            if b == b"\x00":
                break
        self.port.reset_input_buffer()

    def query(self, cmd: str, data: bytes = b"") -> bytes:
        """Send ``cmd`` and return the reply's data (CRC checked)."""
        with self._lock:
            self.port.write(frame(cmd, data))
            try:
                echo = self._read(4)
                if echo in ERRORS:
                    raise DeviceError(f"XIMC {cmd}: {ERRORS[echo]}")
                if echo != cmd.encode():
                    raise DeviceError(f"XIMC {cmd}: reply out of step ({echo!r})")
                n = REPLY_LEN.get(cmd, 4) - 4
                if n == 0:
                    return b""
                body = self._read(n)
                payload, crc = body[:-2], struct.unpack("<H", body[-2:])[0]
                if crc16(payload) != crc:
                    raise DeviceError(f"XIMC {cmd}: reply CRC error")
                return payload
            except DeviceError as exc:
                if "out of step" in str(exc) or "expected" in str(exc):
                    self.resync()
                raise

    def close(self) -> None:
        self.port.close()


class XimcSerialAxis(Axis):
    """Axis on an 8SMC4/5 controller, talking the serial protocol directly."""

    def __init__(self, name: str, uri: str, um_per_step: float = 2.5, microstep: int = 256,
                 port=None, **kw):
        super().__init__(name, **kw)
        self.uri = uri
        self.um_per_step = um_per_step
        self.microstep = microstep
        self.link = XimcPort(serial_path(uri), port)
        self.status()  # fail now, not on the first move, if the device doesn't answer

    # units ---------------------------------------------------------------------
    def _to_steps(self, um: float) -> tuple[int, int]:
        total = round(um / self.um_per_step * self.microstep)
        steps, usteps = divmod(total, self.microstep)
        return int(steps), int(usteps)

    def _to_um(self, steps: int, usteps: int) -> float:
        return (steps + usteps / self.microstep) * self.um_per_step

    # backend hooks -------------------------------------------------------------
    def _set_speed(self, speed_mm_s: float) -> None:
        raw = bytearray(self.link.query("gmov"))
        steps_s = speed_mm_s * 1000.0 / self.um_per_step
        speed, uspeed = int(steps_s), round((steps_s - int(steps_s)) * self.microstep)
        if uspeed >= self.microstep:
            speed, uspeed = speed + 1, 0
        if struct.unpack_from("<IB", raw, 0) != (speed, uspeed):
            struct.pack_into("<IB", raw, 0, speed, uspeed)
            self.link.query("smov", bytes(raw))

    def _move_to(self, position_um: float, speed_mm_s: float) -> None:
        self._set_speed(speed_mm_s)
        steps, usteps = self._to_steps(position_um)
        self.link.query("move", struct.pack("<ih6x", steps, usteps))

    def status(self) -> AxisStatus:
        f = STATUS.unpack(self.link.query("gets"))
        move_sts, mvcmd, pwr = f[0], f[1], f[2]
        pos, upos, gpio = f[5], f[6], f[16]
        return AxisStatus(position_um=self._to_um(pos, upos), moving=bool(mvcmd & MVCMD_RUNNING),
                          powered=pwr != PWR_STATE_OFF, at_lower_limit=bool(gpio & STATE_LEFT_EDGE),
                          at_upper_limit=bool(gpio & STATE_RIGHT_EDGE),
                          temperature_c=f[14] / 10.0, raw={"MoveSts": move_sts, "Flags": f[15]})

    def stop(self) -> None:
        self.link.query("sstp")

    def set_position(self, position_um: float) -> None:
        steps, usteps = self._to_steps(position_um)
        # PosFlags = SETPOS_IGNORE_ENCODER (0x02): only the step counter is redefined
        self.link.query("spos", struct.pack("<ihqB5x", steps, usteps, 0, 0x02))

    def power(self, on: bool) -> None:
        if not on:
            self.link.query("pwof")

    def home(self, timeout_s: float = 120.0) -> None:
        self.link.query("home")
        self.wait(timeout_s)
        self.link.query("zero")

    def close(self) -> None:
        self.link.close()
