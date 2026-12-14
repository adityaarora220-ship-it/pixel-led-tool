#!/usr/bin/env python3
"""Pixel LED Editor by Aditya Arora
1. Pixel LED Layout (clean round LEDs, wiring, ports, Ctrl+Z undo)
2. Sign Module Estimator (13x60, 50x50, 10x30 modules fitted inside normal letters + count)
3. Laser Sheet Nesting (separate page to select letters & nest on custom sheets)
"""
from __future__ import annotations

import argparse
import copy
import os
import sys
import traceback
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from pixelgen.dxf_export import export_all, export_laser_nest_dxf, export_sign_modules_dxf
from pixelgen.geometry_io import load_shapes
from pixelgen.layout import (
    LaserNestResult,
    ModuleEstimateResult,
    estimate_sign_modules,
    generate,
    nest_selected_letters,
)
from pixelgen.params import FIELDS, MODULE_PRESETS, Params

APP_NAME = "Pixel LED Editor by Aditya Arora"
SETTINGS_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "PixelLedEditorByAdityaArora"
SETTINGS_FILE = SETTINGS_DIR / "settings.json"

OUTER_FILL, OUTER_EDGE, OUTER_WIRE = "#ff9c9c", "#b30000", "#e0a000"
INNER_FILL, INNER_EDGE, INNER_WIRE = "#a8caff", "#0b3d91", "#2a9d3b"
MANUAL_FILL, MANUAL_EDGE = "#ffd166", "#9c5700"
SHAPE_FILL, SHAPE_EDGE, CANVAS_BG = "#eef1f5", "#7b8494", "#ffffff"
MOD_FILL, MOD_EDGE = "#93c5fd", "#1d4ed8"
LASER_FILL, LASER_EDGE, SHEET_EDGE = "#fde68a", "#b45309", "#1d4ed8"

LEDEDIT_HELP = """Workspace Guide - Pixel LED Editor by Aditya Arora

1. Pixel LED Layout:
   - Classic round pixel LEDs (border + fill), port numbering, wiring, and LedEdit DXF export.
   - Manual Add / Move / Delete + Ctrl+Z Undo.

2. Sign Module Estimator (Separate Tab):
   - Choose 13x60 mm (3 Lenses), 50x50 mm (4 Lenses), or 10x30 mm (3 Lenses Mini Module).
   - Places modules strictly inside normal letter walls and gives per-letter + total counts.

3. Laser Sheet Nesting (Separate Tab):
   - Select only the letters you want to cut and pack them onto custom sheets (mm / inches / ft).
"""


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
            self.geometry("1380x850")
            self.minsize(1040, 640)
            self.shapes = None
            self.layout = None
            self.mod_result: Optional[ModuleEstimateResult] = None
            self.nest_result: Optional[LaserNestResult] = None
            self.src_path: str | None = None

            # View transforms per canvas
            self.k, self.ox, self.oy = 1.0, 0.0, 0.0
            self.mk, self.mox, self.moy = 1.0, 0.0, 0.0
            self.nk, self.nox, self.noy = 1.0, 0.0, 0.0

            self._after = None
            self._loading = False
            self._pan_start = None
            self._mod_pan_start = None
            self._nest_pan_start = None
            self._drag_auto_idx: Optional[int] = None
            self._drag_added_idx: Optional[int] = None
            self._count_delta = 0

            self.manual_added: List[Dict] = []
            self.manual_deleted: Set[int] = set()
            self.manual_moved: Dict[int, Tuple[float, float]] = {}
            self._undo_stack: List[Dict] = []

            self.letter_check_vars: Dict[int, tk.BooleanVar] = {}
            self.vars, self.choice_to_value, self.value_to_choice = {}, {}, {}

            self._build_menu()
            self._build_ui()
            self.set_params(params)

            self.bind_all("<Control-z>", lambda e: self.undo())
            self.bind_all("<Control-Z>", lambda e: self.undo())
            self.bind("<F5>", lambda e: self.reload())
            self.bind("<Control-o>", lambda e: self.open_file())
            self.bind("<Control-e>", lambda e: self.do_export())
            self.bind("f", lambda e: self._fit_active_view(redraw=True))
            self.protocol("WM_DELETE_WINDOW", self.on_close)

            self._play_opening_animation()
            if path:
                self.after(1100, lambda: self.open_file(path))

        # ---------------- Undo ----------------
        def _push_undo(self):
            snap = {
                "added": copy.deepcopy(self.manual_added),
                "deleted": set(self.manual_deleted),
                "moved": copy.deepcopy(self.manual_moved),
                "delta": int(self._count_delta),
            }
            self._undo_stack.append(snap)
            if len(self._undo_stack) > 60:
                self._undo_stack.pop(0)

        def undo(self):
            if not self._undo_stack:
                self.log("Nothing to undo.")
                return
            snap = self._undo_stack.pop()
            self.manual_added = snap["added"]
            self.manual_deleted = snap["deleted"]
            self.manual_moved = snap["moved"]
            self._count_delta = snap["delta"]
            self.delta_lbl.config(text=f"{self._count_delta:+d}" if self._count_delta else "0")
            self.log("Undid last action (Ctrl+Z).")
            if self.shapes:
                self.regenerate()

        # ---------------- Opening splash ----------------
        def _play_opening_animation(self):
            splash = tk.Toplevel(self)
            splash.overrideredirect(True)
            sw, sh = 460, 200
            sx = (self.winfo_screenwidth() - sw) // 2
            sy = (self.winfo_screenheight() - sh) // 2
            splash.geometry(f"{sw}x{sh}+{sx}+{sy}")
            try:
                splash.attributes("-alpha", 0.0)
            except Exception:
                pass

            cv = tk.Canvas(splash, width=sw, height=sh, bg="#0f172a", highlightthickness=0)
            cv.pack(fill="both", expand=True)
            cv.create_text(sw // 2, 66, text=APP_NAME, fill="#f8fafc",
                           font=("TkDefaultFont", 14, "bold"))
            cv.create_text(sw // 2, 98, text="Pixel LED • Sign Module Estimator • Laser Nesting",
                           fill="#94a3b8", font=("TkDefaultFont", 9))

            nodes = []
            for idx in range(9):
                nx = 75 + idx * 38
                nid = cv.create_oval(nx - 6, 134 - 6, nx + 6, 134 + 6, fill="#1e293b", outline="#38bdf8")
                nodes.append(nid)

            state = {"step": 0, "closed": False}

            def close_splash():
                if state["closed"]:
                    return
                state["closed"] = True
                try:
                    splash.destroy()
                except Exception:
                    pass

            splash.bind("<Button-1>", lambda e: close_splash())

            def tick():
                if state["closed"] or not splash.winfo_exists():
                    return
                st = state["step"]
                try:
                    splash.attributes("-alpha", min(1.0, st / 10.0))
                except Exception:
                    pass
                active = min(len(nodes) - 1, st // 3)
                for i, nid in enumerate(nodes):
                    cv.itemconfig(nid, fill="#38bdf8" if i <= active else "#1e293b")
                state["step"] += 1
                if st <= 25:
                    splash.after(35, tick)
                else:
                    close_splash()

            tick()

        # ---------------- Menu & Top Bar ----------------
        def _build_menu(self):
            m = tk.Menu(self)
            fm = tk.Menu(m, tearoff=0)
            fm.add_command(label="Open DXF...   Ctrl+O", command=self.open_file)
            fm.add_command(label="Reload   F5", command=self.reload)
            fm.add_command(label="Export LedEdit DXF...   Ctrl+E", command=self.do_export)
            fm.add_separator()
            fm.add_command(label="Undo   Ctrl+Z", command=self.undo)
            fm.add_separator()
            fm.add_command(label="Save preset...", command=self.save_preset)
            fm.add_command(label="Load preset...", command=self.load_preset)
            fm.add_separator()
            fm.add_command(label="Exit", command=self.on_close)
            m.add_cascade(label="File", menu=fm)
            hm = tk.Menu(m, tearoff=0)
            hm.add_command(label="Workspace Guide", command=lambda: messagebox.showinfo(APP_NAME, LEDEDIT_HELP))
            m.add_cascade(label="Help", menu=hm)
            self.config(menu=m)

        def _build_ui(self):
            top = ttk.Frame(self, padding=(6, 4))
            top.pack(side="top", fill="x")
            ttk.Button(top, text="Open DXF...", command=self.open_file).pack(side="left")
            ttk.Button(top, text="Reload (F5)", command=self.reload).pack(side="left", padx=(4, 0))
            ttk.Button(top, text="Undo (Ctrl+Z)", command=self.undo).pack(side="left", padx=(10, 0))
            ttk.Button(top, text="Fit View (F)", command=lambda: self._fit_active_view(redraw=True)).pack(side="right")

            # 3 Separate Workspaces
            self.page_nb = ttk.Notebook(self)
            self.page_nb.pack(side="top", fill="both", expand=True)
            self.page_nb.bind("<<NotebookTabChanged>>", lambda e: self._fit_active_view(redraw=True))

            self._build_led_page()
            self._build_module_estimator_page()
            self._build_laser_nesting_page()

            bottom = ttk.Frame(self, padding=(6, 2))
            bottom.pack(side="bottom", fill="x")
            self.stats_var = tk.StringVar(value="Open a DXF with closed letter outlines to start.")
            ttk.Label(bottom, textvariable=self.stats_var, font=("TkDefaultFont", 10, "bold")).pack(side="top", anchor="w")
            self.coord_var = tk.StringVar()
            ttk.Label(bottom, textvariable=self.coord_var, foreground="#666").pack(side="top", anchor="e")
            lf = ttk.Frame(bottom)
            lf.pack(side="top", fill="x")
            self.logbox = tk.Text(lf, height=5, wrap="word", state="disabled", background="#fafafa")
            sb = ttk.Scrollbar(lf, command=self.logbox.yview)
            self.logbox.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
            self.logbox.pack(side="left", fill="x", expand=True)

        # ---------------- Page 1: Pixel LED Layout ----------------
        def _build_led_page(self):
            led_tab = ttk.Frame(self.page_nb)
            self.page_nb.add(led_tab, text="1. Pixel LED Layout")

            bar = ttk.Frame(led_tab, padding=(6, 3))
            bar.pack(side="top", fill="x")
            ttk.Button(bar, text="Generate LEDs", command=self.regenerate).pack(side="left")
            ttk.Button(bar, text="Export LedEdit DXF...", command=self.do_export).pack(side="left", padx=(4, 0))

            ttk.Label(bar, text="Edit:").pack(side="left", padx=(12, 2))
            self.mode_var = tk.StringVar(value="auto")
            mode_cb = ttk.Combobox(bar, textvariable=self.mode_var, width=9, state="readonly",
                                   values=("auto", "add", "move", "delete"))
            mode_cb.pack(side="left")
            mode_cb.bind("<<ComboboxSelected>>", lambda e: self._update_hint())

            ttk.Label(bar, text="Count:").pack(side="left", padx=(10, 2))
            ttk.Button(bar, text="-", width=2, command=lambda: self._adjust_count(-1)).pack(side="left")
            self.delta_lbl = ttk.Label(bar, text="0", width=4, anchor="center")
            self.delta_lbl.pack(side="left")
            ttk.Button(bar, text="+", width=2, command=lambda: self._adjust_count(+1)).pack(side="left")
            ttk.Button(bar, text="Reset Manual", command=self.reset_manual).pack(side="left", padx=(6, 0))

            self.auto_var = tk.BooleanVar(value=True)
            self.num_var = tk.BooleanVar(value=False)
            self.wire_var = tk.BooleanVar(value=True)
            self.outline_var = tk.BooleanVar(value=True)
            for text, var in (("Auto-update", self.auto_var), ("Numbers", self.num_var),
                              ("Wiring", self.wire_var), ("Letters", self.outline_var)):
                ttk.Checkbutton(bar, text=text, variable=var,
                                command=lambda: self.redraw()).pack(side="left", padx=(10 if text == "Auto-update" else 4, 0))

            body = ttk.PanedWindow(led_tab, orient="horizontal")
            body.pack(fill="both", expand=True)

            left = ttk.Frame(body, width=370)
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

            lf_letters = ttk.LabelFrame(left, text="Per-Letter Pixel LED Count", padding=6)
            lf_letters.pack(side="bottom", fill="x", padx=6, pady=4)
            self.letter_box = tk.Text(lf_letters, height=5, wrap="word", state="disabled", background="#fdfdfd")
            self.letter_box.pack(fill="x")

            self.hint_var = tk.StringVar()
            ttk.Label(left, textvariable=self.hint_var, wraplength=350, foreground="#333",
                      justify="left").pack(side="bottom", fill="x", padx=6, pady=2)

            right = ttk.Frame(body)
            body.add(right, weight=1)
            self.canvas = tk.Canvas(right, bg=CANVAS_BG, highlightthickness=0)
            self.canvas.pack(fill="both", expand=True)
            self.canvas.bind("<ButtonPress-1>", self._press)
            self.canvas.bind("<B1-Motion>", self._drag_move)
            self.canvas.bind("<ButtonRelease-1>", self._release_1)
            self.canvas.bind("<ButtonPress-3>", self._right_click)
            self.canvas.bind("<MouseWheel>", self._wheel)
            self.canvas.bind("<Button-4>", lambda e: self._zoom_canvas("led", e, 1.2))
            self.canvas.bind("<Button-5>", lambda e: self._zoom_canvas("led", e, 1 / 1.2))
            self.canvas.bind("<Motion>", self._motion)
            self.canvas.bind("<Double-Button-1>", lambda e: self.fit_view(redraw=True))

        # ---------------- Page 2: Separate Sign Module Estimator ----------------
        def _build_module_estimator_page(self):
            mod_tab = ttk.Frame(self.page_nb)
            self.page_nb.add(mod_tab, text="2. Sign Module Count (Separate)")

            body = ttk.PanedWindow(mod_tab, orient="horizontal")
            body.pack(fill="both", expand=True)

            panel = ttk.Frame(body, width=370, padding=8)
            body.add(panel, weight=0)

            ttk.Label(panel, text="Sign Module Placement & Count", font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
            ttk.Label(panel, text="Fits rectangular modules strictly inside normal letters and gives exact module & lens counts.",
                      wraplength=345, foreground="#444").pack(anchor="w", pady=(2, 8))

            sf = ttk.LabelFrame(panel, text="Module Settings", padding=8)
            sf.pack(fill="x", pady=(0, 8))
            sf.columnconfigure(1, weight=1)

            ttk.Label(sf, text="Module Size:").grid(row=0, column=0, sticky="w", pady=3)
            self.mod_preset_var = tk.StringVar(value="13x60 mm (3 Lenses)")
            self._mod_label_to_key = {v["label"]: k for k, v in MODULE_PRESETS.items()}
            cb_mod = ttk.Combobox(sf, textvariable=self.mod_preset_var,
                                  values=[v["label"] for v in MODULE_PRESETS.values()],
                                  state="readonly", width=24)
            cb_mod.grid(row=0, column=1, sticky="ew", pady=3)
            cb_mod.bind("<<ComboboxSelected>>", lambda e: self.run_module_estimator())

            ttk.Label(sf, text="Orientation:").grid(row=1, column=0, sticky="w", pady=3)
            self.mod_orient_var = tk.StringVar(value="auto")
            cb_ori = ttk.Combobox(sf, textvariable=self.mod_orient_var,
                                  values=("auto", "horizontal", "vertical"),
                                  state="readonly", width=16)
            cb_ori.grid(row=1, column=1, sticky="ew", pady=3)
            cb_ori.bind("<<ComboboxSelected>>", lambda e: self.run_module_estimator())

            ttk.Label(sf, text="Wall Margin (mm):").grid(row=2, column=0, sticky="w", pady=3)
            self.mod_margin_var = tk.StringVar(value="3")
            ttk.Entry(sf, textvariable=self.mod_margin_var, width=12).grid(row=2, column=1, sticky="ew", pady=3)

            ttk.Label(sf, text="Module Gap (mm):").grid(row=3, column=0, sticky="w", pady=3)
            self.mod_gap_var = tk.StringVar(value="8")
            ttk.Entry(sf, textvariable=self.mod_gap_var, width=12).grid(row=3, column=1, sticky="ew", pady=3)

            ttk.Label(sf, text="Row Gap (mm):").grid(row=4, column=0, sticky="w", pady=3)
            self.mod_rowgap_var = tk.StringVar(value="10")
            ttk.Entry(sf, textvariable=self.mod_rowgap_var, width=12).grid(row=4, column=1, sticky="ew", pady=3)

            btn_row = ttk.Frame(panel)
            btn_row.pack(fill="x", pady=(0, 8))
            ttk.Button(btn_row, text="Calculate Module Count", command=self.run_module_estimator).pack(side="left", fill="x", expand=True)
            ttk.Button(btn_row, text="Export DXF...", command=self.export_module_estimator).pack(side="left", padx=(6, 0))

            cf = ttk.LabelFrame(panel, text="Module & Lens Count Breakdown", padding=6)
            cf.pack(fill="both", expand=True)
            self.mod_summary_var = tk.StringVar(value="Total: 0 modules | 0 lenses")
            ttk.Label(cf, textvariable=self.mod_summary_var, font=("TkDefaultFont", 10, "bold"),
                      foreground="#1d4ed8").pack(anchor="w", pady=(0, 4))
            self.mod_count_box = tk.Text(cf, height=12, wrap="word", state="disabled", background="#fdfdfd")
            self.mod_count_box.pack(fill="both", expand=True)

            right = ttk.Frame(body)
            body.add(right, weight=1)
            self.mod_canvas = tk.Canvas(right, bg=CANVAS_BG, highlightthickness=0)
            self.mod_canvas.pack(fill="both", expand=True)
            self.mod_canvas.bind("<ButtonPress-1>", lambda e: setattr(self, "_mod_pan_start", (e.x, e.y)))
            self.mod_canvas.bind("<B1-Motion>", self._mod_drag)
            self.mod_canvas.bind("<ButtonRelease-1>", lambda e: setattr(self, "_mod_pan_start", None))
            self.mod_canvas.bind("<MouseWheel>", lambda e: self._zoom_canvas("mod", e, 1.2 ** (e.delta / 120.0)))
            self.mod_canvas.bind("<Button-4>", lambda e: self._zoom_canvas("mod", e, 1.2))
            self.mod_canvas.bind("<Button-5>", lambda e: self._zoom_canvas("mod", e, 1 / 1.2))
            self.mod_canvas.bind("<Double-Button-1>", lambda e: self.fit_mod_view(redraw=True))

        # ---------------- Page 3: Separate Laser Sheet Nesting ----------------
        def _build_laser_nesting_page(self):
            nest_tab = ttk.Frame(self.page_nb)
            self.page_nb.add(nest_tab, text="3. Laser Sheet Nesting (Separate)")

            body = ttk.PanedWindow(nest_tab, orient="horizontal")
            body.pack(fill="both", expand=True)

            panel = ttk.Frame(body, width=370, padding=8)
            body.add(panel, weight=0)

            ttk.Label(panel, text="Laser Cutting Sheet Nesting", font=("TkDefaultFont", 11, "bold")).pack(anchor="w")
            ttk.Label(panel, text="Select only the letters you want to laser-cut, set sheet size, and nest.",
                      wraplength=345, foreground="#444").pack(anchor="w", pady=(2, 8))

            sf = ttk.LabelFrame(panel, text="Custom Sheet Size & Spacing", padding=8)
            sf.pack(fill="x", pady=(0, 8))
            sf.columnconfigure(1, weight=1)

            ttk.Label(sf, text="Unit:").grid(row=0, column=0, sticky="w", pady=2)
            self.nest_unit_var = tk.StringVar(value="ft")
            ttk.Combobox(sf, textvariable=self.nest_unit_var, values=("mm", "inches", "ft"),
                         state="readonly", width=12).grid(row=0, column=1, sticky="ew", pady=2)

            ttk.Label(sf, text="Sheet Width:").grid(row=1, column=0, sticky="w", pady=2)
            self.nest_w_var = tk.StringVar(value="8")
            ttk.Entry(sf, textvariable=self.nest_w_var, width=12).grid(row=1, column=1, sticky="ew", pady=2)

            ttk.Label(sf, text="Sheet Height:").grid(row=2, column=0, sticky="w", pady=2)
            self.nest_h_var = tk.StringVar(value="4")
            ttk.Entry(sf, textvariable=self.nest_h_var, width=12).grid(row=2, column=1, sticky="ew", pady=2)

            ttk.Label(sf, text="Edge Margin (mm):").grid(row=3, column=0, sticky="w", pady=2)
            self.nest_margin_var = tk.StringVar(value="15")
            ttk.Entry(sf, textvariable=self.nest_margin_var, width=12).grid(row=3, column=1, sticky="ew", pady=2)

            ttk.Label(sf, text="Letter Gap (mm):").grid(row=4, column=0, sticky="w", pady=2)
            self.nest_gap_var = tk.StringVar(value="10")
            ttk.Entry(sf, textvariable=self.nest_gap_var, width=12).grid(row=4, column=1, sticky="ew", pady=2)

            self.nest_rot_var = tk.BooleanVar(value=True)
            ttk.Checkbutton(sf, text="Allow 90° rotation", variable=self.nest_rot_var).grid(
                row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))

            lf = ttk.LabelFrame(panel, text="Select Letters to Nest", padding=6)
            lf.pack(fill="both", expand=True, pady=(0, 8))

            btn_row = ttk.Frame(lf)
            btn_row.pack(fill="x", pady=(0, 4))
            ttk.Button(btn_row, text="Select All", command=self._select_all_letters).pack(side="left")
            ttk.Button(btn_row, text="Clear All", command=self._clear_all_letters).pack(side="left", padx=(4, 0))

            self.letters_scroll_canvas = tk.Canvas(lf, height=180, highlightthickness=0)
            sb = ttk.Scrollbar(lf, orient="vertical", command=self.letters_scroll_canvas.yview)
            self.letters_checks_frame = ttk.Frame(self.letters_scroll_canvas)
            self.letters_checks_frame.bind(
                "<Configure>",
                lambda e: self.letters_scroll_canvas.configure(scrollregion=self.letters_scroll_canvas.bbox("all")),
            )
            self.letters_scroll_canvas.create_window((0, 0), window=self.letters_checks_frame, anchor="nw")
            self.letters_scroll_canvas.configure(yscrollcommand=sb.set)
            self.letters_scroll_canvas.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")

            act_row = ttk.Frame(panel)
            act_row.pack(fill="x")
            ttk.Button(act_row, text="Nest Selected Letters", command=self.run_laser_nesting).pack(side="left", fill="x", expand=True)
            ttk.Button(act_row, text="Export Nest DXF...", command=self.export_laser_nesting).pack(side="left", padx=(6, 0))

            right = ttk.Frame(body)
            body.add(right, weight=1)
            self.nest_canvas = tk.Canvas(right, bg=CANVAS_BG, highlightthickness=0)
            self.nest_canvas.pack(fill="both", expand=True)
            self.nest_canvas.bind("<ButtonPress-1>", lambda e: setattr(self, "_nest_pan_start", (e.x, e.y)))
            self.nest_canvas.bind("<B1-Motion>", self._nest_drag)
            self.nest_canvas.bind("<ButtonRelease-1>", lambda e: setattr(self, "_nest_pan_start", None))
            self.nest_canvas.bind("<MouseWheel>", lambda e: self._zoom_canvas("nest", e, 1.2 ** (e.delta / 120.0)))
            self.nest_canvas.bind("<Button-4>", lambda e: self._zoom_canvas("nest", e, 1.2))
            self.nest_canvas.bind("<Button-5>", lambda e: self._zoom_canvas("nest", e, 1 / 1.2))
            self.nest_canvas.bind("<Double-Button-1>", lambda e: self.fit_nest_view(redraw=True))

        # ---------------- Module Estimator actions ----------------
        def run_module_estimator(self):
            if not self.shapes or not self.shapes.polys:
                messagebox.showwarning(APP_NAME, "Open a DXF file first.")
                return
            key = self._mod_label_to_key.get(self.mod_preset_var.get(), "m13x60")
            try:
                margin = float(self.mod_margin_var.get())
                gap = float(self.mod_gap_var.get())
                rowgap = float(self.mod_rowgap_var.get())
            except ValueError:
                messagebox.showerror(APP_NAME, "Enter valid numbers for margin and gaps.")
                return
            ori = self.mod_orient_var.get()
            self.mod_result = estimate_sign_modules(
                self.shapes.polys, preset_key=key,
                wall_margin_mm=margin, module_gap_mm=gap, row_gap_mm=rowgap, orientation=ori,
            )
            self.mod_summary_var.set(
                f"Total: {self.mod_result.total_modules} modules  |  {self.mod_result.total_lenses} lenses"
            )
            self.mod_count_box.configure(state="normal")
            self.mod_count_box.delete("1.0", "end")
            lines = []
            for si in sorted(self.mod_result.per_letter.keys()):
                d = self.mod_result.per_letter[si]
                lines.append(f"Letter {si + 1}:  {d['modules']} modules   ({d['lenses']} lenses)")
            self.mod_count_box.insert("end", "\n".join(lines))
            self.mod_count_box.configure(state="disabled")
            for line in self.mod_result.log:
                self.log(line)
            self.fit_mod_view(redraw=True)

        def export_module_estimator(self):
            if not self.mod_result:
                self.run_module_estimator()
            if not self.mod_result or not self.shapes:
                return
            p = self.collect_params() or Params()
            stem = (Path(self.src_path).stem if self.src_path else "letters") + "_MODULES"
            out = filedialog.asksaveasfilename(
                title="Export Module Layout DXF",
                defaultextension=".dxf",
                initialfile=stem + ".dxf",
                filetypes=[("DXF drawing", "*.dxf")],
            )
            if not out:
                return
            written = export_sign_modules_dxf(out, self.shapes.polys, self.mod_result, p.export_unit, p.dxf_version)
            self.log(f"Exported Sign Module DXF ({p.export_unit}): {written}")
            messagebox.showinfo(APP_NAME, f"Sign Module DXF saved to:\n{written}")

        # ---------------- Laser Nesting actions ----------------
        def _refresh_letter_selector(self):
            for child in self.letters_checks_frame.winfo_children():
                child.destroy()
            self.letter_check_vars.clear()
            if not self.shapes or not self.shapes.polys:
                ttk.Label(self.letters_checks_frame, text="Open a DXF to select letters.").pack(anchor="w")
                return
            for idx, poly in enumerate(self.shapes.polys):
                b = poly.bounds
                w_mm, h_mm = b[2] - b[0], b[3] - b[1]
                var = tk.BooleanVar(value=True)
                self.letter_check_vars[idx] = var
                ttk.Checkbutton(
                    self.letters_checks_frame,
                    text=f"Letter {idx + 1}  ({w_mm:.0f} x {h_mm:.0f} mm)",
                    variable=var,
                ).pack(anchor="w", pady=1)

        def _select_all_letters(self):
            for var in self.letter_check_vars.values():
                var.set(True)

        def _clear_all_letters(self):
            for var in self.letter_check_vars.values():
                var.set(False)

        def run_laser_nesting(self):
            if not self.shapes or not self.shapes.polys:
                messagebox.showwarning(APP_NAME, "Open a DXF file first.")
                return
            selected = [idx for idx, var in sorted(self.letter_check_vars.items()) if var.get()]
            if not selected:
                messagebox.showwarning(APP_NAME, "Please select at least one letter to nest.")
                return
            try:
                sw = float(self.nest_w_var.get())
                sh = float(self.nest_h_var.get())
                margin = float(self.nest_margin_var.get())
                gap = float(self.nest_gap_var.get())
            except ValueError:
                messagebox.showerror(APP_NAME, "Enter valid numbers for sheet width, height, margin, and gap.")
                return
            unit = self.nest_unit_var.get()
            allow_rot = bool(self.nest_rot_var.get())

            self.nest_result = nest_selected_letters(
                self.shapes.polys, selected, sw, sh, unit, margin, gap, allow_rotate=allow_rot
            )
            for line in self.nest_result.log:
                self.log(line)
            self.fit_nest_view(redraw=True)

        def export_laser_nesting(self):
            if not self.nest_result or not self.nest_result.sheets:
                self.run_laser_nesting()
            if not self.nest_result or not self.nest_result.sheets:
                return
            p = self.collect_params() or Params()
            stem = (Path(self.src_path).stem if self.src_path else "letters") + "_LASER_NEST"
            out = filedialog.asksaveasfilename(
                title="Export Laser Nesting DXF",
                defaultextension=".dxf",
                initialfile=stem + ".dxf",
                filetypes=[("DXF drawing", "*.dxf")],
            )
            if not out:
                return
            try:
                gap_mm = float(self.nest_gap_var.get())
            except ValueError:
                gap_mm = 10.0
            written = export_laser_nest_dxf(
                out, self.nest_result, export_unit=p.export_unit,
                dxf_version=p.dxf_version, gap_mm=gap_mm
            )
            self.log(f"Exported Laser Nesting DXF ({p.export_unit}): {written}")
            messagebox.showinfo(APP_NAME, f"Laser nesting DXF saved to:\n{written}")

        # ---------------- Field & Params ----------------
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
                elif f.choices:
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
            self._count_delta = int(p.count_delta)
            self.delta_lbl.config(text=f"{self._count_delta:+d}" if self._count_delta else "0")
            self._loading = False
            self._update_hint()

        def collect_params(self) -> Optional[Params]:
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
            p.count_delta = int(self._count_delta)
            return p if p.module_dia > 0 else None

        def _adjust_count(self, step: int):
            self._push_undo()
            self._count_delta += step
            self.delta_lbl.config(text=f"{self._count_delta:+d}" if self._count_delta else "0")
            self._update_hint()
            if self.shapes:
                self.regenerate()

        def reset_manual(self):
            if not (self.manual_added or self.manual_deleted or self.manual_moved or self._count_delta):
                return
            self._push_undo()
            self.manual_added.clear()
            self.manual_deleted.clear()
            self.manual_moved.clear()
            self._count_delta = 0
            self.delta_lbl.config(text="0")
            self._update_hint()
            if self.shapes:
                self.regenerate()

        def _update_hint(self):
            mode = self.mode_var.get()
            mode_txt = {
                "auto": "Drag=Pan, Right-click=Delete LED, Ctrl+Z=Undo",
                "add": "Left-click=Add LED, Right-click=Delete, Ctrl+Z=Undo",
                "move": "Left-drag=Move LED, Right-click=Delete, Ctrl+Z=Undo",
                "delete": "Left-click or Right-click=Delete LED, Ctrl+Z=Undo",
            }.get(mode, "")
            self.hint_var.set(mode_txt)

        def _on_change(self, *_):
            if self._loading:
                return
            self._update_hint()
            if self.auto_var.get() and self.shapes:
                if self._after:
                    self.after_cancel(self._after)
                self._after = self.after(300, self.regenerate)

        def log(self, msg: str, clear=False):
            self.logbox.configure(state="normal")
            if clear:
                self.logbox.delete("1.0", "end")
            self.logbox.insert("end", msg + "\n")
            self.logbox.see("end")
            self.logbox.configure(state="disabled")

        def _update_letter_counts(self, lay):
            self.letter_box.configure(state="normal")
            self.letter_box.delete("1.0", "end")
            if not lay or not lay.per_letter:
                self.letter_box.configure(state="disabled")
                return
            lines = []
            for si in sorted(lay.per_letter.keys()):
                d = lay.per_letter[si]
                lines.append(f"Letter {si + 1}: {d['total']} LEDs  [Border:{d['outer']}  Fill:{d['inner']}  Manual:{d['manual']}]")
            self.letter_box.insert("end", "\n".join(lines))
            self.letter_box.configure(state="disabled")

        # ---------------- File & Regenerate ----------------
        def open_file(self, path=None):
            path = path or filedialog.askopenfilename(
                title="Open DXF", filetypes=[("DXF drawing", "*.dxf"), ("All files", "*.*")])
            if not path:
                return
            self.src_path = path
            self.manual_added.clear()
            self.manual_deleted.clear()
            self.manual_moved.clear()
            self._undo_stack.clear()
            self.mod_result = None
            self.nest_result = None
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
            self._refresh_letter_selector()
            self.fit_view()
            self.regenerate()
            # Also auto-compute Sign Module Count so Page 2 is ready immediately
            if self.shapes and self.shapes.polys:
                self.run_module_estimator()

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
                self.layout = generate(
                    self.shapes.polys, p,
                    manual_added=self.manual_added,
                    manual_deleted=self.manual_deleted,
                    manual_moved=self.manual_moved,
                )
            except Exception as e:
                self.layout = None
                self.config(cursor="")
                self.log(f"ERROR: {e}" if isinstance(e, ValueError) else traceback.format_exc())
                self.redraw()
                return
            self.config(cursor="")
            self.cur_params = p
            st = self.layout.stats
            ports = "  ".join(f"{p.port_prefix}{pn}:{n}" for pn, n, _z in st["ports"][:12])
            if len(st["ports"]) > 12:
                ports += " ..."
            self.stats_var.set(
                f"Pixel LEDs: Border {st['outer']} | Fill {st['inner']} | Manual {st.get('manual', 0)} | Total {st['total']} | {ports}"
            )
            self._update_letter_counts(self.layout)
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
                title="Export LedEdit DXF", defaultextension=".dxf", initialfile=stem + ".dxf",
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
            if messagebox.askyesno(APP_NAME, f"{len(files)} file(s) written to\n{Path(out).parent}\n\nOpen folder?"):
                try:
                    os.startfile(str(Path(out).parent))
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
                loaded = Params.load(f)
                self._count_delta = loaded.count_delta
                self.set_params(loaded)
                self.regenerate()

        def on_close(self):
            p = self.collect_params()
            if p:
                save_last_params(p)
            self.destroy()

        # ---------------- Canvas Interactions ----------------
        def _fit_active_view(self, redraw=False):
            idx = self.page_nb.index(self.page_nb.select())
            if idx == 1:
                self.fit_mod_view(redraw=redraw)
            elif idx == 2:
                self.fit_nest_view(redraw=redraw)
            else:
                self.fit_view(redraw=redraw)

        def _screen_to_world(self, sx: float, sy: float) -> Tuple[float, float]:
            return ((sx - self.ox) / self.k, -(sy - self.oy) / self.k)

        def _find_nearest_pixel(self, wx: float, wy: float, max_dist_mm: float = 25.0):
            if not self.layout:
                return None
            best = None
            best_d2 = max_dist_mm ** 2
            auto_counter = 0
            for q in self.layout.pixels:
                if not q.manual:
                    d2 = (q.x - wx) ** 2 + (q.y - wy) ** 2
                    if d2 <= best_d2:
                        best_d2 = d2
                        best = ("auto", auto_counter, q)
                    auto_counter += 1
            for add_idx, item in enumerate(self.manual_added):
                d2 = (item["x"] - wx) ** 2 + (item["y"] - wy) ** 2
                if d2 <= best_d2:
                    best_d2 = d2
                    best = ("added", add_idx, item)
            return best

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

        def fit_mod_view(self, redraw=False):
            self.update_idletasks()
            W, H = max(self.mod_canvas.winfo_width(), 50), max(self.mod_canvas.winfo_height(), 50)
            if not self.shapes or not self.shapes.polys:
                if redraw:
                    self.redraw_modules()
                return
            x0, y0, x1, y1 = self.shapes.bounds
            bw, bh = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
            self.mk = 0.90 * min(W / bw, H / bh)
            self.mox = W / 2 - (x0 + x1) / 2 * self.mk
            self.moy = H / 2 + (y0 + y1) / 2 * self.mk
            if redraw:
                self.redraw_modules()

        def fit_nest_view(self, redraw=False):
            self.update_idletasks()
            W, H = max(self.nest_canvas.winfo_width(), 50), max(self.nest_canvas.winfo_height(), 50)
            if not self.nest_result or not self.nest_result.sheets:
                if redraw:
                    self.redraw_nest()
                return
            try:
                gap_mm = float(self.nest_gap_var.get())
            except ValueError:
                gap_mm = 10.0
            sh0 = self.nest_result.sheets[0]
            stride = sh0.width_mm + max(100.0, gap_mm * 4)
            x0, y0 = 0.0, 0.0
            x1 = (len(self.nest_result.sheets) - 1) * stride + sh0.width_mm
            y1 = sh0.height_mm
            bw, bh = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
            self.nk = 0.90 * min(W / bw, H / bh)
            self.nox = W / 2 - (x0 + x1) / 2 * self.nk
            self.noy = H / 2 + (y0 + y1) / 2 * self.nk
            if redraw:
                self.redraw_nest()

        def _press(self, e):
            mode = self.mode_var.get()
            wx, wy = self._screen_to_world(e.x, e.y)
            if mode == "add" and self.shapes and self.shapes.polys:
                self._push_undo()
                best_si = 0
                best_d = float("inf")
                for si, g in enumerate(self.shapes.polys):
                    d = g.centroid.distance(type(g.centroid)(wx, wy))
                    if d < best_d:
                        best_d = d
                        best_si = si
                self.manual_added.append({"x": wx, "y": wy, "shape": best_si})
                self.regenerate()
                return
            if mode == "delete":
                hit = self._find_nearest_pixel(wx, wy)
                if hit:
                    self._push_undo()
                    kind, idx, _ = hit
                    if kind == "auto":
                        self.manual_deleted.add(idx)
                    else:
                        self.manual_added.pop(idx)
                    self.regenerate()
                return
            if mode == "move":
                hit = self._find_nearest_pixel(wx, wy)
                if hit:
                    self._push_undo()
                    kind, idx, _ = hit
                    if kind == "auto":
                        self._drag_auto_idx = idx
                    else:
                        self._drag_added_idx = idx
                    return
            self._pan_start = (e.x, e.y)

        def _drag_move(self, e):
            wx, wy = self._screen_to_world(e.x, e.y)
            if self._drag_auto_idx is not None:
                self.manual_moved[self._drag_auto_idx] = (wx, wy)
                self.regenerate()
                return
            if self._drag_added_idx is not None and 0 <= self._drag_added_idx < len(self.manual_added):
                self.manual_added[self._drag_added_idx]["x"] = wx
                self.manual_added[self._drag_added_idx]["y"] = wy
                self.regenerate()
                return
            if self._pan_start:
                dx, dy = e.x - self._pan_start[0], e.y - self._pan_start[1]
                self._pan_start = (e.x, e.y)
                self.ox += dx
                self.oy += dy
                self.canvas.move("all", dx, dy)

        def _release_1(self, _e):
            self._pan_start = None
            self._drag_auto_idx = None
            self._drag_added_idx = None

        def _right_click(self, e):
            wx, wy = self._screen_to_world(e.x, e.y)
            hit = self._find_nearest_pixel(wx, wy)
            if hit:
                self._push_undo()
                kind, idx, _ = hit
                if kind == "auto":
                    self.manual_deleted.add(idx)
                else:
                    self.manual_added.pop(idx)
                self.regenerate()

        def _mod_drag(self, e):
            if self._mod_pan_start:
                dx, dy = e.x - self._mod_pan_start[0], e.y - self._mod_pan_start[1]
                self._mod_pan_start = (e.x, e.y)
                self.mox += dx
                self.moy += dy
                self.mod_canvas.move("all", dx, dy)

        def _nest_drag(self, e):
            if self._nest_pan_start:
                dx, dy = e.x - self._nest_pan_start[0], e.y - self._nest_pan_start[1]
                self._nest_pan_start = (e.x, e.y)
                self.nox += dx
                self.noy += dy
                self.nest_canvas.move("all", dx, dy)

        def _wheel(self, e):
            self._zoom_canvas("led", e, 1.2 ** (e.delta / 120.0))

        def _zoom_canvas(self, tag: str, e, f: float):
            if tag == "led":
                wx, wy = (e.x - self.ox) / self.k, -(e.y - self.oy) / self.k
                self.k = min(max(self.k * f, 1e-4), 1e3)
                self.ox = e.x - wx * self.k
                self.oy = e.y + wy * self.k
                self.redraw()
            elif tag == "mod":
                wx, wy = (e.x - self.mox) / self.mk, -(e.y - self.moy) / self.mk
                self.mk = min(max(self.mk * f, 1e-4), 1e3)
                self.mox = e.x - wx * self.mk
                self.moy = e.y + wy * self.mk
                self.redraw_modules()
            else:
                wx, wy = (e.x - self.nox) / self.nk, -(e.y - self.noy) / self.nk
                self.nk = min(max(self.nk * f, 1e-4), 1e3)
                self.nox = e.x - wx * self.nk
                self.noy = e.y + wy * self.nk
                self.redraw_nest()

        def _motion(self, e):
            if self.shapes:
                wx, wy = self._screen_to_world(e.x, e.y)
                self.coord_var.set(f"x {wx:,.1f} mm   y {wy:,.1f} mm")

        # ---------------- Drawing ----------------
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
            p = getattr(self, "cur_params", Params())
            r = max(2.0, (p.module_dia / 2.0) * k)

            if self.wire_var.get():
                for ch in lay.chains:
                    if not ch.pixels:
                        continue
                    col = OUTER_WIRE if ch.pixels[0].zone == "outer" else INNER_WIRE
                    if len(ch.pixels) > 1:
                        c.create_line(*flat([(q.x, q.y) for q in ch.pixels]), fill=col, width=1)
                    if ch.label_xy:
                        c.create_line(*flat([ch.label_xy, (ch.pixels[0].x, ch.pixels[0].y)]), fill="#333", dash=(2, 2))

            for q in lay.pixels:
                cx, cy = q.x * k + ox, oy - q.y * k
                if q.zone == "outer":
                    fill, edge = OUTER_FILL, OUTER_EDGE
                elif q.zone == "manual":
                    fill, edge = MANUAL_FILL, MANUAL_EDGE
                else:
                    fill, edge = INNER_FILL, INNER_EDGE
                c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=fill, outline=edge)

            if self.num_var.get() and r >= 6 and lay.stats["total"] < 4000:
                fs = max(6, int(r * 0.8))
                for q in lay.pixels:
                    c.create_text(q.x * k + ox, oy - q.y * k, text=str(q.idx), font=("TkDefaultFont", fs))

            for ch in lay.chains:
                if ch.label_xy:
                    lx, ly = ch.label_xy[0] * k + ox, oy - ch.label_xy[1] * k
                    c.create_text(lx, ly, text=f"{p.port_prefix}{ch.port}", fill="#000",
                                  font=("TkDefaultFont", 11, "bold"))

        def redraw_modules(self):
            c = self.mod_canvas
            c.delete("all")
            if not self.shapes or not self.shapes.polys:
                c.create_text(24, 24, anchor="nw", fill="#555",
                              text="Open a DXF file to estimate Sign Module placement & count.")
                return
            k, ox, oy = self.mk, self.mox, self.moy

            def flat(coords):
                out = []
                for x, y in coords:
                    out.append(x * k + ox)
                    out.append(oy - y * k)
                return out

            for g in sorted(self.shapes.polys, key=lambda g: -g.area):
                c.create_polygon(flat(g.exterior.coords), fill=SHAPE_FILL, outline=SHAPE_EDGE, width=1.2)
                for h in g.interiors:
                    c.create_polygon(flat(h.coords), fill=CANVAS_BG, outline=SHAPE_EDGE, width=1.2)

            if not self.mod_result:
                return
            for mod in self.mod_result.modules:
                c.create_polygon(flat(mod.poly.exterior.coords), fill=MOD_FILL, outline=MOD_EDGE, width=1.2)
                cx, cy = mod.x * k + ox, oy - mod.y * k
                c.create_oval(cx - 2, cy - 2, cx + 2, cy + 2, fill=MOD_EDGE, outline="")

        def redraw_nest(self):
            c = self.nest_canvas
            c.delete("all")
            if not self.nest_result or not self.nest_result.sheets:
                c.create_text(24, 24, anchor="nw", fill="#555",
                              text="Select letters on the left and click 'Nest Selected Letters'.")
                return
            k, ox, oy = self.nk, self.nox, self.noy
            try:
                gap_mm = float(self.nest_gap_var.get())
            except ValueError:
                gap_mm = 10.0
            unit = self.nest_unit_var.get()
            sw_txt = self.nest_w_var.get()
            sh_txt = self.nest_h_var.get()
            stride = self.nest_result.sheets[0].width_mm + max(100.0, gap_mm * 4)

            def flat_shifted(coords, x_base):
                out = []
                for x, y in coords:
                    out.append((x + x_base) * k + ox)
                    out.append(oy - y * k)
                return out

            for sh in self.nest_result.sheets:
                x_base = (sh.index - 1) * stride
                frame = [(0.0, 0.0), (sh.width_mm, 0.0), (sh.width_mm, sh.height_mm), (0.0, sh.height_mm)]
                c.create_polygon(flat_shifted(frame, x_base), fill="#f8fafc", outline=SHEET_EDGE, width=2)
                c.create_text(x_base * k + ox + 6, oy - sh.height_mm * k - 12,
                              text=f"Sheet {sh.index} ({sw_txt} x {sh_txt} {unit}) - {len(sh.parts)} part(s)",
                              anchor="w", fill=SHEET_EDGE, font=("TkDefaultFont", 9, "bold"))
                for part in sh.parts:
                    c.create_polygon(flat_shifted(part.poly.exterior.coords, x_base),
                                     fill=LASER_FILL, outline=LASER_EDGE, width=1.5)
                    for h in part.poly.interiors:
                        c.create_polygon(flat_shifted(h.coords, x_base),
                                         fill="#f8fafc", outline=LASER_EDGE, width=1.2)
                    cent = part.poly.centroid
                    rot_lbl = f" [R{int(part.rot_deg)}]" if part.rot_deg else ""
                    c.create_text((cent.x + x_base) * k + ox, oy - cent.y * k,
                                  text=f"L{part.source_index + 1}{rot_lbl}", fill="#111",
                                  font=("TkDefaultFont", 9, "bold"))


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
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")

    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument("dxf", nargs="?", help="DXF with closed letter outlines")
    ap.add_argument("--out", help="headless mode: base name of the DXF to write")
    ap.add_argument("--preset", help="JSON preset to start from")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="override a parameter")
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
