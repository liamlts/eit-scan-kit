"""Look shared by the EIT scan window and the Arduino relay window (tkinter only, no plotting)."""

import sys
from tkinter import ttk

BG, CARD, BORDER = "#eef1f5", "#ffffff", "#d5dbe3"
FG, MUTED = "#1d2433", "#5b6577"
ACCENT, ACCENT_D = "#1f4e9c", "#173b77"
GOOD, BAD, WARN, GREY = "#2e7d32", "#c62828", "#e07b39", "#8a94a6"
HEADER, HINT_BG = "#1b2a4a", "#e3ecfa"
if sys.platform == "win32":
    FAMILY, SIZE, MONO = "Segoe UI", 10, "Consolas"
elif sys.platform == "darwin":
    FAMILY, SIZE, MONO = "Helvetica Neue", 13, "Menlo"
else:
    FAMILY, SIZE, MONO = "DejaVu Sans", 10, "DejaVu Sans Mono"
F, FB, FS = (FAMILY, SIZE), (FAMILY, SIZE, "bold"), (FAMILY, SIZE - 1)
FSB, FH = (FAMILY, SIZE - 1, "bold"), (FAMILY, SIZE + 6, "bold")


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
    # same font as a plain button: the scan window moves the blue from button to button (the next
    # step), and a bold font would change the button's width each time
    st.configure(
        "Accent.TButton",
        background=ACCENT,
        foreground="white",
        bordercolor=ACCENT_D,
        font=F,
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
