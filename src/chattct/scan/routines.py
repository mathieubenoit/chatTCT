"""Measurement routines used to set up the beam: find signal, edge, focus, adaptive scans.

All positions in um. Each routine works on a ``Setup`` and an optional ``Job``
(for progress and cancellation) and returns plain dicts, so the GUI and the
MCP server can show them as they are.
"""

from __future__ import annotations

import numpy as np

from ..analysis import pulse_metrics
from ..errors import ChatTCTError
from ..jobs import Job


def measure_point(setup, averages: int, metric: str = "amplitude", channel: int | None = None) -> float:
    wf = setup.digitizer.acquire(averages)
    setup.last = wf
    ch = channel or setup.digitizer.channels[0]
    m = pulse_metrics(wf.time_ns, wf.channel(ch))
    if metric == "amplitude":
        return abs(m.amplitude_mv)
    if metric == "charge":
        return abs(m.charge_mv_ns)
    raise ChatTCTError(f"unknown metric '{metric}' (amplitude or charge)")


def _positions(start: float, stop: float, step: float) -> np.ndarray:
    if step <= 0:
        raise ChatTCTError("step must be positive")
    n = int(np.floor(abs(stop - start) / step + 1e-9)) + 1
    if n > 5000:
        raise ChatTCTError(f"{n} points is too many for a line scan")
    return start + np.sign(stop - start or 1) * step * np.arange(n)


def line_scan(setup, axis: str, start: float, stop: float, step: float, averages: int = 50,
              metric: str = "amplitude", job: Job | None = None, progress=(0.0, 1.0)) -> dict:
    a = setup.stage[axis]
    pos = _positions(start, stop, step)
    a.check_target(float(pos.min()))
    a.check_target(float(pos.max()))
    vals = []
    for i, p in enumerate(pos):
        if job:
            job.update(progress[0] + (progress[1] - progress[0]) * i / len(pos),
                       f"{axis} = {p:.1f} um")
        a.move_to(float(p))
        vals.append(measure_point(setup, averages, metric))
    return {"axis": axis, "position_um": pos.tolist(), "value": vals, "metric": metric}


def _crossing(x: np.ndarray, y: np.ndarray, level: float) -> float | None:
    for i in range(len(x) - 1):
        if (y[i] - level) * (y[i + 1] - level) <= 0 and y[i] != y[i + 1]:
            return float(x[i] + (level - y[i]) * (x[i + 1] - x[i]) / (y[i + 1] - y[i]))
    return None


def analyse_edge(position: list[float], value: list[float]) -> dict:
    """Edge position (50 % crossing) and 10-90 % width of a step-like profile."""
    x = np.asarray(position, float)
    y = np.asarray(value, float)
    order = np.argsort(x)
    x, y = x[order], y[order]
    if len(y) >= 5:  # light smoothing against noise
        y = np.convolve(np.pad(y, 1, mode="edge"), np.ones(3) / 3, mode="valid")
    lo, hi = float(np.min(y)), float(np.max(y))
    contrast = hi - lo
    rising = np.argmax(y) > np.argmin(y)
    if contrast <= 0:
        return {"found": False, "reason": "flat profile"}
    yn = (y - lo) / contrast
    if not rising:
        yn = 1 - yn
    x10, x50, x90 = (_crossing(x, yn, lv) for lv in (0.1, 0.5, 0.9))
    if None in (x10, x50, x90):
        return {"found": False, "reason": "no complete edge inside the scanned range"}
    width = abs(x90 - x10)
    return {"found": True, "edge_um": x50, "width_10_90_um": width,
            "sigma_um": width / 2.563, "rising": bool(rising), "contrast": contrast}


def find_edge(setup, axis: str, start: float, stop: float, step: float, averages: int = 50,
              move_to_edge: bool = True, job: Job | None = None, progress=(0.0, 1.0)) -> dict:
    scan = line_scan(setup, axis, start, stop, step, averages, job=job, progress=progress)
    res = analyse_edge(scan["position_um"], scan["value"])
    if res.get("found") and move_to_edge:
        setup.stage[axis].move_to(res["edge_um"])
    return {**res, "scan": scan}


def focus(setup, z_start: float, z_stop: float, z_step: float, edge_axis: str = "x",
          edge_start: float = -50.0, edge_stop: float = 50.0, edge_step: float = 2.0,
          averages: int = 50, job: Job | None = None) -> dict:
    """Find the z where the edge is sharpest; leaves the stage there.

    At every z an edge scan along ``edge_axis`` is taken (positions are absolute,
    so start near a known edge, e.g. from ``find_edge``). The best z is refined
    with a parabola through the three narrowest points.
    """
    zs = _positions(z_start, z_stop, z_step)
    setup.stage["z"].check_target(float(zs.min()))
    setup.stage["z"].check_target(float(zs.max()))
    rows = []
    for i, z in enumerate(zs):
        setup.stage["z"].move_to(float(z))
        span = (i / len(zs), (i + 1) / len(zs))
        e = find_edge(setup, edge_axis, edge_start, edge_stop, edge_step, averages,
                      move_to_edge=False, job=job, progress=span)
        rows.append({"z_um": float(z), "width_10_90_um": e.get("width_10_90_um"),
                     "edge_um": e.get("edge_um")})
    good = [r for r in rows if r["width_10_90_um"] is not None]
    if not good:
        return {"found": False, "reason": "no edge found at any z", "rows": rows}
    zz = np.array([r["z_um"] for r in good])
    ww = np.array([r["width_10_90_um"] for r in good])
    k = int(np.argmin(ww))
    best = float(zz[k])
    if 0 < k < len(zz) - 1:
        c = np.polyfit(zz[k - 1:k + 2], ww[k - 1:k + 2], 2)
        if c[0] > 0:
            best = float(np.clip(-c[1] / (2 * c[0]), zz[k - 1], zz[k + 1]))
    setup.stage["z"].move_to(best)
    edge = good[k]["edge_um"]
    if edge is not None:
        setup.stage[edge_axis].move_to(edge)
    return {"found": True, "focus_z_um": best, "min_width_10_90_um": float(ww[k]),
            "edge_um": edge, "rows": rows}


def find_signal(setup, x_range: tuple[float, float], y_range: tuple[float, float], step: float,
                averages: int = 20, threshold_mv: float | None = None, job: Job | None = None) -> dict:
    """Coarse x-y raster; moves to the point with the largest signal."""
    xs = _positions(*x_range, step)
    ys = _positions(*y_range, step)
    for axis, arr in (("x", xs), ("y", ys)):
        setup.stage[axis].check_target(float(arr.min()))
        setup.stage[axis].check_target(float(arr.max()))
    grid = np.full((len(ys), len(xs)), np.nan)
    n = grid.size
    for j, y in enumerate(ys):
        setup.stage["y"].move_to(float(y))
        cols = range(len(xs)) if j % 2 == 0 else range(len(xs) - 1, -1, -1)
        for i in cols:
            if job:
                job.update((j * len(xs) + i) / n, f"x={xs[i]:.0f} y={y:.0f}")
            setup.stage["x"].move_to(float(xs[i]))
            grid[j, i] = measure_point(setup, averages)
    j, i = np.unravel_index(np.nanargmax(grid), grid.shape)
    best = float(grid[j, i])
    noise_floor = float(np.nanmedian(grid))
    found = best > (threshold_mv if threshold_mv is not None else max(3 * noise_floor, 2.0))
    if found:
        setup.stage.move_to(x=float(xs[i]), y=float(ys[j]))
    return {"found": bool(found), "best_um": {"x": float(xs[i]), "y": float(ys[j])},
            "best_value": best, "median_value": noise_floor,
            "x_um": xs.tolist(), "y_um": ys.tolist(), "map": grid.tolist()}


def adaptive_line_scan(setup, axis: str, start: float, stop: float, coarse_step: float,
                       min_step: float, averages: int = 50, rel_change: float = 0.1,
                       max_points: int = 400, job: Job | None = None) -> dict:
    """Coarse line scan, then bisect intervals where the signal changes by more than
    ``rel_change`` of its full range, down to ``min_step``. Good for edges and
    depletion boundaries with few points."""
    a = setup.stage[axis]
    pts: dict[float, float] = {}

    def meas(p: float) -> None:
        a.move_to(p)
        pts[p] = measure_point(setup, averages)

    for p in _positions(start, stop, coarse_step):
        if job:
            job.update(0.3 * len(pts) / max_points, f"coarse {axis}={p:.1f}")
        meas(float(p))
    while len(pts) < max_points:
        xs = sorted(pts)
        vals = np.array([pts[x] for x in xs])
        rng = float(vals.max() - vals.min()) or 1.0
        todo = [(xs[i] + xs[i + 1]) / 2 for i in range(len(xs) - 1)
                if xs[i + 1] - xs[i] > min_step * 1.5 and abs(vals[i + 1] - vals[i]) > rel_change * rng]
        if not todo:
            break
        for p in todo[: max_points - len(pts)]:
            if job:
                job.update(0.3 + 0.7 * len(pts) / max_points, f"refine {axis}={p:.2f}")
            meas(p)
    xs = sorted(pts)
    return {"axis": axis, "position_um": xs, "value": [pts[x] for x in xs], "points": len(xs)}
