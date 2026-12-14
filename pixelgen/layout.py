"""Pixel LED placement engine + Standalone Sign Module Estimator + Laser Nesting."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import shapely
from shapely import affinity
from shapely.geometry import Polygon, box
from shapely.geometry.polygon import orient

from .params import MODULE_PRESETS, Params

XY = Tuple[float, float]
QUAD = 16
MAX_PIXELS = 150_000


def unit_to_mm(unit: str) -> float:
    u = (unit or "mm").lower()
    if u in ("in", "inch", "inches"):
        return 25.4
    if u in ("ft", "foot", "feet"):
        return 304.8
    if u == "cm":
        return 10.0
    if u == "m":
        return 1000.0
    return 1.0


@dataclass
class Pixel:
    x: float
    y: float
    zone: str            # "outer" | "inner" | "manual"
    shape: int           # index of the letter / shape (0-based)
    manual: bool = False
    port: int = 0
    idx: int = 0
    gidx: int = 0


@dataclass
class PortChain:
    port: int
    pixels: List[Pixel]
    label_xy: Optional[XY] = None

    @property
    def zones(self):
        return {p.zone for p in self.pixels}


@dataclass
class Unit:
    pts: List[XY]
    kind: str
    order: float


@dataclass
class PlacedModule:
    x: float
    y: float
    w_mm: float
    h_mm: float
    angle_deg: float
    lenses: int
    shape: int
    poly: Polygon


@dataclass
class ModuleEstimateResult:
    preset_key: str
    preset_label: str
    w_mm: float
    h_mm: float
    lenses_per_module: int
    modules: List[PlacedModule]
    per_letter: Dict[int, Dict[str, int]]
    log: List[str]

    @property
    def total_modules(self) -> int:
        return len(self.modules)

    @property
    def total_lenses(self) -> int:
        return sum(m.lenses for m in self.modules)


@dataclass
class NestedPart:
    source_index: int
    sheet: int
    poly: Polygon
    rot_deg: float = 0.0


@dataclass
class LaserSheet:
    index: int
    width_mm: float
    height_mm: float
    parts: List[NestedPart] = field(default_factory=list)


@dataclass
class LaserNestResult:
    sheets: List[LaserSheet]
    skipped_indices: List[int]
    log: List[str]


@dataclass
class Layout:
    chains: List[PortChain]
    log: List[str]
    stats: Dict
    shapes: List[Polygon]
    per_letter: Dict[int, Dict[str, int]] = field(default_factory=dict)

    @property
    def pixels(self) -> List[Pixel]:
        return [px for c in self.chains for px in c.pixels]


def iter_polygons(g):
    if g is None or g.is_empty:
        return
    if isinstance(g, Polygon):
        yield g
    elif hasattr(g, "geoms"):
        for s in g.geoms:
            yield from iter_polygons(s)


def _center_point(poly: Polygon) -> XY:
    c = poly.centroid
    if poly.contains(c):
        return (float(c.x), float(c.y))
    r = poly.representative_point()
    return (float(r.x), float(r.y))


class PointIndex:
    def __init__(self, min_dist: float):
        self.cell = max(min_dist, 1e-6)
        self.r2 = max(min_dist - 0.01, 0.0) ** 2
        self.cells: Dict[Tuple[int, int], List[XY]] = {}

    def try_add(self, x: float, y: float) -> bool:
        kx, ky = int(math.floor(x / self.cell)), int(math.floor(y / self.cell))
        for i in (kx - 1, kx, kx + 1):
            for j in (ky - 1, ky, ky + 1):
                for px, py in self.cells.get((i, j), ()):
                    if (px - x) ** 2 + (py - y) ** 2 < self.r2:
                        return False
        self.cells.setdefault((kx, ky), []).append((x, y))
        return True


def _dedupe(pts: np.ndarray, eps=1e-6) -> np.ndarray:
    if len(pts) < 2:
        return pts
    d = np.hypot(*np.diff(pts, axis=0).T)
    return pts[np.r_[True, d > eps]]


def _turning(pts: np.ndarray) -> np.ndarray:
    v1 = pts - np.roll(pts, 1, axis=0)
    v2 = np.roll(pts, -1, axis=0) - pts
    a1 = np.arctan2(v1[:, 1], v1[:, 0])
    a2 = np.arctan2(v2[:, 1], v2[:, 0])
    d = (a2 - a1 + np.pi) % (2 * np.pi) - np.pi
    return np.abs(np.degrees(d))


def _resample(seg: np.ndarray, pitch: float, min_pitch: float) -> List[XY]:
    d = np.hypot(*np.diff(seg, axis=0).T)
    cum = np.r_[0.0, np.cumsum(d)]
    L = float(cum[-1])
    if L < 1e-9:
        return [(float(seg[0, 0]), float(seg[0, 1]))]
    lo = max(1, int(L // pitch))
    hi = lo + 1
    n = lo if abs(L / lo - pitch) <= abs(L / hi - pitch) else hi
    while True:
        s = np.arange(n) * (L / n)
        xs = np.interp(s, cum, seg[:, 0])
        ys = np.interp(s, cum, seg[:, 1])
        if n == 1:
            break
        px = np.r_[xs, seg[-1, 0]]
        py = np.r_[ys, seg[-1, 1]]
        if np.hypot(np.diff(px), np.diff(py)).min() >= min_pitch - 0.01:
            break
        n -= 1
    return list(zip(xs.tolist(), ys.tolist()))


def sample_ring(coords: Sequence[XY], pitch: float, min_pitch: float,
                corner_angle: float = 0.0) -> List[XY]:
    pts = np.asarray(coords, dtype=float)
    if len(pts) > 1 and np.allclose(pts[0], pts[-1]):
        pts = pts[:-1]
    pts = _dedupe(pts)
    n = len(pts)
    if n < 3:
        return [(float(pts[0, 0]), float(pts[0, 1]))] if n else []

    corners = np.where(_turning(pts) >= corner_angle)[0] if corner_angle > 0 else np.array([], int)
    if len(corners) == 0:
        start = int(np.lexsort((pts[:, 0], pts[:, 1]))[0])
        rolled = np.roll(pts, -start, axis=0)
        return _resample(np.vstack([rolled, rolled[:1]]), pitch, min_pitch)

    c0 = int(corners[0])
    rolled = np.roll(pts, -c0, axis=0)
    cidx = sorted(int((c - c0) % n) for c in corners)
    bounds = cidx + [n]
    out: List[XY] = []
    for a, b in zip(bounds[:-1], bounds[1:]):
        seg = rolled[a:b + 1] if b < n else np.vstack([rolled[a:], rolled[:1]])
        out.extend(_resample(seg, pitch, min_pitch))
    return out


def _make_rect_poly(cx: float, cy: float, w: float, h: float, ang_deg: float) -> Polygon:
    rect = box(-w * 0.5, -h * 0.5, w * 0.5, h * 0.5)
    if abs(ang_deg) > 1e-6:
        rect = affinity.rotate(rect, ang_deg, origin=(0.0, 0.0))
    return affinity.translate(rect, cx, cy)


def estimate_sign_modules(
    shapes: List[Polygon],
    preset_key: str,
    wall_margin_mm: float = 4.0,
    module_gap_mm: float = 8.0,
    row_gap_mm: float = 10.0,
    orientation: str = "auto",
) -> ModuleEstimateResult:
    """Accurate polygon-contained placement of rectangular LED sign modules (13x60, 50x50, 10x30)
    inside normal channel letters, without any overlap or wall protrusion."""
    pr = MODULE_PRESETS.get(preset_key, MODULE_PRESETS["m13x60"])
    w_mm = float(pr["w"])
    h_mm = float(pr["h"])
    lenses = int(pr["lenses"])
    label = str(pr["label"])

    shapes = sorted(shapes, key=lambda g: (g.centroid.x, g.centroid.y))
    placed_all: List[PlacedModule] = []
    per_letter: Dict[int, Dict[str, int]] = {}
    log: List[str] = []

    short_side = min(w_mm, h_mm)
    long_side = max(w_mm, h_mm)
    step_along = long_side + max(0.0, module_gap_mm)
    step_across = short_side + max(0.0, row_gap_mm)

    for si, letter_poly in enumerate(shapes):
        safe_area = letter_poly.buffer(-max(0.0, wall_margin_mm), quad_segs=QUAD, join_style=2)
        if safe_area.is_empty:
            placed_all.extend(letter_modules)
        per_letter[si] = {
            "modules": len(letter_modules),
            "lenses": len(letter_modules) * lenses,
        }
