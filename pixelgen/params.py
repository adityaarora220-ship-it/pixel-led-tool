"""Parameter models + UI field specs.

One source of truth for the GUI (auto-built from the *FIELDS lists), the CLI
(--set key=value) and preset files (JSON).  All lengths are millimetres unless a
field says otherwise.

Three parameter sets, one per workspace:
    Params        Workspace 1  Pixel LED layout   (border + fill -> LedEdit DXF)
    ModuleParams  Workspace 2  Module placement   (rectangular lens modules)
    NestParams    Workspace 3  Laser sheet nesting
"""
from __future__ import annotations

import json
from dataclasses import dataclass, asdict, fields
from pathlib import Path
from typing import Dict, Optional, Tuple


# --------------------------------------------------------------------------- shared (de)serialisation
class _Serializable:
    """to_dict / from_dict / save / load for the flat parameter dataclasses."""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict):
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
    def load(cls, path):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        # accept both a flat preset and the combined settings file written by save_settings()
        if isinstance(data.get("layout"), dict) or isinstance(data.get("modules"), dict):
            section = {"Params": "layout", "ModuleParams": "modules", "NestParams": "nest"}[cls.__name__]
            data = data.get(section, {})
        return cls.from_dict(data)


# --------------------------------------------------------------------------- Workspace 1
@dataclass
class Params(_Serializable):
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
    outer_target: int = 0          # >0: solve the pitch so the border has about this many pixels
    outer_corners: bool = True     # force a pixel on every sharp corner
    corner_angle: float = 40.0     # turning angle that counts as a "sharp corner"

    # ---- Inner fill -----------------------------------------------------
    inner_enabled: bool = True
    inner_pattern: str = "hex"     # hex | grid | rings
    inner_pitch: float = 40.0
    inner_target: int = 0          # >0: solve the pitch so the fill has about this many pixels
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


# --------------------------------------------------------------------------- Workspace 2
# name -> (long side mm, short side mm, lenses)
MODULE_PRESETS: Dict[str, Optional[Tuple[float, float, int]]] = {
    "13x60 mm (3 Lenses)": (60.0, 13.0, 3),
    "50x50 mm (4 Lenses)": (50.0, 50.0, 4),
    "10x30 mm (3 Lenses Mini Module)": (30.0, 10.0, 3),
    "Custom": None,
}


@dataclass
class ModuleParams(_Serializable):
    preset: str = "13x60 mm (3 Lenses)"
    mod_length: float = 60.0       # long side
    mod_width: float = 13.0        # short side
    lenses: int = 3
    orientation: str = "auto"      # auto | horizontal | vertical
    wall_margin: float = 15.0      # letter wall -> module edge
    module_gap: float = 5.0        # gap between modules along the module's long axis
    row_gap: float = 8.0           # gap between rows (across the long axis)
    filled: bool = True            # filled vs outline / hollow display
    show_lenses: bool = True
    show_margin: bool = True       # dashed wall-margin line
    export_lenses: bool = True
    export_outline: bool = True
    export_csv: bool = True
    move_to_origin: bool = True
    dxf_version: str = "R2000"


# --------------------------------------------------------------------------- Workspace 3
UNIT_TO_MM = {"mm": 1.0, "in": 25.4, "ft": 304.8}

# name -> (unit, width, height)
SHEET_PRESETS: Dict[str, Optional[Tuple[str, float, float]]] = {
    "4 x 8 ft": ("ft", 4.0, 8.0),
    "4 x 4 ft": ("ft", 4.0, 4.0),
    "2 x 4 ft": ("ft", 2.0, 4.0),
    "24 x 48 in": ("in", 24.0, 48.0),
    "1220 x 2440 mm": ("mm", 1220.0, 2440.0),
    "600 x 400 mm": ("mm", 600.0, 400.0),
    "Custom": None,
}


@dataclass
class NestParams(_Serializable):
    sheet_preset: str = "4 x 8 ft"
    sheet_unit: str = "ft"         # mm | in | ft   (unit of sheet_w / sheet_h)
    sheet_w: float = 4.0
    sheet_h: float = 8.0
    edge_margin: float = 10.0      # mm
    letter_gap: float = 5.0        # mm
    allow_rotate: bool = True      # allow 90 degree rotation
    show_labels: bool = True
    export_sheet: bool = True      # sheet + margin rectangles on their own layer
    dxf_version: str = "R2000"

    def sheet_mm(self) -> Tuple[float, float]:
        f = UNIT_TO_MM.get(self.sheet_unit, 1.0)
        return self.sheet_w * f, self.sheet_h * f


# --------------------------------------------------------------------------- UI field spec
@dataclass
class Field:
    tab: str                       # tab name (Workspace 1) or section heading (Workspaces 2/3)
    name: str
    label: str
    kind: str                      # float | int | bool | choice
    tip: str = ""
    choices: Tuple = ()            # choice: ((value, label), ...) ; float: suggested values
    lo: Optional[float] = None
    hi: Optional[float] = None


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
    Field("Outer border", "outer_target", "Border target count (0 = use pitch)", "int",
          "Solves the pitch automatically so the whole border has about this many pixels.", (), 0, 100000),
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
    Field("Inner fill", "inner_target", "Fill target count (0 = use pitch)", "int",
          "Solves the pitch automatically so the whole fill has about this many pixels.", (), 0, 100000),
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

_DXF_CHOICES = (("R12", "R12 (AC1009)"), ("R2000", "R2000 (AC1015)"), ("R2004", "R2004"), ("R2010", "R2010"))

MODULE_FIELDS = [
    Field("Module type", "preset", "Preset", "choice",
          "Pick a ready-made module or 'Custom' and type the size yourself.",
          tuple((k, k) for k in MODULE_PRESETS)),
    Field("Module type", "mod_length", "Module length (mm)", "float", "Long side of the module.", (), 1, 500),
    Field("Module type", "mod_width", "Module width (mm)", "float", "Short side of the module.", (), 1, 500),
    Field("Module type", "lenses", "Lenses per module", "int",
          "Used for the exact lens count (modules x lenses).", (), 1, 64),
    Field("Layout", "orientation", "Orientation", "choice",
          "Auto = best orientation per letter, the other orientation fills what is left.",
          (("auto", "Auto"), ("horizontal", "Horizontal"), ("vertical", "Vertical"))),
    Field("Layout", "wall_margin", "Wall margin (mm)", "float",
          "Clear distance from the letter wall to the module edge.", (), 0, 200),
    Field("Layout", "module_gap", "Module gap (mm)", "float",
          "Gap between neighbouring modules along the row.", (), 0, 200),
    Field("Layout", "row_gap", "Row gap (mm)", "float",
          "Gap between rows of modules.", (), 0, 200),
    Field("Display", "filled", "Filled modules (off = hollow outline)", "bool"),
    Field("Display", "show_lenses", "Show lenses", "bool"),
    Field("Display", "show_margin", "Show wall-margin line", "bool"),
    Field("Export", "dxf_version", "DXF version", "choice", "", _DXF_CHOICES),
    Field("Export", "export_lenses", "Draw lens circles", "bool"),
    Field("Export", "export_outline", "Include letter outline", "bool"),
    Field("Export", "export_csv", "Also write CSV (counts + positions)", "bool"),
    Field("Export", "move_to_origin", "Move drawing to origin (0,0)", "bool"),
]

NEST_FIELDS = [
    Field("Sheet", "sheet_preset", "Sheet preset", "choice", "",
          tuple((k, k) for k in SHEET_PRESETS)),
    Field("Sheet", "sheet_unit", "Sheet units", "choice", "Unit of the width / height below.",
          (("mm", "mm"), ("in", "inches"), ("ft", "ft"))),
    Field("Sheet", "sheet_w", "Sheet width", "float", "", (), 0.001, 1e6),
    Field("Sheet", "sheet_h", "Sheet height", "float", "", (), 0.001, 1e6),
    Field("Nesting", "edge_margin", "Edge margin (mm)", "float",
          "Keep-out band along every sheet edge.", (), 0, 1000),
    Field("Nesting", "letter_gap", "Letter gap (mm)", "float",
          "Minimum distance between letter bounding boxes.", (), 0, 1000),
    Field("Nesting", "allow_rotate", "Allow 90\u00b0 rotation", "bool"),
    Field("Nesting", "show_labels", "Show letter numbers in preview", "bool"),
    Field("Export", "dxf_version", "DXF version", "choice", "", _DXF_CHOICES),
    Field("Export", "export_sheet", "Include sheet outline layer", "bool"),
]


# --------------------------------------------------------------------------- combined settings file
def save_settings(path, p: Params, m: ModuleParams, n: NestParams) -> None:
    data = {"layout": p.to_dict(), "modules": m.to_dict(), "nest": n.to_dict()}
    Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")


def load_settings(path) -> Tuple[Params, ModuleParams, NestParams]:
    """Reads a combined settings file; a flat Workspace-1 preset is accepted too."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if any(k in data for k in ("layout", "modules", "nest")):
        return (Params.from_dict(data.get("layout", {})),
                ModuleParams.from_dict(data.get("modules", {})),
                NestParams.from_dict(data.get("nest", {})))
    return Params.from_dict(data), ModuleParams(), NestParams()
