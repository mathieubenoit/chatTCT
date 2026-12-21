"""Configuration: a TOML file describing the instruments and safety limits.

See ``examples/setup.toml``. ``load_legacy_dat`` imports the measurement
parameters saved by the old Windows PSTCT program (``Parameters_*.dat``).
"""

from __future__ import annotations

import configparser
import copy
import sys
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from .errors import ConfigError

DEFAULTS: dict = {
    "setup": {"name": "tct", "data_dir": "~/chattct-data", "simulate": False},
    "laser": {"backend": "sim", "temp_sensor": "LM35", "default_frequency_hz": 1000.0},
    "stage": {
        "backend": "sim",
        "x": {"min_um": -25000.0, "max_um": 25000.0, "speed_mm_s": 0.5},
        "y": {"min_um": -25000.0, "max_um": 25000.0, "speed_mm_s": 0.5},
        "z": {"min_um": -25000.0, "max_um": 25000.0, "speed_mm_s": 0.5},
    },
    "bias": {"backend": "sim", "max_abs_v": 100.0, "ramp_step_v": 5.0, "ramp_delay_s": 0.25,
             "compliance_a": 1e-4},
    "digitizer": {"backend": "sim", "channels": [1]},
    "safety": {
        # bias above this needs confirm=True from the caller (GUI button, or a human in the MCP client)
        "confirm_above_v": 200.0,
        "max_scan_points": 200_000,
        # let the MCP client (an LLM) confirm bias above confirm_above_v itself; off = only a human can
        "mcp_allow_confirm": False,
    },
    # MCP server over HTTP (GUI 'MCP' tab, or `chattct mcp --transport streamable-http`)
    "mcp": {"host": "127.0.0.1", "port": 8765, "autostart": False},
    "sim": {
        "edge_x_um": 0.0,
        "focus_z_um": 0.0,
        "waist_um": 8.0,
        "rayleigh_um": 300.0,
        "amplitude_mv": 60.0,
        "full_depletion_v": 80.0,
        "sample_y_um": [-2000.0, 2000.0],
        "sample_x_um": [0.0, 300.0],
    },
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(path: str | Path | None = None, overrides: dict | None = None) -> dict:
    """Load a TOML config on top of the defaults. ``path=None`` gives a pure simulation setup."""
    cfg = copy.deepcopy(DEFAULTS)
    if path is not None:
        p = Path(path).expanduser()
        try:
            cfg = _merge(cfg, tomllib.loads(p.read_text()))
        except FileNotFoundError:
            raise ConfigError(f"config file not found: {p}") from None
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{p}: {exc}") from None
    if overrides:
        cfg = _merge(cfg, overrides)
    if cfg["setup"].get("simulate"):
        cfg = simulated(cfg)
    validate(cfg)
    return cfg


def simulated(cfg: dict) -> dict:
    """Same config, every instrument replaced by its simulator (limits are kept)."""
    out = copy.deepcopy(cfg)
    for section in ("laser", "bias", "digitizer", "stage"):
        out[section]["backend"] = "sim"
    for axis in ("x", "y", "z"):
        if isinstance(out["stage"].get(axis), dict):
            out["stage"][axis].pop("backend", None)
    out["bias"]["ramp_delay_s"] = min(out["bias"].get("ramp_delay_s", 0.0), 0.01)
    out["setup"]["simulate"] = True
    return out


def validate(cfg: dict) -> None:
    b = cfg["bias"]
    if b["max_abs_v"] <= 0:
        raise ConfigError("bias.max_abs_v must be positive")
    if cfg["safety"]["confirm_above_v"] < 0:
        raise ConfigError("safety.confirm_above_v must be >= 0")
    for axis in ("x", "y", "z"):
        a = cfg["stage"].get(axis)
        if isinstance(a, dict) and "min_um" in a and "max_um" in a and a["min_um"] >= a["max_um"]:
            raise ConfigError(f"stage.{axis}: min_um must be below max_um")


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    raise ConfigError(f"cannot write {type(v).__name__} to TOML")


def dumps_config(cfg: dict) -> str:
    """Write a config dict as TOML (tables of scalars, lists and sub-tables)."""
    lines: list[str] = ["# ChatTCT configuration (written by ChatTCT)"]

    def table(name: str, d: dict) -> None:
        scalars = {k: v for k, v in d.items() if not isinstance(v, dict) and v is not None}
        subs = {k: v for k, v in d.items() if isinstance(v, dict)}
        lines.append("")
        lines.append(f"[{name}]")
        lines.extend(f"{k} = {_toml_value(v)}" for k, v in scalars.items())
        for k, v in subs.items():
            table(f"{name}.{k}", v)

    for name, d in cfg.items():
        if isinstance(d, dict):
            table(name, d)
    return "\n".join(lines) + "\n"


def save_config(cfg: dict, path: str | Path) -> Path:
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(dumps_config(cfg))
    return p


# --- legacy PSTCT parameter files ------------------------------------------------------


def _val(s: str):
    s = s.strip().strip('"')
    if s.upper() in ("TRUE", "FALSE"):
        return s.upper() == "TRUE"
    try:
        f = float(s)
        return int(f) if f.is_integer() and "." not in s else f
    except ValueError:
        return s


def load_legacy_dat(path: str | Path) -> dict:
    """Read a ``Parameters_*.dat`` file from PSTCT V3.x into a scan description."""
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str
    cp.read(Path(path), encoding="latin-1")
    raw = {s: {k: _val(v) for k, v in cp[s].items()} for s in cp.sections()}
    mv = raw.get("Movement parameters", {})
    rot = [[mv.get(f"R{i}{j}", 1.0 if i == j else 0.0) for j in (1, 2, 3)] for i in (1, 2, 3)]
    gen = raw.get("General", {})
    drs = raw.get("DRS", {})
    vs1 = raw.get("Voltage Source 1", {})
    return {
        "scan": {
            "x0_um": mv.get("x0", 0.0), "dx_um": mv.get("dx", 1.0), "nx": int(mv.get("Nx", 1)),
            "y0_um": mv.get("y0", 0.0), "dy_um": mv.get("dy", 1.0), "ny": int(mv.get("Ny", 1)),
            "z0_um": mv.get("z0", 0.0), "dz_um": mv.get("dz", 1.0), "nz": int(mv.get("Nz", 1)),
            "rotation": rot,
            "translation_um": [mv.get("TX", 0.0), mv.get("TY", 0.0), mv.get("TZ", 0.0)],
            "settle_s": mv.get("Time between moves", 0.5),
            "averages": int(drs.get("Average", 1)),
            "sample": gen.get("Sample name", ""),
            "comment": gen.get("Comment", ""),
            "temperature_k": gen.get("T", None),
        },
        "bias": {"ramp_step_v": vs1.get("Inc bias", 5.0), "ramp_delay_s": vs1.get("Inc speed", 0.25),
                 "compliance_a": vs1.get("Curr compl", 1e-4)},
        "digitizer": {"frequency_ghz": drs.get("Frequency", 5.0),
                      "trigger": {"level_v": drs.get("Trigger level", -0.05),
                                  "delay_ns": int(round(drs.get("Trigger delay", 150))),
                                  "negative_edge": not drs.get("Trigger edge", False)}},
        "legacy": raw,
    }
