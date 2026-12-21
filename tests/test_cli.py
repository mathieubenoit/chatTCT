from chattct.cli import main


def test_cli_sim_roundtrip(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CHATTCT_CONFIG", str(tmp_path / "none.toml"))
    cfg = tmp_path / "c.toml"
    cfg.write_text(f"[setup]\nsimulate = true\ndata_dir = '{tmp_path}'\n")  # literal string: Windows paths have backslashes
    assert main(["-c", str(cfg), "stage", "move", "x=10", "y=-5"]) == 0
    assert '"x": 10.0' in capsys.readouterr().out
    assert main(["-c", str(cfg), "bias", "set", "-1000"]) == 2
    spec = tmp_path / "s.toml"
    spec.write_text("[scan]\nnx = 3\ndx_um = 5\naverages = 2\n")
    assert main(["-c", str(cfg), "scan", str(spec)]) == 0
    assert list(tmp_path.glob("*.h5"))
