from pathlib import Path

import pytest

from chattct.config import load_config, load_legacy_dat
from chattct.setup import ConfirmationRequired, Setup

LEGACY = """[General]
Sample name = "Spaghetti-T1"
T = 300.000000
Comment = "InfraRed laser focus"

[Movement parameters]
Nx = 100
dx = 2.500000
Nz = 20
dz = 50.000000
z0 = -500.000000
R11 = 1.000000
R22 = 1.000000
R33 = 1.000000
Time between moves = 0.500000

[Voltage Source 1]
Inc bias = 5.000000
Curr compl = 0.000100

[DRS]
Frequency = 5.000000
Average = 100
Trigger level = -0.378788
Trigger delay = 166.666667
Trigger edge = FALSE
"""


@pytest.fixture
def setup(tmp_path):
    cfg = load_config(overrides={"setup": {"simulate": True, "data_dir": str(tmp_path)}})
    with Setup(cfg) as s:
        yield s


def test_example_config_loads_and_simulates():
    cfg = load_config(Path(__file__).parents[1] / "examples/setup.toml", {"setup": {"simulate": True}})
    assert cfg["stage"]["backend"] == "sim" and cfg["bias"]["max_abs_v"] == 500
    Setup(cfg).close()


def test_legacy_dat_import(tmp_path):
    p = tmp_path / "Parameters_ScanningTCT.dat"
    p.write_text(LEGACY)
    d = load_legacy_dat(p)
    assert d["scan"]["nx"] == 100 and d["scan"]["dz_um"] == 50 and d["scan"]["z0_um"] == -500
    assert d["scan"]["averages"] == 100
    assert d["digitizer"]["trigger"]["delay_ns"] == 167
    assert d["scan"]["rotation"][1][1] == 1.0


def test_bias_confirmation_and_log(setup):
    setup.cfg["safety"]["confirm_above_v"] = 50
    setup.set_bias(-40)
    with pytest.raises(ConfirmationRequired):
        setup.set_bias(-60)
    setup.set_bias(-60, confirm=True)
    assert setup.status()["bias"]["voltage_v"] == -60
    log = (setup.data_dir / "actions.jsonl").read_text()
    assert log.count("set_bias") == 2


def test_sim_signal_follows_edge_and_bias(setup):
    setup.laser.on(1000)
    setup.set_bias(-100)
    setup.move(x=-100)
    assert abs(setup.acquire(20)["amplitude_mv"]) < 5
    setup.move(x=150)
    assert setup.acquire(20)["amplitude_mv"] < -50
    setup.safe_state()
    assert not setup.laser.enabled
    assert setup.status()["bias"]["output_on"] is False


def test_log_feed_records_actions_and_jobs(setup):
    start = setup.log_since(0)[-1][0]
    setup.laser_on(2000, source="gui")
    setup.jobs.start("noop", lambda j: 1).wait()
    actions = [r["action"] for _, r in setup.log_since(start)]
    assert actions[:1] == ["laser_on"] and "job_started" in actions and "job_done" in actions
    last = setup.log_since(0)[-1][0]
    setup.laser_off()
    assert [r["action"] for _, r in setup.log_since(last)] == ["laser_off"]
    setup.log("note", persist=False, text="not written to disk")
    assert "note" not in (setup.data_dir / "actions.jsonl").read_text()


def test_connect_disconnect_and_lenient(tmp_path):
    cfg = load_config(overrides={"setup": {"simulate": True, "data_dir": str(tmp_path)}})
    s = Setup(cfg, connect=False)
    assert not s.connected("laser")
    with pytest.raises(Exception, match="laser is not connected"):
        s.laser_on()
    s.safe_state()  # nothing connected: nothing to do, no error
    s.connect("laser")
    s.laser_on(1000)
    assert s.status()["connections"]["laser"]["connected"]
    s.disconnect("laser")
    assert "laser" not in s.status()
    bad = dict(cfg)
    bad["bias"] = {**cfg["bias"], "backend": "nonsense"}
    s2 = Setup(bad, connect="lenient")
    assert s2.connected("stage") and not s2.connected("bias")
    assert "nonsense" in s2.connection_errors["bias"]
    with pytest.raises(Exception):
        Setup(bad)


def test_config_toml_roundtrip_and_discovery(tmp_path):
    from chattct.config import save_config, tomllib
    from chattct.discovery import find_devices

    cfg = load_config(Path(__file__).parents[1] / "examples/setup.toml")
    p = save_config(cfg, tmp_path / "out.toml")
    assert tomllib.loads(p.read_text()) == cfg
    found = find_devices()
    assert set(found) == {"laser", "usmc", "ximc", "visa", "drs4"}  # lists or "unavailable: ..."


def test_find_devices_skips_buses_in_use(tmp_path):
    cfg = load_config(overrides={"setup": {"simulate": True, "data_dir": str(tmp_path)}})
    s = Setup(cfg)
    s.cfg["stage"]["backend"] = "usmc"  # pretend the connected stage is a uSMC one
    found = s.find_devices()
    assert found["usmc"].startswith("in use") and "ximc" in found
