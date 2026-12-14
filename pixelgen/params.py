"""Parameter model + UI field spec.

One source of truth for the GUI (auto-built from FIELDS), the CLI (--set key=value)
and preset files (JSON).  All lengths are millimetres.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, asdict, fields
from pathlib import Path
from typing import Optional, Tuple


@dataclass
class Params:
    # ---- Input ----------------------------------------------------------
    input_units: str = "auto"      # auto | mm | cm | inch | m
    flatten_tol: float = 0.05      # curve -> polyline tolerance (mm)
    join_tol: float = 0.2          # gap that is still closed when joining open paths (mm)

    # ---- Module ---------------------------------------------------------
    module_dia: float = 12.0       # pixel module / hole diameter
    wall_margin: float = 4.0       # clear distance wall -> module edge
    min_gap: float = 1.0           # minimum clear gap between any two modules

    # ---- Outer border ---------------------------------------------------
    outer_enabled: bool = True
    outer_pitch: float = 20.0      # target centre-to-centre along the border
    outer_corners: bool = True     # force a pixel on every sharp corner
    corner_angle: float = 40.0     # turning angle that counts as a "sharp corner"

    # ---- Inner fill -----------------------------------------------------
    inner_enabled: bool = True
    inner_pattern: str = "hex"     # hex | grid | rings
    inner_pitch: float = 40.0
    inner_angle: float = 0.0       # lattice rotation (deg)
    zone_gap: float = 6.0          # clear gap border modules <-> fill modules
    inner_order: str = "rows"      # rows (serpentine) | nearest

    # ---- Wiring / ports -------------------------------------------------
    wiring: str = "separate"       # separate | linked
    linked_order: str = "outer_first"
    chain_scope: str = "sign"      # sign (all letters on one chain) | letter (chain per letter)
    max_per_port: int = 0          # 0 = unlimited
    outer_first_port: int = 1
    inner_first_port: int = 0      # 0 = continue after the border ports
    port_prefix: str = "P"
    outer_map_dx: float = 0.0      # shift BORDER zone in the exported map (optional trick)
    outer_map_dy: float = 0.0

    # ---- Export ---------------------------------------------------------
    dxf_version: str = "R2000"
    lamp_dia: float = 0.0          # circle diameter written to DXF (0 = module_dia)
    wiring_lines: bool = True      # draw port-label -> lamp -> lamp ... connection lines
    wire_entity: str = "line"      # line | polyline
    label_height: float = 15.0
    label_offset: float = 30.0
    export_combined: bool = True
    export_zones: bool = True
    export_ports: bool = False
    include_outline: bool = False
    move_to_origin: bool = True
    write_csv: bool = True

    # -- helpers ----------------------------------------------------------
    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Params":
        base = cls()
        for f in fields(cls):
            if f.name in d:
                default = getattr(base, f.name)
                v = d[f.name]
                try:
                    if isinstance(default, bool):
                        v = bool(v)
                    elif isinstance(default, int):
                        v = int(float(v))
                    elif isinstance(default, float):
                        v = float(v)
                    else:
                        v = str(v)
                except (TypeError, ValueError):
                    continue
                setattr(base, f.name, v)
        return base

    def save(self, path) -> None:
        Path(path).write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path) -> "Params":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


@dataclass
class Field:
    tab: str
    name: str
    label: str
    kind: str                      # float | int | bool | choice
    tip: str = ""
    choices: Tuple = ()            # choice: ((value, label), ...) ; float: suggested values
    lo: Optional[float] = None
    hi: Optional[float] = None


YESNO = ()
FIELDS = [
    # ---------------- Module ----------------
    Field("Module", "module_dia", "Module diameter (mm)", "float",
          "Pixel module / hole diameter. 9-12 mm typical.", (9, 10, 11, 12), 3, 40),
    Field("Module", "wall_margin", "Wall margin (mm)", "float",
          "Clear distance from the letter wall to the EDGE of the border modules.", (), 0, 50),
    Field("Module", "min_gap", "Min gap between modules (mm)", "float",
          "Anything closer than module + this gap (centre to centre) is removed.", (), 0, 50),
    Field("Module", "input_units", "Input units", "choice",
          "Units of the imported DXF. 'auto' reads $INSUNITS (falls back to mm).",
          (("auto", "Auto (from DXF)"), ("mm", "mm"), ("cm", "cm"), ("inch", "inch"), ("m", "m"))),
    Field("Module", "flatten_tol", "Curve tolerance (mm)", "float",
          "Max deviation when converting curves to line segments.", (), 0.005, 2),
    Field("Module", "join_tol", "Join gap tolerance (mm)", "float",
          "Open paths whose ends are closer than this are joined into closed shapes.", (), 0, 5),
    # ---------------- Border ----------------
    Field("Outer border", "outer_enabled", "Enable outer border", "bool"),
    Field("Outer border", "outer_pitch", "Border pitch (mm)", "float",
          "Target centre-to-centre spacing along the border.", (), 1, 500),
    Field("Outer border", "outer_corners", "Pixel on sharp corners", "bool",
          "Forces a module on every sharp corner so the outline looks closed."),
    Field("Outer border", "corner_angle", "Corner angle (deg)", "float",
          "Turning angle at a vertex above which it counts as a sharp corner.", (), 10, 120),
    # ---------------- Inner ----------------
    Field("Inner fill", "inner_enabled", "Enable inner fill", "bool"),
    Field("Inner fill", "inner_pattern", "Fill pattern", "choice",
          "Hex = staggered (most even), Grid = square, Rings = concentric offsets.",
          (("hex", "Hex (staggered)"), ("grid", "Grid (square)"), ("rings", "Concentric rings"))),
    Field("Inner fill", "inner_pitch", "Fill pitch (mm)", "float",
          "Centre-to-centre spacing of the fill pixels.", (), 1, 500),
    Field("Inner fill", "inner_angle", "Lattice angle (deg)", "float",
          "Rotates the hex/grid lattice (e.g. 90 swaps rows and columns).", (), -180, 180),
    Field("Inner fill", "zone_gap", "Border <-> fill gap (mm)", "float",
          "Clear gap between border modules and fill modules.", (), 0, 200),
    Field("Inner fill", "inner_order", "Fill wiring order", "choice",
          "Serpentine rows or nearest-neighbour chain.",
          (("rows", "Serpentine rows"), ("nearest", "Nearest neighbour"))),
    # ---------------- Wiring ----------------
    Field("Wiring / ports", "wiring", "Border vs fill wiring", "choice",
          "Separate = own port(s) for border and fill. Linked = one continuous chain.",
          (("separate", "Separate ports"), ("linked", "Linked (one chain)"))),
    Field("Wiring / ports", "linked_order", "Linked order", "choice", "",
          (("outer_first", "Border then fill"), ("inner_first", "Fill then border"))),
    Field("Wiring / ports", "chain_scope", "Chain scope", "choice",
          "One chain across all letters, or one port (chain) per letter.",
          (("sign", "All letters on one chain"), ("letter", "One chain per letter"))),
    Field("Wiring / ports", "max_per_port", "Max pixels per port (0 = off)", "int",
          "Chains longer than this are split onto the next port.", (), 0, 100000),
    Field("Wiring / ports", "outer_first_port", "First border port #", "int", "", (), 1, 999),
    Field("Wiring / ports", "inner_first_port", "First fill port # (0 = auto)", "int",
          "0 = continue after the last border port.", (), 0, 999),
    Field("Wiring / ports", "port_prefix", "Port label prefix", "choice",
          "Text written to the DXF, e.g. P1. (If your LedEdit version rejects it try lowercase p.)",
          (("P", "P  ->  P1, P2 ..."), ("p", "p  ->  p1, p2 ..."))),
    Field("Wiring / ports", "outer_map_dx", "Move border in map: dX (mm)", "float",
          "Optional: shifts the border zone away in the exported map so LedEdit split-screen "
          "areas can address it separately. 0 = leave on the letter.", (), -100000, 100000),
    Field("Wiring / ports", "outer_map_dy", "Move border in map: dY (mm)", "float", "", (), -100000, 100000),
    # ---------------- Export ----------------
    Field("Export", "dxf_version", "DXF version", "choice",
          "R2000 is the safest default; try R12 for very old software.",
          (("R12", "R12 (AC1009)"), ("R2000", "R2000 (AC1015)"), ("R2004", "R2004"), ("R2010", "R2010"))),
    Field("Export", "lamp_dia", "DXF circle dia (mm, 0 = module)", "float",
          "LedEdit-K manual: circles from CorelDRAW must be > 10 mm, from CAD > 1 mm.", (), 0, 100),
    Field("Export", "wiring_lines", "Draw wiring lines + port labels", "bool",
          "LedEdit-K imports chains drawn as label -> circle -> circle ..."),
    Field("Export", "wire_entity", "Wiring entity", "choice",
          "LINE per hop is safest; POLYLINE = one polyline per port.",
          (("line", "LINE segments"), ("polyline", "One POLYLINE per port"))),
    Field("Export", "label_height", "Port label height (mm)", "float", "", (), 1, 500),
    Field("Export", "label_offset", "Port label offset (mm)", "float",
          "Distance of the label text from the first lamp of a port.", (), 0, 2000),
    Field("Export", "export_combined", "File: combined (all ports)", "bool"),
    Field("Export", "export_zones", "File: one per zone (border / fill)", "bool",
          "Only for 'Separate' wiring."),
    Field("Export", "export_ports", "File: one per port", "bool"),
    Field("Export", "include_outline", "Include letter outline (may confuse import)", "bool",
          "Outline curves are lines too - LedEdit may treat them as connections."),
    Field("Export", "move_to_origin", "Move drawing to origin (0,0)", "bool"),
    Field("Export", "write_csv", "Also write CSV of pixel positions", "bool"),
]
