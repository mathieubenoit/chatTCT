"""Particulars laser driver."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Protocol

from ..errors import DeviceError, DeviceNotFound
from . import protocol as P


class HidTransport(Protocol):
    """Minimal HID transport: what the driver needs from hidapi."""

    def write(self, data: bytes) -> int: ...
    def read(self, size: int, timeout_ms: int) -> bytes: ...
    def close(self) -> None: ...


class HidapiTransport:
    """Transport over the ``hidapi`` Python package (hidraw or libusb backend)."""

    def __init__(self, vendor_id: int = P.VENDOR_ID, product_id: int = P.PRODUCT_ID,
                 serial: str | None = None, path: bytes | None = None):
        try:
            import hid
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise DeviceNotFound("the 'hidapi' package is needed: pip install hidapi") from exc
        self._dev = hid.device()
        try:
            if path is not None:
                self._dev.open_path(path)
            else:
                self._dev.open(vendor_id, product_id, serial)
        except (OSError, IOError) as exc:
            raise DeviceNotFound(
                f"laser {vendor_id:04x}:{product_id:04x} not found or not accessible "
                "(is it plugged in and not open in another program? On Linux, is the udev rule installed?)"
            ) from exc

    @staticmethod
    def enumerate(vendor_id: int = P.VENDOR_ID, product_id: int = P.PRODUCT_ID) -> list[dict]:
        import hid

        return list(hid.enumerate(vendor_id, product_id))

    def write(self, data: bytes) -> int:
        n = self._dev.write(list(data))
        if n < 0:
            raise DeviceError("HID write to laser failed")
        return n

    def read(self, size: int, timeout_ms: int) -> bytes:
        return bytes(self._dev.read(size, timeout_ms))

    def close(self) -> None:
        self._dev.close()


class ParticularsLaser:
    """High-level control of a Particulars pulsed laser.

    Timings (sleeps between commands) copy the vendor DLL, which the firmware
    may rely on.
    """

    def __init__(self, transport: HidTransport, temp_sensor: P.TempSensor = P.TempSensor.LM35,
                 read_timeout_ms: int = 2000):
        self._t = transport
        self._lock = threading.RLock()
        self.temp_sensor = temp_sensor
        self.read_timeout_ms = read_timeout_ms
        self.frequency_hz: float | None = None
        self.dac_mv: float | None = None
        self._enabled = False

    @classmethod
    def open(cls, serial: str | None = None, **kwargs) -> "ParticularsLaser":
        return cls(HidapiTransport(serial=serial), **kwargs)

    # -- low level ---------------------------------------------------------------
    def send(self, cmd: int, payload: bytes = b"", sleep_s: float = 0.0) -> None:
        with self._lock:
            self._t.write(P.report(cmd, payload))
            if sleep_s:
                time.sleep(sleep_s)

    def _read(self) -> bytes:
        data = self._t.read(P.INPUT_SIZE, self.read_timeout_ms)
        if not data:
            raise DeviceError("no answer from laser (read timed out)")
        return data

    # -- operations ---------------------------------------------------------------
    def clear(self) -> None:
        self.send(P.Cmd.CLEAR_MCU)

    def set_frequency(self, frequency_hz: float) -> None:
        """Set the repetition rate and start pulsing (vendor ``SetFrequency``)."""
        word = P.frequency_word(frequency_hz)
        with self._lock:
            self.send(P.Cmd.TIMING, P.u16(word), sleep_s=0.05)
            self.send(P.Cmd.SEQ_ENABLE)
            self.frequency_hz = float(frequency_hz)
            self._enabled = True

    def on(self, frequency_hz: float | None = None) -> None:
        freq = frequency_hz or self.frequency_hz
        if freq is None:
            raise ValueError("no frequency given and none set before")
        self.set_frequency(freq)

    def off(self) -> None:
        """Stop pulsing (vendor ``LASERTurnOff``)."""
        with self._lock:
            self.send(P.Cmd.SEQ_DISABLE, sleep_s=0.1)
            self.send(P.Cmd.LASER_OFF)
            self._enabled = False

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_pulse_duration(self, pulse_ps: int) -> None:
        self.send(P.Cmd.TIMING, P.u16(P.pulse_word(pulse_ps)), sleep_s=0.05)

    def enable_dac(self, enable: bool = True) -> None:
        self.send(P.Cmd.DAC_ENABLE if enable else P.Cmd.DAC_DISABLE)

    def set_dac(self, millivolts: float) -> None:
        """Set the DAC that controls pulse amplitude/width (0-3300 mV)."""
        self.send(P.Cmd.DAC_SET, P.u16(P.dac_code(millivolts)))
        self.dac_mv = float(millivolts)

    def external_trigger(self, enable: bool) -> None:
        self.send(P.Cmd.EXT_INT_ENABLE if enable else P.Cmd.EXT_INT_DISABLE)

    def timer_interrupt(self, enable: bool, period_ms: int | None = None) -> None:
        with self._lock:
            if period_ms is not None:
                self.send(P.Cmd.RIT_PERIOD, P.u32(P.rit_ticks(period_ms)))
            self.send(P.Cmd.RIT_ENABLE if enable else P.Cmd.RIT_DISABLE)

    def read_adc(self) -> P.AdcReading:
        with self._lock:
            self.send(P.Cmd.ADC_ACQUIRE, b"\x01", sleep_s=0.05)
            return P.parse_adc(self._read())

    def temperature(self) -> float:
        """Laser head temperature in degC."""
        return self.read_adc().temperature(self.temp_sensor)

    def read_state(self) -> bool:
        with self._lock:
            return P.parse_laser_on(self._read())

    def load_sequence(self, path: str | Path, mode: int | None = None) -> P.SequenceFile:
        """Upload a pulse-sequence file. Experimental: the chunking is unverified."""
        seq = P.parse_sequence_file(Path(path).read_text())
        with self._lock:
            for rep in P.sequence_reports(seq):
                self._t.write(rep)
                time.sleep(0.02 if rep[1] != P.Cmd.SEQ_CHUNK_DONE else 0.2)
            if mode is not None:
                time.sleep(0.1)
                self.send(P.Cmd.SEQ_MODE, bytes([mode & 0xFF]))
        return seq

    def status(self) -> dict:
        return {
            "enabled": self._enabled,
            "frequency_hz": self.frequency_hz,
            "dac_mv": self.dac_mv,
            "temp_sensor": self.temp_sensor.value,
        }

    def close(self) -> None:
        self._t.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
