"""LedEdit-ready DXF export with mm / inches / ft unit support."""
from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import List, Tuple

import ezdxf
from ezdxf import units as ezunits

from .layout import Layout, PortChain, unit_to_mm
from .params import Params

LAYERS = {
    "LED_OUTER": 1,
    "LED_INNER": 5,
    "LED_MANUAL": 4,
    "WIRE_OUTER": 2,
    "WIRE_INNER": 3,
    "WIRE_LINKED": 6,
    "PORT_LABELS": 7,
    "LETTER_OUTLINE": 8,
    "SHEET_FRAME": 9,
}


def _export_scale_and_unit(p: Params) -> Tuple[float, int, str]:
    u = (p.export_unit or "mm").lower()
    if u in ("in", "inch", "inches"):
        return 1.0 / 25.4, ezunits.INCHES, "in"
    if u in ("ft", "foot", "feet"):
        return 1.0 / 304.8, ezunits.FOOT, "ft"
    return 1.0, ezunits.MM, "mm"


def _shift(layout: Layout, p: Params) -> Tuple[float, float]:
    if not p.move_to_origin:
        return (0.0, 0.0)
    xs, ys = [], []
    for c in layout.chains:
        for q in c.pixels:
            xs.append(q.x)
            ys.append(q.y)
        if c.label_xy:
            xs.append(c.label_xy[0])
            ys.append(c.label_xy[1])
    for g in layout.shapes:
        b = g.bounds
        xs += [b[0], b[2]]
        ys += [b[1], b[3]]
    return (min(xs), min(ys)) if xs else (0.0, 0.0)


def _add_rect_module(msp, cx: float, cy: float, w: float, h: float, ang_deg: float, layer: str, r12: bool):
    th = math.radians(ang_deg)
    ca, sa = math.cos(th), math.sin(th)
    hw, hh = w * 0.5, h * 0.5
    corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
    pts = [(cx + lx * ca - ly * sa, cy + lx * sa + ly * ca) for lx, ly in corners]
    if r12:
        msp.add_polyline2d(pts, close=True, dxfattribs={"layer": layer})
    else:
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})


def _write(path: Path, chains: List[PortChain], layout: Layout, p: Params,
           shift: Tuple[float, float]) -> None:
    scale, ez_unit, _ = _export_scale_and_unit(p)
    doc = ezdxf.new(p.dxf_version)
    if p.dxf_version != "R12":
        doc.units = ez_unit
        doc.header["$MEASUREMENT"] = 1 if ez_unit == ezunits.MM else 0
    for name, aci in LAYERS.items():
        doc.layers.add(name, color=aci)
    msp = doc.modelspace()
    sx, sy = shift
    r_mm = (p.lamp_dia if p.lamp_dia > 0 else p.module_dia) / 2.0
    r = r_mm * scale

    def S(x, y):
        return ((x - sx) * scale, (y - sy) * scale)

    r12 = p.dxf_version == "R12"
    for ch in chains:
        if not ch.pixels:
            continue
        pts = [S(q.x, q.y) for q in ch.pixels]
        for q, c in zip(ch.pixels, pts):
            lay = "LED_OUTER" if q.zone == "outer" else ("LED_MANUAL" if q.zone == "manual" else "LED_INNER")
            msp.add_circle(c, r, dxfattribs={"layer": lay})
            if p.module_preset != "round":
                _add_rect_module(msp, c[0], c[1], q.w_mm * scale, q.h_mm * scale, q.angle_deg, lay, r12)

        if not p.wiring_lines or not ch.label_xy:
            continue
        lab = S(*ch.label_xy)
        text = f"{p.port_prefix}{ch.port}"
        t = msp.add_text(text, height=p.label_height * scale, dxfattribs={"layer": "PORT_LABELS"})
        t.set_placement(lab)

        def wlayer(q):
            if q.zone == "outer":
                return "WIRE_OUTER"
            if q.zone == "manual":
                return "WIRE_LINKED"
            return "WIRE_INNER"

        chain_pts = [lab] + pts
        if p.wire_entity == "polyline":
            lay = wlayer(ch.pixels[0])
            if r12:
                msp.add_polyline2d(chain_pts, dxfattribs={"layer": lay})
            else:
                msp.add_lwpolyline(chain_pts, dxfattribs={"layer": lay})
        else:
            msp.add_line(lab, pts[0], dxfattribs={"layer": wlayer(ch.pixels[0])})
            for a, b, qb, qa in zip(pts[:-1], pts[1:], ch.pixels[1:], ch.pixels[:-1]):
                lay = wlayer(qb) if qa.zone == qb.zone else "WIRE_LINKED"
                msp.add_line(a, b, dxfattribs={"layer": lay})

    if p.include_outline:
        for g in layout.shapes:
            for ring in [g.exterior, *g.interiors]:
                pl = [S(x, y) for x, y in ring.coords[:-1]]
                if r12:
                    msp.add_polyline2d(pl, close=True, dxfattribs={"layer": "LETTER_OUTLINE"})
                else:
                    msp.add_lwpolyline(pl, close=True, dxfattribs={"layer": "LETTER_OUTLINE"})

    if p.nesting_enabled and layout.sheets:
        stride = (layout.sheets[0].width_mm + max(100.0, p.nest_gap * 4)) if layout.sheets else 0.0
        for sh in layout.sheets:
            if sh.width_mm > 0 and sh.height_mm > 0:
                x0 = (sh.index - 1) * stride
                rect = [S(x0, 0.0), S(x0 + sh.width_mm, 0.0),
                        S(x0 + sh.width_mm, sh.height_mm), S(x0, sh.height_mm)]
                if r12:
                    msp.add_polyline2d(rect, close=True, dxfattribs={"layer": "SHEET_FRAME"})
                else:
                    msp.add_lwpolyline(rect, close=True, dxfattribs={"layer": "SHEET_FRAME"})

    doc.saveas(str(path))


def write_csv(path: Path, layout: Layout, shift, p: Params) -> None:
    scale, _, u_label = _export_scale_and_unit(p)
    sx, sy = shift
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["global_index", "port", "index_in_port", "zone", "shape", "sheet",
                    "lenses", f"x_{u_label}", f"y_{u_label}"])
        for c in layout.chains:
            for q in c.pixels:
                w.writerow([q.gidx, q.port, q.idx, q.zone, q.shape + 1, q.sheet,
                            q.lenses, f"{(q.x - sx) * scale:.4f}", f"{(q.y - sy) * scale:.4f}"])


def export_all(out_path, layout: Layout, p: Params) -> List[Path]:
    out = Path(out_path)
    stem, folder = out.stem, out.parent
    shift = _shift(layout, p)
    written: List[Path] = []
    notes: List[str] = []

    if p.export_combined:
        f = folder / f"{stem}.dxf"
        _write(f, layout.chains, layout, p, shift)
        written.append(f)

    if p.export_zones:
        for zone, tag in (("outer", "OUTER"), ("inner", "INNER"), ("manual", "MANUAL")):
            chains = [c for c in layout.chains if c.zones == {zone}]
            if chains:
                f = folder / f"{stem}_{tag}.dxf"
                _write(f, chains, layout, p, shift)
                written.append(f)

    if p.export_ports:
        for c in layout.chains:
            f = folder / f"{stem}_{p.port_prefix}{c.port:02d}.dxf"
            _write(f, [c], layout, p, shift)
            written.append(f)

    if p.write_csv:
        f = folder / f"{stem}.csv"
        write_csv(f, layout, shift, p)
        written.append(f)

    layout.log.extend(notes)
    return written
