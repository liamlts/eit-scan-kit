"""Figure 1 of the website's front page, made with the kit's own simulated tank and image code.

(a) the image of plain water in the centre well against a uniform gel baseline, five frames each;
(b) the 40 readings of both sets. Writes fig_water.png (for the page, 2x) and fig_water_preview.png.

  python3 docs/site/make_figures.py     # needs numpy, scipy, matplotlib, scienceplots
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import scienceplots  # noqa: E402, F401  # pyright: ignore[reportMissingImports, reportUnusedImport]
from matplotlib.colors import TwoSlopeNorm  # noqa: E402
from matplotlib.patches import Circle  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "app"))
import eit_scan as sc  # noqa: E402  # pyright: ignore[reportMissingImports]

OUT = HERE / "fig_water.png"
PREVIEW = HERE / "fig_water_preview.png"
BASELINE = "uniform gel (no object)"
OBJECT = "plain water in the centre well (r 20 mm)"
N_FRAMES = 5
SEED = 4
C_BASE, C_OBJ, C_MODEL = (
    "#1f4e9c",
    "#e07b39",
    "0.55",
)  # the scan window's first two label colours
WELL_R_MM = 20.0


def frames(tank, name, n, rng):
    """n frames of the simulated tank, with its drift per frame and noise per reading."""
    z0 = np.array([tank.z_model(name)[k] for k in tank.k0])
    out = []
    for _ in range(n):
        scale = 1 + sc.SIM_DRIFT_PCT / 100 * rng.standard_normal()
        out.append(
            SimpleNamespace(
                z=z0
                * scale
                * (1 + sc.SIM_NOISE_PCT / 100 * rng.standard_normal(len(z0)))
            )
        )
    return out


def draw_tank(ax, im):
    r = 1e3 * sc.es.R
    ax.add_patch(Circle((0, 0), r, fill=False, color="#444", lw=0.9))
    ax.add_patch(
        Circle((0, 0), WELL_R_MM, fill=False, color="#888", lw=0.6, ls=(0, (4, 3)))
    )
    for k, a in enumerate(im.el_ang):
        ax.plot(r * np.cos(a), r * np.sin(a), "s", color="#222", ms=3.8)
        ax.text(
            1.17 * r * np.cos(a),
            1.17 * r * np.sin(a),
            f"E{k + 1}",
            ha="center",
            va="center",
            fontsize=8,
        )
    ax.set_xlim(-1.3 * r, 1.3 * r)
    ax.set_ylim(-1.3 * r, 1.3 * r)
    ax.set_aspect("equal")
    ax.axis("off")


def main():
    plt.style.use(["science", "no-latex"])
    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": ["Helvetica Neue", "Helvetica", "Arial", "DejaVu Sans"],
            "font.size": 9,
            "axes.labelsize": 9,
            "xtick.labelsize": 8,
            "ytick.labelsize": 8,
        }
    )
    rng = np.random.default_rng(SEED)
    im = sc.Imager()
    tank = sc.SimTankBackend()
    base, obj = (
        sc.set_stats(frames(tank, BASELINE, N_FRAMES, rng)),
        sc.set_stats(frames(tank, OBJECT, N_FRAMES, rng)),
    )
    y = sc.difference(base["mean"], obj["mean"])
    img = im.image(y)
    snr = sc.image_snr(y, base, obj["n"], obj["median_spread_pct"])
    (x0, y0), sgn = sc.es.localize(im.mesh, img)
    lim = float(np.percentile(np.abs(img), 99.5))

    fig = plt.figure(figsize=(5.2, 2.6))  # its size on the page (about 520 px)
    ax_a = fig.add_axes((0.0, 0.2, 0.4, 0.76))
    cax = fig.add_axes((0.06, 0.13, 0.28, 0.032))
    ax_b = fig.add_axes((0.55, 0.18, 0.435, 0.7))

    m = im.mesh
    tpc = ax_a.tripcolor(
        1e3 * m["p"][:, 0],
        1e3 * m["p"][:, 1],
        m["t"],
        facecolors=img,
        cmap=sc.es.DIV,
        norm=TwoSlopeNorm(0, -lim, lim),
        edgecolors="face",
        linewidth=0.2,
    )
    ax_a.plot(1e3 * x0, 1e3 * y0, "+", color="#111", ms=10, mew=1.4)
    draw_tank(ax_a, im)
    cb = fig.colorbar(tpc, cax=cax, orientation="horizontal")
    cb.set_ticks([-lim, 0, lim], labels=["less", "0", "more"])
    cb.ax.tick_params(length=0, labelsize=7.5)
    cb.ax.minorticks_off()
    cb.set_label("conductivity change", fontsize=8, labelpad=2)
    for s in cax.spines.values():
        s.set_linewidth(0.5)

    x = np.arange(1, sc.N_READ + 1)
    ref = np.abs(base["mean"]).mean()
    ax_b.plot(
        x,
        im.expected_pattern(False),
        "o",
        mfc="none",
        color=C_MODEL,
        ms=4.2,
        mew=0.7,
        label="model",
    )
    for st, c, lab in (
        (base, C_BASE, "baseline"),
        (obj, C_OBJ, "water"),
    ):
        ax_b.errorbar(
            x,
            np.abs(st["mean"]) / ref,
            yerr=st["sem"] / ref,
            fmt="o",
            ms=2.8,
            color=c,
            lw=0.7,
            capsize=0,
            label=lab,
        )
    for k in range(5, sc.N_READ, 5):
        ax_b.axvline(k + 0.5, color="0.75", ls="--", lw=0.5)
    ax_b.set_xlim(0.5, sc.N_READ + 0.5)
    ax_b.set_ylim(0, 1.1 * max(np.abs(obj["mean"]).max() / ref, 1.5))
    ax_b.set_xticks(range(5, sc.N_READ + 1, 5))
    ax_b.set_xlabel("Reading (5 per drive pair)")
    ax_b.set_ylabel("Reading / baseline mean")
    ax_b.legend(
        loc="lower center",
        bbox_to_anchor=(0.5, 1.0),
        ncol=3,
        fontsize=8,
        frameon=False,
        handletextpad=0.3,
        columnspacing=1.2,
        borderaxespad=0.2,
    )

    fig.text(0.015, 0.95, "(a)", fontsize=10, fontweight="bold")
    fig.text(0.435, 0.95, "(b)", fontsize=10, fontweight="bold")
    fig.savefig(OUT, dpi=300, facecolor="white")  # sharp on 3x screens
    fig.savefig(PREVIEW, dpi=100, facecolor="white")
    print(
        f"s/n {snr:.0f}, object at x = {1e3 * x0:.1f} mm, y = {1e3 * y0:.1f} mm, "
        f"{'less' if sgn < 0 else 'more'} conductive, largest change {100 * np.abs(y).max():.1f} %"
    )
    print(f"wrote {OUT} and {PREVIEW.name}")


if __name__ == "__main__":
    main()
