#!/usr/bin/env python3
"""2D finite-element simulation of the 8-electrode agarose EIT phantom.

Implements, with numpy/scipy only:
  * forward model of a 100 mm disk with 8 full-depth shunt electrodes
  * adjacent-drive / adjacent-measure protocol (40 measurements)
  * Jacobian by the adjoint (reciprocity) method
  * NOSER-regularized linear difference reconstruction on a separate, coarser
    mesh (avoids the "inverse crime" of reconstructing on the mesh that made the data)
  * Kron reduction of the phantom to an equivalent 8-terminal resistor network,
    written out as SPICE subcircuits for the front-end simulation

Usage:  python3 eit_sim.py            (writes ../figures/*.pdf, results.json, ../spice/*.lib)
"""
import json
import os

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla
from scipy.spatial import Delaunay

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.tri as mtri
from matplotlib.colors import LinearSegmentedColormap, TwoSlopeNorm

HERE = os.path.dirname(os.path.abspath(__file__))
FIG = os.path.join(HERE, "..", "figures")
SPICE = os.path.join(HERE, "..", "spice")
os.makedirs(FIG, exist_ok=True)
os.makedirs(SPICE, exist_ok=True)

# ------------------------------------------------------------------ parameters
R = 0.050            # phantom radius [m]
H = 0.025            # gel depth [m]
SIGMA_BG = 0.38      # background conductivity [S/m]  (2 g/L NaCl)
I_DRIVE = 0.5e-3     # drive current, peak [A]
N_EL = 8
EL_WIDTH = 0.005     # electrode width [m]
WELL_R = 0.010       # well radius [m]
SIGMA_ROD = 1e-6 * SIGMA_BG   # insulating rod (tiny but nonzero keeps K definite)

EL_ANG = np.pi / 2 - np.arange(N_EL) * np.pi / 4          # E1 at top, clockwise
WELLS = {
    "A": (0.0, 0.0),
    "B": (0.025 * np.cos(np.pi / 4), 0.025 * np.sin(np.pi / 4)),      # toward E2
    "C": (0.030 * np.cos(-3 * np.pi / 4), 0.030 * np.sin(-3 * np.pi / 4)),  # toward E6
}
TARGETS = {"insulating": SIGMA_ROD, "conductive": 3.0 * SIGMA_BG, "resistive": SIGMA_BG / 3.0}

# Colors (validated categorical slots 1-3, diverging blue/gray/red)
C_WELL = {"A": "#2a78d6", "B": "#eb6834", "C": "#1baf7a"}
INK, INK2, GRID = "#0b0b0b", "#52514e", "#d9d8d4"
DIV = LinearSegmentedColormap.from_list("div", ["#2a78d6", "#f0efec", "#e34948"])
SEQ = LinearSegmentedColormap.from_list("seq", ["#f3f6fb", "#9cc0ea", "#2a78d6", "#123b6e"])

plt.rcParams.update({
    "font.family": "serif", "font.size": 9, "axes.edgecolor": INK2, "axes.labelcolor": INK,
    "xtick.color": INK2, "ytick.color": INK2, "axes.linewidth": 0.6,
    "axes.spines.top": False, "axes.spines.right": False, "savefig.bbox": "tight",
})

# ------------------------------------------------------------------ protocol
PROTOCOL = [(d, m) for d in range(N_EL) for m in range(N_EL)
            if not ({m, (m + 1) % N_EL} & {d, (d + 1) % N_EL})]
assert len(PROTOCOL) == 40


# ------------------------------------------------------------------ mesh
def make_mesh(h, h_boundary=0.00125, el_ang=EL_ANG):
    """Disk mesh from staggered concentric rings + Delaunay. Boundary ring is
    refined so each 5 mm electrode spans ~5 nodes; electrode centres are nodes."""
    pts = [(0.0, 0.0)]
    nr = max(2, int(round(R / h)))
    for k in range(1, nr):
        r = R * k / nr
        n = max(6, int(round(2 * np.pi * r / h)))
        th = 2 * np.pi * (np.arange(n) + 0.5 * (k % 2)) / n
        pts += list(zip(r * np.cos(th), r * np.sin(th)))
    nb = 8 * int(np.ceil(2 * np.pi * R / h_boundary / 8))
    thb = np.pi / 2 + 2 * np.pi * np.arange(nb) / nb
    bstart = len(pts)
    pts += list(zip(R * np.cos(thb), R * np.sin(thb)))
    p = np.array(pts)
    t = Delaunay(p).simplices
    x, y = p[t, 0], p[t, 1]
    area = 0.5 * ((x[:, 1] - x[:, 0]) * (y[:, 2] - y[:, 0]) - (x[:, 2] - x[:, 0]) * (y[:, 1] - y[:, 0]))
    t = t[np.abs(area) > 1e-14]

    # electrode membership (shunt model: all nodes under an electrode share one potential)
    half = (EL_WIDTH / 2) / R
    dof = -np.ones(len(p), dtype=int)
    for e, a in enumerate(el_ang):
        dth = np.angle(np.exp(1j * (thb - a)))
        dof[bstart + np.where(np.abs(dth) <= half + 1e-9)[0]] = e
    free = dof < 0
    dof[free] = N_EL + np.arange(free.sum())

    x, y = p[t, 0], p[t, 1]
    b = np.stack([y[:, 1] - y[:, 2], y[:, 2] - y[:, 0], y[:, 0] - y[:, 1]], 1)
    c = np.stack([x[:, 2] - x[:, 1], x[:, 0] - x[:, 2], x[:, 1] - x[:, 0]], 1)
    a2 = (x[:, 1] - x[:, 0]) * (y[:, 2] - y[:, 0]) - (x[:, 2] - x[:, 0]) * (y[:, 1] - y[:, 0])  # 2*signed area
    return dict(p=p, t=t, dof=dof, ndof=dof.max() + 1, b=b, c=c, a2=a2,
                area=np.abs(a2) / 2, cent=p[t].mean(axis=1))


def sigma_map(mesh, well=None, target=None):
    s = np.full(len(mesh["t"]), SIGMA_BG)
    if well is not None:
        cx, cy = WELLS[well]
        inside = np.hypot(mesh["cent"][:, 0] - cx, mesh["cent"][:, 1] - cy) < WELL_R
        s[inside] = TARGETS[target]
    return s


# ------------------------------------------------------------------ forward model
def assemble(mesh, sigma):
    b, c, a2 = mesh["b"], mesh["c"], mesh["a2"]
    ke = (b[:, :, None] * b[:, None, :] + c[:, :, None] * c[:, None, :]) / (2 * np.abs(a2))[:, None, None]
    ke *= (sigma * H)[:, None, None]
    d = mesh["dof"][mesh["t"]]
    rows = np.repeat(d, 3, axis=1).ravel()
    cols = np.tile(d, (1, 3)).ravel()
    n = mesh["ndof"]
    return sp.csc_matrix((ke.ravel(), (rows, cols)), shape=(n, n))


def solve_fields(mesh, sigma):
    """Unit-current potentials for each adjacent pair (k -> k+1). Returns (ndof, 8)."""
    K = assemble(mesh, sigma)
    n = mesh["ndof"]
    keep = np.arange(n - 1)                 # ground the last (interior) dof
    lu = spla.splu(K[keep][:, keep].tocsc())
    U = np.zeros((n, N_EL))
    for k in range(N_EL):
        f = np.zeros(n)
        f[k], f[(k + 1) % N_EL] = 1.0, -1.0
        U[keep, k] = lu.solve(f[keep])
    return U, K


def transfer(U):
    """Transfer impedances Z [ohm] for the 40-measurement protocol."""
    return np.array([U[m, d] - U[(m + 1) % N_EL, d] for d, m in PROTOCOL])


def drive_impedance(U):
    return U[0, 0] - U[1, 0]


def jacobian(mesh, U):
    """dZ/dsigma_e for every measurement and element: -H*A_e*(grad phi_d . grad phi_m)."""
    un = U[mesh["dof"]]                      # node potentials (nnode, 8)
    ue = un[mesh["t"]]                       # (nelem, 3, 8)
    gx = np.einsum("ei,eik->ek", mesh["b"], ue) / mesh["a2"][:, None]
    gy = np.einsum("ei,eik->ek", mesh["c"], ue) / mesh["a2"][:, None]
    J = np.empty((len(PROTOCOL), len(mesh["t"])))
    for i, (d, m) in enumerate(PROTOCOL):
        J[i] = -H * mesh["area"] * (gx[:, d] * gx[:, m] + gy[:, d] * gy[:, m])
    return J


def analytic_point_electrodes():
    """Closed-form boundary potentials for point electrodes on a uniform disk:
    u(theta) = I/(pi*sigma*H) * ln|sin((theta-b)/2) / sin((theta-a)/2)|."""
    def u(th, a, b):
        return np.log(np.abs(np.sin((th - b) / 2) / np.sin((th - a) / 2))) / (np.pi * SIGMA_BG * H)
    out = []
    for d, m in PROTOCOL:
        a, b = EL_ANG[d], EL_ANG[(d + 1) % N_EL]
        out.append(u(EL_ANG[m], a, b) - u(EL_ANG[(m + 1) % N_EL], a, b))
    return np.array(out)


# ------------------------------------------------------------------ inverse
def reconstruct(S, y, lam):
    """NOSER: (S^T S + lam*diag(S^T S))^-1 S^T y, evaluated in the equivalent
    40x40 data-space form  W^-1 S^T (S W^-1 S^T + lam I)^-1 y  with W = diag(S^T S)."""
    w = np.einsum("ij,ij->j", S, S)
    SW = S / w
    return SW.T @ np.linalg.solve(SW @ S.T + lam * np.eye(len(y)), y)


def localize(mesh, ds, frac=0.25):
    k = np.argmax(np.abs(ds))
    sgn = np.sign(ds[k])
    sel = sgn * ds >= frac * np.abs(ds[k])
    w = mesh["area"][sel]
    return (mesh["cent"][sel] * w[:, None]).sum(0) / w.sum(), sgn


def loc_error(mesh, ds, well):
    est, _ = localize(mesh, ds)
    return np.hypot(*(est - np.array(WELLS[well]))) / R


# ------------------------------------------------------------------ SPICE export
def kron_network(mesh, sigma):
    """Exact 8-terminal equivalent of the phantom: Kron-reduce the stiffness
    matrix onto the electrode dofs. Off-diagonals give branch conductances."""
    K = assemble(mesh, sigma).tocsr()
    E = np.arange(N_EL)
    Iidx = np.arange(N_EL, mesh["ndof"])
    Kii = K[Iidx][:, Iidx].tocsc()
    Kie = K[Iidx][:, E].toarray()
    Kee = K[E][:, E].toarray()
    L = Kee - K[E][:, Iidx] @ spla.splu(Kii).solve(Kie)
    return L


def write_spice_lib(L, name, path, note):
    lines = [f"* {note}", "* Exact 8-terminal resistor equivalent of the FEM phantom (Kron reduction).",
             "* Terminals e1..e8 are the electrode surfaces (gel side).",
             f".subckt {name} e1 e2 e3 e4 e5 e6 e7 e8"]
    for i in range(N_EL):
        for j in range(i + 1, N_EL):
            g = -L[i, j]
            lines.append(f"R{i + 1}_{j + 1} e{i + 1} e{j + 1} {1.0 / g:.6g}")
    lines.append(f".ends {name}")
    with open(path, "w") as fh:
        fh.write("\n".join(lines) + "\n")


# ------------------------------------------------------------------ figures
def disk_axes(ax):
    ax.set_aspect("equal")
    ax.axis("off")
    th = np.linspace(0, 2 * np.pi, 400)
    ax.plot(1e3 * R * np.cos(th), 1e3 * R * np.sin(th), color=INK2, lw=0.8)
    for e, a in enumerate(EL_ANG):
        ax.plot(1e3 * R * np.cos(a), 1e3 * R * np.sin(a), "s", ms=4.5, color=INK)
        ax.text(1e3 * 1.13 * R * np.cos(a), 1e3 * 1.13 * R * np.sin(a), f"E{e + 1}",
                ha="center", va="center", fontsize=7.5, color=INK)


def fig_fields(mesh):
    fig, axes = plt.subplots(1, 2, figsize=(6.6, 3.4))
    fig.subplots_adjust(wspace=0.3)
    norm = None
    tri = mtri.Triangulation(1e3 * mesh["p"][:, 0], 1e3 * mesh["p"][:, 1], mesh["t"])
    gx, gy = np.meshgrid(np.linspace(-49.5, 49.5, 160), np.linspace(-49.5, 49.5, 160))
    for ax, (title, well) in zip(axes, [("Uniform phantom", None), ("Insulating rod in well B", "B")]):
        s = sigma_map(mesh, well, "insulating" if well else None)
        U, _ = solve_fields(mesh, s)
        u = 1e3 * I_DRIVE * U[mesh["dof"], 0]                   # mV, drive E1->E2
        u -= np.median(u)
        lev = np.linspace(-np.percentile(np.abs(u), 97), np.percentile(np.abs(u), 97), 21)
        ax.tricontour(tri, u, levels=lev, colors="#a9a8a3", linewidths=0.55)
        interp = mtri.LinearTriInterpolator(tri, u)
        ex, ey = interp.gradient(gx, gy)
        sg = np.full(gx.shape, SIGMA_BG)
        if well:
            cx, cy = 1e3 * np.array(WELLS[well])
            sg[np.hypot(gx - cx, gy - cy) < 1e3 * WELL_R] = 0.0
        jx, jy = -sg * np.asarray(ex.filled(0)), -sg * np.asarray(ey.filled(0))
        outside = np.hypot(gx, gy) > 49.5
        jx[outside] = jy[outside] = np.nan
        mag = np.log10(np.hypot(jx, jy) + 1e-12)
        if norm is None:
            norm = matplotlib.colors.Normalize(np.nanpercentile(mag, 5), np.nanpercentile(mag, 99))
        ax.streamplot(gx, gy, jx, jy, density=1.5, color=mag, cmap=SEQ, norm=norm,
                      linewidth=0.7, arrowsize=0.6)
        if well:
            cx, cy = 1e3 * np.array(WELLS[well])
            ax.add_patch(plt.Circle((cx, cy), 1e3 * WELL_R, fc="white", ec=INK, lw=0.8, zorder=3))
        disk_axes(ax)
        ax.set_title(title, fontsize=9, color=INK, pad=16)
    fig.text(0.5, 0.01, "Current streamlines (darker = higher current density) and equipotentials (grey), drive E1→E2",
             ha="center", fontsize=7.5, color=INK2)
    fig.savefig(os.path.join(FIG, "sim_fields.pdf"))
    plt.close(fig)


def fig_boundary(Z0, dzrel):
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(6.4, 4.2), sharex=True)
    idx = np.arange(40)
    V0 = 1e3 * I_DRIVE * np.abs(Z0)
    a1.plot(idx, V0, "-o", color=INK2, ms=3, lw=1.2)
    a1.set_ylim(0, 1.15 * V0.max())
    a1.set_ylabel("|V₀| (mV)")
    for d in range(8):
        a1.text(5 * d + 2, 1.02, f"E{d + 1}–E{(d + 1) % 8 + 1}", transform=a1.get_xaxis_transform(),
                ha="center", va="bottom", fontsize=6.5, color=INK2)
    for well in "ABC":
        a2.plot(idx, 100 * dzrel[well], "-o", ms=3, lw=1.4, color=C_WELL[well], label=f"rod in well {well}")
    a2.axhline(0, color=INK2, lw=0.6)
    a2.set_ylabel("ΔV / V₀ (%)")
    a2.set_ylim(-15, 70)
    a2.set_xlabel("Measurement index (5 per drive pair)")
    h_, l_ = a2.get_legend_handles_labels()
    a1.legend(h_, l_, frameon=False, fontsize=8, ncol=3, loc="lower center")
    for ax in (a1, a2):
        for k in range(1, 8):
            ax.axvline(5 * k - 0.5, color=GRID, lw=0.6, zorder=0)
        ax.grid(False)
    fig.savefig(os.path.join(FIG, "sim_boundary.pdf"))
    plt.close(fig)


def fig_recon(cmesh, recon):
    fig, axes = plt.subplots(2, 3, figsize=(6.4, 4.6))
    tri = mtri.Triangulation(1e3 * cmesh["p"][:, 0], 1e3 * cmesh["p"][:, 1], cmesh["t"])
    for r, target in enumerate(["insulating", "conductive"]):
        for c, well in enumerate("ABC"):
            ax = axes[r, c]
            ds = recon[(target, well)]
            vmax = np.abs(ds).max()
            ax.tripcolor(tri, facecolors=ds, cmap=DIV, norm=TwoSlopeNorm(0, -vmax, vmax), rasterized=True)
            cx, cy = 1e3 * np.array(WELLS[well])
            ax.add_patch(plt.Circle((cx, cy), 1e3 * WELL_R, fc="none", ec=INK, lw=0.9, ls="--"))
            est, _ = localize(cmesh, ds)
            ax.plot(*(1e3 * est), "+", color=INK, ms=8, mew=1.3)
            err = loc_error(cmesh, ds, well)
            disk_axes(ax)
            ax.text(0, -66, f"error {100 * err:.1f}% of R", ha="center", fontsize=7.5, color=INK)
            if r == 0:
                ax.set_title(f"Well {well}", fontsize=9, color=INK)
        axes[r, 0].text(-80, 0, "Insulating rod" if target == "insulating" else "Conductive plug (3×)",
                        rotation=90, ha="center", va="center", fontsize=8.5, color=INK)
    fig.text(0.5, 0.0, "Blue = conductivity decrease, red = increase. Dashed circle: true position; +: estimate. 0.1% noise.",
             ha="center", fontsize=7.5, color=INK2)
    fig.savefig(os.path.join(FIG, "sim_recon.pdf"), dpi=300)
    plt.close(fig)


def fig_noise(noise_levels, err_curves):
    fig, axes = plt.subplots(1, 2, figsize=(6.4, 2.6), sharey=True)
    for ax, target, title in zip(axes, ["insulating", "conductive"], ["Insulating rod", "Conductive plug (3×)"]):
        for well in "ABC":
            m = np.array([err_curves[(target, well)][n][0] for n in noise_levels])
            ax.plot(100 * np.array(noise_levels), 100 * m, "-o", ms=3.5, lw=1.4, color=C_WELL[well],
                    label=f"well {well}")
        ax.axhline(15, color=INK2, lw=0.8, ls="--")
        ax.text(100 * noise_levels[0], 16.5, "target ≤ 15%", fontsize=7, color=INK2)
        ax.set_xscale("log")
        ax.set_xlabel("Measurement noise (% of V₀)")
        ax.set_title(title, fontsize=9, color=INK)
    axes[0].set_ylabel("Localization error (% of R)")
    axes[0].legend(frameon=False, fontsize=7.5)
    fig.savefig(os.path.join(FIG, "sim_noise.pdf"))
    plt.close(fig)


# ------------------------------------------------------------------ main
def main():
    rng = np.random.default_rng(1)
    fine = make_mesh(0.0012)
    coarse = make_mesh(0.0030, h_boundary=0.0016)
    print(f"fine mesh: {len(fine['p'])} nodes, {len(fine['t'])} elements")
    print(f"coarse mesh: {len(coarse['p'])} nodes, {len(coarse['t'])} elements")

    res = {"parameters": dict(R_mm=1e3 * R, H_mm=1e3 * H, sigma_bg=SIGMA_BG, I_peak_mA=1e3 * I_DRIVE,
                              electrode_width_mm=1e3 * EL_WIDTH, well_radius_mm=1e3 * WELL_R)}

    # ---- forward: uniform
    s0 = sigma_map(fine)
    U0, _ = solve_fields(fine, s0)
    Z0 = transfer(U0)
    res["uniform"] = dict(
        V0_min_mV=float(1e3 * I_DRIVE * np.abs(Z0).min()),
        V0_max_mV=float(1e3 * I_DRIVE * np.abs(Z0).max()),
        Z_drive_ohm=float(drive_impedance(U0)),
        V_drive_mV=float(1e3 * I_DRIVE * drive_impedance(U0)),
    )
    Zan = analytic_point_electrodes()
    res["uniform"]["fem_vs_point_analytic_median_pct"] = float(100 * np.median(np.abs(Z0 / Zan - 1)))
    res["uniform"]["fem_vs_point_analytic_max_pct"] = float(100 * np.max(np.abs(Z0 / Zan - 1)))

    # reciprocity check of the solver (should be ~machine precision)
    recip = []
    for d, m in PROTOCOL:
        z_dm = U0[m, d] - U0[(m + 1) % N_EL, d]
        z_md = U0[d, m] - U0[(d + 1) % N_EL, m]
        recip.append(abs(z_dm - z_md) / abs(z_dm))
    res["uniform"]["solver_reciprocity_max"] = float(max(recip))

    # ---- forward: inclusions
    Z1 = {}
    res["inclusions"] = {}
    for target in TARGETS:
        for well in WELLS:
            U1, _ = solve_fields(fine, sigma_map(fine, well, target))
            Z1[(target, well)] = transfer(U1)
            dz = Z1[(target, well)] - Z0
            res["inclusions"][f"{target}_{well}"] = dict(
                max_rel_change_pct=float(100 * np.max(np.abs(dz / Z0))),
                max_abs_change_uV=float(1e6 * I_DRIVE * np.max(np.abs(dz))),
                n_channels_above_1pct=int(np.sum(np.abs(dz / Z0) > 0.01)),
            )
            print(f"{target:10s} {well}: max |dV/V| = {100 * np.max(np.abs(dz / Z0)):.2f}%  "
                  f"max |dV| = {1e6 * I_DRIVE * np.max(np.abs(dz)):.0f} uV")

    # ---- inverse
    Uc, _ = solve_fields(coarse, sigma_map(coarse))
    Zc0 = transfer(Uc)
    S = jacobian(coarse, Uc) / Zc0[:, None]          # Jacobian of normalized measurements

    def noisy_y(z1, noise, n_rep):
        ys = []
        for _ in range(n_rep):
            v0 = Z0 * (1 + noise * rng.standard_normal(40))
            v1 = z1 * (1 + noise * rng.standard_normal(40))
            ys.append((v1 - v0) / v0)
        return ys

    lams = np.logspace(-4, 1.5, 23)

    # (1) lambda tuned on ideal-model data at 0.1% noise
    score = [np.mean([loc_error(coarse, reconstruct(S, y, lam), w)
                      for t in ("insulating", "conductive") for w in WELLS
                      for y in noisy_y(Z1[(t, w)], 1e-3, 5)]) for lam in lams]
    lam_ideal = float(lams[int(np.argmin(score))])

    # (2) realistic data: electrodes misplaced by ~1.5 mm (s.d.) along the wall,
    # while the reconstruction still assumes the nominal positions
    mm_y = {(t, w): [] for t in ("insulating", "conductive") for w in WELLS}
    for seed in range(5):
        r2 = np.random.default_rng(100 + seed)
        pm = make_mesh(0.0012, el_ang=EL_ANG + r2.normal(0, 0.0015 / R, N_EL))
        Up, _ = solve_fields(pm, sigma_map(pm))
        Zp0 = transfer(Up)
        for t, w in mm_y:
            Up1, _ = solve_fields(pm, sigma_map(pm, w, t))
            Zp1 = transfer(Up1)
            v0 = Zp0 * (1 + 1e-3 * rng.standard_normal(40))
            v1 = Zp1 * (1 + 1e-3 * rng.standard_normal(40))
            mm_y[(t, w)].append((v1 - v0) / v0)

    def mm_err(lam):
        return {k: [loc_error(coarse, reconstruct(S, y, lam), k[1]) for y in ys] for k, ys in mm_y.items()}

    worst = [max(max(v) for v in mm_err(lam).values()) for lam in lams]
    lam_best = float(lams[int(np.argmin(worst))])
    summarize = lambda d: {f"{t}_{w}": dict(mean=float(100 * np.mean(v)), max=float(100 * np.max(v)))
                           for (t, w), v in d.items()}
    res["model_mismatch"] = dict(electrode_sd_mm=1.5, noise_pct=0.1, n_trials=5,
                                 lambda_ideal=lam_ideal, loc_error_pct_lambda_ideal=summarize(mm_err(lam_ideal)),
                                 lambda_robust=lam_best, loc_error_pct_lambda_robust=summarize(mm_err(lam_best)))
    res["reconstruction"] = dict(lambda_noser=lam_best, chosen_by="worst case over electrode-misplacement trials")
    print(f"lambda ideal = {lam_ideal:.3g}, robust = {lam_best:.3g}")
    print("mismatch @ ideal:", res["model_mismatch"]["loc_error_pct_lambda_ideal"])
    print("mismatch @ robust:", res["model_mismatch"]["loc_error_pct_lambda_robust"])

    recon = {}
    res["reconstruction"]["loc_error_pct_at_0p1pct_noise"] = {}
    for target in TARGETS:
        for well in WELLS:
            y = noisy_y(Z1[(target, well)], 1e-3, 1)[0]
            ds = reconstruct(S, y, lam_best)
            recon[(target, well)] = ds
            errs = [loc_error(coarse, reconstruct(S, yy, lam_best), well)
                    for yy in noisy_y(Z1[(target, well)], 1e-3, 30)]
            _, sgn = localize(coarse, ds)
            res["reconstruction"]["loc_error_pct_at_0p1pct_noise"][f"{target}_{well}"] = dict(
                mean=float(100 * np.mean(errs)), std=float(100 * np.std(errs)),
                sign_correct=bool(sgn == np.sign(TARGETS[target] - SIGMA_BG)))

    # noise sweep: lambda re-tuned at each noise level (never below the robust value)
    noise_levels = [1e-4, 3e-4, 1e-3, 3e-3, 1e-2, 3e-2]
    lams_r = lams[lams >= lam_best * 0.999]
    err_curves = {(t, w): {} for t in ("insulating", "conductive") for w in WELLS}
    lam_at = {}
    for n in noise_levels:
        sc = [np.mean([loc_error(coarse, reconstruct(S, y, lam), w)
                       for t in ("insulating", "conductive") for w in WELLS
                       for y in noisy_y(Z1[(t, w)], n, 5)]) for lam in lams_r]
        lam_at[n] = float(lams_r[int(np.argmin(sc))])
        for t, w in err_curves:
            e = [loc_error(coarse, reconstruct(S, y, lam_at[n]), w) for y in noisy_y(Z1[(t, w)], n, 30)]
            err_curves[(t, w)][n] = (float(np.mean(e)), float(np.std(e)))
    res["noise_sweep_lambda"] = {f"{100 * n:g}%": v for n, v in lam_at.items()}
    res["noise_sweep"] = {f"{t}_{w}": {f"{100 * n:g}%": 100 * v[0] for n, v in d.items()}
                          for (t, w), d in err_curves.items()}

    # ---- SPICE export
    L0 = kron_network(fine, s0)
    LB = kron_network(fine, sigma_map(fine, "B", "insulating"))
    write_spice_lib(L0, "PHANTOM", os.path.join(SPICE, "phantom_uniform.lib"),
                    "Uniform agarose phantom, sigma = 0.38 S/m, D = 100 mm, depth 25 mm")
    write_spice_lib(LB, "PHANTOM", os.path.join(SPICE, "phantom_rodB.lib"),
                    "Same phantom with a 20 mm insulating rod in well B")
    res["spice"] = dict(min_branch_ohm=float(1 / np.max(-L0[np.triu_indices(8, 1)])),
                        any_negative_branch=bool(np.any(-L0[np.triu_indices(8, 1)] < 0)))
    # expected values at the E4-E5 measurement for drive E1-E2 (index in PROTOCOL)
    k = PROTOCOL.index((0, 3))
    res["spice"]["fem_E1E2_drive_E4E5_uV_uniform"] = float(1e6 * I_DRIVE * Z0[k])
    res["spice"]["fem_E1E2_drive_E4E5_uV_rodB"] = float(1e6 * I_DRIVE * Z1[("insulating", "B")][k])
    k2 = PROTOCOL.index((0, 2))
    res["spice"]["fem_E1E2_drive_E3E4_uV_uniform"] = float(1e6 * I_DRIVE * Z0[k2])
    res["spice"]["fem_E1E2_drive_E3E4_uV_rodB"] = float(1e6 * I_DRIVE * Z1[("insulating", "B")][k2])

    # ---- figures
    fig_fields(fine)
    fig_boundary(Z0, {w: (Z1[("insulating", w)] - Z0) / Z0 for w in WELLS})
    fig_recon(coarse, recon)
    fig_noise(noise_levels, err_curves)

    with open(os.path.join(HERE, "results.json"), "w") as fh:
        json.dump(res, fh, indent=2)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
