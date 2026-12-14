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
from shapely.ops import unary_union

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


# ----------------------------------------------------------------------------- Standalone Sign Module Placement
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
    orientation: str = "auto",   # auto | horizontal | vertical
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
        safe_area = letter_poly.buffer(-max(0.0, wall_margin_mm), quad_segs=QUAD, join_style="mitre")
        if safe_area.is_empty:
            per_letter[si] = {"modules": 0, "lenses": 0}
            log.append(f"Letter {si + 1}: stroke too narrow for {w_mm:g}x{h_mm:g} mm module with {wall_margin_mm:g} mm margin.")
            continue

        letter_modules: List[PlacedModule] = []
        occupied_polys: List[Polygon] = []

        def try_place(cx: float, cy: float, ang_deg: float) -> bool:
            cand = _make_rect_poly(cx, cy, w_mm, h_mm, ang_deg)
            if not safe_area.covers(cand):
                return False
            # Ensure clearance gap from already placed modules in this letter
            padded = cand.buffer(max(0.0, min(module_gap_mm, row_gap_mm) * 0.45), join_style="mitre")
            for prev in occupied_polys:
                if padded.intersects(prev):
                    return False
            occupied_polys.append(cand)
            letter_modules.append(
                PlacedModule(
                    x=cx, y=cy, w_mm=w_mm, h_mm=h_mm,
                    angle_deg=ang_deg, lenses=lenses, shape=si, poly=cand,
                )
            )
            return True

        # Pass 1: Trace concentric spine/offset rings inside the letter stroke
        # so modules naturally follow straight bars, diagonals, and curves.
        max_rings = 25
        for k in range(max_rings):
            inset = short_side * 0.5 + k * step_across
            ring_zone = safe_area.buffer(-inset, quad_segs=QUAD, join_style="round")
            if ring_zone.is_empty:
                break
            for part in iter_polygons(ring_zone):
                part = orient(part, 1.0)
                rings = [part.exterior, *part.interiors]
                for ring in rings:
                    coords = list(ring.coords)
                    if len(coords) < 2:
                        continue
                    # Walk segment by segment so each module aligns cleanly with the stroke segment
                    for a, b in zip(coords[:-1], coords[1:]):
                        dx, dy = b[0] - a[0], b[1] - a[1]
                        seg_len = math.hypot(dx, dy)
                        if seg_len < 1e-3:
                            continue
                        seg_ang = math.degrees(math.atan2(dy, dx))
                        if orientation == "horizontal":
                            mod_ang = 0.0
                        elif orientation == "vertical":
                            mod_ang = 90.0
                        else:
                            # Align long axis (h_mm) along segment direction
                            mod_ang = seg_ang - 90.0

                        n_steps = max(1, int(seg_len // step_along) + 1)
                        for s_i in range(n_steps):
                            t = (s_i + 0.5) / n_steps if seg_len >= step_along else 0.5
                            px = a[0] + dx * t
                            py = a[1] + dy * t
                            if not try_place(px, py, mod_ang):
                                # Try perpendicular fallback (0 / 90) if diagonal clips corner
                                if orientation == "auto":
                                    try_place(px, py, 0.0) or try_place(px, py, 90.0)

        # Pass 2: Structured grid fill in any remaining wide pockets (e.g. thick serifs / intersections)
        minx, miny, maxx, maxy = safe_area.bounds
        cand_angles = [0.0, 90.0] if orientation == "auto" else ([0.0] if orientation == "horizontal" else [90.0])
        for ang in cand_angles:
            th = math.radians(ang)
            eff_w = abs(w_mm * math.cos(th)) + abs(h_mm * math.sin(th))
            eff_h = abs(w_mm * math.sin(th)) + abs(h_mm * math.cos(th))
            sx = eff_w + max(1.0, module_gap_mm)
            sy = eff_h + max(1.0, row_gap_mm)
            y = miny + eff_h * 0.5
            while y <= maxy - eff_h * 0.5 + 1e-6:
                x = minx + eff_w * 0.5
                while x <= maxx - eff_w * 0.5 + 1e-6:
                    try_place(x, y, ang)
                    x += sx * 0.5
                y += sy * 0.5

        placed_all.extend(letter_modules)
        per_letter[si] = {
            "modules": len(letter_modules),
            "lenses": len(letter_modules) * lenses,
        }

    log.append(
        f"Sign Module Estimator ({label}): {len(placed_all)} modules "
        f"({sum(m.lenses for m in placed_all)} lenses) placed cleanly inside {len(shapes)} letter(s)."
    )
    return ModuleEstimateResult(
        preset_key=preset_key,
        preset_label=label,
        w_mm=w_mm,
        h_mm=h_mm,
        lenses_per_module=lenses,
        modules=placed_all,
        per_letter=per_letter,
        log=log,
    )


# ----------------------------------------------------------------------------- Pixel LED Zones
def outer_rings_for_shape(poly: Polygon, c_o: float, pitch: float, min_c2c: float,
                          corner_angle: float) -> List[List[XY]]:
    region = poly.buffer(-c_o, quad_segs=QUAD, join_style="round")
    rings: List[List[XY]] = []
    for part in iter_polygons(region):
        part = orient(part, 1.0)
        for ring in [part.exterior, *part.interiors]:
            pts = sample_ring(list(ring.coords), pitch, min_c2c, corner_angle)
            if pts:
                rings.append(pts)
    return rings


def lattice_units(region, pitch: float, pattern: str, angle_deg: float, anchor: XY) -> List[Unit]:
    if region.is_empty:
        return []
    minx, miny, maxx, maxy = region.bounds
    th = math.radians(angle_deg)
    c, s = math.cos(th), math.sin(th)
    ax, ay = anchor
    cx = np.array([minx, maxx, maxx, minx], float) - ax
    cy = np.array([miny, miny, maxy, maxy], float) - ay
    u = cx * c + cy * s
    v = -cx * s + cy * c
    hexp = pattern == "hex"
    dx = pitch
    dy = pitch * math.sqrt(3) / 2 if hexp else pitch
    i0, i1 = int(math.floor(u.min() / dx)) - 1, int(math.ceil(u.max() / dx)) + 1
    j0, j1 = int(math.floor(v.min() / dy)) - 1, int(math.ceil(v.max() / dy)) + 1
    jj, ii = np.meshgrid(np.arange(j0, j1 + 1), np.arange(i0, i1 + 1), indexing="ij")
    uu = ii * dx + ((jj % 2) * dx / 2 if hexp else 0.0)
    vv = jj * dy
    X = ax + uu * c - vv * s
    Y = ay + uu * s + vv * c
    inside = shapely.contains_xy(region, X.ravel(), Y.ravel()).reshape(X.shape)

    units: List[Unit] = []
    for r in range(inside.shape[0]):
        m = np.where(inside[r])[0]
        if len(m):
            units.append(Unit(list(zip(X[r][m].tolist(), Y[r][m].tolist())), "row", float(jj[r, 0])))

    if units:
        selx = np.array([p[0] for u_ in units for p in u_.pts])
        sely = np.array([p[1] for u_ in units for p in u_.pts])
    else:
        selx = sely = np.array([])
    for part in iter_polygons(region):
        if len(selx) and shapely.contains_xy(part, selx, sely).any():
            continue
        cxp, cyp = _center_point(part)
        vrow = (-(cxp - ax) * s + (cyp - ay) * c) / dy
        units.append(Unit([(cxp, cyp)], "row", float(vrow)))
    return units


def ring_units(poly: Polygon, c_i: float, pitch: float, min_c2c: float,
               max_levels: int = 200) -> List[Unit]:
    units: List[Unit] = []
    for k in range(max_levels):
        region = poly.buffer(-(c_i + k * pitch), quad_segs=QUAD, join_style="round")
        if region.is_empty:
            break
        for part in iter_polygons(region):
            part = orient(part, 1.0)
            if part.exterior.length < pitch:
                units.append(Unit([_center_point(part)], "ring", float(k)))
                continue
            for ring in [part.exterior, *part.interiors]:
                pts = sample_ring(list(ring.coords), pitch, min_c2c, 0.0)
                if pts:
                    units.append(Unit(pts, "ring", float(k)))
    return units


def order_nearest(points: List[XY], cur: XY) -> List[XY]:
    if not points:
        return []
    pts = np.asarray(points, float)
    used = np.zeros(len(pts), bool)
    c = np.asarray(cur, float)
    out = []
    for _ in range(len(pts)):
        d = ((pts - c) ** 2).sum(1)
        d[used] = np.inf
        i = int(d.argmin())
        used[i] = True
        out.append(i)
        c = pts[i]
    return [(float(pts[i, 0]), float(pts[i, 1])) for i in out]


def chain_rings(rings: List[List[XY]], cur: XY) -> List[XY]:
    rings = [list(r) for r in rings if r]
    out: List[XY] = []
    while rings:
        best = None
        for ri, r in enumerate(rings):
            d = ((np.asarray(r, float) - np.asarray(cur, float)) ** 2).sum(1)
            k = int(d.argmin())
            if best is None or d[k] < best[0]:
                best = (d[k], ri, k)
        _, ri, k = best
        r = rings.pop(ri)
        r = r[k:] + r[:k]
        out.extend(r)
        cur = r[-1]
    return out


def order_inner(units: List[Unit], pattern: str, mode: str, cur: XY) -> List[XY]:
    units = [u for u in units if u.pts]
    if not units:
        return []
    if mode == "nearest":
        return order_nearest([p for u in units for p in u.pts], cur)
    if pattern == "rings":
        out: List[XY] = []
        for lvl in sorted({u.order for u in units}):
            ring_pts = [u.pts for u in units if u.order == lvl]
            seg = chain_rings(ring_pts, cur)
            out.extend(seg)
            if seg:
                cur = seg[-1]
        return out
    rows = sorted(units, key=lambda u: u.order)
    cx, cy = cur
    cands = [
        (rows[0].pts[0], False, False), (rows[0].pts[-1], False, True),
        (rows[-1].pts[0], True, False), (rows[-1].pts[-1], True, True),
    ]
    _, reverse_rows, first_reversed = min(
        cands, key=lambda t: (t[0][0] - cx) ** 2 + (t[0][1] - cy) ** 2)
    if reverse_rows:
        rows = rows[::-1]
    out = []
    for i, u in enumerate(rows):
        pts = list(u.pts)
        if (i % 2 == 1) != first_reversed:
            pts.reverse()
        out.extend(pts)
    return out


def _split(seq: list, max_n: int) -> List[list]:
    if max_n and max_n > 0 and len(seq) > max_n:
        return [seq[i:i + max_n] for i in range(0, len(seq), max_n)]
    return [seq] if seq else []


def nest_selected_letters(
    all_shapes: List[Polygon],
    selected_indices: Sequence[int],
    sheet_w_val: float,
    sheet_h_val: float,
    sheet_unit: str,
    margin_mm: float,
    gap_mm: float,
    allow_rotate: bool = True,
) -> LaserNestResult:
    """Pack ONLY user-selected letter polygons onto custom-sized laser sheets."""
    log: List[str] = []
    scale = unit_to_mm(sheet_unit)
    sw = max(10.0, float(sheet_w_val) * scale)
    sh = max(10.0, float(sheet_h_val) * scale)
    margin = max(0.0, float(margin_mm))
    gap = max(0.0, float(gap_mm))

    usable_w = max(1.0, sw - 2 * margin)
    usable_h = max(1.0, sh - 2 * margin)

    sel_set = set(selected_indices)
    skipped = [i for i in range(len(all_shapes)) if i not in sel_set]
    selected_items = [(i, all_shapes[i]) for i in sorted(sel_set) if 0 <= i < len(all_shapes)]
    if not selected_items:
        return LaserNestResult([], skipped, ["No letters selected for laser nesting."])

    selected_items.sort(key=lambda item: -(item[1].bounds[3] - item[1].bounds[1]))

    sheets_data = []
    for src_idx, poly in selected_items:
        minx, miny, maxx, maxy = poly.bounds
        w, h = max(1e-3, maxx - minx), max(1e-3, maxy - miny)
        placed = False

        for sh_info in sheets_data:
            for row in sh_info["rows"]:
                if row["cur_x"] + w <= usable_w + 1e-6 and h <= row["h"] + 1e-6:
                    nx = margin + row["cur_x"] - minx
                    ny = margin + row["y0"] - miny
                    row["cur_x"] += w + gap
                    sh_info["parts"].append((src_idx, affinity.translate(poly, nx, ny), 0.0))
                    placed = True
                    break
                if allow_rotate and row["cur_x"] + h <= usable_w + 1e-6 and w <= row["h"] + 1e-6:
                    rot_p = affinity.rotate(poly, 90.0, origin=(minx, miny))
                    rminx, rminy, _, _ = rot_p.bounds
                    nx = margin + row["cur_x"] - rminx
                    ny = margin + row["y0"] - rminy
                    row["cur_x"] += h + gap
                    sh_info["parts"].append((src_idx, affinity.translate(rot_p, nx, ny), 90.0))
                    placed = True
                    break
            if placed:
                break

            next_y = sh_info["used_h"]
            if w <= usable_w + 1e-6 and next_y + h <= usable_h + 1e-6:
                nx = margin - minx
                ny = margin + next_y - miny
                sh_info["rows"].append({"y0": next_y, "h": h, "cur_x": w + gap})
                sh_info["used_h"] = next_y + h + gap
                sh_info["parts"].append((src_idx, affinity.translate(poly, nx, ny), 0.0))
                placed = True
                break
            if allow_rotate and h <= usable_w + 1e-6 and next_y + w <= usable_h + 1e-6:
                rot_p = affinity.rotate(poly, 90.0, origin=(minx, miny))
                rminx, rminy, _, _ = rot_p.bounds
                nx = margin - rminx
                ny = margin + next_y - rminy
                sh_info["rows"].append({"y0": next_y, "h": w, "cur_x": h + gap})
                sh_info["used_h"] = next_y + w + gap
                sh_info["parts"].append((src_idx, affinity.translate(rot_p, nx, ny), 90.0))
                placed = True
                break

        if not placed:
            sh_info = {"rows": [], "used_h": 0.0, "parts": []}
            if w <= usable_w + 1e-6 and h <= usable_h + 1e-6:
                nx = margin - minx
                ny = margin - miny
                sh_info["rows"].append({"y0": 0.0, "h": h, "cur_x": w + gap})
                sh_info["used_h"] = h + gap
                sh_info["parts"].append((src_idx, affinity.translate(poly, nx, ny), 0.0))
            elif allow_rotate and h <= usable_w + 1e-6 and w <= usable_h + 1e-6:
                rot_p = affinity.rotate(poly, 90.0, origin=(minx, miny))
                rminx, rminy, _, _ = rot_p.bounds
                nx = margin - rminx
                ny = margin - rminy
                sh_info["rows"].append({"y0": 0.0, "h": w, "cur_x": h + gap})
                sh_info["used_h"] = w + gap
                sh_info["parts"].append((src_idx, affinity.translate(rot_p, nx, ny), 90.0))
            else:
                log.append(f"Warning: Letter {src_idx + 1} exceeds sheet {sheet_w_val:g}x{sheet_h_val:g} {sheet_unit}; placed on its own sheet.")
                nx = margin - minx
                ny = margin - miny
                sh_info["rows"].append({"y0": 0.0, "h": h, "cur_x": w + gap})
                sh_info["used_h"] = h + gap
                sh_info["parts"].append((src_idx, affinity.translate(poly, nx, ny), 0.0))
            sheets_data.append(sh_info)

    result_sheets: List[LaserSheet] = []
    for idx, sh_info in enumerate(sheets_data, 1):
        parts = [
            NestedPart(source_index=src_idx, sheet=idx, poly=poly, rot_deg=rot)
            for src_idx, poly, rot in sh_info["parts"]
        ]
        result_sheets.append(LaserSheet(index=idx, width_mm=sw, height_mm=sh, parts=parts))

    log.append(
        f"Laser Nesting: {len(selected_items)} selected letter(s) packed across {len(result_sheets)} sheet(s) "
        f"[{sheet_w_val:g}x{sheet_h_val:g} {sheet_unit}]."
    )
    return LaserNestResult(sheets=result_sheets, skipped_indices=skipped, log=log)


def generate(
    shapes: List[Polygon],
    p: Params,
    manual_added: Optional[List[Dict]] = None,
    manual_deleted: Optional[set] = None,
    manual_moved: Optional[Dict[int, XY]] = None,
) -> Layout:
    """Generate clean round Pixel LED layout (Workspace 1)."""
    log: List[str] = []
    shapes = sorted(shapes, key=lambda g: (g.centroid.x, g.centroid.y))
    if not shapes:
        return Layout([], ["No shapes loaded."], {}, [], {})

    manual_deleted = manual_deleted or set()
    manual_moved = manual_moved or {}
    manual_added = manual_added or []

    d = float(p.module_dia)
    min_c2c = d + max(0.0, p.min_gap)
    pitch_factor = max(0.45, 1.0 - float(p.count_delta) * 0.05)
    o_pitch = max(min_c2c, float(p.outer_pitch) * pitch_factor)
    i_pitch = max(min_c2c, float(p.inner_pitch) * pitch_factor)

    c_o = p.wall_margin + d / 2.0
    c_i = c_o + d + max(0.0, p.zone_gap)

    est = sum(g.length for g in shapes) / o_pitch + sum(g.area for g in shapes) / (0.8 * i_pitch ** 2)
    if est > MAX_PIXELS:
        raise ValueError(f"About {est:,.0f} pixels would be generated (limit {MAX_PIXELS:,}).")

    allb = np.array([s.bounds for s in shapes])
    anchor = (float(allb[:, 0].min()), float(allb[:, 1].min()))

    index = PointIndex(min_c2c)
    removed = {"outer": 0, "inner": 0}

    outer_rings: List[List[List[XY]]] = []
    for g in shapes:
        kept_rings: List[List[XY]] = []
        if p.outer_enabled:
            raw = outer_rings_for_shape(g, c_o, o_pitch, min_c2c,
                                        p.corner_angle if p.outer_corners else 0.0)
            for ring in raw:
                kept = []
                for pt in ring:
                    if index.try_add(*pt):
                        kept.append(pt)
                    else:
                        removed["outer"] += 1
                if kept:
                    kept_rings.append(kept)
        outer_rings.append(kept_rings)

    inner_units: List[List[Unit]] = []
    for g in shapes:
        units: List[Unit] = []
        if p.inner_enabled:
            if p.inner_pattern == "rings":
                units = ring_units(g, c_i, i_pitch, min_c2c)
            else:
                region = g.buffer(-c_i, quad_segs=QUAD, join_style="round")
                units = lattice_units(region, i_pitch, p.inner_pattern, p.inner_angle, anchor)
            for u in units:
                kept = []
                for pt in u.pts:
                    if index.try_add(*pt):
                        kept.append(pt)
                    else:
                        removed["inner"] += 1
                u.pts = kept
            units = [u for u in units if u.pts]
        inner_units.append(units)

    cur_o = cur_i = (anchor[0], anchor[1])
    outer_pts: List[List[XY]] = []
    inner_pts: List[List[XY]] = []
    for si in range(len(shapes)):
        seq = chain_rings(outer_rings[si], cur_o)
        if seq:
            cur_o = seq[-1]
        outer_pts.append(seq)
        seq = order_inner(inner_units[si], p.inner_pattern, p.inner_order, cur_i)
        if seq:
            cur_i = seq[-1]
        inner_pts.append(seq)

    auto_pixels: List[Pixel] = []
    for zone, src in (("outer", outer_pts), ("inner", inner_pts)):
        for si in range(len(shapes)):
            for x, y in src[si]:
                auto_pixels.append(Pixel(x=x, y=y, zone=zone, shape=si, manual=False))

    filtered_auto: List[Pixel] = []
    for auto_idx, q in enumerate(auto_pixels):
        if auto_idx in manual_deleted:
            continue
        if auto_idx in manual_moved:
            nx, ny = manual_moved[auto_idx]
            q.x, q.y = float(nx), float(ny)
            q.manual = True
        filtered_auto.append(q)

    for item in manual_added:
        mx, my = float(item["x"]), float(item["y"])
        si = max(0, min(len(shapes) - 1, int(item.get("shape", 0))))
        filtered_auto.append(Pixel(x=mx, y=my, zone="manual", shape=si, manual=True))

    by_zone_shape: Dict[Tuple[str, int], List[Pixel]] = {}
    for q in filtered_auto:
        by_zone_shape.setdefault((q.zone, q.shape), []).append(q)

    letter_scope = p.chain_scope == "letter"
    specs: List[List[Pixel]] = []
    spec_zone: List[str] = []
    zones_present = ["outer", "inner", "manual"]

    if p.wiring == "linked":
        first, second = ("outer", "inner") if p.linked_order == "outer_first" else ("inner", "outer")
        order_zones = [first, second, "manual"]
        if letter_scope:
            for si in range(len(shapes)):
                s = [q for zn in order_zones for q in by_zone_shape.get((zn, si), [])]
                if s:
                    specs.append(s)
                    spec_zone.append("linked")
        else:
            s = [q for zn in order_zones for si in range(len(shapes)) for q in by_zone_shape.get((zn, si), [])]
            if s:
                specs.append(s)
                spec_zone.append("linked")
    else:
        for zn in zones_present:
            if letter_scope:
                for si in range(len(shapes)):
                    s = by_zone_shape.get((zn, si), [])
                    if s:
                        specs.append(s)
                        spec_zone.append(zn)
            else:
                s = [q for si in range(len(shapes)) for q in by_zone_shape.get((zn, si), [])]
                if s:
                    specs.append(s)
                    spec_zone.append(zn)

    chains: List[PortChain] = []
    next_port = max(1, int(p.outer_first_port))
    inner_started = False
    for spec, zn in zip(specs, spec_zone):
        if zn == "inner" and not inner_started:
            inner_started = True
            if p.inner_first_port and p.inner_first_port > 0:
                next_port = int(p.inner_first_port)
        for part in _split(spec, int(p.max_per_port)):
            chains.append(PortChain(next_port, part))
            next_port += 1

    cents = [_center_point(g) for g in shapes]
    g_i = 0
    placed: List[XY] = []
    for ch in chains:
        if not ch.pixels:
            continue
        f = ch.pixels[0]
        vx, vy = f.x - cents[f.shape][0], f.y - cents[f.shape][1]
        n = math.hypot(vx, vy)
        vx, vy = (vx / n, vy / n) if n > 1e-9 else (-1.0, 0.0)
        lx, ly = f.x + vx * p.label_offset, f.y + vy * p.label_offset
        for _ in range(12):
            if all(math.hypot(lx - ax, ly - ay) >= 3 * p.label_height for ax, ay in placed):
                break
            lx, ly = lx + vx * 2 * p.label_height, ly + vy * 2 * p.label_height
        placed.append((lx, ly))
        ch.label_xy = (lx, ly)
        for k, q in enumerate(ch.pixels, 1):
            g_i += 1
            q.port, q.idx, q.gidx = ch.port, k, g_i

    if p.outer_map_dx or p.outer_map_dy:
        for ch in chains:
            if ch.pixels and ch.pixels[0].zone == "outer" and ch.label_xy:
                lx, ly = ch.label_xy
                ch.label_xy = (lx + p.outer_map_dx, ly + p.outer_map_dy)
            for q in ch.pixels:
                if q.zone == "outer":
                    q.x += p.outer_map_dx
                    q.y += p.outer_map_dy

    all_px = [q for c in chains for q in c.pixels]
    per_letter: Dict[int, Dict[str, int]] = {}
    for si in range(len(shapes)):
        s_px = [q for q in all_px if q.shape == si]
        per_letter[si] = {
            "outer": sum(1 for q in s_px if q.zone == "outer"),
            "inner": sum(1 for q in s_px if q.zone == "inner"),
            "manual": sum(1 for q in s_px if q.zone == "manual"),
            "total": len(s_px),
        }

    stats = {
        "outer": sum(1 for q in all_px if q.zone == "outer"),
        "inner": sum(1 for q in all_px if q.zone == "inner"),
        "manual": sum(1 for q in all_px if q.zone == "manual"),
        "total": len(all_px),
        "removed": removed,
        "ports": [(c.port, len(c.pixels), sorted(c.zones)) for c in chains],
        "min_c2c": min_c2c,
        "c_outer": c_o,
        "c_inner": c_i,
    }
    return Layout(chains, log, stats, shapes, per_letter=per_letter)
