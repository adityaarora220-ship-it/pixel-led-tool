"""Workspace 1 - Pixel LED Layout (border + fill, wiring, ports, manual editing, LedEdit export)."""
from __future__ import annotations

import math
import os
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional

from pixelgen.dxf_export import export_all
from pixelgen.layout import Layout, ManualOp, Pixel, apply_manual_ops, generate
from pixelgen.params import FIELDS, Params
from ui_shared import (CANVAS_BG, INNER_EDGE, INNER_FILL, INNER_WIRE, LETTER_ID, OUTER_EDGE,
                       OUTER_FILL, OUTER_WIRE, SHAPE_EDGE, SHAPE_FILL, CanvasView, FieldPanel,
                       make_log, make_table)

INPUT_FIELDS = {"input_units", "flatten_tol", "join_tol"}      # need a re-read of the DXF
MODES = (("pan", "Pan"), ("add", "Add"), ("move", "Move"), ("delete", "Delete"))
CURSORS = {"pan": "fleur", "add": "crosshair", "move": "hand2", "delete": "X_cursor"}


class LayoutWorkspace(ttk.Frame):
    title = "1. Pixel LED Layout"

    def __init__(self, parent, host, params: Params):
        super().__init__(parent)
        self.host = host
        self.shapes = None                 # geometry_io.ShapeSet
        self.load_log: List[str] = []
        self.base: Optional[Layout] = None     # generated layout
        self.layout: Optional[Layout] = None   # generated layout + manual edits
        self.cur_params = params
        self.ops: List[ManualOp] = []
        self.undo_stack: List[List[ManualOp]] = []
        self.redo_stack: List[List[ManualOp]] = []
        self._after = None
        self._drag: Optional[dict] = None
        self._pan = None
        self._items: Dict[int, list] = {}
        self._fit_needed = True
        self.panel = FieldPanel(FIELDS, Params, self._on_change)
        self._build()
        self.panel.set(params)
        self._update_hint()

    # ------------------------------------------------------------------ UI construction
    def _build(self):
        top = ttk.Frame(self, padding=(6, 4))
        top.pack(side="top", fill="x")
        ttk.Button(top, text="Open DXF...", command=self.host.open_file).pack(side="left")
        ttk.Button(top, text="Reload (F5)", command=self.host.reload).pack(side="left", padx=(4, 0))
        ttk.Button(top, text="Generate", command=self.regenerate).pack(side="left", padx=(12, 0))
        ttk.Button(top, text="Export LedEdit DXF...", command=self.export).pack(side="left", padx=(4, 0))
        self.auto_var = tk.BooleanVar(value=True)
        self.num_var = tk.BooleanVar(value=False)
        self.wire_var = tk.BooleanVar(value=True)
        self.outline_var = tk.BooleanVar(value=True)
        for text, var in (("Auto-update", self.auto_var), ("Numbers", self.num_var),
                          ("Wiring", self.wire_var), ("Letters", self.outline_var)):
            ttk.Checkbutton(top, text=text, variable=var, command=self.redraw).pack(
                side="left", padx=(12 if text == "Auto-update" else 4, 0))
        ttk.Button(top, text="Fit (F)", command=lambda: self.fit_view(redraw=True)).pack(side="right")

        edit = ttk.Frame(self, padding=(6, 0, 6, 4))
        edit.pack(side="top", fill="x")
        ttk.Label(edit, text="Manual edit:", font=("TkDefaultFont", 9, "bold")).pack(side="left")
        self.mode = tk.StringVar(value="pan")
        for val, text in MODES:
            ttk.Radiobutton(edit, text=text, value=val, variable=self.mode,
                            command=self._mode_changed).pack(side="left", padx=2)
        ttk.Label(edit, text="   Add to:").pack(side="left")
        self.zone_var = tk.StringVar(value="Border")
        ttk.Combobox(edit, textvariable=self.zone_var, values=("Border", "Fill"),
                     state="readonly", width=7).pack(side="left")
        ttk.Button(edit, text="Undo (Ctrl+Z)", command=self.undo).pack(side="left", padx=(14, 2))
        ttk.Button(edit, text="Redo (Ctrl+Y)", command=self.redo).pack(side="left", padx=2)
        ttk.Button(edit, text="Reset Manual", command=self.reset_manual).pack(side="left", padx=2)
        self.manual_var = tk.StringVar(value="Manual edits: none")
        ttk.Label(edit, textvariable=self.manual_var, foreground="#333").pack(side="left", padx=12)
        ttk.Label(edit, text="Right-click = delete  |  wheel = zoom",
                  foreground="#777").pack(side="right")

        # bottom area is packed BEFORE the body so a tall settings column can never squeeze it
        bottom = ttk.Frame(self, padding=(6, 2))
        bottom.pack(side="bottom", fill="x")
        self.stats_var = tk.StringVar(value="Open a DXF with closed letter outlines to start.")
        ttk.Label(bottom, textvariable=self.stats_var, font=("TkDefaultFont", 10, "bold")).pack(side="top", anchor="w")
        self.coord_var = tk.StringVar()
        ttk.Label(bottom, textvariable=self.coord_var, foreground="#666").pack(side="top", anchor="e")
        row = ttk.Frame(bottom)
        row.pack(side="top", fill="x")
        lf, self.log = make_log(row, height=6)
        lf.pack(side="left", fill="both", expand=True)
        tf, self.table = make_table(row, [("letter", "Letter", 70), ("size", "Size (mm)", 100),
                                          ("outer", "Border", 60), ("inner", "Fill", 60),
                                          ("total", "Total", 60)], height=6)
        tf.pack(side="left", fill="y", padx=(8, 0))

        body = ttk.PanedWindow(self, orient="horizontal")
        body.pack(side="top", fill="both", expand=True)
        left = ttk.Frame(body, width=360)
        body.add(left, weight=0)
        self.nb = ttk.Notebook(left)
        self.nb.pack(side="top", fill="both", expand=True)
        tabs: Dict[str, list] = {}
        for f in FIELDS:
            if f.tab not in tabs:
                fr = ttk.Frame(self.nb, padding=8)
                fr.columnconfigure(1, weight=1)
                self.nb.add(fr, text=f.tab)
                tabs[f.tab] = [fr, 0]
            fr, row = tabs[f.tab]
            self.panel.add(fr, row, f)
            tabs[f.tab][1] += 1
        self.hint_var = tk.StringVar()
        ttk.Label(left, textvariable=self.hint_var, wraplength=340, foreground="#444",
                  justify="left").pack(side="bottom", fill="x", padx=6, pady=4)

        right = ttk.Frame(body)
        body.add(right, weight=1)
        self.canvas = tk.Canvas(right, bg=CANVAS_BG, highlightthickness=0, cursor=CURSORS["pan"])
        self.canvas.pack(side="top", fill="both", expand=True)
        self.view = CanvasView(self.canvas, self.redraw)
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.canvas.bind("<ButtonPress-3>", self._right_click)
        self.canvas.bind("<Motion>", self._motion)
        self.canvas.bind("f", lambda e: self.fit_view(redraw=True))


    # ------------------------------------------------------------------ params <-> widgets
    def set_params(self, p: Params):
        self.panel.set(p)
        self._update_hint()

    def collect_params(self) -> Optional[Params]:
        p = self.panel.collect()
        return p if p is not None and p.module_dia > 0 else None

    def _update_hint(self):
        p = self.collect_params()
        if not p:
            return
        c_o = p.wall_margin + p.module_dia / 2
        c_i = c_o + p.module_dia + p.zone_gap
        self.hint_var.set(
            f"Min centre spacing {p.module_dia + p.min_gap:g} mm  |  border needs strokes >= {2 * c_o:g} mm  |  "
            f"fill needs strokes >= {2 * c_i:g} mm")

    def _on_change(self, name: str):
        self._update_hint()
        if not (self.auto_var.get() and self.shapes):
            return
        if self._after:
            self.after_cancel(self._after)
        if name in INPUT_FIELDS:                       # needs the DXF to be read again
            self._after = self.after(500, self.host.reload)
        else:
            self._after = self.after(350, self.regenerate)

    # ------------------------------------------------------------------ data flow
    def set_shapes(self, shapes, reset_edits: bool = True):
        self.shapes = shapes
        self.load_log = list(shapes.log) if shapes else []
        if reset_edits:
            self.ops, self.undo_stack, self.redo_stack = [], [], []
        self._fit_needed = True
        self.regenerate()
        if self.winfo_ismapped():
            self.fit_view(redraw=True)

    def regenerate(self):
        if self._after:
            self.after_cancel(self._after)
            self._after = None
        p = self.collect_params()
        if p is None or not self.shapes or not self.shapes.polys:
            return
        self.config(cursor="watch")
        self.update_idletasks()
        try:
            self.base = generate(self.shapes.polys, p)
        except Exception as e:
            self.base = self.layout = None
            self.config(cursor="")
            self.log(f"ERROR: {e}" if isinstance(e, ValueError) else traceback.format_exc(), clear=True)
            self.redraw()
            return
        self.config(cursor="")
        self.cur_params = p
        self._apply_and_show()

    def _apply_and_show(self):
        if self.base is None:
            return
        self.layout = apply_manual_ops(self.base, self.ops, self.cur_params) if self.ops else self.base
        self.log("\n".join(self.load_log + self.layout.log), clear=True)
        self._update_stats()
        self.redraw()

    def _update_stats(self):
        lay, p = self.layout, self.cur_params
        st = lay.stats
        ports = "  ".join(f"{p.port_prefix}{pn}:{n}" for pn, n, _z in st["ports"][:14])
        if len(st["ports"]) > 14:
            ports += " ..."
        self.stats_var.set(f"Border {st['outer']}  |  Fill {st['inner']}  |  Total {st['total']}  |  Ports  {ports}"
                           f"  |  Pitch used: border {st['outer_pitch']:.1f} / fill {st['inner_pitch']:.1f} mm")
        m = st.get("manual", {})
        if any(m.get(k) for k in ("added", "deleted", "moved")):
            self.manual_var.set(f"Manual edits: {m['added']} added, {m['deleted']} deleted, {m['moved']} moved")
        else:
            self.manual_var.set("Manual edits: none")
        self.table.delete(*self.table.get_children())
        for i, (row, g) in enumerate(zip(st["per_shape"], lay.shapes), 1):
            b = g.bounds
            self.table.insert("", "end", values=(f"Letter {i}", f"{b[2] - b[0]:.0f} x {b[3] - b[1]:.0f}",
                                                 row["outer"], row["inner"], row["outer"] + row["inner"]))
        self.table.insert("", "end", tags=("total",),
                          values=("TOTAL", "", st["outer"], st["inner"], st["total"]))

    # ------------------------------------------------------------------ manual editing API
    def _commit(self, new_ops: List[ManualOp]):
        if self.base is None:
            return
        self.undo_stack.append(list(self.ops))
        self.redo_stack.clear()
        self.ops = new_ops
        self._apply_and_show()

    def edit_add(self, x: float, y: float, zone: Optional[str] = None):
        zone = zone or ("outer" if self.zone_var.get() == "Border" else "inner")
        self._commit(self.ops + [ManualOp("add", x, y, zone)])

    def edit_delete(self, q: Pixel):
        self._commit(self.ops + [ManualOp("del", q.x, q.y)])

    def edit_move(self, q: Pixel, x2: float, y2: float):
        self._commit(self.ops + [ManualOp("move", q.x, q.y, x2=x2, y2=y2)])

    def undo(self):
        if not self.undo_stack:
            return
        self.redo_stack.append(list(self.ops))
        self.ops = self.undo_stack.pop()
        self._apply_and_show()

    def redo(self):
        if not self.redo_stack:
            return
        self.undo_stack.append(list(self.ops))
        self.ops = self.redo_stack.pop()
        self._apply_and_show()

    def reset_manual(self):
        if self.ops:
            self._commit([])

    def hit_pixel(self, sx: float, sy: float) -> Optional[Pixel]:
        if not self.layout:
            return None
        v = self.view
        r = max(self.cur_params.module_dia / 2 * v.k, 6.0)
        best, bd = None, r * r
        for q in self.layout.pixels:
            dx, dy = v.sx(q.x) - sx, v.sy(q.y) - sy
            d2 = dx * dx + dy * dy
            if d2 <= bd:
                best, bd = q, d2
        return best

    # ------------------------------------------------------------------ mouse
    def _mode_changed(self):
        self.canvas.config(cursor=CURSORS.get(self.mode.get(), "arrow"))

    def _press(self, e):
        self.canvas.focus_set()
        mode = self.mode.get()
        if mode == "pan":
            self._pan = (e.x, e.y)
            return
        if not self.layout:
            return
        if mode == "add":
            self.edit_add(*self.view.to_world(e.x, e.y))
        elif mode == "delete":
            q = self.hit_pixel(e.x, e.y)
            if q:
                self.edit_delete(q)
        elif mode == "move":
            q = self.hit_pixel(e.x, e.y)
            if q:
                wx, wy = self.view.to_world(e.x, e.y)
                self._drag = {"q": q, "x0": q.x, "y0": q.y, "last": (e.x, e.y),
                              "off": (wx - q.x, wy - q.y), "cur": (q.x, q.y)}

    def _drag_move(self, e):
        mode = self.mode.get()
        if mode == "pan" and self._pan:
            self.view.pan_by(e.x - self._pan[0], e.y - self._pan[1])
            self._pan = (e.x, e.y)
        elif mode == "move" and self._drag:
            d = self._drag
            for it in self._items.get(id(d["q"]), ()):
                self.canvas.move(it, e.x - d["last"][0], e.y - d["last"][1])
            d["last"] = (e.x, e.y)
            wx, wy = self.view.to_world(e.x, e.y)
            d["cur"] = (wx - d["off"][0], wy - d["off"][1])

    def _release(self, _e):
        self._pan = None
        d, self._drag = self._drag, None
        if d:
            if math.hypot(d["cur"][0] - d["x0"], d["cur"][1] - d["y0"]) > 0.2:
                self.edit_move(d["q"], *d["cur"])
            else:
                self.redraw()

    def _right_click(self, e):
        q = self.hit_pixel(e.x, e.y)
        if q:
            self.edit_delete(q)

    def _motion(self, e):
        if self.shapes:
            x, y = self.view.to_world(e.x, e.y)
            self.coord_var.set(f"x {x:,.1f} mm   y {y:,.1f} mm")

    # ------------------------------------------------------------------ view
    def on_show(self):
        if self._fit_needed and self.shapes:
            self.fit_view(redraw=True)

    def fit_view(self, redraw: bool = False):
        if not self.shapes or not self.shapes.polys:
            return
        x0, y0, x1, y1 = self.shapes.bounds
        if self.layout:
            pts = [(q.x, q.y) for q in self.layout.pixels]
            pts += [c.label_xy for c in self.layout.chains if c.label_xy]      # keep port labels in view
            for x, y in pts:
                x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
        self.view.fit((x0, y0, x1, y1))
        self._fit_needed = False
        if redraw:
            self.redraw()

    def redraw(self):
        c = self.canvas
        c.delete("all")
        self._items = {}
        if not self.shapes or not self.shapes.polys:
            return
        v = self.view
        lay = self.layout
        polys = lay.shapes if lay else self.shapes.polys
        if self.outline_var.get():
            for g in sorted(polys, key=lambda g: -g.area):
                c.create_polygon(v.flat(g.exterior.coords), fill=SHAPE_FILL, outline=SHAPE_EDGE, width=1)
                for h in g.interiors:
                    c.create_polygon(v.flat(h.coords), fill=CANVAS_BG, outline=SHAPE_EDGE, width=1)
            for i, g in enumerate(polys, 1):
                cp = g.representative_point()
                c.create_text(v.sx(cp.x), v.sy(cp.y), text=f"L{i}", fill=LETTER_ID, font=("TkDefaultFont", 9))
        if not lay:
            return
        p = self.cur_params
        r = p.module_dia / 2 * v.k
        if self.wire_var.get():
            for ch in lay.chains:
                col = OUTER_WIRE if ch.pixels[0].zone == "outer" else INNER_WIRE
                if len(ch.pixels) > 1:
                    c.create_line(*v.flat([(q.x, q.y) for q in ch.pixels]), fill=col, width=1)
                if ch.label_xy:
                    c.create_line(*v.flat([ch.label_xy, (ch.pixels[0].x, ch.pixels[0].y)]),
                                  fill="#333", dash=(2, 2))
        for q in lay.pixels:
            x, y = v.sx(q.x), v.sy(q.y)
            fill, edge = (OUTER_FILL, OUTER_EDGE) if q.zone == "outer" else (INNER_FILL, INNER_EDGE)
            self._items[id(q)] = [c.create_oval(x - r, y - r, x + r, y + r, fill=fill, outline=edge)]
        if self.num_var.get() and r >= 7 and lay.stats["total"] < 4000:
            fs = max(6, int(r * 0.8))
            for q in lay.pixels:
                self._items[id(q)].append(c.create_text(v.sx(q.x), v.sy(q.y), text=str(q.idx),
                                                        font=("TkDefaultFont", fs)))
        for ch in lay.chains:
            if ch.label_xy:
                c.create_text(v.sx(ch.label_xy[0]), v.sy(ch.label_xy[1]), text=f"{p.port_prefix}{ch.port}",
                              fill="#000", font=("TkDefaultFont", 11, "bold"))

    # ------------------------------------------------------------------ export
    def export_to(self, out) -> List[Path]:
        return export_all(out, self.layout, self.cur_params)

    def export(self):
        self.regenerate()
        if not self.layout or not self.layout.chains:
            messagebox.showwarning(self.host.app_title, "Nothing to export yet - open a DXF and generate first.")
            return
        src = self.host.src_path
        stem = (Path(src).stem if src else "letters") + "_LED"
        out = filedialog.asksaveasfilename(
            title="Export LedEdit DXF (base name)", defaultextension=".dxf", initialfile=stem + ".dxf",
            initialdir=str(Path(src).parent) if src else None, filetypes=[("DXF drawing", "*.dxf")])
        if not out:
            return
        try:
            files = self.export_to(out)
        except Exception:
            self.log("EXPORT ERROR:\n" + traceback.format_exc())
            messagebox.showerror(self.host.app_title, "Export failed - see the log.")
            return
        self.log("Exported:\n  " + "\n  ".join(str(f) for f in files))
        self.host.remember_settings()
        if messagebox.askyesno(self.host.app_title,
                               f"{len(files)} file(s) written to\n{Path(out).parent}\n\nOpen the folder?"):
            try:
                os.startfile(str(Path(out).parent))          # Windows only
            except Exception:
                pass
