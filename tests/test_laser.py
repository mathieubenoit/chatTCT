import pytest

from chattct.laser import TempSensor, sim_laser
from chattct.laser import protocol as P

SEQ = """freq: 0

seqLength: 16

CH number: 2

CH1:
AA AA AA AA 00 00 00 00 00 00 00 00 00 00 00 00 ;
0F 03 0F 03 0F 03 0F 03 0F 03 0F 03 0F 03 0F 03 ;
0F 03 0F 03 0F 03 0F 03 0F 03 0F 03 0F 03 0F 03 ;
0F 03 0F 03 0F 03 0F 03 0F 03 0F 03 0F 03 0F 3C ;

CH2:
AA AA 00 01 00 00 00 00 00 00 00 00 00 00 00 00 ;
"""


def test_report_layout():
    r = P.report(P.Cmd.TIMING, P.u16(0x1234))
    assert len(r) == 65
    assert r[:4] == bytes([0, 0x63, 0x34, 0x12])
    assert set(r[4:]) == {0}


def test_frequency_word_matches_dll_formula():
    # n = (500e6/f - 440)/180 + 1, truncated
    assert P.frequency_word(1000) == 2776
    assert P.frequency_word(500_000) == 4
    with pytest.raises(ValueError):
        P.frequency_word(10)


def test_pulse_and_dac():
    assert P.pulse_word(4000) == 19
    assert P.dac_code(1650) == 512
    assert P.dac_code(0) == 0
    with pytest.raises(ValueError):
        P.dac_code(4000)


def test_adc_and_temperature():
    data = bytes([0x00, 0x08, 0x00, 0x04, 0x62, 0x01]) + bytes(58)
    adc = P.parse_adc(data)
    assert adc.ch1_mv == pytest.approx(1650.0)
    assert adc.ch3_mv == pytest.approx(0x162 * 3300 / 4096)
    assert TempSensor.MCP9700.to_celsius(750) == pytest.approx(25.0)
    assert TempSensor.LM35.to_celsius(250) == pytest.approx(25.0)


def test_laser_on_off_sequence_matches_vendor():
    laser = sim_laser()
    laser.set_frequency(1000)
    assert laser._t.commands() == [0x63, 0x5B]
    assert laser.read_state() is True
    laser.off()
    assert laser._t.commands()[-2:] == [0x5A, 0x04]
    assert laser.read_state() is False


def test_temperature_round_trip():
    laser = sim_laser(temperature_c=31.0, sensor=TempSensor.MCP9700)
    assert laser.temperature() == pytest.approx(31.0, abs=0.1)


def test_sequence_file_parse_and_reports():
    seq = P.parse_sequence_file(SEQ)
    assert seq.seq_length == 16
    assert len(seq.channels) == 2
    assert len(seq.channels[0]) == 64 and len(seq.channels[1]) == 16
    reps = P.sequence_reports(seq)
    cmds = [r[1] for r in reps]
    assert cmds == [0x01, 0x0B, 0x0A, 0x0C, 0x15]
    assert reps[0][2:5] == bytes([16, 0, 0])
