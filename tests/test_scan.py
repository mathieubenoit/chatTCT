from pathlib import Path
import h5py
import numpy as np
import pytest

from chattct.config import load_config
from chattct.scan import LiveScan, ScanSpec, adaptive_line_scan, find_edge, find_signal, focus, run_scan
from chattct.setup import ConfirmationRequired, Setup


@pytest.fixture
def setup(tmp_path):
    cfg = load_config(overrides={"setup": {"simulate": True, "data_dir": str(tmp_path)},
                                 "sim": {"focus_z_um": 120.0, "edge_x_um": 0.0}})
    with Setup(cfg) as s:
        s.laser.on(1000)
        s.set_bias(-100)
        yield s


def test_grid_snake_and_rotation():
    spec = ScanSpec(nx=3, ny=2, dx_um=10, dy_um=5, snake=True,
                    rotation=[[0, -1, 0], [1, 0, 0], [0, 0, 1]], translation_um=[100, 0, 0])
    pts = list(spec.points())
    assert [p[0][3] for p in pts] == [0, 1, 2, 2, 1, 0]
    # x=10 in sample coordinates -> (100, 10) on the stage after the 90 degree rotation
    assert pts[1][2] == pytest.approx((100, 10, 0))


def test_scan_writes_hdf5(setup, tmp_path):
    spec = ScanSpec(x0_um=-60, dx_um=20, nx=7, z0_um=120, averages=5, bias_v=[-50, -100], sample="T1")
    res = run_scan(setup, spec)
    assert res["points"] == 14
    with h5py.File(res["path"]) as f:
        assert f["waveforms/ch1"].shape == (2, 1, 1, 7, 1024)
        amp = f["amplitude_mv/ch1"][1, 0, 0]
        assert abs(amp[0]) < 5 and amp[-1] < -40
        assert np.allclose(f["bias_v"][0], -50)
        live = setup.live_scan
        assert live.points_done == 14
        assert np.allclose(live.amplitude_mv[1], f["amplitude_mv/ch1"][()])
    loaded = LiveScan.from_file(res["path"])
    assert np.allclose(loaded.charge_mv_ns[1], live.charge_mv_ns[1], equal_nan=True)
    assert loaded.axes_um["x"][-1] == 60


def test_scan_respects_limits(setup):
    with pytest.raises(Exception):
        run_scan(setup, ScanSpec(x0_um=0, dx_um=10000, nx=5))
    setup.cfg["safety"]["confirm_above_v"] = 50
    with pytest.raises(ConfirmationRequired):
        run_scan(setup, ScanSpec(bias_v=[-80]))


def test_find_edge(setup):
    setup.move(z=120)
    r = find_edge(setup, "x", -60, 60, 4, averages=10)
    assert r["found"]
    assert r["edge_um"] == pytest.approx(0, abs=4)
    assert r["width_10_90_um"] == pytest.approx(2.563 * 8, rel=0.4)


def test_focus_finds_waist(setup):
    r = focus(setup, -380, 620, 100, edge_start=-80, edge_stop=80, edge_step=4, averages=10)
    assert r["found"]
    assert r["focus_z_um"] == pytest.approx(120, abs=110)
    assert setup.stage["z"].position_um == pytest.approx(r["focus_z_um"])


def test_find_signal(setup):
    setup.move(z=120)
    r = find_signal(setup, (-400, 400), (-4000, -2400), 400, averages=5)
    assert not r["found"]  # the simulated sample spans y = -2000 ... 2000
    r = find_signal(setup, (-400, 400), (-200, 200), 200, averages=5)
    assert r["found"] and r["best_um"]["x"] > 0


def test_adaptive_line_scan_concentrates_points_at_edge(setup):
    setup.move(z=120)
    r = adaptive_line_scan(setup, "x", -200, 200, 50, 2, averages=10)
    xs = np.array(r["position_um"])
    near = np.sum(np.abs(xs) < 25)
    assert near >= 6 and r["points"] < 60


def test_working_folder_and_metadata_sidecar(setup, tmp_path):
    import json

    new = setup.set_data_dir(tmp_path / "run7", source="test")
    res = run_scan(setup, ScanSpec(x0_um=0, dx_um=10, nx=3, averages=1, sample="S1", comment="hi"))
    assert Path(res["path"]).parent == new
    meta = json.loads(Path(res["path"]).with_suffix(".json").read_text())
    assert meta["sample"] == "S1" and meta["points_done"] == 3 and meta["state"] == "complete"
    assert meta["instruments"]["bias"] == {"backend": "sim"}
    assert (new / "actions.jsonl").exists()
    assert setup.status()["data_dir"] == str(new)
