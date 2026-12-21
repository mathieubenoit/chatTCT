"""Run a scan and write it to HDF5 point by point."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path

import h5py
import numpy as np

from .. import __version__
from ..analysis import pulse_metrics
from ..errors import ConfigError
from ..jobs import Job
from .grid import ScanSpec


def check_scan(setup, spec: ScanSpec) -> None:
    """Refuse scans that leave the stage limits, exceed the bias limit or are too large."""
    if spec.n_points > setup.cfg["safety"]["max_scan_points"]:
        raise ConfigError(f"scan has {spec.n_points} points, above safety.max_scan_points")
    for axis, (lo, hi) in spec.bounds().items():
        if axis not in setup.stage.axes:
            if (lo, hi) != (0.0, 0.0):
                raise ConfigError(f"scan moves axis {axis}, which is not configured")
            continue
        a = setup.stage[axis]
        a.check_target(lo)
        a.check_target(hi)
    for v in spec.bias_v or []:
        setup.bias.check(v)
        if abs(v) > setup.cfg["safety"]["confirm_above_v"]:
            from ..setup import ConfirmationRequired

            raise ConfirmationRequired(f"scan uses {v} V, above the confirmation threshold")


def default_path(setup, spec: ScanSpec) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", spec.sample or "scan")
    return setup.data_dir / f"{stamp}_{name}.h5"


class LiveScan:
    """In-memory copy of a running scan's per-point results, for live maps.

    Arrays have the file's shape (bias, z, y, x); points not measured yet are NaN.
    ``setup.live_scan`` holds the latest one.
    """

    def __init__(self, spec: ScanSpec, channels, path: Path):
        self.spec = spec
        self.path = str(path)
        self.channels = list(channels)
        self.amplitude_mv = {ch: np.full(spec.shape, np.nan, dtype="f4") for ch in channels}
        self.charge_mv_ns = {ch: np.full(spec.shape, np.nan, dtype="f4") for ch in channels}
        self.axes_um = {"x": spec.x0_um + spec.dx_um * np.arange(spec.nx),
                        "y": spec.y0_um + spec.dy_um * np.arange(spec.ny),
                        "z": spec.z0_um + spec.dz_um * np.arange(spec.nz)}
        self.last_index: tuple | None = None
        self.points_done = 0

    @classmethod
    def from_file(cls, path: str | Path) -> "LiveScan":
        """Load the maps of a saved scan file (to view it like a running one)."""
        with h5py.File(path) as f:
            spec = ScanSpec.from_dict(json.loads(f.attrs["spec"]))
            chans = sorted(int(k[2:]) for k in f["amplitude_mv"])
            ls = cls(spec, chans, Path(path))
            for ch in chans:
                ls.amplitude_mv[ch][...] = f[f"amplitude_mv/ch{ch}"][()]
                ls.charge_mv_ns[ch][...] = f[f"charge_mv_ns/ch{ch}"][()]
            ls.points_done = int(f.attrs.get("points_done", 0))
        return ls


def _instrument_info(setup) -> dict:
    info = {}
    for name in ("laser", "stage", "bias", "digitizer"):
        if not setup.connected(name):
            info[name] = "not connected"
            continue
        dev = getattr(setup, name)
        try:
            info[name] = dev.info() if hasattr(dev, "info") else {"backend": setup.cfg[name].get("backend")}
        except Exception as exc:
            info[name] = f"unavailable: {exc}"
        if isinstance(info[name], dict) and getattr(dev, "idn", None):
            info[name]["idn"] = dev.idn
    return info


def write_metadata(path: Path, meta: dict) -> Path:
    """JSON sidecar next to the HDF5 file, readable without HDF5 tools."""
    side = path.with_suffix(".json")
    side.write_text(json.dumps(meta, indent=2, default=str))
    return side


def run_scan(setup, spec: ScanSpec, job: Job | None = None, path: str | Path | None = None,
             confirmed: bool = False) -> dict:
    """Acquire every point of ``spec``. Returns a summary with the file path."""
    try:
        check_scan(setup, spec)
    except Exception as exc:
        from ..setup import ConfirmationRequired

        if not (confirmed and isinstance(exc, ConfirmationRequired)):
            raise
    path = Path(path) if path else default_path(setup, spec)
    path.parent.mkdir(parents=True, exist_ok=True)
    chans = setup.digitizer.channels
    shape = spec.shape
    live = LiveScan(spec, chans, path)
    setup.live_scan = live
    setup.log("scan_start", path=str(path), spec=spec.as_dict())
    t0 = time.time()
    meta = {"software": f"ChatTCT {__version__}", "data_file": path.name, "sample": spec.sample,
            "comment": spec.comment, "started": datetime.now().isoformat(), "finished": None,
            "points_planned": spec.n_points, "points_done": 0, "shape_order": "bias, z, y, x",
            "shape": list(shape), "channels": list(chans), "spec": spec.as_dict(),
            "instruments": _instrument_info(setup), "config": setup.cfg}
    write_metadata(path, meta)
    with h5py.File(path, "w") as f:
        f.attrs["software"] = f"ChatTCT {__version__}"
        f.attrs["started"] = datetime.now().isoformat()
        f.attrs["spec"] = json.dumps(spec.as_dict())
        f.attrs["config"] = json.dumps(setup.cfg, default=str)
        f.attrs["digitizer"] = json.dumps(setup.digitizer.info(), default=str)
        f.attrs["shape_order"] = "bias, z, y, x"
        waves = None
        pos = f.create_dataset("position_um", shape + (3,), "f8", fillvalue=np.nan)
        bias_v = f.create_dataset("bias_v", shape, "f8", fillvalue=np.nan)
        cur = f.create_dataset("current_a", shape, "f8", fillvalue=np.nan)
        temp = f.create_dataset("laser_temp_c", shape, "f4", fillvalue=np.nan)
        tstamp = f.create_dataset("timestamp", shape, "f8", fillvalue=np.nan)
        amp = {ch: f.create_dataset(f"amplitude_mv/ch{ch}", shape, "f4", fillvalue=np.nan) for ch in chans}
        charge = {ch: f.create_dataset(f"charge_mv_ns/ch{ch}", shape, "f4", fillvalue=np.nan) for ch in chans}
        done = 0
        current_bias = None
        try:
            for idx, v, (x, y, z) in spec.points():
                if job:
                    job.update(done / spec.n_points, f"point {done + 1}/{spec.n_points}")
                if v is not None and v != current_bias:
                    setup.bias.output(True)
                    setup.bias.ramp_to(v)
                    current_bias = v
                targets = {a: p for a, p in zip("xyz", (x, y, z)) if a in setup.stage.axes}
                setup.stage.move_to(**targets)
                if spec.settle_s:
                    time.sleep(spec.settle_s)
                wf = setup.digitizer.acquire(spec.averages)
                setup.last = wf
                if waves is None:
                    n = len(wf.time_ns)
                    f.create_dataset("time_ns", data=wf.time_ns)
                    waves = {ch: f.create_dataset(f"waveforms/ch{ch}", shape + (n,), "f4",
                                                  chunks=(1, 1, 1, 1, n), compression="gzip",
                                                  compression_opts=4) for ch in chans}
                for ch in chans:
                    waves[ch][idx] = wf.channel(ch)
                    m = pulse_metrics(wf.time_ns, wf.channel(ch))
                    amp[ch][idx] = m.amplitude_mv
                    charge[ch][idx] = m.charge_mv_ns
                    live.amplitude_mv[ch][idx] = m.amplitude_mv
                    live.charge_mv_ns[ch][idx] = m.charge_mv_ns
                live.last_index = idx
                st = setup.stage.position()
                pos[idx] = [st.get(a, np.nan) for a in "xyz"]
                r = setup.bias.measure()
                bias_v[idx] = r.voltage_v
                cur[idx] = r.current_a
                try:
                    temp[idx] = setup.laser.temperature()
                except Exception:
                    pass
                tstamp[idx] = time.time()
                done += 1
                live.points_done = done
        finally:
            f.attrs["points_done"] = done
            f.attrs["finished"] = datetime.now().isoformat()
            meta.update(finished=f.attrs["finished"], points_done=done,
                        duration_s=round(time.time() - t0, 2),
                        state="complete" if done == spec.n_points else "stopped early")
            write_metadata(path, meta)
            setup.log("scan_end", path=str(path), points_done=done)
    return {"path": str(path), "points": done, "shape": list(shape),
            "duration_s": round(time.time() - t0, 2)}
