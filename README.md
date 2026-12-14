# Pixel LED Letter Tool

Lays out **two independent pixel zones** inside channel letters and exports **LedEdit-ready DXF**:

* **OUTER border** – one row of modules around every outline *and* every counter (O, A, B, D, P, Q, R, 0, 6, 8, 9 ...), pixel forced onto sharp corners.
* **INNER fill** – hex / grid / concentric pattern, kept a clear gap away from the border.
* Own **port(s)** per zone (or one linked chain), optional max-pixels-per-port split, port labels `P1`, `P2` ...
* Removes duplicate / too-close pixels (border has priority), reports pixel counts per port.

![preview](docs/preview_AB.png)

## Workflow

1. In CorelDRAW: convert text to curves, **Combine** (Ctrl+L) each letter so counters are real holes, select, **File > Export > DXF** (units: mm).
2. Open the DXF in this tool (`File > Open`, or drag it onto `PixelLedTool.exe`). Keep the tool open: re-export from Corel and press **F5** to reload.
3. Set module size (9-12 mm), wall margin, pitches, wiring. The preview updates live.
4. **Export LedEdit DXF**. Import in LedEdit with mode **"Fully accurate"** and compare LedEdit's lamp count with the count shown here.

## Run / build

```
run_dev.bat            REM run from source (creates .venv, installs requirements)
build_exe.bat          REM -> dist\PixelLedTool.exe  (single file, no Python needed on target PC)
python tests\selftest.py
```
Needs 64-bit Python 3.10-3.12 for building. Headless / batch use:

```
python app.py letters.dxf --out out\sign.dxf --set module_dia=10 --set inner_pitch=50 --preset my.json
```

## What the exported DXF contains (LedEdit-K manual, "Importing .dxf files")

| Entity | Layer | Meaning |
|---|---|---|
| CIRCLE | `LED_OUTER` / `LED_INNER` | one lamp, centre = pixel position |
| TEXT `P1`, `P2` ... | `PORT_LABELS` | controller port (single-line text, base point = insertion point) |
| LINE | `WIRE_OUTER` / `WIRE_INNER` / `WIRE_LINKED` | port text -> first lamp -> next lamp ... in wiring order |
| LWPOLYLINE | `LETTER_OUTLINE` | optional reference outline (off by default) |

Files written (tick in *Export* tab): combined, one per zone (`_OUTER`, `_INNER`), one per port (`_P01` ...), plus a CSV of coordinates.

## Settings cheat-sheet

* **Wall margin** – wall to module *edge*. Border centre line = margin + module/2 from the wall.
* **Border <-> fill gap** – clear gap between the last border module and the first fill module.
* **Min gap** – anything closer than module + gap (centre to centre) is deleted.
* **Separate ports** – border and fill get their own port numbers so effects do not mix. **Linked** – one chain.
* **Chain scope** – all letters on one chain, or one chain (port) per letter.
* **Move border in map** – shifts the border zone away in the exported *map only*, so LedEdit split-screen rectangles can address it separately from the fill.
* **DXF circle dia** – LedEdit-K needs circles > 10 mm from CorelDRAW; for 9 mm modules set e.g. 10.5.

## Limits to know

* Strokes must be wide enough: border needs `2 x (margin + module/2)`, fill needs `2 x (margin + 1.5 x module + gap)` (shown live at the bottom of the settings panel). Narrow serifs/tails get no fill, and the log tells you which shape.
* LedEdit versions differ. Test one letter first. If port text is rejected try the lowercase prefix; if long chains fail try *LINE segments* (default) vs *POLYLINE*.
* Letters are chained left to right by centre; for multi-line signs use *Chain scope: one chain per letter*.
* Text objects in the DXF are ignored (convert to curves). Open paths are joined within *Join gap tolerance*.

## Layout

```
app.py                 GUI (Tkinter) + CLI
pixelgen/params.py     parameters + UI field spec (one source of truth)
pixelgen/geometry_io.py  DXF -> letter polygons with holes
pixelgen/layout.py     border/fill placement, pruning, chains, ports
pixelgen/dxf_export.py LedEdit DXF + CSV writer
tests/selftest.py      invariants (spacing, margins, wire ends)
samples/               sample_letters.dxf (+ generator)
```
