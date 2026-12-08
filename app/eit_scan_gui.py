#!/usr/bin/env python3
"""EIT scan window: check the setup, scan, repeat and average frames, and watch the image form.

Start it with 'Start EIT scan' in the kit folder (double-click), or from a terminal in this folder:
  python eit_scan_gui.py
  python eit_scan_gui.py --demo plots.png [--demo-mode sim|ring|check] [--shot window.png]
      (scripted practice run that saves pictures and closes; used to test the window)

How to use it
  1. Connect: Practice (simulated tank or test ring) or Real hardware.
  2. New setup, or anything moved? 'Setup check' tab, 'Run all'. Fix every FAIL before taking data.
  3. Scan the tank as it is with the label 'baseline', 3-5 times: the spread between frames is the noise.
  4. 'Use this set as baseline'. Change the tank (water in the well, a peg), new label, scan 2-5 times.
     The image builds up during each frame, and the frames of a set are averaged.
  5. 'signal / noise' under the image: above 5 the image is real, below it is noise.

Frames go in data/<session>/ (practice frames in data/practice/<session>/), in the CSV format eit_image.py
reads, with a line per frame in log.csv and everything the window said in session_log.txt. Nothing is ever
overwritten.
"""

import sys

try:
    import json
    import os
    import queue
    import subprocess
    import threading
    import time
    import tkinter as tk
    import traceback
    from datetime import datetime
    from pathlib import Path
    from tkinter import filedialog, messagebox, ttk
    from tkinter.scrolledtext import ScrolledText

    import matplotlib
    import matplotlib.tri as mtri
    import numpy as np
    from matplotlib import font_manager
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
    from matplotlib.colors import TwoSlopeNorm
    from matplotlib.figure import Figure
    from matplotlib.patches import Circle

    import eit_scan as sc
except ImportError as e:
    _msg = (
        f"Part of Python is missing: {e}\n\n"
        "Run 'Setup (run once)' in the EIT_scan_kit folder, then start the scan window again."
    )
    try:
        import tkinter as _tk
        from tkinter import messagebox as _mb

        _r = _tk.Tk()
        _r.withdraw()
        _mb.showerror("EIT scan", _msg)
    except Exception:
        print(_msg)
        input("Press Enter to close.")
    sys.exit(1)

# ---------------------------------------------------------------- look
BG, CARD, BORDER = "#eef1f5", "#ffffff", "#d5dbe3"
FG, MUTED = "#1d2433", "#5b6577"
ACCENT, ACCENT_D = "#1f4e9c", "#173b77"
GOOD, BAD, WARN, GREY = "#2e7d32", "#c62828", "#e07b39", "#8a94a6"
HEADER, HINT_BG = "#1b2a4a", "#e3ecfa"
C_AVG, C_NOW, C_EXP = ACCENT, WARN, "0.45"
LABEL_COLORS = [
    "#1f4e9c",
    "#e07b39",
    "#2e7d32",
    "#8e44ad",
    "#c62828",
    "#5d6d7e",
    "#b7950b",
]
if sys.platform == "win32":
    FAMILY, SIZE, MONO = "Segoe UI", 10, "Consolas"
elif sys.platform == "darwin":
    FAMILY, SIZE, MONO = "Helvetica Neue", 13, "Menlo"
else:
    FAMILY, SIZE, MONO = "DejaVu Sans", 10, "DejaVu Sans Mono"
F, FB, FS = (FAMILY, SIZE), (FAMILY, SIZE, "bold"), (FAMILY, SIZE - 1)
FSB, FH = (FAMILY, SIZE - 1, "bold"), (FAMILY, SIZE + 6, "bold")

TANK_R_MM = 50.0
WELL_R_MM = 20.0  # centre well of the gel phantom, drawn as a guide only
MODES = {
    "sim": "Practice: simulated tank",
    "ring": "Practice: test ring (simulated scope)",
    "hw": "Real hardware",
}
PILL = {  # status: (text, colour)
    "pass": ("PASS", GOOD),
    "warn": ("CHECK", WARN),
    "fail": ("FAIL", BAD),
    "skip": ("SKIP", GREY),
    "todo": ("not run", "#c3cad6"),
    "run": ("running", ACCENT),
}
CHECK_STEPS = [
    (
        "env",
        "1  Computer and software",
        "Python, packages, scope driver, Arduino port, disk space.",
    ),
    (
        "mux",
        "2  Arduino and multiplexers",
        "Sends 8 electrode settings and checks every answer.",
    ),
    (
        "scope",
        "3  Scope settings",
        "1 ms/div, DC coupling, trigger on CH1. Puts them right if they're not.",
    ),
    (
        "drive",
        "4  Drive current (TP2)",
        "Drive 1-2, measure 3-4, ten times (steps 4-6 share these readings).",
    ),
    (
        "tp4",
        "5  Amplifier output (TP4)",
        "A clean sine, not clipped, filling the screen.",
    ),
    ("noise", "6  Reading noise", "Spread of the same reading taken ten times."),
    (
        "ring",
        "7  Test ring frame",
        "100 ohm ring instead of the tank: 40 equal readings; gives the real gain.",
    ),
    (
        "tank",
        "8  Tank repeatability",
        "Frames of the label shown under '2 Scan' (scan the baseline 3 times first).",
    ),
]
BENCH = ("drive", "tp4", "noise")


def style_app(root):
    st = ttk.Style(root)
    st.theme_use(
        "clam"
    )  # the same look on Windows and Mac (the Mac theme draws blank buttons in dark mode)
    root.configure(bg=BG)
    root.option_add("*Font", F)
    root.option_add("*TCombobox*Listbox.font", F)
    st.configure(
        ".", background=BG, foreground=FG, font=F, bordercolor=BORDER, focuscolor=ACCENT
    )
    st.configure("TFrame", background=BG)
    st.configure("Card.TFrame", background=CARD)
    st.configure("TLabel", background=BG, foreground=FG)
    st.configure("Card.TLabel", background=CARD, foreground=FG)
    st.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=FS)
    st.configure("Bold.TLabel", background=CARD, foreground=FG, font=FB)
    st.configure(
        "Card.TLabelframe",
        background=CARD,
        bordercolor=BORDER,
        relief="solid",
        borderwidth=1,
    )
    st.configure("Card.TLabelframe.Label", background=CARD, foreground=ACCENT, font=FB)
    for w in ("TRadiobutton", "TCheckbutton"):
        st.configure(w, background=CARD, foreground=FG)
        st.map(w, background=[("active", CARD)], foreground=[("disabled", "#9aa3b2")])
    st.configure("TButton", padding=(10, 4), background="#e4e8ef", bordercolor=BORDER)
    st.map(
        "TButton",
        background=[
            ("disabled", "#f0f2f5"),
            ("pressed", "#cfd6e0"),
            ("active", "#d9dfe8"),
        ],
        foreground=[("disabled", "#a3abb8")],
    )
    st.configure(
        "Accent.TButton",
        background=ACCENT,
        foreground="white",
        bordercolor=ACCENT_D,
        font=FB,
    )
    st.map(
        "Accent.TButton",
        background=[
            ("disabled", "#b4c2dc"),
            ("pressed", ACCENT_D),
            ("active", "#2a5fb5"),
        ],
        foreground=[("disabled", "#f3f6fb")],
    )
    st.configure(
        "Stop.TButton",
        background=BAD,
        foreground="white",
        bordercolor="#8e1b1b",
        font=FB,
    )
    st.map(
        "Stop.TButton",
        background=[("disabled", "#ecc6c6"), ("active", "#d63b3b")],
        foreground=[("disabled", "#fdf2f2")],
    )
    st.configure("TEntry", fieldbackground="white", padding=3)
    st.map(
        "TEntry",
        fieldbackground=[("disabled", "#f0f2f5")],
        foreground=[("disabled", "#a3abb8")],
    )
    st.configure("TCombobox", fieldbackground="white", padding=3, arrowsize=14)
    st.map(
        "TCombobox",
        fieldbackground=[("readonly", "white"), ("disabled", "#f0f2f5")],
        foreground=[("disabled", "#a3abb8")],
    )
    st.configure("TSpinbox", fieldbackground="white", padding=3, arrowsize=12)
    st.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(4, 4, 4, 0))
    st.configure(
        "TNotebook.Tab",
        padding=(18, 6),
        font=FB,
        background="#dfe4ec",
        foreground=MUTED,
    )
    st.map(
        "TNotebook.Tab",
        background=[("selected", CARD)],
        foreground=[("selected", ACCENT)],
    )
    st.configure(
        "Accent.Horizontal.TProgressbar",
        troughcolor="#e4e8ef",
        background=ACCENT,
        bordercolor=BORDER,
        lightcolor=ACCENT,
        darkcolor=ACCENT,
    )


def style_plots():
    have = {f.name for f in font_manager.fontManager.ttflist}
    fams = [
        f
        for f in (FAMILY, "Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans")
        if f in have
    ]
    matplotlib.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": fams or ["DejaVu Sans"],
            "font.size": 9,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.edgecolor": "#8a94a6",
            "axes.labelcolor": FG,
            "axes.titlecolor": FG,
            "xtick.color": MUTED,
            "ytick.color": MUTED,
        }
    )


class App:
    def __init__(self, root, data_dir=sc.DATA_DIR):
        self.root, self.data_dir = root, Path(data_dir)
        self.q = queue.Queue()
        self.stop = threading.Event()
        self.worker = None
        self.backend = None
        self.imager = None
        self.sets = {}  # label -> [Frame]
        self.order = []  # every frame in the order taken (for the history plot)
        self.baseline = None  # label of the baseline set
        self.partial = {}  # reading index -> z of the frame coming in
        self.partial_label = None
        self.steps = []  # scripted actions (--demo)
        self.echo = False  # also print the log (--demo)
        self.assume_yes = False  # answer yes to every question (--demo)
        self.last_snr = None
        self.last_fail = False
        self.checks_run = set()
        self.prog = {"done": 0, "total": 0, "t0": 0.0, "what": ""}
        self.warned_disk = False
        # Drawing during a frame: a full render of the plots takes ~0.4 s, so between drive pairs only the
        # 'this frame' points are redrawn (blitted) and the image is recoloured in place.
        # _bg_read: the readings panel as last rendered, without the 'this frame' points
        self._bg_read = None
        self._img_live = None  # (tripcolor, colorbar) of the image of a frame coming in
        self._saving = False

        root.title("EIT scan")
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.report_callback_exception = self._tk_error
        self._vars()
        self._build()
        self._mode_changed()
        self.draw_all()
        self.log("Getting the image model ready ...")
        self.run_bg(lambda: self.q.put(("imager", sc.Imager())))
        root.after(50, self.poll)

    # ------------------------------------------------------------ settings
    def _settings_path(self):
        return self.data_dir / "scan_settings.json"

    def _vars(self):
        v = tk.StringVar
        try:
            saved = json.loads(self._settings_path().read_text())
        except (OSError, ValueError):
            saved = {}
        g = saved.get
        self.mode = v(value=g("mode", "sim"))
        self.ard = v(value=g("ard", "relay"))
        self.port, self.relay = v(value=g("port", "")), v(value=g("relay", ""))
        self.resource = v(value=g("resource", ""))
        self.ch2 = v(value=g("ch2", "1.0"))
        self.session = v(value=datetime.now().strftime("S_%Y-%m-%d"))
        self.label = v(value="baseline")
        self.note = v()
        self.gain = v(value=g("gain", "242"))
        self.shots = v(value=g("shots", "1"))
        self.ring = tk.BooleanVar(value=False)
        self.obj = v(value=list(sc.OBJECTS)[0])
        self.noise = v(value=str(sc.SIM_NOISE_PCT))
        self.nrep = v(value=g("nrep", "5"))
        self.hint = v()
        self.status = v(value="Ready.")
        self.prog_text = v(value="")

    def save_settings(self):
        keep = (
            "mode",
            "ard",
            "port",
            "relay",
            "resource",
            "ch2",
            "gain",
            "shots",
            "nrep",
        )
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            self._settings_path().write_text(
                json.dumps({k: getattr(self, k).get() for k in keep}, indent=1)
            )
        except OSError:
            pass

    # ------------------------------------------------------------ widgets
    def _build(self):
        root = self.root
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        head = tk.Frame(root, bg=HEADER, padx=16, pady=10)
        head.grid(row=0, column=0, sticky="ew")
        tk.Label(head, text="EIT scan", bg=HEADER, fg="white", font=FH).pack(
            side="left"
        )
        tk.Label(
            head,
            text="   8 electrodes  ·  adjacent drive  ·  40 readings per frame",
            bg=HEADER,
            fg="#b8c4dc",
            font=F,
        ).pack(side="left", pady=(4, 0))
        self.badge = tk.Label(
            head, text="NOT CONNECTED", bg=GREY, fg="white", font=FB, padx=12, pady=3
        )
        self.badge.pack(side="right")

        body = ttk.Frame(root, padding=(10, 10, 10, 4))
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        side = ttk.Frame(body)
        side.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        self._build_connect(side)
        self._build_scan(side)
        self._build_image(side)

        self.nb = ttk.Notebook(body)
        self.nb.grid(row=0, column=1, sticky="nsew")
        self._build_live()
        self._build_setup()
        self._build_log()

        bar = tk.Frame(root, bg="#dfe4ec")
        bar.grid(row=2, column=0, sticky="ew")
        tk.Label(
            bar,
            textvariable=self.status,
            bg="#dfe4ec",
            fg=MUTED,
            font=FS,
            anchor="w",
            padx=12,
            pady=3,
        ).pack(fill="x")

    def _card(self, parent, title):
        f = ttk.LabelFrame(
            parent, text=f" {title} ", style="Card.TLabelframe", padding=(10, 6, 10, 8)
        )
        f.pack(fill="x", pady=(0, 8))
        return f

    @staticmethod
    def _lab(parent, text, style="Card.TLabel", **kw):
        return ttk.Label(parent, text=text, style=style, **kw)

    def _build_connect(self, side):
        f = self._card(side, "1  Connect")
        self.mode_btns = [
            ttk.Radiobutton(
                f, text=t, value=k, variable=self.mode, command=self._mode_changed
            )
            for k, t in MODES.items()
        ]
        for b in self.mode_btns:
            b.pack(anchor="w", pady=1)
        self.hw_frame = ttk.Frame(f, style="Card.TFrame")
        self.hw_frame.pack(fill="x", pady=(4, 0), padx=(18, 0))
        self.hw_frame.columnconfigure(1, weight=1)
        ttk.Radiobutton(
            self.hw_frame, text="Arduino here, port", value="local", variable=self.ard
        ).grid(row=0, column=0, sticky="w")
        pr = ttk.Frame(self.hw_frame, style="Card.TFrame")
        pr.grid(row=0, column=1, sticky="ew")
        self.cb_port = ttk.Combobox(pr, textvariable=self.port, width=13, values=[])
        self.cb_port.pack(side="left", fill="x", expand=True)
        self.b_ports = ttk.Button(pr, text="Find", width=5, command=self.find_ports)
        self.b_ports.pack(side="left", padx=(3, 0))
        ttk.Radiobutton(
            self.hw_frame, text="Arduino on relay", value="relay", variable=self.ard
        ).grid(row=1, column=0, sticky="w", pady=2)
        ttk.Entry(self.hw_frame, textvariable=self.relay, width=16).grid(
            row=1, column=1, sticky="ew", pady=2
        )
        self._lab(self.hw_frame, "Scope VISA name").grid(row=2, column=0, sticky="w")
        ttk.Entry(self.hw_frame, textvariable=self.resource, width=16).grid(
            row=2, column=1, sticky="ew"
        )
        self._lab(
            self.hw_frame,
            "Leave port and VISA name empty to find them.",
            "Muted.TLabel",
        ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))
        row = ttk.Frame(f, style="Card.TFrame")
        row.pack(fill="x", pady=(8, 0))
        self.b_connect = ttk.Button(
            row, text="Connect", style="Accent.TButton", command=self.connect
        )
        self.b_connect.pack(side="left")
        self.b_disconnect = ttk.Button(row, text="Disconnect", command=self.disconnect)
        self.b_disconnect.pack(side="left", padx=6)
        row = ttk.Frame(f, style="Card.TFrame")
        row.pack(fill="x", pady=(6, 0))
        self.b_setup = ttk.Button(row, text="Set up scope", command=self.setup_scope)
        self.b_setup.pack(side="left")
        self._lab(row, "  CH2").pack(side="left")
        ttk.Combobox(
            row,
            textvariable=self.ch2,
            width=5,
            values=[f"{v:g}" for v in sc.VDIV_STEPS],
        ).pack(side="left", padx=3)
        self._lab(row, "V/div").pack(side="left")

    def _build_scan(self, side):
        f = self._card(side, "2  Scan")
        f.columnconfigure(1, weight=1)
        self._lab(f, "Session").grid(row=0, column=0, sticky="w", pady=2)
        ttk.Entry(f, textvariable=self.session).grid(
            row=0, column=1, sticky="ew", pady=2
        )
        self._lab(f, "Label").grid(row=1, column=0, sticky="w", pady=2)
        self.cb_label = ttk.Combobox(
            f, textvariable=self.label, values=["baseline", "water", "peg_centre"]
        )
        self.cb_label.grid(row=1, column=1, sticky="ew", pady=2)
        self.cb_label.bind("<<ComboboxSelected>>", lambda _e: self.draw_all())
        self.cb_label.bind("<FocusOut>", lambda _e: self.draw_all())
        self.cb_label.bind("<Return>", lambda _e: self.draw_all())
        self._lab(f, "Note").grid(row=2, column=0, sticky="w", pady=2)
        ttk.Entry(f, textvariable=self.note).grid(row=2, column=1, sticky="ew", pady=2)
        g = ttk.Frame(f, style="Card.TFrame")
        g.grid(row=3, column=0, columnspan=2, sticky="ew", pady=2)
        self._lab(g, "Chain gain").pack(side="left")
        ttk.Entry(g, textvariable=self.gain, width=7).pack(side="left", padx=(13, 12))
        self._lab(g, "Shots per reading").pack(side="left")
        ttk.Combobox(
            g,
            textvariable=self.shots,
            values=["1", "2", "4", "8"],
            width=3,
            state="readonly",
        ).pack(side="left", padx=3)
        ttk.Checkbutton(
            f,
            text="100 ohm test ring (expect 40 equal readings)",
            variable=self.ring,
            command=self.draw_all,
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.sim_frame = ttk.Frame(f, style="Card.TFrame")
        self.sim_frame.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.sim_frame.columnconfigure(1, weight=1)
        self._lab(self.sim_frame, "Simulated tank").grid(row=0, column=0, sticky="w")
        ttk.Combobox(
            self.sim_frame,
            textvariable=self.obj,
            values=list(sc.OBJECTS),
            state="readonly",
            width=30,
        ).grid(row=1, column=0, columnspan=2, sticky="ew", pady=2)
        self._lab(self.sim_frame, "Noise per reading (%)").grid(
            row=2, column=0, sticky="w"
        )
        ttk.Entry(self.sim_frame, textvariable=self.noise, width=6).grid(
            row=2, column=1, sticky="w", padx=4
        )
        row = ttk.Frame(f, style="Card.TFrame")
        row.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.b_scan = ttk.Button(
            row, text="Scan once", style="Accent.TButton", command=lambda: self.scan(1)
        )
        self.b_scan.pack(side="left")
        self.b_rep = ttk.Button(
            row,
            text="Repeat",
            command=lambda: self.scan(self._int(self.nrep, 5, 1, 100)),
        )
        self.b_rep.pack(side="left", padx=(6, 3))
        ttk.Spinbox(row, from_=2, to=100, textvariable=self.nrep, width=4).pack(
            side="left"
        )
        self._lab(row, "x").pack(side="left", padx=(3, 0))
        self.b_stop = ttk.Button(
            row, text="Stop", style="Stop.TButton", command=self.request_stop
        )
        self.b_stop.pack(side="right")

    def _build_image(self, side):
        f = self._card(side, "3  Image and files")
        row = ttk.Frame(f, style="Card.TFrame")
        row.pack(fill="x")
        self.b_base = ttk.Button(
            row,
            text="Use this set as baseline",
            style="Accent.TButton",
            command=self.use_baseline,
        )
        self.b_base.pack(side="left")
        ttk.Button(row, text="Forget set", command=self.clear_set).pack(
            side="left", padx=6
        )
        self.base_lbl = self._lab(f, "Baseline: none yet", "Muted.TLabel")
        self.base_lbl.pack(anchor="w", pady=(4, 6))
        row = ttk.Frame(f, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Button(row, text="Open session ...", command=self.open_session).pack(
            side="left"
        )
        ttk.Button(row, text="Add frames ...", command=self.load_frames).pack(
            side="left", padx=6
        )
        row = ttk.Frame(f, style="Card.TFrame")
        row.pack(fill="x", pady=(6, 0))
        ttk.Button(row, text="Save picture", command=self.save_picture).pack(
            side="left"
        )
        ttk.Button(row, text="Open data folder", command=self.open_folder).pack(
            side="left", padx=6
        )

    def _build_live(self):
        tab = ttk.Frame(self.nb, style="Card.TFrame", padding=8)
        self.nb.add(tab, text="Live")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(2, weight=1)
        tk.Label(
            tab,
            textvariable=self.hint,
            bg=HINT_BG,
            fg=ACCENT_D,
            font=FB,
            anchor="w",
            padx=12,
            pady=7,
            justify="left",
        ).grid(row=0, column=0, sticky="ew")
        pr = ttk.Frame(tab, style="Card.TFrame")
        pr.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        pr.columnconfigure(0, weight=1)
        self.pbar = ttk.Progressbar(
            pr, style="Accent.Horizontal.TProgressbar", mode="determinate"
        )
        self.pbar.grid(row=0, column=0, sticky="ew")
        self._lab(pr, "", "Muted.TLabel", textvariable=self.prog_text, width=44).grid(
            row=0, column=1, padx=(10, 0)
        )
        self.fig = Figure(figsize=(9.6, 5.8), dpi=self.root.fig_dpi, facecolor=CARD)  # pyright: ignore
        gs = self.fig.add_gridspec(
            2,
            2,
            width_ratios=[1.0, 1.15],
            height_ratios=[1.2, 1.0],
            left=0.03,
            right=0.98,
            top=0.94,
            bottom=0.09,
            wspace=0.2,
            hspace=0.45,
        )
        lg = gs[:, 0].subgridspec(3, 1, height_ratios=[1.0, 0.035, 0.17], hspace=0.2)
        self.ax_img = self.fig.add_subplot(lg[0])
        self.ax_cb = self.fig.add_subplot(lg[1])
        self.ax_txt = self.fig.add_subplot(lg[2])
        self.ax_read = self.fig.add_subplot(gs[0, 1])
        self.ax_hist = self.fig.add_subplot(gs[1, 1])
        self.canvas = FigureCanvasTkAgg(self.fig, master=tab)
        self.canvas.mpl_connect("draw_event", self._on_draw)
        self.canvas.get_tk_widget().grid(row=2, column=0, sticky="nsew", pady=(4, 0))
        self.live_checks = ttk.Frame(tab, style="Card.TFrame")
        self.live_checks.grid(row=3, column=0, sticky="ew", pady=(4, 0))
        self._lab(
            self.live_checks, "Checks of the last frame appear here.", "Muted.TLabel"
        ).grid(row=0, column=0)

    def _build_setup(self):
        tab = ttk.Frame(self.nb, style="Card.TFrame", padding=14)
        self.nb.add(tab, text="Setup check")
        tab.columnconfigure(2, weight=1)
        top = ttk.Frame(tab, style="Card.TFrame")
        top.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 10))
        self._lab(
            top,
            "Run these after building or moving anything, and at the start of each session. Fix every FAIL before "
            "taking data: the scans are only as good as the worst line here.",
            wraplength=760,
            justify="left",
        ).pack(side="left", anchor="w")
        self.b_runall = ttk.Button(
            top,
            text="Run all (1-6)",
            style="Accent.TButton",
            command=self.run_all_checks,
        )
        self.b_runall.pack(side="right")
        self.chk = {}
        for r, (key, name, desc) in enumerate(CHECK_STEPS, start=1):
            pill = tk.Label(tab, text="", fg="white", font=FSB, width=8, pady=2)
            pill.grid(row=2 * r - 1, column=0, sticky="nw", padx=(0, 10), pady=(8, 0))
            self._lab(tab, name, "Bold.TLabel").grid(
                row=2 * r - 1, column=1, sticky="nw", pady=(8, 0)
            )
            res = self._lab(tab, desc, "Card.TLabel", wraplength=640, justify="left")
            res.grid(row=2 * r - 1, column=2, sticky="nw", padx=(12, 6), pady=(8, 0))
            btn = ttk.Button(
                tab, text="Run", width=6, command=lambda k=key: self.run_check(k)
            )
            btn.grid(row=2 * r - 1, column=3, sticky="ne", pady=(5, 0))
            adv = tk.Label(
                tab,
                text="",
                bg=CARD,
                fg=BAD,
                font=FS,
                wraplength=640,
                justify="left",
                anchor="w",
            )
            adv.grid(row=2 * r, column=2, sticky="nw", padx=(12, 6))
            self.chk[key] = {
                "pill": pill,
                "res": res,
                "adv": adv,
                "btn": btn,
                "desc": desc,
            }
            self._set_check(key, "todo")
        ttk.Separator(tab).grid(
            row=2 * len(CHECK_STEPS) + 1, column=0, columnspan=4, sticky="ew", pady=12
        )
        self._lab(
            tab,
            "Each check is also written to session_log.txt in the session folder. From a terminal: "
            "python check_setup.py --hardware does steps 1-6 without the window.",
            "Muted.TLabel",
            wraplength=900,
            justify="left",
        ).grid(row=2 * len(CHECK_STEPS) + 2, column=0, columnspan=4, sticky="w")

    def _build_log(self):
        tab = ttk.Frame(self.nb, style="Card.TFrame", padding=6)
        self.nb.add(tab, text="Log")
        self.logbox = ScrolledText(
            tab,
            font=(MONO, SIZE - 1),
            wrap="word",
            bg="white",
            fg=FG,
            relief="flat",
            borderwidth=0,
        )
        self.logbox.pack(fill="both", expand=True)
        self.logbox.tag_configure("bad", foreground=BAD)
        self.logbox.tag_configure("warn", foreground=WARN)

    def _mode_changed(self):
        m = self.mode.get()
        for parent in (self.hw_frame, self.hw_frame.winfo_children()[1]):
            for w in parent.winfo_children():
                self._set_state(w, m == "hw")
        for w in self.sim_frame.winfo_children():
            self._set_state(w, m == "sim")
        self.ring.set(m == "ring" or (self.ring.get() and m == "hw"))
        self.update_hint()

    def _set_state(self, w, on):
        try:
            readonly = {
                str(self.obj),
                str(self.shots),
            }  # comboboxes that offer a list only
            if isinstance(w, ttk.Combobox) and str(w.cget("textvariable")) in readonly:
                w.configure(state="readonly" if on else "disabled")
            elif isinstance(w, (ttk.Entry, ttk.Button, ttk.Radiobutton, ttk.Combobox)):
                w.configure(state="normal" if on else "disabled")
        except tk.TclError:
            pass

    # ------------------------------------------------------------ helpers
    def log(self, msg, tag=None):
        if self.echo:
            print(msg, flush=True)
        self.logbox.insert("end", f"{datetime.now():%H:%M:%S}  {msg}\n", tag or ())
        self.logbox.see("end")
        self.status.set(msg.splitlines()[0][:160])
        if self.backend is not None:
            sc.append_session_log(self.folder(), msg)

    def _error_file(self, text):
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with open(self.data_dir / "error_log.txt", "a", encoding="utf-8") as fh:
                fh.write(f"--- {datetime.now():%Y-%m-%d %H:%M:%S}\n{text}\n")
        except OSError:
            pass

    def _tk_error(self, exc, val, tb):
        text = "".join(traceback.format_exception(exc, val, tb))
        self._error_file(text)
        self.log(f"PROBLEM in the window: {val}", "bad")
        messagebox.showerror(
            "EIT scan",
            f"Something went wrong in the window:\n{val}\n\nDetails: {self.data_dir / 'error_log.txt'}",
        )

    def ask(self, title, text):
        return True if self.assume_yes else messagebox.askyesno(title, text)

    @staticmethod
    def _int(var, default, lo, hi):
        try:
            return min(hi, max(lo, int(float(var.get()))))
        except ValueError:
            return default

    @staticmethod
    def _float(var, name, lo, hi):
        try:
            x = float(var.get())
        except ValueError:
            raise sc.ScanError(f"'{var.get()}' is not a number ({name}).") from None
        if not lo <= x <= hi:
            raise sc.ScanError(
                f"{name} should be between {lo:g} and {hi:g}, not {x:g}."
            )
        return x

    def busy(self):
        return self.worker is not None and self.worker.is_alive()

    def run_bg(self, fn):
        """Run fn in a worker thread; errors come back as message boxes."""

        def wrap():
            try:
                fn()
            except (sc.ScanError, SystemExit) as e:  # problems the user can fix
                self.q.put(("error", str(e), None))
            except Exception as e:
                self.q.put(
                    ("error", f"{type(e).__name__}: {e}", traceback.format_exc())
                )
            finally:
                self.q.put(("idle",))

        self.worker = threading.Thread(target=wrap, daemon=True)
        self.worker.start()
        self._buttons()

    def _buttons(self):
        busy, conn = self.busy(), self.backend is not None
        ready = self.imager is not None

        def st(on):
            return "normal" if on else "disabled"

        self.b_connect.configure(state=st(not busy and not conn))
        self.b_disconnect.configure(state=st(not busy and conn))
        self.b_setup.configure(state=st(not busy and conn))
        for b in (self.b_scan, self.b_rep):
            b.configure(state=st(not busy and conn and ready))
        self.b_stop.configure(state=st(busy and conn))
        self.b_runall.configure(state=st(not busy))
        for k, w in self.chk.items():
            w["btn"].configure(state=st(not busy and (conn or k in ("env", "tank"))))
        for b in self.mode_btns:
            b.configure(state=st(not conn and not busy))

    def folder(self):
        return sc.session_folder(
            self.session.get(),
            bool(self.backend and self.backend.simulated),
            self.data_dir,
        )

    def request_stop(self):
        self.stop.set()
        self.log("Stopping after this reading ...")

    # ------------------------------------------------------------ connect
    def find_ports(self):
        ports = sc.find_arduino_ports()
        self.cb_port.configure(values=ports)
        if ports:
            self.port.set(ports[0])
            self.ard.set("local")
            self.log(f"Arduino ports here: {', '.join(ports)}")
        else:
            self.log(
                "No Arduino on this computer. Use the relay if it's on the other one.",
                "warn",
            )

    def connect(self):
        m = self.mode.get()
        port = self.port.get().strip() if self.ard.get() == "local" else None
        relay = self.relay.get().strip() if self.ard.get() == "relay" else None
        if m == "hw" and self.ard.get() == "relay" and not relay:
            messagebox.showerror(
                "EIT scan",
                "Type the relay address that mux_relay.py printed on the Arduino's computer, e.g. 10.0.0.5:5050.\n"
                "Or pick 'Arduino here' if the Arduino is plugged into this computer.",
            )
            return
        try:
            noise = self._float(self.noise, "Noise per reading", 0, 20)
        except sc.ScanError as e:
            messagebox.showerror("EIT scan", str(e))
            return
        self.save_settings()
        self.log(f"Connecting: {MODES[m]} ...")
        resource = self.resource.get().strip()

        def work():
            if m == "sim":
                b = sc.SimTankBackend(noise_pct=noise)
            elif m == "ring":
                b = sc.HardwareBackend(fake=True)
                b.setup_scope(1.0)
            else:
                b = sc.HardwareBackend(port=port, relay=relay, resource=resource)
            try:
                probs = b.problems()
            except sc.ScanError as e:
                probs = [str(e)]
            self.q.put(("connected", b, probs))

        self.run_bg(work)

    def disconnect(self):
        if self.backend is not None:
            self.log("Disconnected.")
            self.backend.close()
        self.backend = None
        self.badge.configure(text="NOT CONNECTED", bg=GREY)
        self._buttons()
        self.update_hint()

    def setup_scope(self):
        try:
            v = self._float(self.ch2, "CH2 V/div", 0.002, 10)
        except sc.ScanError as e:
            messagebox.showerror("EIT scan", str(e))
            return
        b = self.backend
        assert b is not None

        def work():
            s = b.setup_scope(v)
            self.q.put(
                ("log", "Scope set: " + "; ".join(f"{k} {val}" for k, val in s.items()))
            )

        self.run_bg(work)

    # ------------------------------------------------------------ scanning
    def _clean_label(self):
        raw = self.label.get().strip() or "frame"
        safe = sc.safe_label(raw)
        if safe != raw:
            self.label.set(safe)
            self.log(
                f"Label '{raw}' saved as '{safe}' (letters, numbers, - and _ only)."
            )
        return safe

    def scan(self, n):
        b = self.backend
        if b is None or self.busy():
            return
        label = self._clean_label()
        try:
            gain = self._float(self.gain, "Chain gain", 1, 1e5)
            b.shots = self._int(self.shots, 1, 1, 16)
            if isinstance(b, sc.SimTankBackend):
                b.object = self.obj.get()
                b.noise_pct = self._float(self.noise, "Noise per reading", 0, 20)
        except sc.ScanError as e:
            messagebox.showerror("EIT scan", str(e))
            return
        folder, note, ring = self.folder(), self.note.get().strip(), self.ring.get()
        mb = sc.free_space_mb(folder)
        if mb < 20:
            messagebox.showerror(
                "EIT scan",
                f"Only {mb:.0f} MB free on the disk. Free some space before scanning.",
            )
            return
        if mb < 300 and not self.warned_disk:
            self.warned_disk = True
            self.log(
                f"Disk nearly full: {mb:.0f} MB free. A real frame takes about 1 MB.",
                "warn",
            )
        if isinstance(b, sc.SimTankBackend):
            note = (
                note + "; " if note else ""
            ) + f"simulated: {b.object}, noise {b.noise_pct:g} %"
        if label == self.baseline and len(self.sets.get(label, [])) >= 3:
            self.log(
                "Adding to the baseline set. Scanning it again at the end is a good drift check."
            )
        self.stop.clear()
        self.save_settings()
        self._prog_start(n * sc.N_READ, f"'{label}'")
        self.nb.select(0)

        def on_reading(k, _els, r):
            self.q.put(
                (
                    "reading",
                    label,
                    k,
                    r["v"] / r["i"],
                    r.get("clipped", False),
                    r.get("events", []),
                )
            )

        def work():
            for j in range(n):
                if self.stop.is_set():
                    break
                self.q.put(("frame_start", label, j, n))
                f = sc.run_frame(
                    b, label, gain, folder, note, ring, self.stop, on_reading
                )
                if f is None:
                    self.q.put(("log", "Stopped. The unfinished frame was not saved."))
                    break
                self.q.put(("frame", f))

        self.run_bg(work)

    def _prog_start(self, total, what):
        self.prog = {"done": 0, "total": total, "t0": time.time(), "what": what}
        self.pbar.configure(maximum=max(total, 1), value=0)
        self.prog_text.set(f"{what}: starting ...")

    def _prog_step(self, frame_txt=""):
        p = self.prog
        p["done"] += 1
        self.pbar.configure(value=p["done"])
        el = time.time() - p["t0"]
        left = el / p["done"] * (p["total"] - p["done"])
        eta = f"{left:.0f} s left" if left < 120 else f"{left / 60:.0f} min left"
        self.prog_text.set(f"{p['what']} {frame_txt}  ·  {eta}")

    # ------------------------------------------------------------ sets and files
    def use_baseline(self):
        label = self._clean_label()
        if not self.sets.get(label):
            messagebox.showinfo(
                "EIT scan",
                f"No frames labelled '{label}' yet. Scan the baseline first.",
            )
            return
        self.baseline = label
        n = len(self.sets[label])
        self._base_text()
        self.log(
            f"Baseline is now '{label}' ({n} frames). Change the tank, give it a new label, then scan."
        )
        if n < 3:
            self.log(
                "Tip: 3-5 baseline frames give the noise level; 'signal / noise' needs at least 2.",
                "warn",
            )
        self.label.set("water" if "water" not in self.sets else "object")
        self.draw_all()

    def _base_text(self):
        if self.baseline is None:
            self.base_lbl.configure(text="Baseline: none yet")
        else:
            n = len(self.sets.get(self.baseline, []))
            self.base_lbl.configure(
                text=f"Baseline: '{self.baseline}' ({n} frame{'s' if n != 1 else ''})"
            )

    def clear_set(self):
        label = self.label.get().strip()
        if label in self.sets and self.ask(
            "EIT scan",
            f"Forget the {len(self.sets[label])} frames labelled '{label}' in this window? (The saved files stay.)",
        ):
            del self.sets[label]
            self.order = [f for f in self.order if f.label != label]
            if self.baseline == label:
                self.baseline = None
            self._base_text()
            self._labels_changed()
            self.draw_all()

    def _labels_changed(self):
        vals = list(
            dict.fromkeys(list(self.sets) + ["baseline", "water", "peg_centre"])
        )
        self.cb_label.configure(values=vals)

    def _add_frames(self, frames):
        have = {str(f.path) for f in self.order if f.path is not None}
        for f in frames:
            if f.path is not None and str(f.path) in have:
                continue  # already in the window: counting it twice would fake a smaller error
            self.sets.setdefault(f.label, []).append(f)
            self.order.append(f)
        self._labels_changed()
        self._base_text()

    def open_session(self):
        d = filedialog.askdirectory(
            title="A session folder (data/<session>)",
            initialdir=str(self.data_dir),
            mustexist=True,
        )
        if not d:
            return
        sets, probs = sc.load_session(d)
        for p in probs:
            self.log("Skipped " + p, "warn")
        if not sets:
            messagebox.showinfo("EIT scan", "No full frames in that folder.")
            return
        self._add_frames([f for frs in sets.values() for f in frs])
        self.log(
            f"Opened {d}: " + ", ".join(f"'{k}' x {len(v)}" for k, v in sets.items())
        )
        if self.baseline is None and "baseline" in sets:
            self.baseline = "baseline"
            self._base_text()
        others = [k for k in sets if k != self.baseline]
        if others:
            self.label.set(others[0])
        self.draw_all()

    def load_frames(self):
        paths = filedialog.askopenfilenames(
            title="Frames to add to the label under '2 Scan'",
            initialdir=str(self.data_dir),
            filetypes=[("EIT frames", "*.csv")],
        )
        if not paths:
            return
        label = self._clean_label()
        frames = []
        for p in paths:
            if Path(p).name == "log.csv":
                continue
            try:
                frames.append(sc.load_frame(p, label))
            except sc.ScanError as e:
                self.log("Skipped " + str(e), "warn")
        self._add_frames(frames)
        self.log(f"Added {len(frames)} frames as '{label}'.")
        self.draw_all()

    def save_picture(self):
        folder = self.folder() if self.backend else self.data_dir
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"picture_{datetime.now():%Y%m%d_%H%M%S}.png"
            self._savefig(path, dpi=150, facecolor="white")
            self.log(f"Saved {path}")
        except OSError as e:
            messagebox.showerror("EIT scan", f"Could not save the picture: {e}")

    def open_folder(self):
        p = self.folder() if self.backend else self.data_dir
        while not p.exists() and p != p.parent:
            p = p.parent
        try:
            if sys.platform == "win32":
                os.startfile(p)  # pyright: ignore[reportAttributeAccessIssue]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(p)])
            else:
                subprocess.Popen(["xdg-open", str(p)])
        except Exception as e:
            messagebox.showerror("EIT scan", f"Could not open {p}: {e}")

    def on_close(self):
        if self.busy() and not self.ask(
            "EIT scan", "Something is still running. Stop it and close?"
        ):
            return
        self.stop.set()
        if self.worker is not None:
            self.worker.join(timeout=8)
        self.save_settings()
        if self.backend is not None:
            self.backend.close()
            sc.append_session_log(self.folder(), "Window closed.")
        self.root.destroy()

    # ------------------------------------------------------------ setup checks
    def _set_check(self, key, status, text=None, advice=""):
        w = self.chk[key]
        t, col = PILL[status]
        w["pill"].configure(text=t, bg=col)
        w["res"].configure(text=text if text is not None else w["desc"])
        w["adv"].configure(text=advice, fg=BAD if status == "fail" else WARN)
        if status in ("pass", "warn", "fail"):
            self.checks_run.add(key)

    def _post_check(self, key, c):
        self.q.put(("check", key, c))

    def _need_backend(self):
        if self.backend is None:
            messagebox.showinfo("EIT scan", "Connect first (card 1 on the left).")
            return None
        return self.backend

    def _params(self):
        """Read the entry boxes here, in the window's thread; worker threads must not touch tk variables."""
        try:
            return {
                "gain": self._float(self.gain, "Chain gain", 1, 1e5),
                "shots": self._int(self.shots, 1, 1, 16),
                "ch2": self._float(self.ch2, "CH2 V/div", 0.002, 10),
            }
        except sc.ScanError as e:
            messagebox.showerror("EIT scan", str(e))
            return None

    def _bench(self, b, p):
        sc.ea.GAIN = p["gain"]
        b.shots = p["shots"]
        rs = sc.bench_readings(b, n=10, stop=self.stop)
        for e in sorted({e for r in rs for e in r.get("events", [])}):
            self.q.put(("log", "note: " + e))
        for key, c in zip(
            BENCH, (sc.check_drive(rs), sc.check_tp4(rs), sc.check_noise(rs))
        ):
            self._post_check(key, c)

    def _env(self):
        res = sc.environment_report(self.data_dir)
        for c in res:
            self.q.put(("log", f"  [{c.status}] {c.name}: {c.text}"))
        worst = (
            "fail"
            if any(c.status == "fail" for c in res)
            else "warn"
            if any(c.status == "warn" for c in res)
            else "pass"
        )
        bad = [c for c in res if c.status != "pass"]
        text = (
            "All software present."
            if not bad
            else "; ".join(f"{c.name}: {c.text}" for c in bad)
        )
        advice = " ".join(c.advice for c in bad if c.advice)
        self._post_check("env", sc.Check("Computer and software", worst, text, advice))

    def run_check(self, key):
        if self.busy():
            return
        if key == "env":
            self._set_check("env", "run")
            self.run_bg(self._env)
            return
        if key == "tank":
            lab = self.label.get().strip()
            frames = self.sets.get(lab, [])
            if len(frames) < 2:
                self._set_check(
                    "tank",
                    "skip",
                    f"'{lab}' has {len(frames)} frame(s): scan it 3 times first.",
                )
                return
            c = sc.check_tank(frames)
            self._set_check("tank", c.status, f"'{lab}': {c.text}", c.advice)
            self.log(f"Check {c.name}: {c.status.upper()}, '{lab}': {c.text}")
            return
        b = self._need_backend()
        if b is None:
            return
        if key == "ring":
            if not self.ask(
                "Test ring",
                "Is the 100 ohm test ring connected to the eight electrode leads, in place of the tank?\n\n"
                "This takes one frame labelled 'ring_check' and saves it in the session folder.",
            ):
                return
            try:
                gain = self._float(self.gain, "Chain gain", 1, 1e5)
                b.shots = self._int(self.shots, 1, 1, 16)
            except sc.ScanError as e:
                messagebox.showerror("EIT scan", str(e))
                return
            self._set_check("ring", "run")
            self._prog_start(sc.N_READ, "test ring")
            self.stop.clear()
            folder = self.folder()

            def work():
                f = sc.run_frame(
                    b,
                    "ring_check",
                    gain,
                    folder,
                    "setup check",
                    True,
                    self.stop,
                    lambda k, _e, r: self.q.put(
                        (
                            "reading",
                            "ring_check",
                            k,
                            r["v"] / r["i"],
                            r["clipped"],
                            r["events"],
                        )
                    ),
                )
                if f is None:
                    self.q.put(
                        (
                            "check",
                            "ring",
                            sc.Check("Test ring frame", "skip", "stopped"),
                        )
                    )
                    return
                self.q.put(("frame", f))
                c = sc.check_ring(f)
                self._post_check("ring", c)
                if c.status == "pass":
                    self.q.put(("ring_gain", c.value, gain))

            self.run_bg(work)
            return
        p = self._params()
        if p is None:
            return
        for k in BENCH if key in BENCH else (key,):
            self._set_check(k, "run")
        self.stop.clear()
        if key == "mux":
            self.run_bg(lambda: self._post_check("mux", sc.check_mux(b)))
        elif key == "scope":
            self.run_bg(lambda: self._scope_check(b, p))
        else:
            self.run_bg(lambda: self._bench(b, p))

    def _scope_check(self, b, p):
        c = sc.check_scope(b)
        if c.status != "pass" and not isinstance(b, sc.SimTankBackend):
            b.setup_scope(p["ch2"])
            c2 = sc.check_scope(b)
            c2.text += "  (set up by the check)"
            c = c2
        self._post_check("scope", c)

    def run_all_checks(self):
        if self.busy():
            return
        b = self.backend
        p = self._params() if b else {}
        if p is None:
            return
        self.stop.clear()
        keys = ["env"] + (["mux", "scope", *BENCH] if b else [])
        for k in keys:
            self._set_check(k, "run")
        if b is None:
            self.log(
                "Not connected: checking this computer only. Connect, then 'Run all' again for steps 2-6.",
                "warn",
            )

        def work():
            self._env()
            if b is None:
                return
            self._post_check("mux", sc.check_mux(b))
            self._scope_check(b, p)
            self._bench(b, p)

        self.run_bg(work)

    # ------------------------------------------------------------ events from the worker
    def poll(self):
        try:
            for _ in range(200):
                try:
                    ev = self.q.get_nowait()
                except queue.Empty:
                    break
                try:
                    self.handle(ev)
                except Exception as e:
                    self._error_file(traceback.format_exc())
                    self.log(
                        f"PROBLEM showing '{ev[0]}': {type(e).__name__}: {e}", "bad"
                    )
            if (
                self.steps
                and not self.busy()
                and self.imager is not None
                and self.q.empty()
            ):
                self.steps.pop(0)()
        finally:
            self.root.after(50, self.poll)

    def handle(self, ev):
        kind = ev[0]
        if kind == "imager":
            self.imager = ev[1]
            self.log("Image model ready.")
            self.draw_all()
        elif kind == "connected":
            self.backend = b = ev[1]
            sim = b.simulated
            self.badge.configure(
                text="PRACTICE  ·  simulated data" if sim else "REAL HARDWARE",
                bg=WARN if sim else GOOD,
            )
            self.checks_run.clear()
            for k, *_ in CHECK_STEPS:
                self._set_check(k, "todo")
            self.log(f"Connected: {b.name}\n{b.describe()}")
            self.log(f"Frames go in {self.folder()}")
            for p in ev[2]:
                self.log("WARNING: " + p, "warn")
        elif kind == "frame_start":
            _, label, j, n = ev
            self.partial, self.partial_label = {}, label
            self.frame_txt = f"frame {j + 1} of {n}"
            self.log(f"Frame {j + 1} of {n}, label '{label}' ...")
            self.draw_readings()
        elif kind == "reading":
            _, label, k, z, clipped, events = ev
            if self.partial_label != label:
                self.partial, self.partial_label = {}, label
            self.partial[k] = z
            for e in events:
                self.log("note: " + e, "warn")
            if clipped:
                self.log(
                    f"Reading {k + 1} is off the scope screen even at the largest range.",
                    "bad",
                )
            self._prog_step(
                f"{getattr(self, 'frame_txt', '')}, reading {k + 1} of {sc.N_READ}"
            )
            if (k + 1) % 5 == 0:  # end of a drive pair: new image, one full render
                self.update_now(redraw=False)
                self._ylim_read(grow_only=True)
                self.draw_image()
                self.canvas.draw_idle()
            else:
                self.update_now()  # only the new point
        elif kind == "frame":
            f = ev[1]
            self._add_frames([f])
            self.partial = {}
            st = sc.set_stats(self.sets[f.label])
            msg = (
                f"Saved {f.path.name} ({f.seconds:.0f} s); {st['n']} in set '{f.label}'"
            )
            if st["n"] > 1:
                msg += f", frame-to-frame spread {st['median_spread_pct']:.2f} %"
            self.log(msg)
            self.draw_all()
            self.show_checks(f)
        elif kind == "check":
            _, key, c = ev
            self._set_check(key, c.status, c.text, c.advice)
            self.log(
                f"Check {c.name}: {c.status.upper()}, {c.text}"
                + (f"  -> {c.advice}" if c.advice and c.status != "pass" else ""),
                {"fail": "bad", "warn": "warn"}.get(c.status),
            )
        elif kind == "ring_gain":
            _, real, set_gain = ev
            if real and abs(real / set_gain - 1) > 0.02:
                if self.ask(
                    "Test ring",
                    f"The ring says the real chain gain is {real:.1f}, not {set_gain:g}.\n\n"
                    f"Use {real:.1f} from now on? (Every V/I is divided by this number.)",
                ):
                    self.gain.set(f"{real:.1f}")
                    self.log(f"Chain gain set to {real:.1f} from the test ring.")
        elif kind == "log":
            self.log(ev[1])
        elif kind == "error":
            _, text, tb = ev
            self.log("PROBLEM: " + text, "bad")
            if tb:
                self._error_file(tb)
            for k, w in self.chk.items():
                if w["pill"].cget("text") == PILL["run"][0]:
                    self._set_check(k, "fail", text.splitlines()[0][:200])
            messagebox.showerror(
                "EIT scan",
                text[-1500:]
                + (f"\n\nDetails: {self.data_dir / 'error_log.txt'}" if tb else ""),
            )
        elif kind == "idle":
            if self.prog["total"] and self.prog["done"] >= self.prog["total"]:
                self.prog_text.set(
                    f"{self.prog['what']}: done in {time.time() - self.prog['t0']:.0f} s"
                )
            elif self.prog["total"]:
                self.prog_text.set(f"{self.prog['what']}: stopped")
            self.prog["total"] = 0
            self.status.set("Ready.")
            if self.worker is not None:
                self.worker.join(
                    timeout=2
                )  # "idle" is its last act; let it finish so busy() is False
            if self.partial:
                self.partial = {}
                self.draw_all()
        self._buttons()
        self.update_hint()

    # ------------------------------------------------------------ what to do next
    def update_hint(self):
        self.hint.set("  " + self._next_step())

    def _next_step(self):
        label = self.label.get().strip()
        if self.imager is None:
            return "Getting the image model ready ..."
        if self.backend is None:
            return "Pick Practice or Real hardware in card 1, then press Connect."
        if self.busy() and self.prog["total"]:
            return (
                f"Scanning {self.prog['what']} ... keep the tank and the leads still."
            )
        if self.busy():
            return "Working ..."
        if (
            not self.backend.simulated
            and not {"mux", "scope", *BENCH} <= self.checks_run
        ):
            return "New session on real hardware: open 'Setup check' and press 'Run all' before taking data."
        if self.last_fail:
            return "The last frame failed a check (red, under the plots). Fix that before taking more data."
        if self.baseline is None:
            n = len(self.sets.get(label, []))
            if n == 0:
                return f"Scan the tank as it is: label 'baseline', then Repeat ({self.nrep.get()} frames)."
            if n < 3:
                return f"'{label}' has {n} frame(s). Repeat until there are 3-5, then 'Use this set as baseline'."
            return f"'{label}' has {n} frames. Press 'Use this set as baseline'."
        if label == self.baseline:
            return "Change the tank (water in the well, a peg), type a new label, and scan."
        n = len(self.sets.get(label, []))
        if n == 0:
            return f"Change the tank, then scan '{label}' (Repeat 3-5 times)."
        if n < 2 or self.last_snr is None or not np.isfinite(self.last_snr):
            return f"Scan '{label}' again: signal / noise needs 2 or more frames in each set."
        if self.last_snr >= sc.CHECKS["snr_image"]:
            return (
                f"signal / noise {self.last_snr:.0f}: the image is real. Scan the baseline again at the end "
                "to check for drift."
            )
        return f"signal / noise {self.last_snr:.1f}: still noise. Add frames, make the change bigger, or rerun the setup check."

    # ------------------------------------------------------------ drawing
    def draw_all(self):
        self.draw_image()
        self.draw_readings()
        self.draw_history()
        self.canvas.draw_idle()
        self.update_hint()

    def _disc(self, ax):
        ax.add_patch(Circle((0, 0), TANK_R_MM, fill=False, color="#444", lw=0.9))
        ax.add_patch(
            Circle((0, 0), WELL_R_MM, fill=False, ls="--", lw=0.6, color="#888")
        )
        ang = (
            self.imager.el_ang
            if self.imager is not None
            else np.pi / 2 - np.arange(8) * np.pi / 4
        )
        for k, a in enumerate(ang):
            ax.plot(
                TANK_R_MM * np.cos(a), TANK_R_MM * np.sin(a), "s", ms=5, color="#222"
            )
            ax.text(
                58 * np.cos(a),
                58 * np.sin(a),
                f"E{k + 1}",
                ha="center",
                va="center",
                fontsize=9,
            )
        ax.set_aspect("equal")
        ax.set(xlim=(-64, 64), ylim=(-64, 64))
        ax.axis("off")

    def _txt(self, text, color=FG):
        self.ax_txt.clear()
        self.ax_txt.axis("off")
        self.ax_txt.text(
            0.5,
            0.5,
            text,
            ha="center",
            va="center",
            fontsize=10,
            color=color,
            transform=self.ax_txt.transAxes,
            wrap=True,
        )

    def draw_image(self):
        ax = self.ax_img
        im = self.imager
        label = self.partial_label if self.partial else self.label.get().strip()
        self.last_snr = None
        if (
            self._img_live is not None
            and self.partial
            and label != self.baseline
            and self.sets.get(self.baseline)
        ):
            self._recolor_live_image(label)
            return
        self._img_live = None
        ax.clear()
        self.ax_cb.clear()
        self.ax_cb.axis("off")
        self._disc(ax)
        if im is None:
            ax.set_title("Image", fontsize=11, fontweight="bold")
            self._txt("Getting the image model ready ...")
            return
        if self.baseline is None or not self.sets.get(self.baseline):
            ax.set_title("Image", fontsize=11, fontweight="bold")
            self._txt("The image appears once a baseline set is chosen.", MUTED)
            return
        base = sc.set_stats(self.sets[self.baseline])
        frames = self.sets.get(label, []) if label != self.baseline else []
        if self.partial and label != self.baseline:
            y, img, title = self._live_image_data(im, label)
            snr, n_obj = None, 1
        elif frames:
            st = sc.set_stats(frames)
            y = sc.difference(base["mean"], st["mean"])
            img = im.image(y)
            title = f"'{label}' ({st['n']} frames) vs baseline '{self.baseline}' ({base['n']})"
            snr, n_obj = (
                sc.image_snr(y, base, st["n"], st["median_spread_pct"]),
                st["n"],
            )
            self.last_snr = snr
        else:
            ax.set_title(f"Baseline: '{self.baseline}'", fontsize=11, fontweight="bold")
            self._txt("Change the tank, give it a new label, and scan.", MUTED)
            return
        lim = float(np.percentile(np.abs(img), 99.5)) or 1.0
        p = 1e3 * im.mesh["p"]
        tpc = ax.tripcolor(
            mtri.Triangulation(p[:, 0], p[:, 1], im.mesh["t"]),
            facecolors=img,
            cmap=sc.es.DIV,
            norm=TwoSlopeNorm(0, -lim, lim),
        )
        self._disc(ax)
        ax.set_title(title, fontsize=10, fontweight="bold")
        self.ax_cb.axis("on")
        cb = self.fig.colorbar(tpc, cax=self.ax_cb, orientation="horizontal")
        cb.set_label(
            "conductivity change (arb. units): red = more conductive, blue = less",
            fontsize=8,
        )
        cb.ax.tick_params(labelsize=7)
        cb.outline.set_edgecolor("#8a94a6")  # pyright: ignore
        big = 100 * float(np.abs(y).max())
        if snr is None:
            self._txt(f"largest change so far {big:.1f} %", MUTED)
            self._img_live = (tpc, cb)  # the rest of this frame is recoloured in place
        elif not np.isfinite(snr):
            self._txt(
                f"largest change {big:.1f} %. Repeat both sets (2 or more frames each) to measure the noise.",
                MUTED,
            )
        else:
            good = snr >= sc.CHECKS["snr_image"]
            (ex, ey), sgn = sc.es.localize(im.mesh, img)
            if good:
                ax.plot(1e3 * ex, 1e3 * ey, "+", ms=14, mew=2, color="#111")
                where = f"\nObject at x = {round(1e3 * ex) + 0} mm, y = {round(1e3 * ey) + 0} mm, {'less' if sgn < 0 else 'more'} conductive."
            else:
                where = "\nBelow 5 the image is mostly noise: more frames, or a bigger change."
            self._txt(
                f"largest change {big:.1f} %,  signal / noise = {snr:.0f}  ({n_obj} vs {base['n']} frames){where}",
                GOOD if good else BAD,
            )

    def _live_image_data(self, im, label):
        """(y, image, title) for the frame coming in, against the mean of the baseline set."""
        base = sc.set_stats(self.sets[self.baseline])
        idx = np.array(sorted(self.partial))
        y = sc.difference(base["mean"], np.array([self.partial[k] for k in idx]), idx)
        title = f"'{label}' vs baseline: frame coming in ({len(idx)} of {sc.N_READ} readings)"
        return y, im.image(y, idx), title

    def _recolor_live_image(self, label):
        """The frame coming in, on the image already on screen: new colours and colour range on the same
        mesh (clearing and rebuilding the image and its colour bar takes ~0.2 s)."""
        if self._img_live is None or self.imager is None:
            return
        tpc, _cb = self._img_live
        y, img, title = self._live_image_data(self.imager, label)
        lim = float(np.percentile(np.abs(img), 99.5)) or 1.0
        tpc.set_array(img)
        tpc.set_norm(TwoSlopeNorm(0, -lim, lim))  # the colour bar follows the new range
        self.ax_img.set_title(title, fontsize=10, fontweight="bold")
        self._txt(f"largest change so far {100 * float(np.abs(y).max()):.1f} %", MUTED)

    def _on_draw(self, _event=None):
        """After every full render: keep the readings panel without the 'this frame' points (they are
        animated, so a full render leaves them out), then put them on top."""
        if self._saving or not hasattr(self, "ln_now"):
            return
        self._bg_read = self.canvas.copy_from_bbox(self.ax_read.bbox)
        self.ax_read.draw_artist(
            self.ln_now
        )  # TkAgg shows the whole buffer right after this

    def _blit_now(self):
        """Redraw only the 'this frame' points (~6 ms, against ~0.4 s for the whole figure)."""
        if self._bg_read is None:
            self.canvas.draw_idle()
            return
        self.canvas.restore_region(self._bg_read)
        self.ax_read.draw_artist(self.ln_now)
        self.canvas.blit(self.ax_read.bbox)

    def _savefig(self, path, **kw):
        """savefig including the 'this frame' points, which ordinary renders leave out."""
        ln = getattr(self, "ln_now", None)
        self._saving = True
        if ln is not None:
            ln.set_animated(False)
        try:
            self.fig.savefig(path, **kw)
        finally:
            if ln is not None:
                ln.set_animated(True)
            self._saving = False
            self._bg_read = None
            self.canvas.draw_idle()

    def _norm_ref(self, label):
        frames = self.sets.get(label, [])
        if frames:
            return float(np.abs(sc.set_stats(frames)["mean"]).mean())
        if self.partial:
            return float(np.mean(np.abs(list(self.partial.values()))))
        return 1.0

    def draw_readings(self):
        ax = self.ax_read
        ax.clear()
        x = np.arange(1, sc.N_READ + 1)
        label = self.partial_label if self.partial else self.label.get().strip()
        ring = self.ring.get() or label == "ring_check"
        if self.imager is not None:
            ax.plot(
                x,
                self.imager.expected_pattern(ring),
                "o",
                mfc="none",
                color=C_EXP,
                ms=4,
                mew=0.8,
                label="test ring" if ring else "uniform tank (model)",
            )
        frames = self.sets.get(label, [])
        title = f"Readings: '{label}'"
        if frames:
            st = sc.set_stats(frames)
            ref = np.abs(st["mean"]).mean()
            yerr = np.abs(st["sem"]) / ref if st["n"] > 1 else None
            ax.errorbar(
                x,
                np.abs(st["mean"]) / ref,
                yerr=yerr,
                fmt="o",
                color=C_AVG,
                ms=3.5,
                lw=0.8,
                capsize=0,
                label=f"average of {st['n']}",
            )
            title += f", {st['n']} frame{'s' if st['n'] > 1 else ''}"
            if st["n"] > 1:
                title += f", spread {st['median_spread_pct']:.2f} %"
        self._bg_read = None  # panel rebuilt: the next show is a full render
        (self.ln_now,) = ax.plot(
            [], [], "o", color=C_NOW, ms=3.5, label="this frame", animated=True
        )  # animated: redrawn on its own after each reading (see _blit_now)
        for k in range(5, sc.N_READ, 5):
            ax.axvline(k + 0.5, color="0.8", ls="--", lw=0.5)
        ax.set(
            xlim=(0.5, sc.N_READ + 0.5),
            xlabel="Reading (5 per drive pair)",
            ylabel="Reading / mean",
        )
        ax.set_title(title, fontsize=10, fontweight="bold")
        ax.legend(loc="upper center", ncol=3, fontsize=7, frameon=False)
        self.update_now(redraw=False)
        self._ylim_read()

    def _ylim_read(self, grow_only=False):
        """y range of the readings panel: 30 % above the highest point (room for the legend). True if it
        changed. grow_only, during a frame: keep the range while every point fits, and grow it with extra
        room when one doesn't, so most readings are shown without a full render."""
        ax = self.ax_read
        ys = [np.asarray(ln.get_ydata(), float) for ln in ax.lines]
        top = max((float(np.nanmax(v)) for v in ys if v.size), default=1.5)
        want = 1.3 * max(top, 1.2)
        cur = ax.get_ylim()[1]
        if grow_only:
            if want <= cur:
                return False
            want *= 1.2  # room for the next few readings too
        if np.isclose(want, cur):
            return False
        ax.set_ylim(0, want)
        return True

    def update_now(self, redraw=True):
        """The 'this frame' points. redraw: show them now (blitted, unless the y range had to grow)."""
        if not hasattr(self, "ln_now"):
            return
        if self.partial:
            ks = sorted(self.partial)
            ref = self._norm_ref(self.partial_label)
            self.ln_now.set_data(
                np.array(ks) + 1, np.abs([self.partial[k] for k in ks]) / ref
            )
        else:
            self.ln_now.set_data([], [])
        if redraw:
            if self._ylim_read(grow_only=True):
                self._bg_read = None  # the panel's axis changed: full render
            self._blit_now()

    def draw_history(self):
        ax = self.ax_hist
        ax.clear()
        labels = list(dict.fromkeys(f.label for f in self.order))
        for j, lab in enumerate(labels):
            xs = [n + 1 for n, f in enumerate(self.order) if f.label == lab]
            ys = [float(np.abs(f.z).mean()) for f in self.order if f.label == lab]
            ax.plot(
                xs, ys, "o", color=LABEL_COLORS[j % len(LABEL_COLORS)], ms=4, label=lab
            )
        ax.set(xlabel="Frame (in the order taken)", ylabel="Mean |V/I| (ohm)")
        ax.set_title("Every frame: drift shows up here", fontsize=10, fontweight="bold")
        if labels:
            ax.legend(loc="best", fontsize=7, frameon=False)
            ax.set_xlim(0.5, len(self.order) + 0.5)

    def show_checks(self, f):
        for w in self.live_checks.winfo_children():
            w.destroy()
        rows = sc.frame_checks(f, ring=self.ring.get() or f.label == "ring_check")
        st = sc.set_stats(self.sets[f.label])
        if st["n"] > 1:
            s = st["median_spread_pct"]
            rows.insert(
                0,
                (
                    "frame-to-frame spread",
                    f"{s:.2f} % over {st['n']} frames",
                    s <= sc.CHECKS["spread_pct"],
                ),
            )
        else:
            rows.insert(0, ("frame-to-frame spread", "repeat to measure", None))
        self.last_fail = any(ok is False for _, _, ok in rows)
        self._lab(
            self.live_checks, f"{f.path.name if f.path else f.label}:", "Bold.TLabel"
        ).grid(row=0, column=0, rowspan=2, sticky="nw", padx=(0, 10))
        for k, (name, txt, ok) in enumerate(rows):
            color = MUTED if ok is None else (GOOD if ok else BAD)
            mark = "●" if ok is None else ("✓" if ok else "✗")
            tk.Label(
                self.live_checks,
                text=f"{mark} {name}: {txt}",
                fg=color,
                bg=CARD,
                font=FS,
            ).grid(row=k // 3, column=1 + k % 3, sticky="w", padx=(0, 18))


def demo_steps(app, plots_png, shot_png=None, mode="sim"):
    """Scripted practice run used to test the window."""

    def set_(var, val):
        return lambda: var.set(val)

    def shot():
        app.root.update()
        app._savefig(plots_png, dpi=110, facecolor="white")
        if shot_png:
            r = app.root
            r.lift()
            r.update()
            geo = f"{r.winfo_rootx()},{r.winfo_rooty()},{r.winfo_width()},{r.winfo_height()}"
            subprocess.run(["screencapture", "-x", "-R", geo, shot_png], check=False)
        print("saved", plots_png, shot_png or "")

    app.echo = True
    app.assume_yes = True
    if mode == "ring":
        app.steps = [
            set_(app.mode, "ring"),
            app._mode_changed,
            app.connect,
            set_(app.label, "ring"),
            lambda: app.scan(2),
            shot,
            app.on_close,
        ]
        return
    if mode == "check":
        app.steps = [
            set_(app.mode, "ring"),
            app._mode_changed,
            app.connect,
            app.run_all_checks,
            lambda: app.run_check("ring"),
            lambda: app.nb.select(1),
            shot,
            app.on_close,
        ]
        return
    app.steps = [
        set_(app.mode, "sim"),
        app._mode_changed,
        app.connect,
        set_(app.label, "baseline"),
        lambda: app.scan(3),
        app.use_baseline,
        set_(app.obj, "plain water in the centre well (r 20 mm)"),
        set_(app.label, "water"),
        lambda: app.scan(2),
        shot,
        app.on_close,
    ]


def main():
    import argparse

    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--demo",
        metavar="PNG",
        help="scripted practice run; save the plots here and close",
    )
    ap.add_argument(
        "--demo-mode",
        choices=["sim", "ring", "check"],
        default="sim",
        help="practice run for --demo",
    )
    ap.add_argument(
        "--shot",
        metavar="PNG",
        help="with --demo on a Mac: also a picture of the whole window",
    )
    ap.add_argument(
        "--data-dir",
        default=str(sc.DATA_DIR),
        help="where frames are saved (default: the kit's data folder)",
    )
    a = ap.parse_args()
    if sys.platform == "win32":  # sharp text on high-resolution screens
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # pyright: ignore[reportAttributeAccessIssue]
        except Exception:
            pass
    root = tk.Tk()
    style_app(root)
    style_plots()
    px_per_inch = root.winfo_fpixels("1i")
    root.fig_dpi = 90 * max(1.0, px_per_inch / 96) if sys.platform == "win32" else 90  # pyright: ignore
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"{min(1480, sw - 40)}x{min(960, sh - 80)}+10+10")
    root.minsize(1150, 720)
    app = App(root, a.data_dir)
    if a.demo:
        root.attributes("-topmost", True)
        demo_steps(app, a.demo, a.shot, a.demo_mode)
    root.mainloop()


if __name__ == "__main__":
    main()
