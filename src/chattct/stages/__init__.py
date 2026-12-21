"""Motorised stages: one interface, backends chosen in the configuration.

Backends: ``usmc`` (Standa 8SMC1-USBhF), ``ximc`` (Standa 8SMC4/5), ``sim``.
"""

from __future__ import annotations

from ..errors import ConfigError
from .base import AXES, Axis, AxisStatus, LimitError, Stage3D

__all__ = ["AXES", "Axis", "AxisStatus", "LimitError", "Stage3D", "build_stage"]


def build_axis(name: str, backend: str, cfg: dict) -> Axis:
    common = {k: cfg[k] for k in ("min_um", "max_um", "speed_mm_s") if k in cfg}
    if backend == "sim":
        from .sim import SimAxis

        return SimAxis(name, time_scale=cfg.get("time_scale", 0.0), **common)
    if backend == "usmc":
        from .usmc import DEFAULT_PID, DEFAULT_VID, UsmcAxis, UsmcController

        ctrl = UsmcController.open(cfg.get("serial"), cfg.get("vid", DEFAULT_VID),
                                   cfg.get("pid", DEFAULT_PID))
        return UsmcAxis(name, ctrl, units_per_mm=cfg.get("units_per_mm", 3200.0),
                        invert=cfg.get("invert", False),
                        home_direction=cfg.get("home_direction", -1), **common)
    if backend == "ximc":
        from .ximc import XimcAxis, libximc_usable
        from .ximc_serial import XimcSerialAxis

        if "uri" not in cfg:
            raise ConfigError(f"axis {name}: XIMC backend needs 'uri'")
        # driver: "libximc" (Standa's library), "native" (pyserial), or "auto": libximc if it
        # loads, else native (the PyPI libximc is Intel-only on macOS)
        driver = cfg.get("driver", "auto")
        if driver not in ("auto", "libximc", "native"):
            raise ConfigError(f"axis {name}: driver must be auto, libximc or native")
        if driver == "auto":
            driver = "libximc" if libximc_usable() else "native"
        cls = XimcAxis if driver == "libximc" else XimcSerialAxis
        return cls(name, cfg["uri"], um_per_step=cfg.get("um_per_step", 2.5),
                   microstep=cfg.get("microstep", 256), **common)
    raise ConfigError(f"unknown stage backend '{backend}' (use usmc, ximc or sim)")


def build_stage(cfg: dict) -> Stage3D:
    """Build a stage from the ``[stage]`` config table.

    ``backend`` applies to every axis unless an axis table overrides it.
    """
    backend = cfg.get("backend", "sim")
    axes = {}
    for name in AXES:
        axis_cfg = cfg.get(name)
        if axis_cfg is None or axis_cfg.get("enabled", True) is False:
            continue
        axes[name] = build_axis(name, axis_cfg.get("backend", backend), axis_cfg)
    return Stage3D(axes)
