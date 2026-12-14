"""Pixel placement engine.

Zones
-----
OUTER  : one row of modules whose centres sit `wall_margin + module/2` inside the wall,
         evenly spaced along every boundary ring (outer boundary AND counters), with a
         module forced onto each sharp corner.
INNER  : hex / grid / concentric fill inside the region that starts one module + gap
         beyond the border row, so the two zones never touch.

Then too-close pixels are removed (border has priority), pixels are ordered into
wiring chains and split into ports.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import shapely
from shapely.geometry import Polygon
from shapely.geometry.polygon import orient

from .params import Params

XY = Tuple[float, float]
QUAD = 16          # buffer round-join resolution
MAX_PIXELS = 150_000   # safety limit against wrong units / tiny pitch


# ----------------------------------------------------------------------------- types
@dataclass
class Pixel:
    x: float
    y: float
    zone: str            # "outer" | "inner"
    shape: int           # index of the letter / shape
    port: int = 0
    idx: int = 0         # 1-based position inside its port chain
    gidx: int = 0        # 1-based position in the whole export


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
    kind: str            # "row" | "ring"
    order: float


@dataclass
class Layout:
    chains: List[PortChain]
    log: List[str]
    stats: Dict
    shapes: List[Polygon]

    @property
    def pixels(self) -> List[Pixel]:
        return [px for c in self.chains for px in c.pixels]


# ----------------------------------------------------------------------------- helpers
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
        return (c.x, c.y)
    r = poly.representative_point()
    return (r.x, r.y)


class PointIndex:
    """Spatial hash that rejects points closer than min_dist to an accepted one."""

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


# ----------------------------------------------------------------------------- ring sampling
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
    """Evenly place points along an open polyline (first point included, last excluded).
    Spacing is as close to `pitch` as possible while every chord stays >= min_pitch."""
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
    """Pixels around a closed ring, in ring order.  With corner_angle > 0 a pixel is put
    on every vertex that turns by at least that angle and the stretches between corners
    are spaced evenly."""
    pts = np.asarray(coords, dtype=float)
    if len(pts) > 1 and np.allclose(pts[0], pts[-1]):
        pts = pts[:-1]
    pts = _dedupe(pts)
    n = len(pts)
    if n < 3:
        return [(float(pts[0, 0]), float(pts[0, 1]))] if n else []

    corners = np.where(_turning(pts) >= corner_angle)[0] if corner_angle > 0 else np.array([], int)
    if len(corners) == 0:
        start = int(np.lexsort((pts[:, 0], pts[:, 1]))[0])      # lowest, then left-most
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


# ----------------------------------------------------------------------------- zones
def outer_rings_for_shape(poly: Polygon, c_o: float, pitch: float, min_c2c: float,
                          corner_angle: float) -> List[List[XY]]:
    region = poly.buffer(-c_o, quad_segs=QUAD, join_style="round")
    rings: List[List[XY]] = []
    for part in iter_polygons(region):
        part = orient(part, 1.0)          # exterior CCW, holes CW -> consistent flow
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

    # guarantee at least one pixel in every separate island of the fill region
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


# ----------------------------------------------------------------------------- ordering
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
    # serpentine over lattice rows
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


# ----------------------------------------------------------------------------- main
def _split(seq: list, max_n: int) -> List[list]:
    if max_n and max_n > 0 and len(seq) > max_n:
        return [seq[i:i + max_n] for i in range(0, len(seq), max_n)]
    return [seq] if seq else []


def generate(shapes: List[Polygon], p: Params) -> Layout:
    log: List[str] = []
    shapes = sorted(shapes, key=lambda g: (g.centroid.x, g.centroid.y))
    if not shapes:
        return Layout([], ["No shapes loaded."], {}, [])

    d = float(p.module_dia)
    min_c2c = d + max(0.0, p.min_gap)
    o_pitch, i_pitch = float(p.outer_pitch), float(p.inner_pitch)
    if o_pitch < min_c2c:
        log.append(f"Border pitch raised {o_pitch:g} -> {min_c2c:g} mm (module + min gap).")
        o_pitch = min_c2c
    if i_pitch < min_c2c:
        log.append(f"Fill pitch raised {i_pitch:g} -> {min_c2c:g} mm (module + min gap).")
        i_pitch = min_c2c
    lamp = p.lamp_dia if p.lamp_dia > 0 else d
    if lamp > min_c2c + 1e-6:
        log.append(f"Note: DXF circle dia {lamp:g} mm is larger than the minimum spacing "
                   f"{min_c2c:g} mm - circles overlap in the drawing (use LedEdit 'fully accurate' import).")

    c_o = p.wall_margin + d / 2
    c_i = c_o + d + max(0.0, p.zone_gap)

    est = sum(g.length for g in shapes) / o_pitch + sum(g.area for g in shapes) / (0.8 * i_pitch ** 2)
    if est > MAX_PIXELS:
        raise ValueError(f"About {est:,.0f} pixels would be generated (limit {MAX_PIXELS:,}). "
                         f"Check 'Input units' and the pitch values.")
    allb = np.array([s.bounds for s in shapes])
    anchor = (float(allb[:, 0].min()), float(allb[:, 1].min()))

    index = PointIndex(min_c2c)
    removed = {"outer": 0, "inner": 0}

    # ---- outer (priority) ----------------------------------------------------
    outer_rings: List[List[List[XY]]] = []
    for si, g in enumerate(shapes):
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
            if not kept_rings:
                log.append(f"Shape {si + 1}: no border pixels - strokes narrower than "
                           f"{2 * c_o:.0f} mm (2 x (wall margin + module/2)).")
        outer_rings.append(kept_rings)

    # ---- inner ---------------------------------------------------------------
    inner_units: List[List[Unit]] = []
    for si, g in enumerate(shapes):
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
            if not units:
                log.append(f"Shape {si + 1}: no fill pixels - strokes narrower than "
                           f"{2 * c_i:.0f} mm for the current margins/gaps.")
        inner_units.append(units)

    if removed["outer"] or removed["inner"]:
        log.append(f"Removed too-close pixels: border {removed['outer']}, fill {removed['inner']}.")

    # ---- order each zone, shape by shape ---------------------------------------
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

    def px(zone, si, pts):
        return [Pixel(x, y, zone, si) for x, y in pts]

    # ---- chains (before port split) --------------------------------------------
    letter_scope = p.chain_scope == "letter"
    specs: List[List[Pixel]] = []          # in port-number order
    spec_zone: List[str] = []              # "outer" / "inner" / "linked"
    if p.wiring == "linked":
        first, second = ("outer", "inner") if p.linked_order == "outer_first" else ("inner", "outer")
        src = {"outer": outer_pts, "inner": inner_pts}
        if letter_scope:
            for si in range(len(shapes)):
                s = px(first, si, src[first][si]) + px(second, si, src[second][si])
                if s:
                    specs.append(s)
                    spec_zone.append("linked")
        else:
            s = [q for si in range(len(shapes)) for q in px(first, si, src[first][si])]
            s += [q for si in range(len(shapes)) for q in px(second, si, src[second][si])]
            if s:
                specs.append(s)
                spec_zone.append("linked")
    else:
        for zone, src in (("outer", outer_pts), ("inner", inner_pts)):
            if letter_scope:
                for si in range(len(shapes)):
                    s = px(zone, si, src[si])
                    if s:
                        specs.append(s)
                        spec_zone.append(zone)
            else:
                s = [q for si in range(len(shapes)) for q in px(zone, si, src[si])]
                if s:
                    specs.append(s)
                    spec_zone.append(zone)

    # ---- ports -----------------------------------------------------------------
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

    # ---- numbering + labels + map offsets ----------------------------------------
    cents = [_center_point(g) for g in shapes]
    g_i = 0
    placed: List[XY] = []
    for ch in chains:
        f = ch.pixels[0]
        vx, vy = f.x - cents[f.shape][0], f.y - cents[f.shape][1]
        n = math.hypot(vx, vy)
        vx, vy = (vx / n, vy / n) if n > 1e-9 else (-1.0, 0.0)
        lx, ly = f.x + vx * p.label_offset, f.y + vy * p.label_offset
        for _ in range(12):                  # keep port labels from sitting on top of each other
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
            if ch.pixels[0].zone == "outer":
                lx, ly = ch.label_xy
                ch.label_xy = (lx + p.outer_map_dx, ly + p.outer_map_dy)
            for q in ch.pixels:
                if q.zone == "outer":
                    q.x += p.outer_map_dx
                    q.y += p.outer_map_dy
        log.append(f"Border zone shifted by ({p.outer_map_dx:g}, {p.outer_map_dy:g}) mm in the exported map.")

    n_out = sum(1 for c in chains for q in c.pixels if q.zone == "outer")
    n_in = sum(1 for c in chains for q in c.pixels if q.zone == "inner")
    stats = {
        "outer": n_out, "inner": n_in, "total": n_out + n_in,
        "removed": removed, "ports": [(c.port, len(c.pixels), sorted(c.zones)) for c in chains],
        "min_c2c": min_c2c, "c_outer": c_o, "c_inner": c_i,
    }
    return Layout(chains, log, stats, shapes)
