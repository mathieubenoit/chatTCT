"""MCP server: lets an LLM client (Claude Code, Claude Desktop) operate the setup.

Run with ``chattct mcp --config setup.toml`` (add ``--simulate`` to try it
without hardware). Every tool goes through ``Setup``, so the same hard limits
apply as in the GUI; in addition the model may never set a bias above
``safety.confirm_above_v`` unless ``safety.mcp_allow_confirm = true``.
Every call is written to ``<data_dir>/actions.jsonl`` with ``source = "mcp"``.
"""

from __future__ import annotations

import functools
import threading
import time
from pathlib import Path

import h5py
import numpy as np

from .scan import (ScanSpec, adaptive_line_scan, find_edge, find_signal, focus, line_scan,
                   run_scan)
from .setup import ConfirmationRequired, Setup

INSTRUCTIONS = """\
You are operating a scanning transient-current technique (TCT) setup: a pulsed
laser focused on a semiconductor sensor that sits on an x-y-z stage, a bias
supply on the sensor, and a digitizer (DRS4 board or oscilloscope) recording
the induced current pulse.

Units: positions in micrometers (um), bias in volts, signal in mV.
Typical workflow to set up a new sample:
0. If get_status shows an instrument as not connected, call find_devices to see
   what is plugged in, then connect_instrument (tell the user what you changed).
1. get_status. Check limits, bias, laser.
2. laser_on, set_bias to the operating voltage (ramped automatically).
3. start_find_signal over the area where the sample should be (coarse step,
   e.g. 200 um), then poll job_status.
4. start_find_edge across the sensor edge, then start_focus around it.
5. Then line scans, adaptive scans or full grid scans (start_scan).
Long operations return a job id: poll job_status every few seconds; never start
a second job while one runs. Call safe_state if anything looks wrong.
Bias above the confirmation threshold must be set by the human, not by you.
"""


def _server_class():
    try:
        from mcp.server.mcpserver import MCPServer  # mcp >= 2

        return MCPServer
    except ImportError:
        from mcp.server.fastmcp import FastMCP  # mcp 1.x

        return FastMCP


def _downsample(t: np.ndarray, w: np.ndarray, n: int = 128) -> dict:
    idx = np.linspace(0, len(t) - 1, min(n, len(t))).astype(int)
    return {"time_ns": np.round(t[idx], 3).tolist(), "mv": np.round(w[idx], 2).tolist()}


def _no_looser_limits(old: dict, new: dict) -> dict:
    """Merge ``new`` into ``old`` but never widen a safety limit (the model may only tighten them)."""
    out = {**old, **new}
    for key in ("max_abs_v", "compliance_a"):
        if key in old and key in new:
            out[key] = min(abs(new[key]), old[key])
    for axis in ("x", "y", "z"):
        if isinstance(old.get(axis), dict) and isinstance(new.get(axis), dict):
            o, a = old[axis], {**old[axis], **new[axis]}
            if "min_um" in o:
                a["min_um"] = max(a["min_um"], o["min_um"])
            if "max_um" in o:
                a["max_um"] = min(a["max_um"], o["max_um"])
            out[axis] = a
    return out


def _short(obj, limit: int = 300) -> str:
    """Compact one-line rendering for the activity log (waveforms and maps are left out)."""
    if isinstance(obj, dict):
        obj = {k: ("..." if k in ("waveform", "amplitude_mv", "config") else v) for k, v in obj.items()}
    text = str(obj)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def build_server(setup: Setup):
    server = _server_class()(name="chattct", instructions=INSTRUCTIONS)
    S = "mcp"

    def tool(fn):
        """Register ``fn`` as a tool and record every call (arguments, outcome, duration)."""

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            t0 = time.monotonic()
            try:
                result = fn(*args, **kwargs)
            except Exception as exc:
                setup.log("mcp_call", level="error", source=S, tool=fn.__name__, args=_short(kwargs),
                          ok=False, error=f"{type(exc).__name__}: {exc}",
                          ms=round((time.monotonic() - t0) * 1000))
                raise
            setup.log("mcp_call", source=S, tool=fn.__name__, args=_short(kwargs), ok=True,
                      result=_short(result), ms=round((time.monotonic() - t0) * 1000))
            return result

        return server.tool()(wrapper)

    def job_started(job) -> dict:
        return {"job_id": job.id, "name": job.name, "state": job.state,
                "hint": "poll job_status(job_id) until state is done, failed or cancelled"}

    @tool
    def get_status() -> dict:
        """Positions, travel limits, laser state and temperature, bias reading and limits, digitizer info, running job."""
        return setup.status()

    @tool
    def find_devices() -> dict:
        """Probe USB/VISA for lasers, uSMC and XIMC stage controllers, VISA instruments (bias supply) and DRS4 boards."""
        return setup.find_devices()

    @tool
    def connect_instrument(name: str, settings: dict | None = None) -> dict:
        """(Re)connect one instrument: laser, stage, bias or digitizer. `settings` replaces that
        config section (e.g. {"backend": "keithley2400", "resource": "GPIB0::24::INSTR", ...});
        omit it to retry with the current configuration. Safety limits stay in force."""
        if settings is not None:
            settings = _no_looser_limits(setup.cfg[name], settings)
        setup.connect(name, settings, source=S)
        return setup.connections()

    @tool
    def laser_on(frequency_hz: float = 1000.0) -> dict:
        """Start the laser pulsing at the given repetition rate (43 Hz - 500 kHz)."""
        return setup.laser_on(frequency_hz, source=S)

    @tool
    def laser_off() -> dict:
        """Stop the laser."""
        return setup.laser_off(source=S)

    @tool
    def laser_set_dac(millivolts: float) -> dict:
        """Set the laser driver DAC (0-3300 mV), which changes pulse amplitude/width."""
        return setup.laser_dac(millivolts, source=S)

    @tool
    def move_stage(x: float | None = None, y: float | None = None, z: float | None = None,
                   relative: bool = False) -> dict:
        """Move the stage (um). Absolute unless relative=True. Moves outside the configured limits are refused."""
        targets = {k: v for k, v in (("x", x), ("y", y), ("z", z)) if v is not None}
        if not targets:
            return {"position_um": setup.stage.position()}
        return {"position_um": setup.move(source=S, relative=relative, **targets)}

    @tool
    def home_axis(axis: str) -> dict:
        """Drive one axis (x, y or z) to its limit switch and define that as 0."""
        return {"position_um": setup.home(axis, source=S)}

    @tool
    def set_bias(volts: float) -> dict:
        """Ramp the sensor bias to `volts`. Values above the confirmation threshold are refused for the model; ask the human to set them."""
        allow = setup.cfg["safety"].get("mcp_allow_confirm", False)
        try:
            return setup.set_bias(volts, confirm=False, source=S)
        except ConfirmationRequired as exc:
            if allow:
                return setup.set_bias(volts, confirm=True, source=S)
            raise ConfirmationRequired(
                f"{exc}. The model may not confirm this; ask the user to set it from the GUI or CLI."
            ) from None

    @tool
    def bias_off() -> dict:
        """Ramp the bias to 0 V and switch the output off."""
        return setup.bias_off(source=S)

    @tool
    def acquire(averages: int = 100, channel: int | None = None, include_waveform: bool = True) -> dict:
        """Take an averaged waveform. Returns amplitude (mV, signed), charge, rise time, noise, SNR and a downsampled trace."""
        m = setup.acquire(averages, channel)
        if include_waveform and setup.last is not None:
            m["waveform"] = _downsample(setup.last.time_ns, setup.last.channel(m["channel"]))
        return m

    @tool
    def set_trigger(source: str | None = None, level_v: float | None = None,
                    negative_edge: bool | None = None, delay_ns: int | None = None) -> dict:
        """Digitizer trigger: source "ext" or "ch1".."ch4", level in V (+/-0.5), falling edge or not,
        delay in ns (shifts where the pulse sits in the window). Only given values change."""
        return setup.set_trigger(source, level_v, negative_edge, delay_ns, source=S)

    @tool
    def set_trigger_mode(mode: str, auto_ms: int | None = None) -> dict:
        """Digitizer trigger mode: "normal" waits for a real trigger; "auto" waits auto_ms (default 100)
        then reads out anyway; "software" never waits (baseline/noise only). acquire reports
        forced_triggers: events that were not real triggers."""
        return setup.set_trigger_mode(mode, auto_ms, source=S)

    @tool
    def start_find_signal(x_min: float, x_max: float, y_min: float, y_max: float, step: float = 200.0,
                          averages: int = 20) -> dict:
        """Coarse x-y raster to locate the sample; ends at the strongest signal. Returns a job id."""
        job = setup.jobs.start("find_signal", lambda j: find_signal(
            setup, (x_min, x_max), (y_min, y_max), step, averages, job=j))
        setup.log("start_find_signal", job=job.id, source=S)
        return job_started(job)

    @tool
    def start_find_edge(axis: str, start: float, stop: float, step: float = 2.0,
                        averages: int = 50) -> dict:
        """Line scan across a sensor edge; reports edge position and 10-90% width (beam size) and moves to the edge. Returns a job id."""
        job = setup.jobs.start("find_edge", lambda j: find_edge(
            setup, axis, start, stop, step, averages, job=j))
        setup.log("start_find_edge", job=job.id, axis=axis, source=S)
        return job_started(job)

    @tool
    def start_focus(z_start: float, z_stop: float, z_step: float, edge_axis: str = "x",
                    edge_start: float = -50.0, edge_stop: float = 50.0, edge_step: float = 2.0,
                    averages: int = 50) -> dict:
        """Find the z with the sharpest edge (best focus) and move there. Edge positions are absolute. Returns a job id."""
        job = setup.jobs.start("focus", lambda j: focus(
            setup, z_start, z_stop, z_step, edge_axis, edge_start, edge_stop, edge_step, averages, job=j))
        setup.log("start_focus", job=job.id, source=S)
        return job_started(job)

    @tool
    def start_line_scan(axis: str, start: float, stop: float, step: float, averages: int = 50) -> dict:
        """Measure signal amplitude along one axis. Returns a job id."""
        job = setup.jobs.start("line_scan", lambda j: line_scan(
            setup, axis, start, stop, step, averages, job=j))
        return job_started(job)

    @tool
    def start_adaptive_scan(axis: str, start: float, stop: float, coarse_step: float, min_step: float,
                            averages: int = 50, rel_change: float = 0.1) -> dict:
        """Line scan that adds points only where the signal changes quickly (edges, depletion boundary). Returns a job id."""
        job = setup.jobs.start("adaptive_scan", lambda j: adaptive_line_scan(
            setup, axis, start, stop, coarse_step, min_step, averages, rel_change, job=j))
        return job_started(job)

    @tool
    def start_scan(x0_um: float, dx_um: float, nx: int, y0_um: float = 0.0, dy_um: float = 1.0,
                   ny: int = 1, z0_um: float = 0.0, dz_um: float = 1.0, nz: int = 1,
                   bias_v: list[float] | None = None, averages: int = 100, sample: str = "",
                   comment: str = "") -> dict:
        """Full grid scan saved to HDF5 (waveforms of all channels at every point, optionally at several bias voltages). Returns a job id."""
        spec = ScanSpec(x0_um=x0_um, dx_um=dx_um, nx=nx, y0_um=y0_um, dy_um=dy_um, ny=ny,
                        z0_um=z0_um, dz_um=dz_um, nz=nz, bias_v=bias_v, averages=averages,
                        sample=sample, comment=comment)
        from .scan.engine import check_scan

        check_scan(setup, spec)  # refuse before starting
        job = setup.jobs.start("scan", lambda j: run_scan(setup, spec, job=j))
        setup.log("start_scan", job=job.id, spec=spec.as_dict(), source=S)
        return {**job_started(job), "points": spec.n_points}

    @tool
    def job_status(job_id: int | None = None) -> dict:
        """Progress and, when done, the result of a job (default: the running or latest job)."""
        if job_id is None:
            job = setup.jobs.current()
            if job is None:
                jobs = setup.jobs.list()
                return jobs[-1] if jobs else {"state": "none"}
            return job.summary()
        return setup.jobs.get(job_id).summary()

    @tool
    def cancel_job(job_id: int | None = None) -> dict:
        """Cancel the running job (stops motion and any bias ramp)."""
        job = setup.jobs.cancel(job_id)
        setup.log("cancel_job", job=job.id if job else None, source=S)
        return job.summary() if job else {"state": "none"}

    @tool
    def safe_state() -> dict:
        """Emergency: cancel jobs, stop the stage, ramp bias to 0 V, laser off."""
        setup.safe_state(source=S)
        return setup.status()

    @tool
    def list_scans(limit: int = 20) -> list[dict]:
        """Most recent scan files with their sample name and size."""
        files = sorted(setup.data_dir.glob("*.h5"), key=lambda p: p.stat().st_mtime, reverse=True)
        out = []
        for p in files[:limit]:
            with h5py.File(p) as f:
                out.append({"path": str(p), "points_done": int(f.attrs.get("points_done", 0)),
                            "started": f.attrs.get("started", ""),
                            "shape": list(f["bias_v"].shape)})
        return out

    @tool
    def scan_summary(path: str, channel: int = 1) -> dict:
        """Amplitude map (mV) of a saved scan, axes in um, for judging where the signal is."""
        p = Path(path)
        if p.parent.resolve() != setup.data_dir.resolve():
            raise ValueError("only scans in the data directory can be read")
        with h5py.File(p) as f:
            amp = f[f"amplitude_mv/ch{channel}"][()]
            pos = f["position_um"][()]
            return {"shape_order": "bias, z, y, x", "amplitude_mv": np.round(amp, 2).tolist(),
                    "x_um": np.round(pos[0, 0, 0, :, 0], 2).tolist(),
                    "y_um": np.round(pos[0, 0, :, 0, 1], 2).tolist(),
                    "z_um": np.round(pos[0, :, 0, 0, 2], 2).tolist(),
                    "bias_v": np.round(np.nanmean(f["bias_v"][()], axis=(1, 2, 3)), 2).tolist()}

    return server


def run(setup: Setup, transport: str = "stdio") -> None:
    if transport == "stdio":
        build_server(setup).run("stdio")
        return
    srv = HttpServer(setup)
    srv.serve_forever()


class HttpServer:
    """The MCP server over streamable HTTP, in a background thread (used by the GUI).

    It shares the GUI's ``Setup``, so the model and the person drive the same
    instruments with the same limits. Binds to ``[mcp] host`` (default 127.0.0.1,
    this computer only) and ``port`` (default 8765); the endpoint is ``/mcp``.
    """

    def __init__(self, setup: Setup, host: str | None = None, port: int | None = None):
        mc = setup.cfg.get("mcp", {})
        self.setup = setup
        self.host = host or mc.get("host", "127.0.0.1")
        self.port = int(port or mc.get("port", 8765))
        self.error: str | None = None
        self.requests = 0
        self.clients: dict[str, float] = {}  # client address -> last request time
        self._uv = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}/mcp"

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and self._uv and self._uv.started)

    def _app(self):
        server = build_server(self.setup)
        try:
            app = server.streamable_http_app(host=self.host)  # mcp >= 2
        except TypeError:  # mcp 1.x: host/port live in the settings
            server.settings.host, server.settings.port = self.host, self.port
            app = server.streamable_http_app()

        async def counting(scope, receive, send):  # note who talks to us
            if scope["type"] == "http":
                self.requests += 1
                client = scope.get("client") or ("?", 0)
                self.clients[str(client[0])] = time.time()
            await app(scope, receive, send)

        return counting

    def _config(self):
        import uvicorn

        return uvicorn.Config(self._app(), host=self.host, port=self.port, log_level="warning",
                              lifespan="on")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        import uvicorn

        self.error = None
        self._uv = uvicorn.Server(self._config())

        def serve():
            try:
                self._uv.run()
                if not self._uv.started and self.error is None:
                    self.error = f"could not listen on {self.host}:{self.port} (port in use?)"
            except BaseException as exc:  # uvicorn exits via SystemExit on bind errors
                self.error = f"{type(exc).__name__}: {exc}"
            self.setup.log("mcp_server_stopped", level="error" if self.error else "info",
                           url=self.url, error=self.error)

        self._thread = threading.Thread(target=serve, name="mcp-http", daemon=True)
        self._thread.start()
        for _ in range(100):  # wait up to 5 s for the socket
            if self._uv.started or not self._thread.is_alive():
                break
            time.sleep(0.05)
        if self._uv.started:
            self.setup.log("mcp_server_started", url=self.url)

    def stop(self) -> None:
        if self._uv is not None:
            self._uv.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=5)

    def serve_forever(self) -> None:
        import uvicorn

        self._uv = uvicorn.Server(self._config())
        self.setup.log("mcp_server_started", url=self.url)
        self._uv.run()
