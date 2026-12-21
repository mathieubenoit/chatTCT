"""Particulars laser USB-HID protocol: pure encode/decode helpers.

Derived from the vendor DLLs (``USBM3.dll``, ``PaLaserLV.dll``); see
``docs/protocols/laser-usb-hid.md``. Nothing here touches hardware, so every
function can be unit-tested.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field

VENDOR_ID = 0xC251
PRODUCT_ID = 0x2201

REPORT_SIZE = 65  # report id + 64 payload bytes
INPUT_SIZE = 64

ADC_REF_MV = 3300.0
ADC_FULL_SCALE = 4096
DAC_FULL_SCALE = 1024

MIN_FREQUENCY_HZ = 43.0
MAX_FREQUENCY_HZ = 500_000.0
MIN_PULSE_PS = 350
MAX_PULSE_PS = 4000


class Cmd(enum.IntEnum):
    SEQ_HEADER = 0x01
    CLEAR_MCU = 0x02
    SEQ_MODE = 0x03
    LASER_OFF = 0x04
    SEQ_CHUNK_DONE = 0x0A
    SEQ_DATA_BASE = 0x0B
    EXT_INT_ENABLE = 0x2F
    EXT_INT_DISABLE = 0x30
    SEQ_DISABLE = 0x5A
    SEQ_ENABLE = 0x5B
    DAC_ENABLE = 0x5C
    DAC_DISABLE = 0x5D
    DAC_SET = 0x5E
    RIT_DISABLE = 0x5F
    RIT_ENABLE = 0x60
    RIT_PERIOD = 0x61
    ADC_ACQUIRE = 0x62
    TIMING = 0x63


class TempSensor(enum.Enum):
    """Laser temperature sensors known to the vendor software."""

    LM35 = "LM35"  # 10 mV/degC, 0 degC at 0 mV
    MCP9700 = "MCP9700"  # 10 mV/degC, 0 degC at 500 mV

    def to_celsius(self, millivolts: float) -> float:
        if self is TempSensor.MCP9700:
            return (millivolts - 500.0) / 10.0
        return millivolts / 10.0


def report(cmd: int, payload: bytes = b"") -> bytes:
    """Build a 65-byte output report: report id 0, command, payload, zero padding."""
    if not 0 <= cmd <= 0xFF:
        raise ValueError(f"command out of range: {cmd}")
    if len(payload) > REPORT_SIZE - 2:
        raise ValueError(f"payload too long: {len(payload)} bytes")
    buf = bytes([0, cmd]) + payload
    return buf + bytes(REPORT_SIZE - len(buf))


def u16(value: int) -> bytes:
    if not 0 <= value <= 0xFFFF:
        raise ValueError(f"value does not fit in 16 bits: {value}")
    return value.to_bytes(2, "little")


def u32(value: int) -> bytes:
    if not 0 <= value <= 0xFFFFFFFF:
        raise ValueError(f"value does not fit in 32 bits: {value}")
    return value.to_bytes(4, "little")


def frequency_word(frequency_hz: float) -> int:
    """Timing word sent with ``Cmd.TIMING`` for a repetition frequency (``SetFrequency``)."""
    if not MIN_FREQUENCY_HZ <= frequency_hz <= MAX_FREQUENCY_HZ:
        raise ValueError(
            f"frequency {frequency_hz} Hz outside {MIN_FREQUENCY_HZ}-{MAX_FREQUENCY_HZ} Hz"
        )
    hz = int(frequency_hz)  # the DLL truncates the float to int first
    period = 500_000_000 // hz
    return int((period - 440.0) / 180.0 + 1.0)


def pulse_word(pulse_ps: int) -> int:
    """Timing word for a pulse duration in ps (``PaLaserLV_MCU_SetPulseDuration``)."""
    if not MIN_PULSE_PS <= pulse_ps <= MAX_PULSE_PS:
        raise ValueError(f"pulse duration {pulse_ps} ps outside {MIN_PULSE_PS}-{MAX_PULSE_PS} ps")
    return int((pulse_ps - 440) / 180)  # C integer division truncates towards zero


def dac_code(millivolts: float) -> int:
    """10-bit DAC code for a voltage in mV (3.3 V reference)."""
    if not 0 <= millivolts <= ADC_REF_MV:
        raise ValueError(f"DAC value {millivolts} mV outside 0-{ADC_REF_MV:.0f} mV")
    return int(int(millivolts) * DAC_FULL_SCALE / ADC_REF_MV)


def rit_ticks(period_ms: int) -> int:
    """Repetitive-interrupt-timer period in 25 MHz ticks."""
    return u32_check(period_ms * 25_000)


def u32_check(value: int) -> int:
    u32(value)
    return value


@dataclass(frozen=True)
class AdcReading:
    """The three 12-bit ADC channels of the laser driver, in mV."""

    ch1_mv: float
    ch2_mv: float
    ch3_mv: float

    def temperature(self, sensor: TempSensor) -> float:
        """Laser temperature in degC; the sensor sits on ADC channel 3."""
        return sensor.to_celsius(self.ch3_mv)


def parse_adc(data: bytes) -> AdcReading:
    """Decode the input report returned after ``Cmd.ADC_ACQUIRE``."""
    if len(data) < 6:
        raise ValueError(f"ADC report too short: {len(data)} bytes")
    raw = [data[i] | (data[i + 1] << 8) for i in (0, 2, 4)]
    mv = [r * ADC_REF_MV / ADC_FULL_SCALE for r in raw]
    return AdcReading(*mv)


def parse_laser_on(data: bytes) -> bool:
    """Decode the laser state from an input report (byte 6 == 1 means on)."""
    return len(data) > 6 and data[6] == 1


# --- pulse-sequence ("stream") files -------------------------------------------------


@dataclass
class SequenceFile:
    """Pulse sequence for the laser's hardware sequence mode."""

    frequency: int
    seq_length: int
    channels: list[bytes] = field(default_factory=list)


_HEX = re.compile(r"\b[0-9A-Fa-f]{2}\b")


def parse_sequence_file(text: str) -> SequenceFile:
    """Parse a stream file in the vendor format (see ``streamFile.txt``)."""
    freq = seq_len = n_ch = None
    channels: dict[int, bytearray] = {}
    current: int | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if low.startswith("freq:"):
            freq = int(line.split(":", 1)[1])
        elif low.startswith("seqlength:"):
            seq_len = int(line.split(":", 1)[1])
        elif low.startswith("ch number:"):
            n_ch = int(line.split(":", 1)[1])
        elif re.match(r"(?i)^ch\d+:", line):
            current = int(re.match(r"(?i)^ch(\d+):", line).group(1))
            channels[current] = bytearray()
        elif current is not None:
            data = line.split(";", 1)[0]
            channels[current].extend(int(h, 16) for h in _HEX.findall(data))
    if freq is None or seq_len is None or n_ch is None:
        raise ValueError("sequence file is missing freq:, seqLength: or CH number:")
    ordered = [bytes(channels.get(i, b"")) for i in range(1, n_ch + 1)]
    return SequenceFile(frequency=freq, seq_length=seq_len, channels=ordered)


CHUNK = 63


def sequence_reports(seq: SequenceFile) -> list[bytes]:
    """Reports that upload a sequence, in order.

    Reconstructed from ``USBM3.dll``; the exact chunking is not yet verified on
    hardware. Header first, then per channel 63-byte chunks sent with command
    ``0x0B + 10*channel + chunk``, each full chunk followed by ``SEQ_CHUNK_DONE``.
    """
    out = [report(Cmd.SEQ_HEADER, u16(seq.seq_length) + bytes([seq.frequency & 0xFF]))]
    for ch, data in enumerate(seq.channels):
        base = Cmd.SEQ_DATA_BASE + 10 * ch
        for k in range(0, max(len(data), 1), CHUNK):
            chunk = data[k : k + CHUNK]
            out.append(report(base + k // CHUNK, chunk))
            if len(chunk) == CHUNK:
                out.append(report(Cmd.SEQ_CHUNK_DONE))
    return out
