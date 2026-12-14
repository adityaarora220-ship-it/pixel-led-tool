#!/usr/bin/env python3
"""Pixel LED Letter Tool - border + fill pixel layout for channel letters -> LedEdit DXF.

GUI:   python app.py [file.dxf]
CLI:   python app.py file.dxf --out result.dxf [--preset my.json] [--set module_dia=10 --set inner_pitch=50]
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import traceback
from pathlib import Path

from pixelgen.dxf_export import export_all
from pixelgen.geometry_io import load_shapes
from pixelgen.layout import generate, iter_polygons
from pixelgen.params import FIELDS, Params

APP_NAME = "Pixel LED Letter Tool"
SETTINGS_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "PixelLedTool"
SETTINGS_FILE = SETTINGS_DIR / "settings.json"

OUTER_FILL, OUTER_EDGE, OUTER_WIRE = "#ff9c9c", "#b30000", "#e0a000"
INNER_FILL, INNER_EDGE, INNER_WIRE = "#a8caff", "#0b3d91", "#2a9d3b"
SHAPE_FILL, SHAPE_EDGE, CANVAS_BG = "#eef1f5", "#7b8494", "#ffffff"

LEDEDIT_HELP = """LedEdit import checklist (from the LedEdit-K manual)

1. In LedEdit click the DXF icon and pick the exported file.
2. Choose import mode "Fully accurate" - lines end exactly on circle
   centres and on the P# text base point.
3. After import LedEdit shows the number of lamps found.
   Compare it with the pixel count shown in this tool.
4. Port text P1, P2 ... : on an 8-port controller P1-P8 are the
   ports of controller 1, P9 is port 1 of controller 2, and so on.
5. Circles drawn from CorelDRAW must be larger than 10 mm
   (CAD: larger than 1 mm).  For 9-10 mm modules set
   "DXF circle dia" on the Export tab to e.g. 10.5.
6. Keep 'Include letter outline' OFF unless you need it: outline
   curves are lines and may be mistaken for wiring.

Tip: border and fill on separate ports lets you run a steady/colour-
change outline and a video/animation fill at the same time.
Behaviour can differ between LedEdit versions - test one letter first.
"""


# --------------------------------------------------------------------------- settings
def load_last_params() -> Params:
    try:
        if SETTINGS_FILE.exists():
            return Params.load(SETTINGS_FILE)
    except Exception:
        pass
    return Params()


def save_last_params(p: Params) -> None:
    try:
        SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
        p.save(SETTINGS_FILE)
    except Exception:
        pass


# --------------------------------------------------------------------------- GUI
def run_gui(params: Params, path: str | None) -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    class Tip:
        def __init__(self, widget, text):
            self.w, self.text, self.tw = widget, text, None
            widget.bind("<Enter>", self.show, add="+")
            widget.bind("<Leave>", self.hide, add="+")

        def show(self, _e=None):
            if self.tw or not self.text:
                return
            x, y = self.w.winfo_rootx() + 20, self.w.winfo_rooty() + self.w.winfo_height() + 4
            self.tw = tk.Toplevel(self.w)
            self.tw.wm_overrideredirect(True)
            self.tw.wm_geometry(f"+{x}+{y}")
            tk.Label(self.tw, text=self.text, justify="left", background="#ffffe0", relief="solid",
                     borderwidth=1, wraplength=320, padx=4, pady=2).pack()

        def hide(self, _e=None):
            if self.tw:
                self.tw.destroy()
                self.tw = None

    class App(tk.Tk):
        def __init__(self):
            super().__init__()
            self.title(APP_NAME)
            self.geometry("1320x820")
            self.minsize(980, 600)
            self.shapes = None          # ShapeSet
            self.layout = None
            self.src_path: str | None = None
            self.k, self.ox, self.oy = 1.0, 0.0, 0.0
            self._after = None
            self._loading = False
            self._drag = None
            self.vars, self.choice_to_value, self.value_to_choice = {}, {}, {}
            self._build_menu()
            self._build_ui()
            self.set_params(params)
            self.bind("<F5>", lambda e: self.reload())
            self.bind("<Control-o>", lambda e: self.open_file())
            self.bind("<Control-e>", lambda e: self.do_export())
            self.bind("f", lambda e: self.fit_view(redraw=True))
            self.protocol("WM_DELETE_WINDOW", self.on_close)
            if path:
                self.after(150, lambda: self.open_file(path))

        # ---------------- UI construction ----------------
        def _build_menu(self):
            m = tk.Menu(self)
            fm = tk.Menu(m, tearoff=0)
            fm.add_command(label="Open DXF...   Ctrl+O", command=self.open_file)
            fm.add_command(label="Reload   F5", command=self.reload)
            fm.add_command(label="Export LedEdit DXF...   Ctrl+E", command=self.do_export)
            fm.add_separator()
            fm.add_command(label="Save preset...", command=self.save_preset)
            fm.add_command(label="Load preset...", command=self.load_preset)
            fm.add_separator()
            fm.add_command(label="Exit", command=self.on_close)
            m.add_cascade(label="File", menu=fm)
            hm = tk.Menu(m, tearoff=0)
            hm.add_command(label="LedEdit import checklist", command=lambda: messagebox.showinfo(
                "LedEdit import checklist", LEDEDIT_HELP))
            m.add_cascade(label="Help", menu=hm)
            self.config(menu=m)

        def _build_ui(self):
            top = ttk.Frame(self, padding=(6, 4))
            top.pack(side="top", fill="x")
            ttk.Button(top, text="Open DXF...", command=self.open_file).pack(side="left")
            ttk.Button(top, text="Reload (F5)", command=self.reload).pack(side="left", padx=(4, 0))
            ttk.Button(top, text="Generate", command=self.regenerate).pack(side="left", padx=(12, 0))
            ttk.Button(top, text="Export LedEdit DXF...", command=self.do_export).pack(side="left", padx=(4, 0))
            self.auto_var = tk.BooleanVar(value=True)
            self.num_var = tk.BooleanVar(value=False)
            self.wire_var = tk.BooleanVar(value=True)
            self.outline_var = tk.BooleanVar(value=True)
            for text, var in (("Auto-update", self.auto_var), ("Numbers", self.num_var),
                              ("Wiring", self.wire_var), ("Letters", self.outline_var)):
                ttk.Checkbutton(top, text=text, variable=var,
                                command=lambda: self.redraw()).pack(side="left", padx=(12 if text == "Auto-update" else 4, 0))
            ttk.Button(top, text="Fit (F)", command=lambda: self.fit_view(redraw=True)).pack(side="right")

            body = ttk.PanedWindow(self, orient="horizontal")
            body.pack(side="top", fill="both", expand=True)

            left = ttk.Frame(body, width=360)
            body.add(left, weight=0)
            self.nb = ttk.Notebook(left)
            self.nb.pack(side="top", fill="both", expand=True)
            tabs = {}
            for f in FIELDS:
                if f.tab not in tabs:
                    fr = ttk.Frame(self.nb, padding=8)
                    fr.columnconfigure(1, weight=1)
                    self.nb.add(fr, text=f.tab)
                    tabs[f.tab] = [fr, 0]
                fr, row = tabs[f.tab]
                self._add_field(fr, row, f)
                tabs[f.tab][1] += 1
            self.hint_var = tk.StringVar()
            ttk.Label(left, textvariable=self.hint_var, wraplength=340, foreground="#444",
                      justify="left").pack(side="bottom", fill="x", padx=6, pady=4)

            right = ttk.Frame(body)
            body.add(right, weight=1)
            self.canvas = tk.Canvas(right, bg=CANVAS_BG, highlightthickness=0)
            self.canvas.pack(side="top", fill="both", expand=True)
            self.canvas.bind("<ButtonPress-1>", self._press)
            self.canvas.bind("<B1-Motion>", self._drag_move)
            self.canvas.bind("<MouseWheel>", self._wheel)
            self.canvas.bind("<Button-4>", lambda e: self._zoom(e, 1.2))
            self.canvas.bind("<Button-5>", lambda e: self._zoom(e, 1 / 1.2))
            self.canvas.bind("<Motion>", self._motion)
            self.canvas.bind("<Double-Button-1>", lambda e: self.fit_view(redraw=True))
            self.canvas.bind("<Configure>", lambda e: self._on_resize())

            bottom = ttk.Frame(self, padding=(6, 2))
            bottom.pack(side="bottom", fill="x")
            self.stats_var = tk.StringVar(value="Open a DXF with closed letter outlines to start.")
            ttk.Label(bottom, textvariable=self.stats_var, font=("TkDefaultFont", 10, "bold")).pack(side="top", anchor="w")
            self.coord_var = tk.StringVar()
            ttk.Label(bottom, textvariable=self.coord_var, foreground="#666").pack(side="top", anchor="e")
            lf = ttk.Frame(bottom)
            lf.pack(side="top", fill="x")
            self.logbox = tk.Text(lf, height=6, wrap="word", state="disabled", background="#fafafa")
            sb = ttk.Scrollbar(lf, command=self.logbox.yview)
            self.logbox.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            self.logbox.pack(side="left", fill="x", expand=True)

        def _add_field(self, parent, row, f):
            if f.kind == "bool":
                var = tk.BooleanVar()
                w = ttk.Checkbutton(parent, text=f.label, variable=var)
                w.grid(row=row, column=0, columnspan=2, sticky="w", pady=2)
            else:
                var = tk.StringVar()
                ttk.Label(parent, text=f.label).grid(row=row, column=0, sticky="w", pady=2, padx=(0, 6))
                if f.kind == "choice":
                    labels = [c[1] for c in f.choices]
                    self.choice_to_value[f.name] = {c[1]: c[0] for c in f.choices}
                    self.value_to_choice[f.name] = {c[0]: c[1] for c in f.choices}
                    w = ttk.Combobox(parent, textvariable=var, values=labels, state="readonly", width=22)
                elif f.choices:                       # float with suggestions (module size)
                    w = ttk.Combobox(parent, textvariable=var, values=[str(c) for c in f.choices], width=10)
                else:
                    hi = f.hi if f.hi is not None else 1e6
                    step = 0.01 if hi <= 2 else (0.5 if hi <= 60 else 1)
                    if f.kind == "int":
                        step = 1
                    w = ttk.Spinbox(parent, textvariable=var, from_=f.lo if f.lo is not None else -1e6,
                                    to=hi, increment=step, width=10)
                w.grid(row=row, column=1, sticky="ew", pady=2)
            if f.tip:
                Tip(w, f.tip)
            self.vars[f.name] = var
            var.trace_add("write", self._on_change)

        # ---------------- params <-> widgets ----------------
        def set_params(self, p: Params):
            self._loading = True
            for f in FIELDS:
                v = getattr(p, f.name)
                if f.kind == "bool":
                    self.vars[f.name].set(bool(v))
                elif f.kind == "choice":
                    self.vars[f.name].set(self.value_to_choice[f.name].get(v, next(iter(self.value_to_choice[f.name].values()))))
                else:
                    self.vars[f.name].set(f"{v:g}" if isinstance(v, float) else str(v))
            self._loading = False
            self._update_hint()

        def collect_params(self):
            d = {}
            try:
                for f in FIELDS:
                    v = self.vars[f.name].get()
                    if f.kind == "bool":
                        d[f.name] = bool(v)
                    elif f.kind == "choice":
                        d[f.name] = self.choice_to_value[f.name][v]
                    elif f.kind == "int":
                        d[f.name] = int(float(v))
                    else:
                        d[f.name] = float(v)
            except (ValueError, KeyError, tk.TclError):
                return None
            p = Params.from_dict(d)
            return p if p.module_dia > 0 else None

        def _update_hint(self):
            p = self.collect_params()
            if not p:
                return
            c_o = p.wall_margin + p.module_dia / 2
            c_i = c_o + p.module_dia + p.zone_gap
            self.hint_var.set(
                f"Min centre spacing {p.module_dia + p.min_gap:g} mm  |  border needs strokes >= {2 * c_o:g} mm  |  "
                f"fill needs strokes >= {2 * c_i:g} mm")

        def _on_change(self, *_):
            if self._loading:
                return
            self._update_hint()
            if self.auto_var.get() and self.shapes:
                if self._after:
                    self.after_cancel(self._after)
                self._after = self.after(350, self.regenerate)

        # ---------------- logging ----------------
        def log(self, msg: str, clear=False):
            self.logbox.configure(state="normal")
            if clear:
                self.logbox.delete("1.0", "end")
            self.logbox.insert("end", msg + "\n")
            self.logbox.see("end")
            self.logbox.configure(state="disabled")

        # ---------------- file actions ----------------
        def open_file(self, path=None):
            path = path or filedialog.askopenfilename(
                title="Open DXF", filetypes=[("DXF drawing", "*.dxf"), ("All files", "*.*")])
            if not path:
                return
            self.src_path = path
            self.reload()

        def reload(self):
            if not self.src_path:
                return self.open_file()
            p = self.collect_params() or Params()
            self.config(cursor="watch")
            self.update_idletasks()
            try:
                self.shapes = load_shapes(self.src_path, p.input_units, p.flatten_tol, p.join_tol)
            except Exception:
                self.log("ERROR reading DXF:\n" + traceback.format_exc(), clear=True)
                self.config(cursor="")
                return
            self.config(cursor="")
            self.title(f"{APP_NAME} - {Path(self.src_path).name}")
            self.log("\n".join(self.shapes.log), clear=True)
            self.update_idletasks()
            self.fit_view()
            self.regenerate()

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
                self.layout = generate(self.shapes.polys, p)
            except Exception as e:
                self.layout = None
                self.config(cursor="")
                self.log(f"ERROR: {e}" if isinstance(e, ValueError) else traceback.format_exc())
                self.redraw()
                return
            self.config(cursor="")
            self.cur_params = p
            st = self.layout.stats
            ports = "  ".join(f"{p.port_prefix}{pn}:{n}" for pn, n, _z in st["ports"][:14])
            if len(st["ports"]) > 14:
                ports += " ..."
            self.stats_var.set(f"Border {st['outer']}  |  Fill {st['inner']}  |  Total {st['total']}  |  Ports  {ports}")
            if self.layout.log:
                self.log("\n".join(self.layout.log))
            self.redraw()

        def do_export(self):
            self.regenerate()
            if not self.layout or not self.layout.chains:
                messagebox.showwarning(APP_NAME, "Nothing to export yet - open a DXF and generate first.")
                return
            p = self.cur_params
            stem = (Path(self.src_path).stem if self.src_path else "letters") + "_LED"
            init_dir = str(Path(self.src_path).parent) if self.src_path else None
            out = filedialog.asksaveasfilename(
                title="Export LedEdit DXF (base name)", defaultextension=".dxf", initialfile=stem + ".dxf",
                initialdir=init_dir, filetypes=[("DXF drawing", "*.dxf")])
            if not out:
                return
            try:
                files = export_all(out, self.layout, p)
            except Exception:
                self.log("EXPORT ERROR:\n" + traceback.format_exc())
                messagebox.showerror(APP_NAME, "Export failed - see the log.")
                return
            self.log("Exported:\n  " + "\n  ".join(str(f) for f in files))
            save_last_params(p)
            if messagebox.askyesno(APP_NAME, f"{len(files)} file(s) written to\n{Path(out).parent}\n\nOpen the folder?"):
                try:
                    os.startfile(str(Path(out).parent))          # Windows only
                except Exception:
                    pass

        def save_preset(self):
            p = self.collect_params()
            if not p:
                return
            f = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("Preset", "*.json")])
            if f:
                p.save(f)

        def load_preset(self):
            f = filedialog.askopenfilename(filetypes=[("Preset", "*.json")])
            if f:
                self.set_params(Params.load(f))
                self.regenerate()

        def on_close(self):
            p = self.collect_params()
            if p:
                save_last_params(p)
            self.destroy()

        # ---------------- view ----------------
        def _on_resize(self):
            if self.shapes and getattr(self, "_fit_pending", False):
                self.fit_view(redraw=True)

        def fit_view(self, redraw=False):
            self.update_idletasks()
            W, H = max(self.canvas.winfo_width(), 50), max(self.canvas.winfo_height(), 50)
            if not self.shapes or not self.shapes.polys:
                return
            x0, y0, x1, y1 = self.shapes.bounds
            if self.layout:
                for q in self.layout.pixels:
                    x0, y0, x1, y1 = min(x0, q.x), min(y0, q.y), max(x1, q.x), max(y1, q.y)
            bw, bh = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
            self.k = 0.92 * min(W / bw, H / bh)
            self.ox = W / 2 - (x0 + x1) / 2 * self.k
            self.oy = H / 2 + (y0 + y1) / 2 * self.k
            if redraw:
                self.redraw()

        def _press(self, e):
            self._drag = (e.x, e.y)

        def _drag_move(self, e):
            if self._drag:
                dx, dy = e.x - self._drag[0], e.y - self._drag[1]
                self._drag = (e.x, e.y)
                self.ox += dx
                self.oy += dy
                self.canvas.move("all", dx, dy)

        def _wheel(self, e):
            self._zoom(e, 1.2 ** (e.delta / 120.0))

        def _zoom(self, e, f):
            wx, wy = (e.x - self.ox) / self.k, -(e.y - self.oy) / self.k
            self.k = min(max(self.k * f, 1e-4), 1e3)
            self.ox = e.x - wx * self.k
            self.oy = e.y + wy * self.k
            self.redraw()

        def _motion(self, e):
            if self.shapes:
                self.coord_var.set(f"x {(e.x - self.ox) / self.k:,.1f} mm   y {-(e.y - self.oy) / self.k:,.1f} mm")

        def redraw(self):
            c = self.canvas
            c.delete("all")
            if not self.shapes or not self.shapes.polys:
                return
            k, ox, oy = self.k, self.ox, self.oy

            def flat(coords):
                out = []
                for x, y in coords:
                    out.append(x * k + ox)
                    out.append(oy - y * k)
                return out

            if self.outline_var.get():
                for g in sorted(self.shapes.polys, key=lambda g: -g.area):
                    c.create_polygon(flat(g.exterior.coords), fill=SHAPE_FILL, outline=SHAPE_EDGE, width=1)
                    for h in g.interiors:
                        c.create_polygon(flat(h.coords), fill=CANVAS_BG, outline=SHAPE_EDGE, width=1)
            lay = self.layout
            if not lay:
                return
            p = self.cur_params
            r = p.module_dia / 2 * k
            if self.wire_var.get():
                for ch in lay.chains:
                    col = OUTER_WIRE if ch.pixels[0].zone == "outer" else INNER_WIRE
                    if len(ch.pixels) > 1:
                        c.create_line(*flat([(q.x, q.y) for q in ch.pixels]), fill=col, width=1)
                    if ch.label_xy:
                        c.create_line(*flat([ch.label_xy, (ch.pixels[0].x, ch.pixels[0].y)]), fill="#333", dash=(2, 2))
            for q in lay.pixels:
                x, y = q.x * k + ox, oy - q.y * k
                fill, edge = (OUTER_FILL, OUTER_EDGE) if q.zone == "outer" else (INNER_FILL, INNER_EDGE)
                c.create_oval(x - r, y - r, x + r, y + r, fill=fill, outline=edge)
            if self.num_var.get() and r >= 7 and lay.stats["total"] < 4000:
                fs = max(6, int(r * 0.8))
                for q in lay.pixels:
                    c.create_text(q.x * k + ox, oy - q.y * k, text=str(q.idx), font=("TkDefaultFont", fs))
            for ch in lay.chains:
                if ch.label_xy:
                    lx, ly = ch.label_xy[0] * k + ox, oy - ch.label_xy[1] * k
                    c.create_text(lx, ly, text=f"{p.port_prefix}{ch.port}", fill="#000",
                                  font=("TkDefaultFont", 11, "bold"))

    App().mainloop()


# --------------------------------------------------------------------------- CLI
def run_cli(args, params: Params) -> int:
    ss = load_shapes(args.dxf, params.input_units, params.flatten_tol, params.join_tol)
    for line in ss.log:
        print(line)
    if not ss.polys:
        return 2
    lay = generate(ss.polys, params)
    for line in lay.log:
        print(line)
    files = export_all(args.out, lay, params)
    st = lay.stats
    print(f"Border {st['outer']} | Fill {st['inner']} | Total {st['total']} | ports {st['ports']}")
    for f in files:
        print("wrote", f)
    return 0


def main(argv=None) -> int:
    # windowed PyInstaller builds have no console streams
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")

    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument("dxf", nargs="?", help="DXF with closed letter outlines")
    ap.add_argument("--out", help="headless mode: base name of the DXF to write")
    ap.add_argument("--preset", help="JSON preset to start from")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="override a parameter (repeatable), e.g. --set module_dia=10")
    args = ap.parse_args(argv)

    params = Params.load(args.preset) if args.preset else (Params() if args.out else load_last_params())
    if args.set:
        d = params.to_dict()
        for item in args.set:
            k, _, v = item.partition("=")
            if k not in d:
                ap.error(f"unknown parameter '{k}'")
            d[k] = v if isinstance(d[k], str) else (v.lower() in ("1", "true", "yes", "on") if isinstance(d[k], bool) else float(v))
        params = Params.from_dict(d)

    if args.out:
        if not args.dxf:
            ap.error("--out needs an input DXF")
        return run_cli(args, params)
    run_gui(params, args.dxf)
    return 0


if __name__ == "__main__":
    sys.exit(main())
