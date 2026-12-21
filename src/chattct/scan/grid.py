"""Scan geometry: grid in sample coordinates, rotation + translation to stage coordinates."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import numpy as np

from ..errors import ConfigError


@dataclass
class ScanSpec:
    x0_um: float = 0.0
    dx_um: float = 1.0
    nx: int = 1
    y0_um: float = 0.0
    dy_um: float = 1.0
    ny: int = 1
    z0_um: float = 0.0
    dz_um: float = 1.0
    nz: int = 1
    rotation: list[list[float]] = field(default_factory=lambda: [[1, 0, 0], [0, 1, 0], [0, 0, 1]])
    translation_um: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    snake: bool = True  # reverse x on every other row to save travel
    bias_v: list[float] | None = None  # None = keep the present bias
    averages: int = 100
    settle_s: float = 0.0
    sample: str = ""
    comment: str = ""
    temperature_k: float | None = None

    def __post_init__(self):
        for n in ("nx", "ny", "nz"):
            if getattr(self, n) < 1:
                raise ConfigError(f"{n} must be >= 1")
        r = np.asarray(self.rotation, float)
        if r.shape != (3, 3):
            raise ConfigError("rotation must be a 3x3 matrix")

    @classmethod
    def from_dict(cls, d: dict) -> "ScanSpec":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def as_dict(self) -> dict:
        return asdict(self)

    @property
    def shape(self) -> tuple[int, int, int, int]:
        return (len(self.bias_v or [None]), self.nz, self.ny, self.nx)

    @property
    def n_points(self) -> int:
        return int(np.prod(self.shape))

    def to_stage(self, xs: float, ys: float, zs: float) -> tuple[float, float, float]:
        p = np.asarray(self.rotation, float) @ np.array([xs, ys, zs]) + np.asarray(self.translation_um, float)
        return float(p[0]), float(p[1]), float(p[2])

    def points(self):
        """Yield ``(ib, iz, iy, ix), bias_v, (x, y, z)`` in acquisition order (stage coordinates)."""
        biases = self.bias_v or [None]
        for ib, v in enumerate(biases):
            row = 0
            for iz in range(self.nz):
                for iy in range(self.ny):
                    xs = range(self.nx)
                    if self.snake and row % 2 == 1:
                        xs = reversed(xs)
                    for ix in xs:
                        pos = self.to_stage(self.x0_um + ix * self.dx_um, self.y0_um + iy * self.dy_um,
                                            self.z0_um + iz * self.dz_um)
                        yield (ib, iz, iy, ix), v, pos
                    row += 1

    def bounds(self) -> dict[str, tuple[float, float]]:
        corners = [self.to_stage(self.x0_um + i * self.dx_um * (self.nx - 1),
                                 self.y0_um + j * self.dy_um * (self.ny - 1),
                                 self.z0_um + k * self.dz_um * (self.nz - 1))
                   for i in (0, 1) for j in (0, 1) for k in (0, 1)]
        arr = np.array(corners)
        return {a: (float(arr[:, n].min()), float(arr[:, n].max())) for n, a in enumerate("xyz")}
