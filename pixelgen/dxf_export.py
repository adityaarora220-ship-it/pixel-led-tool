"""LedEdit-ready DXF export + Sign Module placement DXF + Laser Nesting DXF."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import List, Tuple

import ezdxf
from ezdxf import units as ezunits
from shapely.geometry import Polygon

from .layout import LaserNestResult, Layout, ModuleEstimateResult, PortChain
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
}


def _export_scale_and_unit(unit_name: str) -> Tuple[float, int, str]:
    u = (unit_name or "mm").lower()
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


def _write(path: Path, chains: List[PortChain], layout: Layout, p: Params,
           shift: Tuple[float, float]) -> None:
    scale, ez_unit, _ = _export_scale_and_unit(p.export_unit)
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

    doc.saveas(str(path))


def export_sign_modules_dxf(out_path, shapes: List[Polygon], est: ModuleEstimateResult,
                            export_unit: str = "mm", dxf_version: str = "R2000") -> Path:
    """Export normal letters + fitted rectangular sign modules (no LED wiring)."""
    out = Path(out_path)
    scale, ez_unit, _ = _export_scale_and_unit(export_unit)
    doc = ezdxf.new(dxf_version)
    if dxf_version != "R12":
        doc.units = ez_unit
        doc.header["$MEASUREMENT"] = 1 if ez_unit == ezunits.MM else 0
    doc.layers.add("LETTER_OUTLINE", color=8)
    doc.layers.add("SIGN_MODULES", color=5)
    msp = doc.modelspace()
    r12 = dxf_version == "R12"

    for g in shapes:
        for ring in [g.exterior, *g.interiors]:
            pts = [(x * scale, y * scale) for x, y in ring.coords[:-1]]
            if r12:
                msp.add_polyline2d(pts, close=True, dxfattribs={"layer": "LETTER_OUTLINE"})
            else:
                msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "LETTER_OUTLINE"})

    for mod in est.modules:
        pts = [(x * scale, y * scale) for x, y in mod.poly.exterior.coords[:-1]]
        if r12:
            msp.add_polyline2d(pts, close=True, dxfattribs={"layer": "SIGN_MODULES"})
        else:
            msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "SIGN_MODULES"})

    doc.saveas(str(out))
    return out


def export_laser_nest_dxf(out_path, nest_res: LaserNestResult, export_unit: str = "mm",
                          dxf_version: str = "R2000", gap_mm: float = 10.0) -> Path:
    """Export nested laser-cut letters onto sheets in mm / inches / ft."""
    out = Path(out_path)
    scale, ez_unit, _ = _export_scale_and_unit(export_unit)
    doc = ezdxf.new(dxf_version)
    if dxf_version != "R12":
        doc.units = ez_unit
        doc.header["$MEASUREMENT"] = 1 if ez_unit == ezunits.MM else 0
    doc.layers.add("LASER_CUT", color=7)
    doc.layers.add("SHEET_BORDER", color=3)
    msp = doc.modelspace()
    r12 = dxf_version == "R12"

    stride = ((nest_res.sheets[0].width_mm + max(100.0, gap_mm * 4)) if nest_res.sheets else 0.0)
    for sh in nest_res.sheets:
        x_base = (sh.index - 1) * stride
        frame = [
            (x_base * scale, 0.0),
            ((x_base + sh.width_mm) * scale, 0.0),
            ((x_base + sh.width_mm) * scale, sh.height_mm * scale),
            (x_base * scale, sh.height_mm * scale),
        ]
        if r12:
            msp.add_polyline2d(frame, close=True, dxfattribs={"layer": "SHEET_BORDER"})
        else:
            msp.add_lwpolyline(frame, close=True, dxfattribs={"layer": "SHEET_BORDER"})

        for part in sh.parts:
            for ring in [part.poly.exterior, *part.poly.interiors]:
                pts = [((x + x_base) * scale, y * scale) for x, y in ring.coords[:-1]]
                if r12:
                    msp.add_polyline2d(pts, close=True, dxfattribs={"layer": "LASER_CUT"})
                else:
                    msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": "LASER_CUT"})

    doc.saveas(str(out))
    return out


def write_csv(path: Path, layout: Layout, shift, p: Params) -> None:
    scale, _, u_label = _export_scale_and_unit(p.export_unit)
    sx, sy = shift
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["global_index", "port", "index_in_port", "zone", "shape",
                    f"x_{u_label}", f"y_{u_label}"])
        for c in layout.chains:
            for q in c.pixels:
                w.writerow([q.gidx, q.port, q.idx, q.zone, q.shape + 1,
                            f"{(q.x - sx) * scale:.4f}", f"{(q.y - sy) * scale:.4f}"])


def export_all(out_path, layout: Layout, p: Params) -> List[Path]:
    out = Path(out_path)
    stem, folder = out.stem, out.parent
    shift = _shift(layout, p)
    written: List[Path] = []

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

    return written
