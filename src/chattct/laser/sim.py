"""Simulated laser firmware, for tests and dry runs."""

from __future__ import annotations

from . import protocol as P
from .device import ParticularsLaser


class SimLaserTransport:
    """Records every report and answers ADC/state reads like the firmware would."""

    def __init__(self, temperature_c: float = 25.0, sensor: P.TempSensor = P.TempSensor.LM35):
        self.sent: list[bytes] = []
        self.pulsing = False
        self.temperature_c = temperature_c
        self.sensor = sensor
        self.ch1_mv = 1000.0
        self.ch2_mv = 500.0
        self.closed = False

    def write(self, data: bytes) -> int:
        if len(data) != P.REPORT_SIZE:
            raise ValueError(f"bad report length {len(data)}")
        self.sent.append(bytes(data))
        cmd = data[1]
        if cmd == P.Cmd.SEQ_ENABLE:
            self.pulsing = True
        elif cmd in (P.Cmd.SEQ_DISABLE, P.Cmd.LASER_OFF):
            self.pulsing = False
        return len(data)

    def _raw(self, mv: float) -> int:
        return max(0, min(4095, round(mv * P.ADC_FULL_SCALE / P.ADC_REF_MV)))

    def read(self, size: int, timeout_ms: int) -> bytes:
        if self.sensor is P.TempSensor.MCP9700:
            t_mv = self.temperature_c * 10 + 500
        else:
            t_mv = self.temperature_c * 10
        buf = bytearray(size)
        for i, mv in enumerate((self.ch1_mv, self.ch2_mv, t_mv)):
            raw = self._raw(mv)
            buf[2 * i] = raw & 0xFF
            buf[2 * i + 1] = raw >> 8
        buf[6] = 1 if self.pulsing else 0
        return bytes(buf)

    def close(self) -> None:
        self.closed = True

    def commands(self) -> list[int]:
        return [r[1] for r in self.sent]


def sim_laser(**kwargs) -> ParticularsLaser:
    transport = SimLaserTransport(**kwargs)
    return ParticularsLaser(transport, temp_sensor=transport.sensor)
