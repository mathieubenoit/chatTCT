import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
pytest.importorskip("pyqtgraph", exc_type=ImportError)

from PySide6 import QtWidgets  # noqa: E402

from chattct.config import load_config  # noqa: E402
from chattct.setup import Setup  # noqa: E402


def test_main_window_builds_and_refreshes(tmp_path):
    from chattct import gui

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    s = Setup(load_config(overrides={"setup": {"simulate": True, "data_dir": str(tmp_path)}}))
    s.laser.on(1000)
    s.acquire(5)
    w = gui.MainWindow(s)
    w.refresh()
    app.processEvents()
    assert "PULSING" in w.laser_lbl.text()
    assert w.metrics_lbl.text().startswith("amp")
    s.laser_off(source="test")
    w.refresh()
    assert "laser_off" in w.log_pane.text.toPlainText()
    w.close()
    s.close()


def test_init_tab_connects_and_saves(tmp_path):
    from chattct import gui
    from chattct.config import tomllib

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    s = Setup(load_config(overrides={"setup": {"simulate": True, "data_dir": str(tmp_path)}}), connect=False)
    w = gui.MainWindow(s)
    assert w.laser_lbl.text() == "not connected"
    w.init_tab.boxes["stage"].rows["z"]["on"].setChecked(False)
    w.init_tab.boxes["bias"].field("max_abs_v").setValue(50)  # hard limit
    w.init_tab.connect_all()
    app.processEvents()
    assert all(c["connected"] for c in s.connections().values())
    assert list(s.stage.axes) == ["x", "y"] and s.bias.max_abs_v == 50
    assert set(w.pos_lbl) == {"x", "y"}
    w.init_tab.disconnect("laser")
    assert not s.connected("laser") and w.laser_lbl.text() == "not connected"
    from chattct.config import save_config
    import copy
    cfg = copy.deepcopy(s.cfg)
    for name in ("laser", "stage", "bias", "digitizer"):
        cfg[name] = w.init_tab.section(name)
    saved = tomllib.loads(save_config(cfg, tmp_path / "c.toml").read_text())
    assert saved["bias"]["ammeter"]["backend"] == "none" and saved["bias"]["channel"] == "a"
    assert saved["digitizer"]["frequency_ghz"] == 5.0 and saved["digitizer"]["trigger"]["source"] == "ext"
    assert saved["stage"]["z"]["enabled"] is False and saved["bias"]["compliance_a"] == pytest.approx(1e-4)
    w.close()
    s.close()


def test_scan_map_shows_live_scan(tmp_path):
    import numpy as np

    from chattct import gui
    from chattct.scan import ScanSpec, run_scan
    from chattct.gui.scan_map import extract, plane_axes

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    s = Setup(load_config(overrides={"setup": {"simulate": True, "data_dir": str(tmp_path)}}))
    s.laser_on(1000)
    s.set_bias(-100)
    spec = ScanSpec(x0_um=-40, dx_um=20, nx=6, y0_um=-10, dy_um=10, ny=3, averages=2)
    assert plane_axes(spec) == ("x", "y")
    run_scan(s, spec)
    arr = extract(s.live_scan, "amplitude", 1, ("x", "y"))
    assert arr.shape == (6, 3) and np.all(arr >= 0) and arr[-1, 1] > arr[0, 1]
    w = gui.MainWindow(s)
    w.refresh()
    app.processEvents()
    assert w.scan_map.live is s.live_scan and w.scan_map.image.image.shape == (6, 3)
    w.scan_map.quantity.setCurrentIndex(1)  # integral: signed, so negative pulses give negative values
    assert np.nanmin(w.scan_map.image.image) < -10
    w.close()
    s.close()


def test_jogger_moves_at_speed_and_stops_at_limits(tmp_path):
    from chattct.gui.joystick import Jogger, speed_curve

    assert speed_curve(0.02) == 0 and speed_curve(1.0) == 1 and speed_curve(-1.0) == -1
    s = Setup(load_config(overrides={"setup": {"simulate": True, "data_dir": str(tmp_path)},
                                     "stage": {"x": {"min_um": -100.0, "max_um": 100.0}}}))
    j = Jogger(s)
    t = 0.0
    for _ in range(11):  # 1 s at 50 um/s
        j.update({"x": 50.0, "y": 0.0}, now=t)
        t += 0.1
    assert 50 <= s.stage["x"].position_um <= 50 + 50 * 0.3 + 1e-6
    for _ in range(50):  # keep pushing: stops at the limit
        j.update({"x": 500.0}, now=t)
        t += 0.1
    assert s.stage["x"].position_um == 100.0
    j.update({"x": 0.0}, now=t)
    assert not j.active
    assert any(r["action"] == "jog" for _, r in s.log_since(0))
    s.close()


def test_working_folder_widget(tmp_path):
    from chattct import gui

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    s = Setup(load_config(overrides={"setup": {"simulate": True, "data_dir": str(tmp_path)}}))
    w = gui.MainWindow(s)
    w.init_tab.folder.apply(str(tmp_path / "beamtime"))
    w.refresh()
    assert s.data_dir == tmp_path / "beamtime" and w.sc_folder.edit.text() == str(tmp_path / "beamtime")
    w.close()
    s.close()


def test_mcp_tab_runs_server_and_lists_calls(tmp_path):
    import socket

    from chattct import gui

    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    s = Setup(load_config(overrides={"setup": {"simulate": True, "data_dir": str(tmp_path)}}))
    w = gui.MainWindow(s)
    tab = w.mcp_tab
    tab.port.setValue(port)
    tab.start()
    try:
        assert "running at http://127.0.0.1" in tab.state_lbl.text()
        s.log("mcp_call", source="mcp", tool="laser_on", args="{'frequency_hz': 1000}", ok=True,
              result="{}", ms=3)
        w.refresh()
        assert tab.table.rowCount() == 1 and tab.table.item(0, 1).text() == "laser_on"
        assert f"--transport http chattct http://127.0.0.1:{port}/mcp" in tab.howto.toPlainText()
    finally:
        tab.stop()
    assert "stopped" in tab.state_lbl.text()
    w.close()
    s.close()


def test_waveform_trigger_controls_and_zoom(tmp_path):
    from chattct import gui

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    s = Setup(load_config(overrides={"setup": {"simulate": True, "data_dir": str(tmp_path)}}))
    s.laser.on(1000)
    s.acquire(5)
    w = gui.MainWindow(s)
    w.trig_src.setCurrentText("ch2")
    w.trig_delay.setValue(80)
    assert s.digitizer.trigger.source == "ch2" and s.digitizer.trigger.delay_ns == 80
    w.view_win.setCurrentText("20 ns")
    w.refresh()
    app.processEvents()
    x0, x1 = w.wave_plot.getViewBox().viewRange()[0]
    assert x1 - x0 == pytest.approx(20, abs=0.5)
    assert x0 < 60 < x1  # the simulated pulse starts at 60 ns
    w.view_win.setCurrentText("full")
    w.close()
    s.close()
