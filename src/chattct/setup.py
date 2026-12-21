"""``Setup``: the one object that owns the instruments.

The Python API, CLI, GUI and MCP server all go through a ``Setup``, so
safety limits and logging apply the same way everywhere.
"""

from __future__ import annotations

import json
import math
import threading
import time
from collections import deque
from pathlib import Path

from .analysis import pulse_metrics
from .bias import BiasLimitError, BiasSource, build_bias
from .config import load_config
from .digitizer import Digitizer, Waveforms, build_digitizer
from .errors import ChatTCTError
from .jobs import JobManager
from .laser import ParticularsLaser, TempSensor
from .stages import Stage3D, build_stage


class ConfirmationRequired(ChatTCTError):
    """The action needs explicit confirmation (e.g. high bias)."""


INSTRUMENTS = ("laser", "stage", "bias", "digitizer")


class NotConnected:
    """Stands in for an instrument that is not connected; any use raises a clear error."""

    def __init__(self, name: str, reason: str = ""):
        self._name = name
        self._reason = reason

    def __getattr__(self, attr):
        if attr.startswith("__"):
            raise AttributeError(attr)
        why = f" ({self._reason})" if self._reason else ""
        raise ChatTCTError(f"{self._name} is not connected{why}")

    def __bool__(self) -> bool:
        return False

    def close(self) -> None:
        pass


class Setup:
    def __init__(self, cfg: dict | None = None, connect: bool | str = True):
        """``connect``: True connects every instrument and raises on failure; ``"lenient"``
        tries each one and records failures in ``connection_errors``; False connects none
        (use :meth:`connect` later, e.g. from the GUI's Init tab)."""
        self.cfg = cfg if cfg is not None else load_config()
        self.simulated = bool(self.cfg["setup"].get("simulate"))
        self.data_dir = Path(self.cfg["setup"]["data_dir"]).expanduser()
        self.jobs = JobManager()
        self.jobs.on_cancel = self._emergency_stop_motion
        self.jobs.on_event = self._job_event
        self._log_lock = threading.Lock()
        # recent log records for live views (GUI log pane): (sequence number, record)
        self.recent_log: deque[tuple[int, dict]] = deque(maxlen=5000)
        self._log_seq = 0
        self.laser: ParticularsLaser = NotConnected("laser")
        self.stage: Stage3D = NotConnected("stage")
        self.bias: BiasSource = NotConnected("bias")
        self.digitizer: Digitizer = NotConnected("digitizer")
        self.connection_errors: dict[str, str] = {}
        self.config_path: str | None = None  # file the config came from, if any (for "save")
        self.last: Waveforms | None = None
        self.live_scan = None  # scan.engine.LiveScan of the running or latest scan
        if connect:
            for name in INSTRUMENTS:
                try:
                    self.connect(name)
                except Exception:
                    if connect != "lenient":
                        self.close()
                        raise

    @classmethod
    def from_file(cls, path: str | Path | None = None, simulate: bool = False,
                  connect: bool | str = True) -> "Setup":
        over = {"setup": {"simulate": True}} if simulate else None
        s = cls(load_config(path, over), connect=connect)
        s.config_path = str(path) if path else None
        return s

    # -- connections -------------------------------------------------------------------
    def connected(self, name: str) -> bool:
        return not isinstance(getattr(self, name), NotConnected)

    def connect(self, name: str, cfg: dict | None = None, source: str = "api") -> None:
        """(Re)connect one instrument from its config section (or ``cfg``, which replaces it)."""
        if name not in INSTRUMENTS:
            raise ChatTCTError(f"unknown instrument '{name}' (one of {', '.join(INSTRUMENTS)})")
        if self.jobs.current() is not None:
            raise ChatTCTError("cannot change instruments while a job is running")
        if cfg is not None:
            self.cfg[name] = cfg
        self.disconnect(name, quiet=True)
        try:
            if name == "laser":
                dev = self._build_laser()
            elif name == "stage":
                dev = build_stage(self.cfg["stage"])
            elif name == "bias":
                dev = build_bias(self.cfg["bias"])
            else:
                dev = build_digitizer(self.cfg["digitizer"], sim_signal=self._sim_signal)
        except Exception as exc:
            msg = f"{type(exc).__name__}: {exc}"
            self.connection_errors[name] = msg
            setattr(self, name, NotConnected(name, msg))
            self.log("connect_failed", level="error", instrument=name, error=msg, source=source)
            raise
        setattr(self, name, dev)
        self.connection_errors.pop(name, None)
        self.log("connect", instrument=name, backend=self._backend(name), source=source)

    def disconnect(self, name: str, quiet: bool = False, source: str = "api") -> None:
        dev = getattr(self, name)
        if isinstance(dev, NotConnected):
            return
        if name == "bias":
            try:
                dev.safe_off()
            except Exception:
                pass
        try:
            dev.close()
        except Exception:
            pass
        setattr(self, name, NotConnected(name))
        if not quiet:
            self.log("disconnect", instrument=name, source=source)

    def find_devices(self) -> dict:
        """Probe for instruments, skipping buses whose devices this program already holds open."""
        from .discovery import PROBES, find_devices

        busy = set()
        if self.connected("digitizer") and self._backend("digitizer") == "drs4":
            busy.add("drs4")
        if self.connected("stage"):
            default = self.cfg["stage"].get("backend", "sim")
            for axis in self.stage.axes:
                busy.add(self.cfg["stage"].get(axis, {}).get("backend", default))
        busy &= set(PROBES)
        found = find_devices([k for k in PROBES if k not in busy])
        found.update({k: "in use by this program (connected); disconnect to search" for k in busy})
        return found

    def _backend(self, name: str) -> str:
        return str(self.cfg[name].get("backend", "sim"))

    def connections(self) -> dict:
        return {n: {"connected": self.connected(n), "backend": self._backend(n),
                    "error": self.connection_errors.get(n)} for n in INSTRUMENTS}

    # -- construction ------------------------------------------------------------------
    def _build_laser(self) -> ParticularsLaser:
        lc = self.cfg["laser"]
        sensor = TempSensor(lc.get("temp_sensor", "LM35"))
        if lc.get("backend", "sim") == "sim":
            from .laser.sim import SimLaserTransport

            return ParticularsLaser(SimLaserTransport(sensor=sensor), temp_sensor=sensor)
        if lc["backend"] == "hid":
            return ParticularsLaser.open(serial=lc.get("serial"), temp_sensor=sensor)
        raise ChatTCTError(f"unknown laser backend '{lc['backend']}' (use hid or sim)")

    def _sim_signal(self) -> float:
        """Signal model for simulation: a sensor edge at x = edge_x, focus at z = focus_z."""
        s = self.cfg["sim"]
        if not (self.connected("laser") and self.connected("stage") and self.connected("bias")):
            return 0.0
        if not self.laser.enabled:
            return 0.0
        pos = {n: a.position_um for n, a in self.stage.axes.items()}
        x, y, z = pos.get("x", 0.0), pos.get("y", 0.0), pos.get("z", s["focus_z_um"])
        ylo, yhi = s["sample_y_um"]
        if not ylo <= y <= yhi:
            return 0.0
        xlo, xhi = s["sample_x_um"]
        w = s["waist_um"] * math.sqrt(1 + ((z - s["focus_z_um"]) / s["rayleigh_um"]) ** 2)
        inside = 0.5 * (math.erf((x - xlo) / (math.sqrt(2) * w)) - math.erf((x - xhi) / (math.sqrt(2) * w)))
        reading = self.bias.measure()
        depletion = min(1.0, math.sqrt(abs(reading.voltage_v) / s["full_depletion_v"])) if reading.output_on else 0.0
        return s["amplitude_mv"] * inside * depletion

    # -- working folder ---------------------------------------------------------------
    def set_data_dir(self, path: str | Path, source: str = "api") -> Path:
        """Change the working folder where scans, their metadata and the action log are saved."""
        if self.jobs.current() is not None:
            raise ChatTCTError("cannot change the working folder while a job is running")
        p = Path(path).expanduser().resolve()
        try:
            p.mkdir(parents=True, exist_ok=True)
            probe = p / ".chattct-write-test"
            probe.write_text("")
            probe.unlink()
        except OSError as exc:
            raise ChatTCTError(f"cannot write to {p}: {exc}") from None
        old = self.data_dir
        self.log("data_dir_changed", old=str(old), new=str(p), source=source)  # in the old folder's log
        self.data_dir = p
        self.cfg["setup"]["data_dir"] = str(p)
        self.log("data_dir_changed", old=str(old), new=str(p), source=source)  # and in the new one
        return p

    # -- logging -----------------------------------------------------------------------
    def log(self, action: str, level: str = "info", persist: bool = True, **details) -> None:
        """Record an action (who did what, when).

        It goes to ``<data_dir>/actions.jsonl`` (unless ``persist=False``) and to
        ``recent_log``, which live views poll with :meth:`log_since`.
        """
        rec = {"t": time.time(), "action": action, "level": level, **details}
        with self._log_lock:
            self._log_seq += 1
            self.recent_log.append((self._log_seq, rec))
            if not persist:
                return
            try:
                self.data_dir.mkdir(parents=True, exist_ok=True)
                with open(self.data_dir / "actions.jsonl", "a") as f:
                    f.write(json.dumps(rec, default=str) + "\n")
            except OSError:
                pass

    def log_since(self, seq: int) -> list[tuple[int, dict]]:
        """Log records with a sequence number above ``seq`` (oldest first)."""
        with self._log_lock:
            return [r for r in self.recent_log if r[0] > seq]

    def _job_event(self, job) -> None:
        details = {"job": job.id, "name": job.name}
        if job.state == "failed":
            details["error"] = job.error
        level = {"failed": "error", "cancelled": "warning"}.get(job.state, "info")
        self.log(f"job_{'started' if job.state == 'running' else job.state}", level=level, **details)

    # -- safety ------------------------------------------------------------------------
    def _emergency_stop_motion(self) -> None:
        for fn in (lambda: self.stage.stop(), lambda: self.bias.abort()):
            try:
                fn()
            except Exception:
                pass

    def set_bias(self, volts: float, confirm: bool = False, source: str = "api") -> dict:
        """Ramp the bias to ``volts``. Above ``safety.confirm_above_v`` needs ``confirm=True``."""
        self.bias.check(volts)
        limit = self.cfg["safety"]["confirm_above_v"]
        if abs(volts) > limit and not confirm:
            raise ConfirmationRequired(
                f"{volts} V is above the confirmation threshold of {limit} V; repeat with confirm=True"
            )
        self.log("set_bias", volts=volts, source=source)
        self.bias.output(True)
        r = self.bias.ramp_to(volts)
        return r.__dict__

    def safe_state(self, source: str = "api") -> None:
        """Stop motion, cancel jobs, ramp bias to 0 and switch the laser off."""
        self.log("safe_state", level="warning", source=source)
        self.jobs.cancel()
        errors = []
        for name, fn in (("stage", lambda: self.stage.stop()), ("bias", lambda: self.bias.safe_off()),
                         ("laser", lambda: self.laser.off())):
            if not self.connected(name):
                continue
            try:
                fn()
            except Exception as exc:
                errors.append(f"{name}: {exc}")
        if errors:
            raise ChatTCTError("safe state incomplete: " + "; ".join(errors))

    # -- logged instrument actions (used by the GUI, CLI and MCP server) ------------------
    def laser_on(self, frequency_hz: float | None = None, source: str = "api") -> dict:
        f = frequency_hz or self.cfg["laser"]["default_frequency_hz"]
        self.log("laser_on", frequency_hz=f, source=source)
        self.laser.on(f)
        return self.laser.status()

    def laser_off(self, source: str = "api") -> dict:
        self.log("laser_off", source=source)
        self.laser.off()
        return self.laser.status()

    def laser_dac(self, millivolts: float, source: str = "api") -> dict:
        self.log("laser_dac", millivolts=millivolts, source=source)
        self.laser.enable_dac(True)
        self.laser.set_dac(millivolts)
        return self.laser.status()

    def bias_off(self, source: str = "api") -> dict:
        self.log("bias_off", source=source)
        self.bias.safe_off()
        return self.bias.measure().__dict__

    def home(self, axis: str, source: str = "api") -> dict:
        self.log("home", axis=axis, source=source)
        self.stage[axis].home()
        return self.stage.position()

    def stop_stage(self, source: str = "api") -> None:
        self.log("stage_stop", source=source)
        self.stage.stop()

    # -- operations --------------------------------------------------------------------
    def move(self, source: str = "api", relative: bool = False, **targets: float) -> dict:
        self.log("move", relative=relative, source=source, **targets)
        if relative:
            self.stage.move_by(**targets)
        else:
            self.stage.move_to(**targets)
        return self.stage.position()

    def acquire(self, n_average: int = 1, channel: int | None = None) -> dict:
        wf = self.digitizer.acquire(n_average)
        self.last = wf
        ch = channel or self.digitizer.channels[0]
        m = pulse_metrics(wf.time_ns, wf.channel(ch))
        return {"channel": ch, "n_averaged": wf.n_averaged, "timeouts": wf.timeouts,
                "forced_triggers": wf.forced, "trigger_mode": self.digitizer.trigger.mode,
                **m.as_dict()}

    def set_trigger(self, trigger_source: str | None = None, level_v: float | None = None,
                    negative_edge: bool | None = None, delay_ns: int | None = None,
                    source: str = "api") -> dict:
        """Change the trigger channel (ext, ch1..ch4), level, edge or delay without reconnecting."""
        import dataclasses

        changes = {k: v for k, v in (("source", trigger_source), ("level_v", level_v),
                                     ("negative_edge", negative_edge), ("delay_ns", delay_ns))
                   if v is not None}
        if "source" in changes:
            changes["source"] = str(changes["source"]).lower()
        if "delay_ns" in changes:
            changes["delay_ns"] = int(changes["delay_ns"])
        trig = dataclasses.replace(self.digitizer.trigger, **changes)
        self.digitizer.set_trigger(trig)
        self.cfg.setdefault("digitizer", {}).setdefault("trigger", {}).update(changes)
        self.log("trigger", source=source,
                 **{("trigger_source" if k == "source" else k): v for k, v in changes.items()})
        return dict(self.digitizer.trigger.__dict__)

    def set_trigger_mode(self, mode: str, auto_ms: int | None = None, source: str = "api") -> dict:
        """normal (wait for a trigger), auto (force a readout after auto_ms) or software (always force)."""
        self.digitizer.set_trigger_mode(mode, auto_ms)
        trig = self.cfg.setdefault("digitizer", {}).setdefault("trigger", {})
        trig["mode"] = mode
        if auto_ms is not None:
            trig["auto_ms"] = int(auto_ms)
        self.log("trigger_mode", mode=mode, auto_ms=self.digitizer.trigger.auto_ms, source=source)
        return {"mode": mode, "auto_ms": self.digitizer.trigger.auto_ms}

    def status(self) -> dict:
        st: dict = {"simulated": self.simulated, "data_dir": str(self.data_dir),
                    "connections": self.connections()}
        if self.connected("laser"):
            st["laser"] = self.laser.status()
            try:
                st["laser"]["temperature_c"] = round(self.laser.temperature(), 2)
            except Exception as exc:
                st["laser"]["temperature_c"] = f"unavailable: {exc}"
        if self.connected("stage"):
            st["stage"] = {
                n: {"position_um": s.position_um, "moving": s.moving, "powered": s.powered,
                    "at_lower_limit": s.at_lower_limit, "at_upper_limit": s.at_upper_limit,
                    "min_um": self.stage[n].min_um, "max_um": self.stage[n].max_um}
                for n, s in self.stage.status().items()
            }
        if self.connected("bias"):
            r = self.bias.measure()
            st["bias"] = {**r.__dict__, "max_abs_v": self.bias.max_abs_v,
                          "confirm_above_v": self.cfg["safety"]["confirm_above_v"]}
        if self.connected("digitizer"):
            st["digitizer"] = self.digitizer.info()
        job = self.jobs.current()
        st["job"] = job.summary() if job else None
        return st

    def close(self) -> None:
        for dev in (self.digitizer, self.bias, self.stage, self.laser):
            try:
                dev.close()
            except Exception:
                pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


__all__ = ["INSTRUMENTS", "BiasLimitError", "ConfirmationRequired", "NotConnected", "Setup"]
