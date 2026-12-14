"""Parameter model + UI field spec."""
from __future__ import annotations

import json
from dataclasses import dataclass, asdict, fields
from pathlib import Path
from typing import Optional, Tuple


MODULE_PRESETS = {
    "m13x60": {"label": "13x60 mm (3 Lenses)", "w": 13.0, "h": 60.0, "lenses": 3},
    "m50x50": {"label": "50x50 mm (4 Lenses)", "w": 50.0, "h": 50.0, "lenses": 4},
    "m10x30": {"label": "10x30 mm (3 Lenses Mini Module)", "w": 10.0, "h": 30.0, "lenses": 3},
}


@dataclass
class Params:
    # ---- Input ----------------------------------------------------------
    input_units: str = "auto"      # auto | mm | cm | inch | m
    flatten_tol: float = 0.05      # curve -> polyline tolerance (mm)
    join_tol: float = 0.2          # gap that is still closed when joining open paths (mm)

    # ---- Pixel LED (Workspace 1) ----------------------------------------
    module_dia: float = 12.0       # pixel LED hole diameter (mm)
    wall_margin: float = 4.0       # clear distance wall -> LED edge
    min_gap: float = 1.0           # minimum clear gap between any two LEDs
    count_delta: int = 0           # + / - manual density adjustment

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
    zone_gap: float = 6.0          # clear gap border LEDs <-> fill LEDs
    inner_order: str = "rows"      # rows (serpentine) | nearest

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
    choices: Tuple = ()
    lo: Optional[float] = None
    hi: Optional[float] = None


FIELDS = [
    # ---------------- Pixel LED ----------------
    Field("Pixel LED", "module_dia", "Pixel LED diameter (mm)", "float",
          "Pixel LED hole diameter (9-12 mm typical).", (9, 10, 11, 12), 3, 40),
    Field("Pixel LED", "wall_margin", "Wall margin (mm)", "float",
          "Clear distance from letter wall to LED edge.", (), 0, 50),
    Field("Pixel LED", "min_gap", "Min gap between LEDs (mm)", "float",
          "Minimum clear gap between any two LEDs.", (), 0, 50),
    Field("Pixel LED", "input_units", "Input units", "choice",
          "Units of imported DXF.",
          (("auto", "Auto (from DXF)"), ("mm", "mm"), ("cm", "cm"), ("inch", "inch"), ("m", "m"))),
    Field("Pixel LED", "flatten_tol", "Curve tolerance (mm)", "float", "", (), 0.005, 2),
    Field("Pixel LED", "join_tol", "Join gap tolerance (mm)", "float", "", (), 0, 5),

    # ---------------- Outer border ----------------
    Field("Outer border", "outer_enabled", "Enable outer border", "bool"),
    Field("Outer border", "outer_pitch", "Border pitch (mm)", "float", "", (), 1, 500),
    Field("Outer border", "outer_corners", "Pixel on sharp corners", "bool"),
    Field("Outer border", "corner_angle", "Corner angle (deg)", "float", "", (), 10, 120),

    # ---------------- Inner fill ----------------
    Field("Inner fill", "inner_enabled", "Enable inner fill", "bool"),
    Field("Inner fill", "inner_pattern", "Fill pattern", "choice", "",
          (("hex", "Hex (staggered)"), ("grid", "Grid (square)"), ("rings", "Concentric rings"))),
    Field("Inner fill", "inner_pitch", "Fill pitch (mm)", "float", "", (), 1, 500),
    Field("Inner fill", "inner_angle", "Lattice angle (deg)", "float", "", (), -180, 180),
    Field("Inner fill", "zone_gap", "Border <-> fill gap (mm)", "float", "", (), 0, 200),
    Field("Inner fill", "inner_order", "Fill wiring order", "choice", "",
          (("rows", "Serpentine rows"), ("nearest", "Nearest neighbour"))),

    # ---------------- Wiring ----------------
    Field("Wiring / ports", "wiring", "Border vs fill wiring", "choice", "",
          (("separate", "Separate ports"), ("linked", "Linked (one chain)"))),
    Field("Wiring / ports", "linked_order", "Linked order", "choice", "",
          (("outer_first", "Border then fill"), ("inner_first", "Fill then border"))),
    Field("Wiring / ports", "chain_scope", "Chain scope", "choice", "",
          (("sign", "All letters on one chain"), ("letter", "One chain per letter"))),
    Field("Wiring / ports", "max_per_port", "Max pixels per port (0 = off)", "int", "", (), 0, 100000),
    Field("Wiring / ports", "outer_first_port", "First border port #", "int", "", (), 1, 999),
    Field("Wiring / ports", "inner_first_port", "First fill port # (0 = auto)", "int", "", (), 0, 999),
    Field("Wiring / ports", "port_prefix", "Port label prefix", "choice", "",
          (("P", "P  ->  P1, P2 ..."), ("p", "p  ->  p1, p2 ..."))),
    Field("Wiring / ports", "outer_map_dx", "Move border in map: dX (mm)", "float", "", (), -100000, 100000),
    Field("Wiring / ports", "outer_map_dy", "Move border in map: dY (mm)", "float", "", (), -100000, 100000),

    # ---------------- Export ----------------
    Field("Export", "export_unit", "DXF export unit", "choice",
          "Output units for exported DXF and CSV (mm, inches, or ft).",
          (("mm", "Millimetres (mm)"), ("inches", "Inches (in)"), ("ft", "Feet (ft)"))),
    Field("Export", "dxf_version", "DXF version", "choice", "",
          (("R12", "R12 (AC1009)"), ("R2000", "R2000 (AC1015)"), ("R2004", "R2004"), ("R2010", "R2010"))),
    Field("Export", "lamp_dia", "DXF circle dia (mm, 0 = module)", "float", "", (), 0, 100),
    Field("Export", "wiring_lines", "Draw wiring lines + port labels", "bool"),
    Field("Export", "wire_entity", "Wiring entity", "choice", "",
          (("line", "LINE segments"), ("polyline", "One POLYLINE per port"))),
    Field("Export", "label_height", "Port label height (mm)", "float", "", (), 1, 500),
    Field("Export", "label_offset", "Port label offset (mm)", "float", "", (), 0, 2000),
    Field("Export", "export_combined", "File: combined (all ports)", "bool"),
    Field("Export", "export_zones", "File: one per zone (border / fill)", "bool"),
    Field("Export", "export_ports", "File: one per port", "bool"),
    Field("Export", "include_outline", "Include letter outline (may confuse import)", "bool"),
    Field("Export", "move_to_origin", "Move drawing to origin (0,0)", "bool"),
    Field("Export", "write_csv", "Also write CSV of pixel positions", "bool"),
]
