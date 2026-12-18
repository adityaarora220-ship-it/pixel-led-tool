"""Workspace 3 engine: nests letter outlines onto laser-cutting sheets.

Letters are packed by bounding box with a MaxRects bin packer (several heuristics / sort
orders are tried and the most compact result wins).  Each letter box is inflated by the
letter gap and the sheet is reduced by the edge margin, so after placement every letter is
at least `edge_margin` from the sheet edge and `letter_gap` from its neighbours.  Optional
90 degree rotation; letters that do not fit are moved to an additional sheet.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from shapely.affinity import rotate, translate
from shapely.geometry import Polygon

from .params import NestParams

Rect = Tuple[float, float, float, float]


# ----------------------------------------------------------------------------- result types
@dataclass
class Placement:
    shape: int                   # letter index (0-based, same order as the other workspaces)
    poly: Polygon                # letter in sheet coordinates (origin = sheet corner)
    rotated: bool
    x: float                     # bounding-box origin on the sheet
    y: float
    w: float
    h: float


@dataclass
class Sheet:
    index: int
    width: float
    height: float
    placements: List[Placement] = field(default_factory=list)

    @property
    def letter_area(self) -> float:
        return sum(p.poly.area for p in self.placements)

    @property
    def utilisation(self) -> float:
        return self.letter_area / (self.width * self.height) if self.width * self.height else 0.0


@dataclass
class NestResult:
    sheets: List[Sheet]
    too_big: List[int]
    log: List[str]
    sheet_w: float
    sheet_h: float
    margin: float
    gap: float


# ----------------------------------------------------------------------------- MaxRects packer
class _MaxRects:
    def __init__(self, w: float, h: float):
        self.free: List[Rect] = [(0.0, 0.0, w, h)]

    def find(self, w: float, h: float, allow_rot: bool, heur: str):
        best = None
        rots = (False, True) if allow_rot and abs(w - h) > 1e-9 else (False,)
        for fx, fy, fw, fh in self.free:
            for rot in rots:
                rw, rh = (h, w) if rot else (w, h)
                if rw <= fw + 1e-9 and rh <= fh + 1e-9:
                    if heur == "bssf":
                        score = (min(fw - rw, fh - rh), max(fw - rw, fh - rh))
                    elif heur == "baf":
                        score = (fw * fh - rw * rh, min(fw - rw, fh - rh))
                    else:                                   # bottom-left
                        score = (fy + rh, fx)
                    if best is None or score < best[0]:
                        best = (score, fx, fy, rw, rh, rot)
        return best

    def place(self, x: float, y: float, w: float, h: float) -> None:
        new: List[Rect] = []
        for fx, fy, fw, fh in self.free:
            if x >= fx + fw - 1e-9 or x + w <= fx + 1e-9 or y >= fy + fh - 1e-9 or y + h <= fy + 1e-9:
                new.append((fx, fy, fw, fh))
                continue
            if x > fx + 1e-9:
                new.append((fx, fy, x - fx, fh))
            if x + w < fx + fw - 1e-9:
                new.append((x + w, fy, fx + fw - (x + w), fh))
            if y > fy + 1e-9:
                new.append((fx, fy, fw, y - fy))
            if y + h < fy + fh - 1e-9:
                new.append((fx, y + h, fw, fy + fh - (y + h)))
        keep: List[Rect] = []
        for i, a in enumerate(new):
            contained = False
            for j, b in enumerate(new):
                if i != j and a[0] >= b[0] - 1e-9 and a[1] >= b[1] - 1e-9 \
                        and a[0] + a[2] <= b[0] + b[2] + 1e-9 and a[1] + a[3] <= b[1] + b[3] + 1e-9 \
                        and (a != b or i > j):
                    contained = True
                    break
            if not contained:
                keep.append(a)
        self.free = keep


def _bbox(poly: Polygon) -> Tuple[float, float, float, float]:
    return poly.bounds


def _pack_once(items: List[Tuple[int, float, float]], bin_w: float, bin_h: float,
               gap: float, allow_rot: bool, heur: str):
    """Packs (idx, w, h) boxes into as many bins as needed. Returns [[(idx, x, y, rotated), ...], ...]."""
    remaining = list(items)
    sheets: List[List[Tuple[int, float, float, bool]]] = []
    while remaining:
        mr = _MaxRects(bin_w, bin_h)
        placed: List[Tuple[int, float, float, bool]] = []
        rest = []
        for idx, w, h in remaining:
            hit = mr.find(w + gap, h + gap, allow_rot, heur)
            if hit is None:
                rest.append((idx, w, h))
                continue
            _s, fx, fy, rw, rh, rot = hit
            mr.place(fx, fy, rw, rh)
            placed.append((idx, fx, fy, rot))
        if not placed:                                   # nothing fits any more
            break
        sheets.append(placed)
        remaining = rest
    return sheets, remaining


def nest_letters(shapes: Sequence[Polygon], selected: Sequence[int], np_: NestParams) -> NestResult:
    W, H = np_.sheet_mm()
    m, gap = max(0.0, np_.edge_margin), max(0.0, np_.letter_gap)
    log: List[str] = []
    if W <= 2 * m or H <= 2 * m:
        return NestResult([], list(selected), ["Sheet is smaller than twice the edge margin."], W, H, m, gap)

    bin_w, bin_h = W - 2 * m + gap, H - 2 * m + gap
    items: List[Tuple[int, float, float]] = []
    too_big: List[int] = []
    for i in selected:
        if not (0 <= i < len(shapes)):
            continue
        x0, y0, x1, y1 = _bbox(shapes[i])
        w, h = x1 - x0, y1 - y0
        fits = (w + gap <= bin_w + 1e-9 and h + gap <= bin_h + 1e-9) or \
               (np_.allow_rotate and h + gap <= bin_w + 1e-9 and w + gap <= bin_h + 1e-9)
        if fits:
            items.append((i, w, h))
        else:
            too_big.append(i)
    if too_big:
        log.append("Too large for the sheet: " + ", ".join(f"letter {i + 1}" for i in too_big))

    best = None
    sorts = (lambda t: -(t[1] * t[2]), lambda t: -max(t[1], t[2]), lambda t: -t[2])
    for key in sorts:
        ordered = sorted(items, key=key)
        for heur in ("bssf", "baf", "bl"):
            sheets, rest = _pack_once(ordered, bin_w, bin_h, gap, np_.allow_rotate, heur)
            extent = 0.0
            for s in sheets:
                extent += max((y + (w if r else h)) for (idx, _x, y, r) in s
                              for (w, h) in [(_wh(shapes[idx]))]) if s else 0.0
            score = (len(rest), len(sheets), extent)
            if best is None or score < best[0]:
                best = (score, sheets, rest)

    sheets_out: List[Sheet] = []
    if best is not None:
        _score, sheets, rest = best
        too_big += [i for i, _w, _h in rest]
        for si, placed in enumerate(sheets):
            sh = Sheet(si, W, H)
            for idx, x, y, rot in placed:
                g = shapes[idx]
                if rot:
                    g = rotate(g, 90, origin=(0, 0))
                gx0, gy0, gx1, gy1 = g.bounds
                g = translate(g, m + x - gx0, m + y - gy0)
                sh.placements.append(Placement(idx, g, rot, m + x, m + y, gx1 - gx0, gy1 - gy0))
            sheets_out.append(sh)
    return NestResult(sheets_out, too_big, log, W, H, m, gap)


def _wh(poly: Polygon) -> Tuple[float, float]:
    x0, y0, x1, y1 = poly.bounds
    return (x1 - x0, y1 - y0)
