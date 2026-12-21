"""Standa 8SMC1-USBhF ("uSMC") backend, talking to the controller directly over libusb.

The protocol comes from the open-source Linux kernel driver ``usmcdrv``
(f9daq SVN at IJS: 8SMC1-USBhF/usmcdrv, files usmcpkt.c and usmctypes.h).
Every command is a vendor control transfer on endpoint 0; no kernel module
is needed. Unit conversions and the default VID/PID must be checked on the
real controller (``chattct stage diag``).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from ..errors import DeviceError, DeviceNotFound
from .base import Axis, AxisStatus

# Silicon Labs VID used by Standa for the 8SMC1-USBhF. Check with `lsusb`.
DEFAULT_VID = 0x10C4
DEFAULT_PID = 0x0230

SYSCLK_HZ = 24_000_000

# bRequest codes (usmcpkt.c)
REQ_GET_SERIAL = 0xC9
REQ_GET_ENCODER_STATE = 0x85
REQ_GET_STATE = 0x82
REQ_GOTO = 0x80
REQ_SET_MODE = 0x81
REQ_SET_PARAMETERS = 0x83
REQ_SAVE_PARAMETERS = 0x84
REQ_SET_CURRENT_POSITION = 0x01
REQ_STOP = 0x07
REQ_EMULATE_BUTTONS = 0x0D

VENDOR_IN = 0xC0
VENDOR_OUT = 0x40


# --- packet encoding (pure, unit-tested) ----------------------------------------------


@dataclass
class UsmcState:
    position: int  # raw device units (1/8 microsteps)
    temperature_raw: int
    m1: bool
    m2: bool
    loft: bool
    refin: bool
    cw_ccw: bool
    reset: bool  # set when the motor is powered
    fullspeed: bool
    aftreset: bool
    run: bool
    syncin: bool
    syncout: bool
    rottr: bool
    rottrerr: bool
    emreset: bool
    trailer1: bool
    trailer2: bool
    usb_power: bool
    working: bool
    voltage_raw: int


def _bits(b: int) -> list[bool]:
    return [bool(b >> i & 1) for i in range(8)]  # GCC bitfields: first field = LSB


def parse_state(data: bytes) -> UsmcState:
    if len(data) < 11:
        raise DeviceError(f"uSMC state packet too short: {len(data)} bytes")
    pos, temp = struct.unpack_from("<iH", data, 0)
    b6, b7, b8 = _bits(data[6]), _bits(data[7]), _bits(data[8])
    (volt,) = struct.unpack_from("<H", data, 9)
    return UsmcState(
        position=pos, temperature_raw=temp,
        m1=b6[0], m2=b6[1], loft=b6[2], refin=b6[3], cw_ccw=b6[4], reset=b6[5],
        fullspeed=b6[6], aftreset=b6[7],
        run=b7[0], syncin=b7[1], syncout=b7[2], rottr=b7[3], rottrerr=b7[4], emreset=b7[5],
        trailer1=b7[6], trailer2=b7[7],
        usb_power=b8[0], working=b8[7], voltage_raw=volt,
    )


def timer_period(steps_per_s: float) -> int:
    """GO_TO TimerPeriod for a step rate: step interval = 12*(65536-T)/SysClk."""
    if steps_per_s <= 0:
        raise ValueError("speed must be positive")
    period = 65536 - SYSCLK_HZ / (12.0 * steps_per_s)
    return max(0, min(0xFFFF, int(round(period))))


def goto_setup(dest: int, steps_per_s: float, step_divisor: int = 8,
               slow_start: bool = True) -> tuple[int, int, bytes]:
    """(wValue, wIndex, data) for a GO_TO request.

    The 7-byte GO_TO_PACKET is DestPos (i32) + TimerPeriod (u16) + flags; the
    driver puts DestPos's low word in wIndex, its high word in wValue, and sends
    the remaining 3 bytes as data.
    """
    m1, m2 = {1: (0, 0), 2: (1, 0), 4: (0, 1), 8: (1, 1)}[step_divisor]
    flags = m1 | m2 << 1 | (1 if slow_start else 0) << 4
    pkt = struct.pack("<iHB", dest, timer_period(steps_per_s), flags)
    w_index, w_value = struct.unpack_from("<HH", pkt, 0)
    return w_value, w_index, pkt[4:]


def position_setup(position: int) -> tuple[int, int]:
    """(wValue, wIndex) for SET_CURRENT_POSITION."""
    lo, hi = struct.unpack("<HH", struct.pack("<i", position))
    return hi, lo


@dataclass
class UsmcMode:
    """MODE_PACKET fields we use. Defaults: buttons on, limit switches on."""

    disable_buttons: bool = False
    current_reduction: bool = True
    power_off: bool = False  # RESETD
    emergency_off: bool = False
    tr1_true_state: bool = True
    tr2_true_state: bool = True
    rottr_true_state: bool = False
    swap_trailers: bool = False
    tr1_enable: bool = True
    tr2_enable: bool = True
    rottr_enable: bool = False
    rottr_stop_on_error: bool = False
    butt1_true_state: bool = True
    butt2_true_state: bool = True
    swap_buttons: bool = False
    reset_rottr: bool = False
    sync_count: int = 4

    def pack(self) -> bytes:
        def byte(*flags: bool) -> int:
            return sum(int(f) << i for i, f in enumerate(flags))

        b0 = byte(self.disable_buttons, self.current_reduction, self.power_off, self.emergency_off,
                  self.tr1_true_state, self.tr2_true_state, self.rottr_true_state, self.swap_trailers)
        b1 = byte(self.tr1_enable, self.tr2_enable, self.rottr_enable, self.rottr_stop_on_error,
                  self.butt1_true_state, self.butt2_true_state, self.swap_buttons, self.reset_rottr)
        b2 = 0
        return bytes([b0, b1, b2]) + struct.pack("<H", self.sync_count)

    def setup(self) -> tuple[int, int, bytes]:
        """(wValue, wIndex, data); usmcpkt.c byte-swaps the first two words."""
        p = self.pack() + bytes(2)  # pad to 7 bytes as the driver copies wLength+4
        return (p[0] << 8) | p[1], (p[2] << 8) | p[3], p[4:7]


# --- device -------------------------------------------------------------------------


def _usb_backend():
    """libusb backend for pyusb.

    Linux: pyusb's default search works. macOS: also look in Homebrew's lib
    folders, which ctypes may not search. Windows: use the libusb DLL shipped by
    the ``libusb-package`` wheel, since Windows has no system libusb.
    """
    import sys

    if sys.platform == "win32":
        try:
            import libusb_package
        except ImportError as e:
            raise DeviceNotFound("libusb not found: pip install libusb-package") from e
        be = libusb_package.get_libusb1_backend()
        if be is None:
            raise DeviceNotFound("libusb-package could not load its libusb DLL")
        return be
    if sys.platform != "darwin":
        return None
    import usb.backend.libusb1 as lb

    be = lb.get_backend()
    if be is None:
        for p in ("/opt/homebrew/lib/libusb-1.0.dylib", "/usr/local/lib/libusb-1.0.dylib"):
            be = lb.get_backend(find_library=lambda _name, p=p: p)
            if be is not None:
                break
    if be is None:
        raise DeviceNotFound("libusb not found: brew install libusb")
    return be


class UsmcController:
    """One 8SMC1-USBhF controller (one axis) over pyusb."""

    def __init__(self, dev, timeout_ms: int = 3000):
        self._dev = dev
        self.timeout_ms = timeout_ms

    @staticmethod
    def find_all(vid: int = DEFAULT_VID, pid: int = DEFAULT_PID) -> list["UsmcController"]:
        try:
            import usb.core
        except ImportError as exc:  # pragma: no cover
            raise DeviceNotFound("the 'pyusb' package is needed: pip install pyusb") from exc
        devs = usb.core.find(find_all=True, idVendor=vid, idProduct=pid, backend=_usb_backend())
        return [UsmcController(d) for d in devs]

    @classmethod
    def open(cls, serial: str | None = None, vid: int = DEFAULT_VID,
             pid: int = DEFAULT_PID) -> "UsmcController":
        ctrls = cls.find_all(vid, pid)
        if not ctrls:
            raise DeviceNotFound(f"no 8SMC1-USBhF ({vid:04x}:{pid:04x}) found")
        if serial is None:
            if len(ctrls) > 1:
                raise DeviceNotFound("several uSMC controllers found: set 'serial' for each axis")
            return ctrls[0]
        for c in ctrls:
            if c.serial() == serial:
                return c
        found = ", ".join(c.serial() for c in ctrls)
        raise DeviceNotFound(f"uSMC with serial {serial!r} not found (found: {found})")

    def _in(self, req: int, length: int, value: int = 0, index: int = 0) -> bytes:
        return bytes(self._dev.ctrl_transfer(VENDOR_IN, req, value, index, length, self.timeout_ms))

    def _out(self, req: int, value: int = 0, index: int = 0, data: bytes | None = None) -> None:
        self._dev.ctrl_transfer(VENDOR_OUT, req, value, index, data, self.timeout_ms)

    def serial(self) -> str:
        return self._in(REQ_GET_SERIAL, 16).split(b"\0", 1)[0].decode("ascii", "replace").strip()

    def state(self) -> UsmcState:
        return parse_state(self._in(REQ_GET_STATE, 11))

    def raw_state(self) -> bytes:
        return self._in(REQ_GET_STATE, 11)

    def encoder_state(self) -> tuple[int, int]:
        return struct.unpack("<ii", self._in(REQ_GET_ENCODER_STATE, 8))

    def goto(self, dest: int, steps_per_s: float, step_divisor: int = 8) -> None:
        v, i, data = goto_setup(dest, steps_per_s, step_divisor)
        self._out(REQ_GOTO, v, i, data)

    def set_mode(self, mode: UsmcMode) -> None:
        v, i, data = mode.setup()
        self._out(REQ_SET_MODE, v, i, data)

    def set_current_position(self, position: int) -> None:
        v, i = position_setup(position)
        self._out(REQ_SET_CURRENT_POSITION, v, i)

    def stop(self) -> None:
        self._out(REQ_STOP)

    def close(self) -> None:
        import usb.util

        usb.util.dispose_resources(self._dev)


class UsmcAxis(Axis):
    """Axis on an 8SMC1-USBhF.

    ``units_per_mm``: raw position units per mm. For an 8MT173 (2.5 um full
    step) in 1/8 microstep units this is 3200. Calibrate on the stage.
    """

    def __init__(self, name: str, controller: UsmcController, units_per_mm: float = 3200.0,
                 invert: bool = False, mode: UsmcMode | None = None,
                 home_direction: int = -1, home_speed_mm_s: float = 0.5, **kw):
        super().__init__(name, **kw)
        self.ctrl = controller
        self.units_per_mm = units_per_mm
        self.sign = -1 if invert else 1
        self.mode = mode or UsmcMode()
        self.home_direction = home_direction
        self.home_speed_mm_s = home_speed_mm_s
        self._powered = False

    def _to_units(self, um: float) -> int:
        return int(round(self.sign * um * self.units_per_mm / 1000.0))

    def _to_um(self, units: int) -> float:
        return self.sign * units * 1000.0 / self.units_per_mm

    def _rate(self, speed_mm_s: float) -> float:
        return speed_mm_s * self.units_per_mm  # units per second; one unit per timer tick at 1/8 step

    def power(self, on: bool) -> None:
        self.mode.power_off = not on
        self.ctrl.set_mode(self.mode)
        self._powered = on

    def _move_to(self, position_um: float, speed_mm_s: float) -> None:
        if not self._powered:
            self.power(True)
        self.ctrl.goto(self._to_units(position_um), self._rate(speed_mm_s))

    def status(self) -> AxisStatus:
        s = self.ctrl.state()
        lower, upper = (s.trailer1, s.trailer2) if self.sign > 0 else (s.trailer2, s.trailer1)
        return AxisStatus(position_um=self._to_um(s.position), moving=s.run, powered=s.reset,
                          at_lower_limit=lower, at_upper_limit=upper, raw=s.__dict__)

    def stop(self) -> None:
        self.ctrl.stop()

    def set_position(self, position_um: float) -> None:
        self.ctrl.set_current_position(self._to_units(position_um))

    def home(self, timeout_s: float = 120.0) -> None:
        """Drive into the limit switch in ``home_direction`` and call that position 0."""
        travel_um = 1e6 * self.home_direction  # far beyond any travel; the switch stops it
        with self._lock:
            if not self._powered:
                self.power(True)
            self.ctrl.goto(self._to_units(self.position_um + travel_um), self._rate(self.home_speed_mm_s))
        self.wait(timeout_s)
        st = self.status()
        if not (st.at_lower_limit or st.at_upper_limit):
            raise DeviceError(f"axis {self.name}: homing stopped without reaching a limit switch")
        self.set_position(0.0)

    def close(self) -> None:
        self.ctrl.close()
