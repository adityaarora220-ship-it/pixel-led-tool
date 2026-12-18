"""Workspace 2 - Sign Module Placement & Count.

A dedicated "Module Size & Layout" column on the left, the letters + modules on the right,
exact module / lens counts per letter and in total at the bottom.
"""
from __future__ import annotations

import math
import os
import traceback
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional

from pixelgen.dxf_export import export_modules_dxf
from pixelgen.modules import (Module, ModuleLayout, ModuleOp, apply_module_ops, footprint,
                              lens_centres, long_short, module_at, place_modules)
from pixelgen.params import MODULE_FIELDS, MODULE_PRESETS, ModuleParams
from ui_shared import (CANVAS_BG, LETTER_ID, SHAPE_EDGE, SHAPE_FILL, CanvasView, FieldPanel,
                       make_log, make_table)

DISPLAY_FIELDS = {"filled", "show_lenses", "show_margin"}
COUNT_ONLY_FIELDS = {"lenses"}
LIVE_FIELDS = {"export_lenses", "export_outline", "export_csv", "move_to_origin", "dxf_version"}
MODES = (("pan", "Pan"), ("add", "Add"), ("move", "Move"), ("delete", "Delete"), ("rotate", "Rotate"))
TAB_OF = {"Module type": "Module & Layout", "Layout": "Module & Layout",
          "Display": "Display & Export", "Export": "Display & Export"}
CURSORS = {"pan": "fleur", "add": "crosshair", "move": "hand2", "delete": "X_cursor", "rotate": "exchange"}

FILL_H, FILL_V = "#8fd0ff", "#ffc27f"
EDGE_H, EDGE_V = "#0b6fb3", "#c26a10"
FLAG_EDGE, FLAG_FILL, MANUAL_EDGE = "#d00000", "#ffb3b3", "#6a1b9a"
LENS_FILL = "#fff6a8"


class ModuleWorkspace(ttk.Frame):
    title = "2. Module Placement & Count"

    def __init__(self, parent, host, params: ModuleParams):
        super().__init__(parent)
        self.host = host
        self.shapes = None
        self.load_log: List[str] = []
        self.base: Optional[ModuleLayout] = None
        self.layout: Optional[ModuleLayout] = None
        self.cur_params = params
        self.ops: List[ModuleOp] = []
        self.undo_stack: List[List[ModuleOp]] = []
        self.redo_stack: List[List[ModuleOp]] = []
        self._after = None
        self._drag: Optional[dict] = None
        self._pan = None
        self._items: Dict[int, list] = {}
        self._fit_needed = True
        self._syncing = False
        self._margin_cache = None
        self.panel = FieldPanel(MODULE_FIELDS, ModuleParams, self._on_field)
        self._build()
        self.panel.set(params)
        self._update_hint()

    # ------------------------------------------------------------------ UI construction
    def _build(self):
        top = ttk.Frame(self, padding=(6, 4))
        top.pack(side="top", fill="x")
        edit = ttk.Frame(self, padding=(6, 0, 6, 4))
        edit.pack(side="top", fill="x")
        # bottom area is packed BEFORE the body so a tall settings column can never squeeze it
        bottom = ttk.Frame(self, padding=(6, 2))
        bottom.pack(side="bottom", fill="x")
        self.stats_var = tk.StringVar(value="Open a DXF with closed letter outlines to start.")
        ttk.Label(bottom, textvariable=self.stats_var, font=("TkDefaultFont", 10, "bold")).pack(side="top", anchor="w")
        self.coord_var = tk.StringVar()
        ttk.Label(bottom, textvariable=self.coord_var, foreground="#666").pack(side="top", anchor="e")
        row_ = ttk.Frame(bottom)
        row_.pack(side="top", fill="x")
        lf, self.log = make_log(row_, height=6)
        lf.pack(side="left", fill="both", expand=True)
        tf, self.table = make_table(row_, [("letter", "Letter", 100), ("modules", "Modules", 80),
                                           ("lenses", "Lenses", 80)], height=6)
        tf.pack(side="left", fill="y", padx=(8, 0))

        body = ttk.PanedWindow(self, orient="horizontal")
        body.pack(side="top", fill="both", expand=True)

        # ---- dedicated "Module Size & Layout" column ----
        left = ttk.LabelFrame(body, text="Module Size & Layout", padding=8, width=340)
        body.add(left, weight=0)
        nb = ttk.Notebook(left)
        nb.pack(side="top", fill="x")
        tabs: Dict[str, dict] = {}
        for f in MODULE_FIELDS:
            tab = TAB_OF[f.tab]
            if tab not in tabs:
                fr = ttk.Frame(nb, padding=8)
                fr.columnconfigure(1, weight=1)
                nb.add(fr, text=tab)
                tabs[tab] = {"frame": fr, "row": 0, "section": None}
            t = tabs[tab]
            if t["section"] != f.tab:
                t["section"] = f.tab
                ttk.Label(t["frame"], text=f.tab, font=("TkDefaultFont", 9, "bold"), foreground="#1f4e79"
                          ).grid(row=t["row"], column=0, columnspan=2, sticky="w", pady=(8 if t["row"] else 0, 2))
                t["row"] += 1
            self.panel.add(t["frame"], t["row"], f)
            t["row"] += 1
        btns = ttk.Frame(left)
        btns.pack(side="top", fill="x", pady=(10, 2))
        ttk.Button(btns, text="Place modules", command=self.regenerate).pack(side="left")
        ttk.Button(btns, text="Reset manual", command=self.reset_manual).pack(side="left", padx=6)
        self.hint_var = tk.StringVar()
        ttk.Label(left, textvariable=self.hint_var, wraplength=310, foreground="#444",
                  justify="left").pack(side="top", fill="x", pady=(6, 0))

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
        self.canvas.bind("<Leave>", lambda e: self.canvas.delete("ghost"))
        self.canvas.bind("f", lambda e: self.fit_view(redraw=True))

        # ---- toolbars (built last so the shared variables exist) ----
        ttk.Button(top, text="Open DXF...", command=self.host.open_file).pack(side="left")
        ttk.Button(top, text="Reload (F5)", command=self.host.reload).pack(side="left", padx=(4, 0))
        ttk.Button(top, text="Export Module DXF...", command=self.export).pack(side="left", padx=(12, 0))
        ttk.Checkbutton(top, text="Filled modules (off = hollow)", variable=self.panel.vars["filled"]
                        ).pack(side="left", padx=(16, 0))
        ttk.Checkbutton(top, text="Lenses", variable=self.panel.vars["show_lenses"]).pack(side="left", padx=6)
        ttk.Button(top, text="Fit (F)", command=lambda: self.fit_view(redraw=True)).pack(side="right")

        ttk.Label(edit, text="Manual edit:", font=("TkDefaultFont", 9, "bold")).pack(side="left")
        self.mode = tk.StringVar(value="pan")
        for val, text in MODES:
            ttk.Radiobutton(edit, text=text, value=val, variable=self.mode,
                            command=self._mode_changed).pack(side="left", padx=2)
        ttk.Button(edit, text="Undo (Ctrl+Z)", command=self.undo).pack(side="left", padx=(14, 2))
        ttk.Button(edit, text="Redo (Ctrl+Y)", command=self.redo).pack(side="left", padx=2)
        self.manual_var = tk.StringVar(value="Manual edits: none")
        ttk.Label(edit, textvariable=self.manual_var, foreground="#333").pack(side="left", padx=12)
        ttk.Label(edit, text="Right-click = delete  |  wheel = zoom",
                  foreground="#777").pack(side="right")


    # ------------------------------------------------------------------ params <-> widgets
    def set_params(self, p: ModuleParams):
        self.panel.set(p)
        self._update_hint()

    def collect_params(self) -> Optional[ModuleParams]:
        p = self.panel.collect()
        return p if p is not None and p.mod_length > 0 and p.mod_width > 0 and p.lenses > 0 else None

    def _update_hint(self):
        p = self.collect_params()
        if not p:
            return
        L, S = long_short(p)
        self.hint_var.set(f"Smallest stroke that takes a module: {S + 2 * p.wall_margin:g} mm "
                          f"(width {S:g} + 2 x wall margin).\nRed modules are outside a letter or overlap another.")

    def _on_field(self, name: str):
        if self._syncing:
            return
        if name == "preset":
            v = MODULE_PRESETS.get(self.panel.vars["preset"].get())
            if v:
                self._syncing = True
                try:
                    self.panel.set_value("mod_length", v[0])
                    self.panel.set_value("mod_width", v[1])
                    self.panel.set_value("lenses", v[2])
                finally:
                    self._syncing = False
        elif name in ("mod_length", "mod_width", "lenses"):
            self._sync_preset_name()
        self._update_hint()
        if name in DISPLAY_FIELDS or name in LIVE_FIELDS:
            p = self.collect_params()
            if p:
                self.cur_params = p
                if name in DISPLAY_FIELDS:
                    self.redraw()
            return
        if not self.shapes:
            return
        if self._after:
            self.after_cancel(self._after)
        if name == "lenses":                           # counts only - no re-packing needed
            self._after = self.after(200, self._counts_changed)
        else:
            self._after = self.after(300, self.regenerate)

    def _sync_preset_name(self):
        p = self.collect_params()
        if not p:
            return
        label = "Custom"
        for k, v in MODULE_PRESETS.items():
            if v and math.isclose(v[0], p.mod_length) and math.isclose(v[1], p.mod_width) and v[2] == p.lenses:
                label = k
                break
        self._syncing = True
        try:
            self.panel.set_value("preset", label)
        finally:
            self._syncing = False

    # ------------------------------------------------------------------ data flow
    def set_shapes(self, shapes, reset_edits: bool = True):
        self.shapes = shapes
        self.load_log = list(shapes.log) if shapes else []
        self._margin_cache = None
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
            self.base = place_modules(self.shapes.polys, p)
        except Exception:
            self.base = self.layout = None
            self.config(cursor="")
            self.log(traceback.format_exc(), clear=True)
            self.redraw()
            return
        self.config(cursor="")
        self.cur_params = p
        self._margin_cache = None
        self._apply_and_show()

    def _counts_changed(self):
        self._after = None
        p = self.collect_params()
        if p and self.base is not None:
            self.cur_params = p
            self._apply_and_show()

    def _apply_and_show(self):
        if self.base is None:
            return
        self.layout = apply_module_ops(self.base, self.ops, self.cur_params)
        self.log("\n".join(self.load_log + self.layout.log), clear=True)
        self._update_stats()
        self.redraw()

    def _update_stats(self):
        lay, p = self.layout, self.cur_params
        st = lay.stats
        L, S = long_short(p)
        txt = (f"Modules {st['modules']}  |  Lenses {st['lenses']}  ({p.lenses} per module)  |  "
               f"Module {L:g} x {S:g} mm")
        if st["flagged"]:
            txt += f"  |  {st['flagged']} flagged (red)"
        self.stats_var.set(txt)
        m = st.get("manual", {})
        if any(m.get(k) for k in ("added", "deleted", "moved", "rotated")):
            self.manual_var.set(f"Manual edits: {m['added']} added, {m['deleted']} deleted, "
                                f"{m['moved']} moved, {m['rotated']} rotated")
        else:
            self.manual_var.set("Manual edits: none")
        self.table.delete(*self.table.get_children())
        for i, row in enumerate(st["per_shape"], 1):
            self.table.insert("", "end", values=(f"Letter {i}", row["modules"], row["lenses"]))
        if st["unassigned"]:
            self.table.insert("", "end", values=("Outside letters", st["unassigned"], st["unassigned"] * p.lenses))
        self.table.insert("", "end", tags=("total",), values=("TOTAL", st["modules"], st["lenses"]))

    # ------------------------------------------------------------------ manual editing API
    def _commit(self, new_ops: List[ModuleOp]):
        if self.base is None:
            return
        self.undo_stack.append(list(self.ops))
        self.redo_stack.clear()
        self.ops = new_ops
        self._apply_and_show()

    def _default_orient(self) -> str:
        return "V" if self.cur_params.orientation == "vertical" else "H"

    def edit_add(self, x: float, y: float, orient: Optional[str] = None):
        self._commit(self.ops + [ModuleOp("add", x, y, orient or self._default_orient())])

    def edit_delete(self, m: Module):
        self._commit(self.ops + [ModuleOp("del", m.cx, m.cy)])

    def edit_move(self, m: Module, x2: float, y2: float):
        self._commit(self.ops + [ModuleOp("move", m.cx, m.cy, x2=x2, y2=y2)])

    def edit_rotate(self, m: Module):
        self._commit(self.ops + [ModuleOp("rot", m.cx, m.cy)])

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

    def hit_module(self, sx: float, sy: float) -> Optional[Module]:
        if not self.layout:
            return None
        return module_at(self.layout, *self.view.to_world(sx, sy))

    # ------------------------------------------------------------------ mouse
    def _mode_changed(self):
        self.canvas.delete("ghost")
        self.canvas.config(cursor=CURSORS.get(self.mode.get(), "arrow"))

    def _press(self, e):
        self.canvas.focus_set()
        mode = self.mode.get()
        if mode == "pan":
            self._pan = (e.x, e.y)
            return
        if not self.layout:
            return
        wx, wy = self.view.to_world(e.x, e.y)
        if mode == "add":
            self.edit_add(wx, wy)
            return
        m = self.hit_module(e.x, e.y)
        if m is None:
            return
        if mode == "delete":
            self.edit_delete(m)
        elif mode == "rotate":
            self.edit_rotate(m)
        elif mode == "move":
            self._drag = {"m": m, "x0": m.cx, "y0": m.cy, "last": (e.x, e.y),
                          "off": (wx - m.cx, wy - m.cy), "cur": (m.cx, m.cy)}

    def _drag_move(self, e):
        mode = self.mode.get()
        if mode == "pan" and self._pan:
            self.view.pan_by(e.x - self._pan[0], e.y - self._pan[1])
            self._pan = (e.x, e.y)
        elif mode == "move" and self._drag:
            d = self._drag
            for it in self._items.get(id(d["m"]), ()):
                self.canvas.move(it, e.x - d["last"][0], e.y - d["last"][1])
            d["last"] = (e.x, e.y)
            wx, wy = self.view.to_world(e.x, e.y)
            d["cur"] = (wx - d["off"][0], wy - d["off"][1])

    def _release(self, _e):
        self._pan = None
        d, self._drag = self._drag, None
        if d:
            if math.hypot(d["cur"][0] - d["x0"], d["cur"][1] - d["y0"]) > 0.2:
                self.edit_move(d["m"], *d["cur"])
            else:
                self.redraw()

    def _right_click(self, e):
        m = self.hit_module(e.x, e.y)
        if m is not None:
            self.edit_delete(m)

    def _motion(self, e):
        if not self.shapes:
            return
        x, y = self.view.to_world(e.x, e.y)
        self.coord_var.set(f"x {x:,.1f} mm   y {y:,.1f} mm")
        self.canvas.delete("ghost")
        if self.mode.get() == "add" and self.layout:                  # ghost of the module to be added
            w, h = footprint(self.cur_params, self._default_orient())
            v = self.view
            self.canvas.create_rectangle(v.sx(x - w / 2), v.sy(y + h / 2), v.sx(x + w / 2), v.sy(y - h / 2),
                                         outline="#444", dash=(3, 2), tags="ghost")

    # ------------------------------------------------------------------ view
    def on_show(self):
        if self._fit_needed and self.shapes:
            self.fit_view(redraw=True)

    def fit_view(self, redraw: bool = False):
        if not self.shapes or not self.shapes.polys:
            return
        self.view.fit(self.shapes.bounds)
        self._fit_needed = False
        if redraw:
            self.redraw()

    def _margin_rings(self):
        p = self.cur_params
        key = (id(self.shapes), p.wall_margin)
        if self._margin_cache and self._margin_cache[0] == key:
            return self._margin_cache[1]
        from pixelgen.layout import iter_polygons
        rings = []
        for g in self.shapes.polys:
            for part in iter_polygons(g.buffer(-p.wall_margin, quad_segs=8, join_style="round")):
                rings.append(list(part.exterior.coords))
                rings.extend(list(h.coords) for h in part.interiors)
        self._margin_cache = (key, rings)
        return rings

    def redraw(self):
        c = self.canvas
        c.delete("all")
        self._items = {}
        if not self.shapes or not self.shapes.polys:
            return
        v = self.view
        lay = self.layout
        polys = lay.shapes if lay else self.shapes.polys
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
        if p.show_margin and p.wall_margin > 0:
            for ring in self._margin_rings():
                c.create_line(*v.flat(ring), fill="#c08000", dash=(4, 3))
        k = v.k
        for m in lay.modules:
            x0, y0, x1, y1 = v.sx(m.cx - m.w / 2), v.sy(m.cy + m.h / 2), v.sx(m.cx + m.w / 2), v.sy(m.cy - m.h / 2)
            base_edge = EDGE_H if m.orient == "H" else EDGE_V
            base_fill = FILL_H if m.orient == "H" else FILL_V
            if m.flag:
                edge, width, fill = FLAG_EDGE, 2, FLAG_FILL
            elif m.manual:
                edge, width, fill = MANUAL_EDGE, 2, base_fill
            else:
                edge, width, fill = base_edge, (1 if p.filled else 2), base_fill
            ids = [c.create_rectangle(x0, y0, x1, y1, outline=edge, width=width, fill=fill if p.filled else "")]
            if p.show_lenses:
                centres, dia = lens_centres(m, p.lenses)
                r = dia / 2 * k
                if r >= 0.8:
                    for lx, ly in centres:
                        ids.append(c.create_oval(v.sx(lx) - r, v.sy(ly) - r, v.sx(lx) + r, v.sy(ly) + r,
                                                 fill=LENS_FILL if p.filled else "", outline="#555", width=1))
            self._items[id(m)] = ids

    # ------------------------------------------------------------------ export
    def export_to(self, out) -> List[Path]:
        return export_modules_dxf(out, self.layout, self.cur_params)

    def export(self):
        if not self.layout or not self.layout.modules:
            messagebox.showwarning(self.host.app_title, "No modules to export yet - open a DXF first.")
            return
        src = self.host.src_path
        stem = (Path(src).stem if src else "letters") + "_modules"
        out = filedialog.asksaveasfilename(
            title="Export module layout DXF", defaultextension=".dxf", initialfile=stem + ".dxf",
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
