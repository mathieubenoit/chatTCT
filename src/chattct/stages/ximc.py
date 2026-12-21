"""Standa 8SMC4/8SMC5 backend through the official ``libximc`` Python package."""

from __future__ import annotations

from ..errors import DeviceNotFound
from .base import Axis, AxisStatus


def _ximc():
    try:
        import libximc.highlevel as ximc
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise DeviceNotFound("the 'libximc' package is needed: pip install libximc") from exc
    except OSError as exc:  # pragma: no cover - e.g. Intel-only library on Apple Silicon
        raise DeviceNotFound(f"libximc is installed but its library can't load: {exc}") from exc
    return ximc


def libximc_usable() -> bool:
    """True if libximc imports and its native library loads on this machine."""
    try:
        _ximc()
    except Exception:  # noqa: BLE001 - any failure means: use the native driver
        return False
    return True


def enumerate_devices() -> list[dict]:
    if not libximc_usable():
        from .ximc_serial import list_ports

        return list_ports()
    ximc = _ximc()
    return ximc.enumerate_devices(ximc.EnumerateFlags.ENUMERATE_PROBE)


class XimcAxis(Axis):
    """Axis on an 8SMC4/5 controller.

    ``uri``: e.g. ``xi-com:/dev/ximc/00001234`` (Linux udev symlink), ``xi-com:/dev/ttyACM0``,
    ``xi-com:/dev/cu.usbmodem00001234`` (macOS) or ``xi-com:\\\\.\\COM3`` (Windows).
    ``um_per_step``: stage travel per full step (2.5 for 8MT173).
    """

    def __init__(self, name: str, uri: str, um_per_step: float = 2.5, microstep: int = 256,
                 **kw):
        super().__init__(name, **kw)
        ximc = _ximc()
        self._ximc = ximc
        self.axis = ximc.Axis(uri)
        try:
            self.axis.open_device()
        except Exception as exc:
            raise DeviceNotFound(f"cannot open XIMC controller {uri}: {exc}") from exc
        mode = getattr(ximc.MicrostepMode, f"MICROSTEP_MODE_FRAC_{microstep}")
        self.axis.set_calb(um_per_step, mode)  # user units = um

    def _move_to(self, position_um: float, speed_mm_s: float) -> None:
        ms = self.axis.get_move_settings_calb()
        target = speed_mm_s * 1000.0  # um/s
        if abs(ms.Speed - target) > 1e-6:
            ms.Speed = target
            self.axis.set_move_settings_calb(ms)
        self.axis.command_move_calb(float(position_um))

    def status(self) -> AxisStatus:
        s = self.axis.get_status_calb()
        gpio = int(s.GPIOFlags)
        moving = bool(int(s.MvCmdSts) & int(self._ximc.MvcmdStatus.MVCMD_RUNNING))
        powered = int(s.PWRSts) != 0 if hasattr(s, "PWRSts") else True
        return AxisStatus(
            position_um=float(s.CurPosition),
            moving=moving,
            powered=powered,
            at_lower_limit=bool(gpio & int(self._ximc.GPIOFlags.STATE_LEFT_EDGE)),
            at_upper_limit=bool(gpio & int(self._ximc.GPIOFlags.STATE_RIGHT_EDGE)),
        )

    def stop(self) -> None:
        self.axis.command_sstp()

    def set_position(self, position_um: float) -> None:
        if position_um != 0:
            raise NotImplementedError("XIMC backend can only zero the position")
        self.axis.command_zero()

    def power(self, on: bool) -> None:
        if not on:
            self.axis.command_power_off()
        # power comes back automatically on the next move

    def home(self, timeout_s: float = 120.0) -> None:
        self.axis.command_homezero()
        self.wait(timeout_s)

    def close(self) -> None:
        self.axis.close_device()
