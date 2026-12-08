#!/usr/bin/env python3
"""Difference image from measured EIT frames (8 electrodes).

Usage
  python eit_image.py baseline.csv object.csv [baseline_after.csv] [--out image.png]
  python eit_image.py --simulate B insulating [--pattern skip2]   # fake frames to practise on
  python eit_image.py --repeat f1.csv f2.csv f3.csv f4.csv f5.csv  # noise: spread and SNR

CSV format, one row per reading, with this header:
  drive_a,drive_b,meas_a,meas_b,v,i
  - Electrodes are numbered 1-8: E1 at the key slot, clockwise seen from above.
  - Current goes in at drive_a and out at drive_b. The in-amp + input is on meas_a, - on meas_b.
  - Any drive pair and any measure pair work, as long as the measure pair doesn't use
    a drive electrode. Adjacent (1-2 / 3-4) and skip-2 (1-4 / 2-5) frames both work.
  - v is the sense voltage amplitude, in the same unit in every file.
  - i is the drive current amplitude. Leave it blank if you did not measure it.
  - Rows can be in any order, and a frame can be any subset of a full frame,
    so the 20-reading hand protocol works too.

Needs numpy, scipy, matplotlib, and eit_sim.py in the same folder (or ../plan/sim).
"""

import argparse
import csv
import json
import os
import sys

import numpy as np
import matplotlib.pyplot as plt
import matplotlib.tri as mtri
from matplotlib.colors import TwoSlopeNorm
from matplotlib.patches import Circle

HERE = os.path.dirname(os.path.abspath(__file__))
for d in (HERE, os.path.join(HERE, "..", "plan", "sim")):
    if os.path.exists(os.path.join(d, "eit_sim.py")):
        sys.path.insert(0, d)
        RESULTS = os.path.join(d, "results.json")
        break
import eit_sim as es  # noqa: E402

N = es.N_EL

# ---------------------------------------------------------------- settings
# Measured electrode positions: angle of each electrode center, in degrees clockwise
# from E1 as seen from above. Replace the nominal values with what you measure.
EL_ANGLES_DEG = [0, 45, 90, 135, 180, 225, 270, 315]

# Wells as built (radius mm, angle in degrees counter-clockwise from +x, as in the CAD)
WELLS_MM = {"A": (0, 0), "B": (25, 45), "C": (30, 225), "D": (35, 135)}

# Regularization. None = adjacent frames use the value tuned in the plan's simulations
# (results.json); other patterns use LAMBDA_OTHER (tuned in pattern_compare.py).
LAMBDA = None
LAMBDA_OTHER = 1.0
MEAN_NORMALIZE = False  # divide each frame by its mean first (removes uniform drift)
DRIFT_LIMIT = 0.2  # redo the run if the two baselines differ by more than this
SIM_NOISE = 1e-3  # 0.1 % noise per reading in --simulate mode
SIM_DRIFT = 5e-4  # 0.05 % uniform change between the two simulated baselines
PATTERNS = {"adjacent": 1, "skip2": 3}  # electrode spacing within each pair


# ---------------------------------------------------------------- patterns and forward model
def pattern(step):
    """All readings (drive_a, drive_b, meas_a, meas_b), 0-based, for pairs `step` apart."""
    out = []
    for d in range(N):
        for m in range(N):
            drive, meas = (d, (d + step) % N), (m, (m + step) % N)
            if not set(drive) & set(meas):
                out.append(drive + meas)
    return out


def pair_field(U, a, b):
    """Potential for unit current in at electrode a and out at b, built from the
    adjacent-pair solutions in U by superposition (a->a+1, a+1->a+2, ..., b-1->b)."""
    cols, k = [], a
    while k != b:
        cols.append(k)
        k = (k + 1) % N
    return U[:, cols].sum(axis=1)


def forward(mesh, U, readings):
    """Transfer impedances Z [ohm] and sensitivities dZ/dsigma for any list of readings."""
    pairs = {r[:2] for r in readings} | {r[2:] for r in readings}
    grad = {}
    phi = {}
    for p in pairs:
        f = pair_field(U, *p)
        phi[p] = f
        ue = f[mesh["dof"]][mesh["t"]]
        grad[p] = (
            np.einsum("ei,ei->e", mesh["b"], ue) / mesh["a2"],
            np.einsum("ei,ei->e", mesh["c"], ue) / mesh["a2"],
        )
    Z = np.array([phi[r[:2]][r[2]] - phi[r[:2]][r[3]] for r in readings])
    J = np.array(
        [
            -es.H
            * mesh["area"]
            * (grad[r[:2]][0] * grad[r[2:]][0] + grad[r[:2]][1] * grad[r[2:]][1])
            for r in readings
        ]
    )
    return Z, J


# ---------------------------------------------------------------- reading frames
def read_frame(path):
    """Returns {(drive_a, drive_b, meas_a, meas_b) 0-based: v or v/i}."""
    frame = {}
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            key = tuple(
                int(row[c]) - 1 for c in ("drive_a", "drive_b", "meas_a", "meas_b")
            )
            if not all(0 <= k < N for k in key) or len(set(key)) != 4:
                raise ValueError(
                    f"{path}: bad electrode numbers (1-8, four different): {row}"
                )
            v = float(row["v"])
            i = row.get("i", "").strip()
            frame[key] = v / float(i) if i else v
    return frame


def write_frame(path, readings, z, current):
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["drive_a", "drive_b", "meas_a", "meas_b", "v", "i"])
        for r, zz in zip(readings, z):
            w.writerow([k + 1 for k in r] + [f"{zz * current:.6e}", f"{current:.6e}"])


# ---------------------------------------------------------------- checks
def reciprocity(frame):
    """Driving pair a and measuring pair b should equal driving b and measuring a."""
    errs = [
        abs(v - frame[r[2:] + r[:2]]) / abs(v)
        for r, v in frame.items()
        if r[:2] < r[2:] and r[2:] + r[:2] in frame
    ]
    return np.array(errs)


def drift_ratio(v0, v0b, v1):
    return np.linalg.norm(v0b - v0) / np.linalg.norm(v1 - v0)


def repeat_stats(paths):
    """Spread of each reading over several frames of the same, unchanged tank.
    SNR in dB = 20 log10(mean / standard deviation), per reading."""
    frames = [read_frame(p) for p in paths]
    keys = sorted(set.intersection(*(set(f) for f in frames)))
    v = np.array([[f[k] for k in keys] for f in frames])
    rel = v.std(axis=0, ddof=1) / np.abs(v.mean(axis=0))
    snr = 20 * np.log10(1 / rel)
    w = keys[int(np.argmax(rel))]
    print(f"{len(paths)} frames, {len(keys)} readings")
    print(f"spread per reading: median {100 * np.median(rel):.3f} %, worst {100 * rel.max():.3f} % "
          f"(drive {w[0] + 1}-{w[1] + 1}, measure {w[2] + 1}-{w[3] + 1})")
    print(f"SNR: median {np.median(snr):.1f} dB, worst {snr.min():.1f} dB  (0.3 % = 50 dB, 0.1 % = 60 dB)")
    return rel


def coarse_model():
    el_ang = np.pi / 2 - np.radians(EL_ANGLES_DEG)
    mesh = es.make_mesh(0.0030, h_boundary=0.0016, el_ang=el_ang)
    U, _ = es.solve_fields(mesh, np.full(len(mesh["t"]), es.SIGMA_BG))
    return mesh, U, el_ang


def choose_lambda(keys):
    if LAMBDA is not None:
        return LAMBDA
    if all((r[1] - r[0]) % N == 1 and (r[3] - r[2]) % N == 1 for r in keys):
        return json.load(open(RESULTS))["reconstruction"]["lambda_noser"]
    return LAMBDA_OTHER


# ---------------------------------------------------------------- image
def make_image(base, obj, base_after=None, out="image.png", title=""):
    keys = sorted(
        k for k in base if k in obj and (base_after is None or k in base_after)
    )
    v0 = np.array([base[k] for k in keys])
    v1 = np.array([obj[k] for k in keys])
    print(f"readings used: {len(keys)}")

    rec = reciprocity(base)
    if len(rec):
        print(
            f"reciprocity error (baseline): median {100 * np.median(rec):.2f} %, "
            f"worst {100 * rec.max():.2f} %"
        )
    if base_after is not None:
        v0b = np.array([base_after[k] for k in keys])
        delta = drift_ratio(v0, v0b, v1)
        flag = "OK" if delta <= DRIFT_LIMIT else "TOO MUCH DRIFT, repeat this run"
        print(f"baseline drift / object signal = {delta:.2f}  ({flag})")
        print(
            f"baseline repeat, per reading: median {100 * np.median(np.abs(v0b / v0 - 1)):.3f} %"
        )
        v0 = 0.5 * (v0 + v0b)
    if MEAN_NORMALIZE:
        v0, v1 = v0 / v0.mean(), v1 / v1.mean()
    y = (v1 - v0) / v0
    print(f"largest change: {100 * np.abs(y).max():.1f} %")

    mesh, U, el_ang = coarse_model()
    Z, J = forward(mesh, U, keys)
    S = J / Z[:, None]
    img = es.reconstruct(S, y, choose_lambda(keys))

    (ex, ey), sign = es.localize(mesh, img)
    ex_mm, ey_mm = 1e3 * ex, 1e3 * ey
    near = min(WELLS_MM, key=lambda w: np.hypot(ex_mm - wxy(w)[0], ey_mm - wxy(w)[1]))
    err = np.hypot(ex_mm - wxy(near)[0], ey_mm - wxy(near)[1])
    kind = "more conductive" if sign > 0 else "less conductive"
    print(
        f"object found at x = {ex_mm:.1f} mm, y = {ey_mm:.1f} mm ({kind} than the background)"
    )
    print(
        f"nearest well: {near}, {err:.1f} mm away ({100 * err / 50:.0f} % of the radius)"
    )

    plot(mesh, img, el_ang, (ex_mm, ey_mm), out, title or os.path.basename(out))
    return img


def wxy(w):
    r, a = WELLS_MM[w]
    return r * np.cos(np.radians(a)), r * np.sin(np.radians(a))


def plot(mesh, img, el_ang, est, out, title):
    p = 1e3 * mesh["p"]
    tri = mtri.Triangulation(p[:, 0], p[:, 1], mesh["t"])
    lim = np.percentile(np.abs(img), 99.5)
    fig, ax = plt.subplots(figsize=(4.2, 4.2))
    tpc = ax.tripcolor(
        tri, facecolors=img, cmap=es.DIV, norm=TwoSlopeNorm(0, -lim, lim)
    )
    ax.add_patch(Circle((0, 0), 50, fill=False, color=es.INK2, lw=0.8))
    for w in WELLS_MM:
        x, y = wxy(w)
        ax.add_patch(Circle((x, y), 10, fill=False, ls="--", lw=0.6, color=es.INK2))
        ax.text(x, y, w, ha="center", va="center", fontsize=8, color=es.INK2)
    for k, a in enumerate(el_ang):
        ax.plot(50 * np.cos(a), 50 * np.sin(a), "s", ms=5, color=es.INK)
        ax.text(
            57 * np.cos(a),
            57 * np.sin(a),
            f"E{k + 1}",
            ha="center",
            va="center",
            fontsize=8,
        )
    ax.plot(*est, "+", ms=12, mew=1.5, color=es.INK)
    ax.set_aspect("equal")
    ax.set_xlim(-62, 62)
    ax.set_ylim(-62, 62)
    ax.axis("off")
    ax.set_title(title, fontsize=9)
    cb = fig.colorbar(tpc, ax=ax, shrink=0.7, pad=0.02)
    cb.set_label(
        "conductivity change (arb. units)\nred = more conductive, blue = less",
        fontsize=8,
    )
    fig.savefig(out, dpi=150, bbox_inches="tight")
    plt.close(fig)
    print(f"image saved to {out}")


# ---------------------------------------------------------------- fake data
def simulate(well, target, folder, step):
    """Fake baseline / object / baseline-after frames for a peg or plug in a simulated well."""
    if well not in es.WELLS:
        raise SystemExit(
            f"--simulate knows wells {list(es.WELLS)} (D was not simulated)"
        )
    rng = np.random.default_rng(1)
    readings = pattern(step)
    fine = es.make_mesh(0.0012)
    z0 = forward(fine, es.solve_fields(fine, es.sigma_map(fine))[0], readings)[0]
    z1 = forward(
        fine, es.solve_fields(fine, es.sigma_map(fine, well, target))[0], readings
    )[0]
    os.makedirs(folder, exist_ok=True)

    def noisy(z, scale=1.0):
        return scale * z * (1 + SIM_NOISE * rng.standard_normal(z.size))

    files = [
        os.path.join(folder, f)
        for f in ("baseline.csv", "object.csv", "baseline_after.csv")
    ]
    for f, z in zip(files, (noisy(z0), noisy(z1), noisy(z0, 1 + SIM_DRIFT))):
        write_frame(f, readings, z, es.I_DRIVE)
    print(f"wrote {', '.join(os.path.basename(f) for f in files)} to {folder}")
    return files


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "files", nargs="*", help="baseline.csv object.csv [baseline_after.csv]"
    )
    ap.add_argument(
        "--simulate",
        nargs=2,
        metavar=("WELL", "TARGET"),
        help="TARGET is insulating, conductive (3x) or resistive (1/3x)",
    )
    ap.add_argument(
        "--pattern",
        choices=list(PATTERNS),
        default="adjacent",
        help="pattern for --simulate (default adjacent)",
    )
    ap.add_argument(
        "--out", default=None, help="image file (default: image_<object>.png)"
    )
    ap.add_argument(
        "--repeat",
        nargs="+",
        metavar="FRAME",
        help="two or more frames of the unchanged tank: print spread and SNR, no image",
    )
    a = ap.parse_args()

    if a.repeat:
        if len(a.repeat) < 2:
            ap.error("--repeat needs at least two frames")
        repeat_stats(a.repeat)
        return
    if a.simulate:
        well, target = a.simulate
        files = simulate(
            well, target, os.path.join(os.getcwd(), "sim_frames"), PATTERNS[a.pattern]
        )
        title = f"simulated: {target} in well {well} ({a.pattern})"
    elif len(a.files) in (2, 3):
        files, title = a.files, ""
    else:
        ap.error(
            "give baseline.csv and object.csv (and optionally baseline_after.csv), or --simulate"
        )

    frames = [read_frame(f) for f in files]
    out = a.out or os.path.join(
        os.path.dirname(os.path.abspath(files[1])),
        "image_" + os.path.splitext(os.path.basename(files[1]))[0] + ".png",
    )
    make_image(
        frames[0], frames[1], frames[2] if len(frames) == 3 else None, out, title
    )


if __name__ == "__main__":
    main()
