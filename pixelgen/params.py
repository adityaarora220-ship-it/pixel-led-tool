"""Parameter model + UI field spec.

One source of truth for the GUI (auto-built from FIELDS), the CLI (--set key=value)
and preset files (JSON).  Internal lengths are millimetres.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, asdict, fields
from pathlib import Path
from typing import Optional, Tuple


MODULE_PRESETS = {
    "round": {"label": "Round / Custom Dia", "shape": "round", "w": 12.0, "h": 12.0, "lenses": 1},
    "m13x60": {"label": "13x60 mm (3 Lenses)", "shape": "rect", "w": 13.0, "h": 60.0, "lenses": 3},
    "m50x50": {"label": "50x50 mm (4 Lenses)", "shape": "rect", "w": 50.0, "h": 50.0, "lenses": 4},
    "m10x30": {"label": "10x30 mm (3 Lenses Mini Module)", "shape": "rect", "w": 10.0, "h": 30.0, "lenses": 3},
}


@dataclass
class Params:
    # ---- Input ----------------------------------------------------------
    input_units: str = "auto"      # auto | mm | cm | inch | m
    flatten_tol: float = 0.05      # curve -> polyline tolerance (mm)
    join_tol: float = 0.2          # gap that is still closed when joining open paths (mm)

    # ---- Module ---------------------------------------------------------
    module_preset: str = "round"   # round | m13x60 | m50x50 | m10x30
    module_dia: float = 12.0       # used when module_preset == "round"
    module_w: float = 12.0         # mm (for rectangular presets)
    module_h: float = 12.0         # mm (for rectangular presets)
    module_lenses: int = 1
    rect_align: str = "auto"       # auto (follow stroke/border) | horizontal | vertical
    count_delta: int = 0           # + / - manual pitch/density adjustment in auto mode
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

    # ---- Nesting (eCut-style custom box) --------------------------------
    nesting_enabled: bool = False
    nest_unit: str = "ft"          # mm | inches | ft
    sheet_w: float = 8.0           # in nest_unit (default 8 ft)
    sheet_h: float = 4.0           # in nest_unit (default 4 ft)
    nest_margin: float = 15.0      # mm inside sheet edge
    nest_gap: float = 10.0         # mm gap between nested letters/parts
    nest_allow_rotate: bool = True # allow 90 deg rotation when packing

    # ---- Wiring / ports -------------------------------------------------
    wiring: str = "separate"       # separate | linked
    linked_order: str = "outer_first"
    chain_scope: str = "sign"      # sign (all letters on one chain) | letter (chain per letter)
    max_per_port: int = 0          # 0 = unlimited
    outer_first_port: int = 1
    inner_first_port: int = 0      # 0 = continue after the border ports
    port_prefix: str = "P"
    outer_map_dx: float = 0.0
    outer_map_dy: float = 0.0

    # ---- Export ---------------------------------------------------------
    dxf_version: str = "R2000"
    export_unit: str = "mm"        # mm | inches | ft
    lamp_dia: float = 0.0          # circle diameter written to DXF (0 = module size)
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

    def apply_preset(self) -> None:
        pr = MODULE_PRESETS.get(self.module_preset)
        if pr and self.module_preset != "round":
            self.module_w = float(pr["w"])
            self.module_h = float(pr["h"])
            self.module_lenses = int(pr["lenses"])
            self.module_dia = min(self.module_w, self.module_h)
        else:
            d = max(0.5, float(self.module_dia))
            self.module_w = d
            self.module_h = d
            self.module_lenses = 1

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
        base.apply_preset()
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


FIELDS = [
    # ---------------- Module ----------------
    Field("Module", "module_preset", "Module preset", "choice",
          "Select Round or 13x60 mm / 50x50 mm / 10x30 mm module preset.",
          (("round", "Round / Custom Dia"),
           ("m13x60", "13x60 mm (3 Lenses)"),
           ("m50x50", "50x50 mm (4 Lenses)"),
           ("m10x30", "10x30 mm (3 Lenses Mini Module)"))),
    Field("Module", "module_dia", "Module diameter (mm)", "float",
          "Used for Round preset (9-12 mm typical).", (9, 10, 11, 12), 1, 200),
    Field("Module", "rect_align", "Rect module orientation", "choice",
          "How 13x60 / 10x30 / 50x50 modules align on borders/strokes.",
          (("auto", "Auto along border/stroke"), ("horizontal", "Horizontal (0 deg)"), ("vertical", "Vertical (90 deg)"))),
    Field("Module", "wall_margin", "Wall margin (mm)", "float",
          "Clear distance from the letter wall to the outer modules.", (), 0, 100),
    Field("Module", "min_gap", "Min gap between modules (mm)", "float",
          "Minimum clear gap between any two modules.", (), 0, 100),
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
          "Centre-to-centre spacing of the fill modules.", (), 1, 500),
    Field("Inner fill", "inner_angle", "Lattice angle (deg)", "float",
          "Rotates the hex/grid lattice.", (), -180, 180),
    Field("Inner fill", "zone_gap", "Border <-> fill gap (mm)", "float",
          "Clear gap between border modules and fill modules.", (), 0, 200),
    Field("Inner fill", "inner_order", "Fill wiring order", "choice",
          "Serpentine rows or nearest-neighbour chain.",
          (("rows", "Serpentine rows"), ("nearest", "Nearest neighbour"))),

    # ---------------- Nesting (eCut-style) ----------------
    Field("Nesting", "nesting_enabled", "Enable sheet nesting", "bool",
          "Pack letters into custom sheet dimensions (Sheet 1, Sheet 2...)."),
    Field("Nesting", "nest_unit", "Sheet size unit", "choice",
          "Unit for Sheet Width and Sheet Height.",
          (("ft", "Feet (ft)"), ("inches", "Inches (in)"), ("mm", "Millimetres (mm)"))),
    Field("Nesting", "sheet_w", "Sheet width", "float",
          "Custom sheet width in selected unit (e.g. 8 for 8 ft).", (8, 4, 1200, 2440), 10, 50000),
    Field("Nesting", "sheet_h", "Sheet height", "float",
          "Custom sheet height in selected unit (e.g. 4 for 4 ft).", (4, 2, 600, 1220), 10, 50000),
    Field("Nesting", "nest_margin", "Sheet edge margin (mm)", "float",
          "Margin kept inside all 4 edges of each sheet.", (), 0, 500),
    Field("Nesting", "nest_gap", "Gap between parts (mm)", "float",
          "Spacing between letters/shapes placed on a sheet.", (), 0, 500),
    Field("Nesting", "nest_allow_rotate", "Allow 90 deg rotation", "bool",
          "Rotate shapes 90 degrees when it helps them fit inside the sheet."),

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
          "Text written to the DXF, e.g. P1.",
          (("P", "P  ->  P1, P2 ..."), ("p", "p  ->  p1, p2 ..."))),
    Field("Wiring / ports", "outer_map_dx", "Move border in map: dX (mm)", "float", "", (), -100000, 100000),
    Field("Wiring / ports", "outer_map_dy", "Move border in map: dY (mm)", "float", "", (), -100000, 100000),

    # ---------------- Export ----------------
    Field("Export", "export_unit", "DXF export unit", "choice",
          "Output units for exported DXF and CSV (mm, inches, or ft).",
          (("mm", "Millimetres (mm)"), ("inches", "Inches (in)"), ("ft", "Feet (ft)"))),
    Field("Export", "dxf_version", "DXF version", "choice",
          "R2000 is the safest default; try R12 for very old software.",
          (("R12", "R12 (AC1009)"), ("R2000", "R2000 (AC1015)"), ("R2004", "R2004"), ("R2010", "R2010"))),
    Field("Export", "lamp_dia", "DXF circle dia (0 = auto)", "float",
          "Circle diameter in mm (0 = automatic from module size).", (), 0, 200),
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
