"""Workspace 2 engine: rectangular lens modules inside channel letters.

Each letter is shrunk by the wall margin, then packed with rows of modules:

* a row is a horizontal band of the module height; the band is intersected with the letter
  and every x-interval where the *whole* band height is inside the letter can hold modules
  (centred, separated by `module_gap`); rows are `row_gap` apart,
* several row offsets are tried and the best one is kept,
* vertical orientation = the same algorithm in a transposed frame,
* "auto" tries both orientations as the first pass and fills what is left with the other one.

Manual editing (Add / Move / Delete / Rotate) is a list of ModuleOp replayed on top of the
generated layout (see apply_module_ops), exactly like the pixel layout.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from shapely import STRtree
from shapely.affinity import affine_transform
from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union

from .layout import iter_polygons
from .params import ModuleParams

XY = Tuple[float, float]
N_OFFSETS = 3          # row offsets tried per pass


# ----------------------------------------------------------------------------- types
@dataclass
class Module:
    cx: float
    cy: float
    w: float                    # footprint width  (x)
    h: float                    # footprint height (y)
    orient: str                 # "H" (long side along x) | "V" (long side along y)
    shape: int = -1             # letter index, -1 = outside every letter
    manual: bool = False
    flag: str = ""              # "" | "outside" | "overlap"

    @property
    def rect(self) -> Polygon:
        return box(self.cx - self.w / 2, self.cy - self.h / 2, self.cx + self.w / 2, self.cy + self.h / 2)


@dataclass
class ModuleOp:
    """add: new module at (x, y) with `orient` | del / rot: module under (x, y) |
    move: module under (x, y) -> (x2, y2)."""
    kind: str                   # "add" | "del" | "move" | "rot"
    x: float
    y: float
    orient: str = "H"
    x2: float = 0.0
    y2: float = 0.0


@dataclass
class ModuleLayout:
    modules: List[Module]
    shapes: List[Polygon]
    log: List[str]
    stats: Dict = field(default_factory=dict)


# ----------------------------------------------------------------------------- module geometry
def long_short(mp: ModuleParams) -> Tuple[float, float]:
    a, b = float(mp.mod_length), float(mp.mod_width)
    return (max(a, b), min(a, b))


def footprint(mp: ModuleParams, orient: str) -> Tuple[float, float]:
    L, S = long_short(mp)
    return (L, S) if orient == "H" else (S, L)


def lens_layout(w: float, h: float, n: int) -> Tuple[List[XY], float]:
    """Lens centres relative to the module centre + lens diameter (for drawing / DXF)."""
    if n <= 0:
        return [], 0.0
    if n == 4 and abs(w - h) <= 0.25 * max(w, h):                 # square module -> 2 x 2
        dx, dy = w / 4, h / 4
        return [(-dx, -dy), (dx, -dy), (-dx, dy), (dx, dy)], 0.6 * min(w, h) / 2
    long_x = w >= h
    L = w if long_x else h
    S = h if long_x else w
    cell = L / n
    cs = [((-L / 2 + cell * (i + 0.5)), 0.0) for i in range(n)]
    if not long_x:
        cs = [(0.0, c[0]) for c in cs]
    return cs, min(0.62 * S, 0.7 * cell)


def lens_centres(m: Module, n: int) -> Tuple[List[XY], float]:
    rel, dia = lens_layout(m.w, m.h, n)
    return [(m.cx + dx, m.cy + dy) for dx, dy in rel], dia


# ----------------------------------------------------------------------------- packing
def _row_modules(region, minx: float, maxx: float, y0: float, w: float, h: float, gx: float) -> List[XY]:
    band = box(minx - 1.0, y0, maxx + 1.0, y0 + h)
    gaps = band.difference(region)
    ivs = sorted((g.bounds[0], g.bounds[2]) for g in iter_polygons(gaps) if g.area > 1e-3)
    free: List[Tuple[float, float]] = []
    cursor = minx - 1.0
    for a, b in ivs:
        if a > cursor:
            free.append((cursor, a))
        cursor = max(cursor, b)
    if cursor < maxx + 1.0:
        free.append((cursor, maxx + 1.0))
    out: List[XY] = []
    for a, b in free:
        length = b - a + 1e-6
        if length < w:
            continue
        n = int((length + gx) // (w + gx))
        total = n * w + (n - 1) * gx
        start = a + (length - total) / 2.0
        for i in range(n):
            out.append((start + w / 2 + i * (w + gx), y0 + h / 2))
    return out


def _pack_rows(region, w: float, h: float, gx: float, gy: float) -> List[XY]:
    """Best packing of w x h rectangles in rows (long side along the row) inside `region`."""
    if region is None or region.is_empty:
        return []
    minx, miny, maxx, maxy = region.bounds
    pitch = h + gy
    best: List[XY] = []
    for k in range(N_OFFSETS):
        y0 = miny + k * pitch / N_OFFSETS
        out: List[XY] = []
        while y0 + h <= maxy + 1e-9:
            out.extend(_row_modules(region, minx, maxx, y0, w, h, gx))
            y0 += pitch
        if len(out) > len(best):
            best = out
    return best


_SWAP = [0, 1, 1, 0, 0, 0]


def _pack(region, orient: str, L: float, S: float, gx: float, gy: float) -> List[XY]:
    if orient == "H":
        return _pack_rows(region, L, S, gx, gy)
    swapped = affine_transform(region, _SWAP)                 # x <-> y
    return [(cy, cx) for cx, cy in _pack_rows(swapped, L, S, gx, gy)]


def _rect(cx: float, cy: float, orient: str, L: float, S: float) -> Polygon:
    w, h = (L, S) if orient == "H" else (S, L)
    return box(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


def _pack_letter(region, mp: ModuleParams) -> List[Tuple[float, float, str]]:
    L, S = long_short(mp)
    gx, gy = mp.module_gap, mp.row_gap
    if region.is_empty:
        return []
    if abs(L - S) < 1e-6:                                    # square module: orientation is moot
        return [(x, y, "H") for x, y in _pack(region, "H", L, S, gx, gy)]
    if mp.orientation == "horizontal":
        return [(x, y, "H") for x, y in _pack(region, "H", L, S, gx, gy)]
    if mp.orientation == "vertical":
        return [(x, y, "V") for x, y in _pack(region, "V", L, S, gx, gy)]

    pad = max(gx, gy)
    best: List[Tuple[float, float, str]] = []
    for first, second in (("H", "V"), ("V", "H")):
        p1 = _pack(region, first, L, S, gx, gy)
        res = [(x, y, first) for x, y in p1]
        if p1:
            used = unary_union([_rect(x, y, first, L, S).buffer(pad, join_style=2) for x, y in p1])
            leftover = region.difference(used)
        else:
            leftover = region
        res += [(x, y, second) for x, y in _pack(leftover, second, L, S, gx, gy)]
        if len(res) > len(best):
            best = res
    return best


def _shape_for(shapes: List[Polygon], x: float, y: float) -> int:
    pt = Point(x, y)
    for i, g in enumerate(shapes):
        if g.contains(pt):
            return i
    return -1


def _finalise(modules: List[Module], shapes: List[Polygon], mp: ModuleParams) -> Dict:
    """Assigns letters, flags problems and builds the statistics."""
    for m in modules:
        m.shape = _shape_for(shapes, m.cx, m.cy)
        m.flag = ""
        if m.shape < 0 or not shapes[m.shape].buffer(0.01).contains(m.rect):
            m.flag = "outside"
    if modules:
        rects = [m.rect for m in modules]
        tree = STRtree(rects)
        for i, r in enumerate(rects):
            for j in tree.query(r, predicate="intersects"):
                j = int(j)
                if j != i and r.intersection(rects[j]).area > 1e-3:
                    modules[i].flag = modules[i].flag or "overlap"
                    break
    per = [{"modules": 0, "lenses": 0} for _ in shapes]
    unassigned = 0
    for m in modules:
        if m.shape >= 0:
            per[m.shape]["modules"] += 1
            per[m.shape]["lenses"] += mp.lenses
        else:
            unassigned += 1
    n_mod = len(modules)
    n_flag = sum(1 for m in modules if m.flag)
    return {
        "per_shape": per, "modules": n_mod, "lenses": n_mod * mp.lenses,
        "unassigned": unassigned, "flagged": n_flag,
        "manual": {"added": 0, "deleted": 0, "moved": 0, "rotated": 0, "skipped": 0},
    }


def place_modules(shapes: List[Polygon], mp: ModuleParams) -> ModuleLayout:
    log: List[str] = []
    shapes = sorted(shapes, key=lambda g: (g.centroid.x, g.centroid.y))
    L, S = long_short(mp)
    modules: List[Module] = []
    for si, g in enumerate(shapes):
        region = g.buffer(-mp.wall_margin, quad_segs=8, join_style="round")
        found = _pack_letter(region, mp)
        for cx, cy, o in found:
            w, h = footprint(mp, o)
            modules.append(Module(cx, cy, w, h, o, si))
        if not found:
            log.append(f"Letter {si + 1}: no module fits (stroke narrower than "
                       f"{S + 2 * mp.wall_margin:.0f} mm incl. wall margins).")
    stats = _finalise(modules, shapes, mp)
    return ModuleLayout(modules, shapes, log, stats)


# ----------------------------------------------------------------------------- manual editing
def module_at(layout: ModuleLayout, x: float, y: float) -> Optional[Module]:
    """Module whose rectangle contains (x, y); falls back to the nearest centre within half its size."""
    hit = None
    for m in layout.modules:                              # exact centre first (replayed edits)
        if abs(x - m.cx) < 1e-6 and abs(y - m.cy) < 1e-6:
            return m
    for m in reversed(layout.modules):
        if abs(x - m.cx) <= m.w / 2 and abs(y - m.cy) <= m.h / 2:
            return m
    best = float("inf")
    for m in layout.modules:
        d = math.hypot(x - m.cx, y - m.cy)
        if d < best and d <= max(m.w, m.h) / 2:
            hit, best = m, d
    return hit


def apply_module_ops(layout: ModuleLayout, ops: Sequence[ModuleOp], mp: ModuleParams) -> ModuleLayout:
    """Returns a NEW layout = generated layout + manual edits (the input is never modified)."""
    mods = [Module(m.cx, m.cy, m.w, m.h, m.orient, m.shape, m.manual) for m in layout.modules]
    work = ModuleLayout(mods, layout.shapes, [], {})
    counts = {"added": 0, "deleted": 0, "moved": 0, "rotated": 0, "skipped": 0}
    for op in ops:
        if op.kind == "add":
            w, h = footprint(mp, op.orient)
            mods.append(Module(op.x, op.y, w, h, op.orient, -1, True))
            counts["added"] += 1
            continue
        m = module_at(work, op.x, op.y)
        if m is None:
            counts["skipped"] += 1
            continue
        if op.kind == "del":
            mods.remove(m)
            counts["deleted"] += 1
        elif op.kind == "move":
            m.cx, m.cy, m.manual = op.x2, op.y2, True
            counts["moved"] += 1
        elif op.kind == "rot":
            m.orient = "V" if m.orient == "H" else "H"
            m.w, m.h = m.h, m.w
            m.manual = True
            counts["rotated"] += 1
    log = list(layout.log)
    stats = _finalise(mods, layout.shapes, mp)
    stats["manual"] = counts
    if counts["skipped"]:
        log.append(f"{counts['skipped']} manual edit(s) no longer match a module and were ignored.")
    return ModuleLayout(mods, layout.shapes, log, stats)
