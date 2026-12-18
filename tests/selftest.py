"""Quick self-test: python tests/selftest.py   (needs only the runtime requirements, no display)

Workspace 1  spacing, wall margin, chain numbering, DXF wire ends, target counts, manual
             Add / Move / Delete replay (the basis of Undo / Reset)
Workspace 2  module packing for every preset x orientation: inside the letters, no overlaps,
             exact module / lens counts, manual edits, DXF read-back
Workspace 3  nesting: inside the margins, no overlaps, gap respected, rotation, multi-sheet,
             DXF read-back
"""
import sys, tempfile, itertools
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np
import ezdxf
import shapely
from shapely.ops import unary_union

from pixelgen.geometry_io import load_shapes
from pixelgen.layout import ManualOp, apply_manual_ops, generate
from pixelgen.dxf_export import export_all, export_modules_dxf, export_nest_dxf
from pixelgen.modules import ModuleOp, apply_module_ops, lens_centres, place_modules
from pixelgen.nesting import nest_letters
from pixelgen.params import MODULE_PRESETS, ModuleParams, NestParams, Params

ss = load_shapes(str(ROOT / "samples" / "sample_letters.dxf"))
wall = unary_union([g.boundary for g in ss.polys])


def check(p, label, export=False):
    lay = generate(ss.polys, p)
    xy = np.array([(q.x, q.y) for q in lay.pixels])
    assert len(xy), label
    d2 = ((xy[:, None, :] - xy[None, :, :]) ** 2).sum(-1)
    np.fill_diagonal(d2, np.inf)
    mind = float(np.sqrt(d2.min()))
    min_c2c = p.module_dia + p.min_gap
    assert mind >= min_c2c - 0.02, f"{label}: spacing {mind:.2f} < {min_c2c}"
    clear = min(wall.distance(shapely.Point(x, y)) for x, y in xy[::3]) - p.module_dia / 2
    assert clear >= p.wall_margin - 0.05, f"{label}: wall clearance {clear:.2f}"
    for c in lay.chains:
        assert [q.idx for q in c.pixels] == list(range(1, len(c.pixels) + 1)), label
    if export:
        with tempfile.TemporaryDirectory() as td:
            files = export_all(Path(td) / "t.dxf", lay, p)
            for f in files:
                if f.suffix != ".dxf":
                    continue
                msp = ezdxf.readfile(f).modelspace()
                nodes = {(round(e.dxf.center.x, 6), round(e.dxf.center.y, 6)) for e in msp if e.dxftype() == "CIRCLE"}
                nodes |= {(round(e.dxf.insert.x, 6), round(e.dxf.insert.y, 6)) for e in msp if e.dxftype() == "TEXT"}
                for e in msp:
                    if e.dxftype() == "LINE":
                        for pt in (e.dxf.start, e.dxf.end):
                            assert (round(pt.x, 6), round(pt.y, 6)) in nodes, f"{label}: loose wire end in {f.name}"
    print(f"ok  {label:34s} border={lay.stats['outer']:5d} fill={lay.stats['inner']:5d} ports={[c.port for c in lay.chains][:6]}")


for dia in (9, 10, 11, 12):
    check(Params(module_dia=dia, outer_pitch=dia + 8, inner_pitch=dia * 3.5), f"module {dia} mm", export=(dia == 12))
for pat, order in itertools.product(("hex", "grid", "rings"), ("rows", "nearest")):
    check(Params(inner_pattern=pat, inner_order=order, inner_pitch=30), f"fill {pat}/{order}")
check(Params(wiring="linked"), "linked chain", export=True)
check(Params(wiring="linked", chain_scope="letter"), "linked, chain per letter")
check(Params(chain_scope="letter", max_per_port=300), "per letter, max 300/port", export=True)
check(Params(outer_pitch=13, inner_pitch=13), "pitch == min spacing")
check(Params(dxf_version="R12", wire_entity="polyline"), "R12 + polyline", export=True)


# ============================================================================ Workspace 1 add-ons
print("-- Workspace 1: target counts, manual edits")
for pat in ("hex", "grid", "rings"):
    lay = generate(ss.polys, Params(outer_target=900, inner_target=500, inner_pattern=pat))
    assert abs(lay.stats["outer"] - 900) <= 2 and abs(lay.stats["inner"] - 500) <= 5, (pat, lay.stats["outer"], lay.stats["inner"])
    print(f"ok  target counts ({pat:5s})              border={lay.stats['outer']} fill={lay.stats['inner']}")
lay = generate(ss.polys, Params())
assert sum(r["outer"] + r["inner"] for r in lay.stats["per_shape"]) == lay.stats["total"]
p = Params()
base = generate(ss.polys, p)
q_del = base.pixels[10]
q_mov = [q for q in base.pixels if q.zone == "inner"][5]
ops = [ManualOp("del", q_del.x, q_del.y), ManualOp("move", q_mov.x, q_mov.y, x2=q_mov.x + 7, y2=q_mov.y + 3),
       ManualOp("add", 300, 220, "inner"), ManualOp("add", 15, 15, "outer")]
res = apply_manual_ops(base, ops, p)
assert res.stats["total"] == base.stats["total"] + 1 and res.stats["manual"] == {"added": 2, "deleted": 1, "moved": 1, "skipped": 0}
assert sum(r["outer"] + r["inner"] for r in res.stats["per_shape"]) == res.stats["total"]
assert generate(ss.polys, p).stats["total"] == base.stats["total"], "base layout must stay untouched"
for c in res.chains:
    assert [q.idx for q in c.pixels] == list(range(1, len(c.pixels) + 1))
assert [(q.x, q.y) for q in apply_manual_ops(base, [], p).pixels] == [(q.x, q.y) for q in base.pixels]
# undo == replaying a shorter op list
assert apply_manual_ops(base, ops[:2], p).stats["total"] == base.stats["total"] - 1
assert apply_manual_ops(base, [ManualOp("del", -9999, -9999)], p).stats["manual"]["skipped"] == 1
print("ok  manual add / move / delete / replay")

# ============================================================================ Workspace 2
print("-- Workspace 2: module placement")
for name, v in MODULE_PRESETS.items():
    if not v:
        continue
    for orient in ("auto", "horizontal", "vertical"):
        mp = ModuleParams(preset=name, mod_length=v[0], mod_width=v[1], lenses=v[2], orientation=orient)
        ml = place_modules(ss.polys, mp)
        st = ml.stats
        assert st["modules"] > 0 and st["flagged"] == 0 and st["unassigned"] == 0, (name, orient)
        assert st["lenses"] == st["modules"] * v[2] == sum(r["lenses"] for r in st["per_shape"]), (name, orient)
        assert sum(r["modules"] for r in st["per_shape"]) == st["modules"]
        for m in ml.modules:                      # fully inside its letter, wall margin respected
            region = ml.shapes[m.shape].buffer(-mp.wall_margin + 0.02)
            assert region.contains(m.rect), (name, orient, "outside")
        rects = [m.rect for m in ml.modules]
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                if rects[i].bounds[2] < rects[j].bounds[0] - 1e-9:
                    continue
                assert rects[i].intersection(rects[j]).area < 1e-3, (name, orient, "overlap")
        print(f"ok  {name:34s} {orient:10s} modules={st['modules']:5d} lenses={st['lenses']:5d}")
mp = ModuleParams()
mb = place_modules(ss.polys, mp)
m0 = mb.stats["modules"]
mm = mb.modules
mops = [ModuleOp("add", 150, 250, "H"), ModuleOp("rot", mm[3].cx, mm[3].cy),
        ModuleOp("move", mm[4].cx, mm[4].cy, x2=mm[4].cx + 3, y2=mm[4].cy), ModuleOp("del", mm[0].cx, mm[0].cy)]
mr = apply_module_ops(mb, mops, mp)
assert mr.stats["modules"] == m0 and mr.stats["manual"]["rotated"] == 1 and mr.stats["manual"]["moved"] == 1
assert mr.stats["flagged"] >= 1, "a module dropped into the counter must be flagged"
assert place_modules(ss.polys, mp).stats["modules"] == m0 and apply_module_ops(mb, [], mp).stats["modules"] == m0
assert apply_module_ops(mb, mops[:1], mp).stats["modules"] == m0 + 1
print("ok  module add / rotate / move / delete / replay")
with tempfile.TemporaryDirectory() as td:
    for ver in ("R2000", "R12"):
        mpx = ModuleParams(dxf_version=ver)
        mlx = place_modules(ss.polys, mpx)
        files = export_modules_dxf(Path(td) / f"m_{ver}.dxf", mlx, mpx)
        msp = ezdxf.readfile(files[0]).modelspace()
        layers = {}
        for e in msp:
            layers[e.dxf.layer] = layers.get(e.dxf.layer, 0) + 1
        assert layers["MODULES"] == mlx.stats["modules"] and layers["LENSES"] == mlx.stats["lenses"], ver
        assert (Path(td) / f"m_{ver}_counts.csv").read_text().strip().splitlines()[-1].startswith("TOTAL")
print("ok  module DXF + CSV export (R2000, R12)")

# ============================================================================ Workspace 3
print("-- Workspace 3: nesting")
allsel = list(range(len(ss.polys)))


def nest_check(np_, sel, label):
    r = nest_letters(ss.polys, sel, np_)
    placed = [pl for sh in r.sheets for pl in sh.placements]
    assert sorted(pl.shape for pl in placed) + sorted(r.too_big) == sorted(sel), label
    for sh in r.sheets:
        for pl in sh.placements:
            x0, y0, x1, y1 = pl.poly.bounds
            assert x0 >= r.margin - 1e-6 and y0 >= r.margin - 1e-6, label
            assert x1 <= r.sheet_w - r.margin + 1e-6 and y1 <= r.sheet_h - r.margin + 1e-6, label
            assert abs(pl.poly.area - ss.polys[pl.shape].area) < 1e-3 * ss.polys[pl.shape].area, label
            assert np_.allow_rotate or not pl.rotated, label
        for i, a in enumerate(sh.placements):
            for b in sh.placements[i + 1:]:
                assert a.poly.intersection(b.poly).area < 1e-6, (label, "overlap")
                ax0, ay0, ax1, ay1 = a.poly.bounds
                bx0, by0, bx1, by1 = b.poly.bounds
                assert max(bx0 - ax1, ax0 - bx1, by0 - ay1, ay0 - by1) >= np_.letter_gap - 1e-6, (label, "gap")
    print(f"ok  nesting {label:30s} sheets={len(r.sheets)} placed={len(placed)} too_big={len(r.too_big)}")
    return r


nest_check(NestParams(), allsel, "4x8 ft, rotation")
nest_check(NestParams(allow_rotate=False), allsel, "4x8 ft, no rotation")
nest_check(NestParams(sheet_preset="Custom", sheet_unit="in", sheet_w=24, sheet_h=36, letter_gap=12), allsel, "24x36 in")
r_multi = nest_check(NestParams(sheet_preset="Custom", sheet_unit="mm", sheet_w=1000, sheet_h=700), allsel, "1000x700 mm (multi)")
assert len(r_multi.sheets) > 1
r_big = nest_check(NestParams(sheet_preset="Custom", sheet_unit="mm", sheet_w=300, sheet_h=300), allsel, "300x300 mm (too big)")
assert len(r_big.too_big) == len(allsel)
nest_check(NestParams(), [], "empty selection")
nest_check(NestParams(), [0, 3, 7], "subset")
assert abs(NestParams(sheet_unit="ft", sheet_w=4, sheet_h=8).sheet_mm()[0] - 1219.2) < 1e-9
with tempfile.TemporaryDirectory() as td:
    for ver in ("R2000", "R12"):
        npx = NestParams(dxf_version=ver, sheet_preset="Custom", sheet_unit="mm", sheet_w=1500, sheet_h=1000)
        rx = nest_letters(ss.polys, allsel, npx)
        files = export_nest_dxf(Path(td) / f"n_{ver}.dxf", rx, npx)
        assert len(files) == len(rx.sheets)
        tot = {}
        for f in files:
            for e in ezdxf.readfile(f).modelspace():
                tot[e.dxf.layer] = tot.get(e.dxf.layer, 0) + 1
        holes = sum(len(pl.poly.interiors) for sh in rx.sheets for pl in sh.placements)
        assert tot["CUT_OUTER"] == len(allsel) and tot["CUT_INNER"] == holes, ver
print("ok  nested DXF export (R2000, R12)")
print("ALL OK")
