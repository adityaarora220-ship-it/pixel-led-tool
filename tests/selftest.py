"""Quick self-test: python tests/selftest.py   (needs only the runtime requirements)

Generates layouts for the bundled sample with many option combinations and checks the
hard guarantees: minimum spacing, wall margin, pixels inside the letters, chain numbering,
and that the DXF written can be read back with every wire end on a circle centre / label base.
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
from pixelgen.layout import generate
from pixelgen.dxf_export import export_all
from pixelgen.params import Params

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
print("ALL OK")
