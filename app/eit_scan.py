#!/usr/bin/env python3
"""Scan engine behind the EIT scan window (eit_scan_gui.py). No window code here, so it can be checked on
its own:

  python eit_scan.py --selftest            # practice tank and test ring, prints every check

What it does
  - Backends: the real scope and Arduino (through eit_acquire.py, Arduino on this computer or through
    mux_relay.py), the simulated test ring (eit_acquire.py's fake scope and Arduino, the same code path as the
    real thing), or a simulated tank (the forward model in eit_sim.py, with an object you pick).
  - Robust readings: a failed scope read is retried; a channel that goes off the screen gets a bigger V/div
    and the reading is taken again; several shots per reading can be averaged.
  - Frames: 40 readings, saved as CSV in the format eit_image.py reads (plus _raw.npz with the waveforms
    for real frames), one line per frame in <session>/log.csv. Files are written whole or not at all, and
    never overwritten.
  - Sets: frames with the same label are averaged; the frame-to-frame spread is the noise.
  - Images: one set chosen as the baseline, any other set (or a frame still coming in) against it, with the
    same reconstruction as eit_image.py.
  - Checks: software and drivers, scope settings, Arduino, drive current, TP4, reading noise, ring, tank.
"""

from __future__ import annotations  # "Path | None" below on Python 3.9

import argparse
import csv
import importlib
import os
import platform
import sys
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import eit_acquire as ea  # noqa: E402

for _d in (HERE, HERE.parent / "EIT_project_pack" / "code"):
    if (_d / "eit_image.py").exists():
        sys.path.insert(0, str(_d))
        break
import eit_image as ei  # noqa: E402  # pyright: ignore[reportMissingImports]
import eit_sim as es  # noqa: E402  # pyright: ignore[reportMissingImports]

KIT_DIR = HERE.parent
DATA_DIR = ea.DATA_DIR
N_READ = 40

# ---------------------------------------------------------------- what counts as good (tune these)
CHECKS = {
    "min_time_per_div": 0.5e-3,  # s; below this the record holds too few cycles (50 us/div gave nan CSVs)
    "spread_pct": 1.0,  # frame-to-frame spread per reading, median: above this the tank isn't stable
    "reciprocity_pct": 2.0,  # median reciprocity error of a frame
    "max_time_per_div": 5e-3,  # s; above this the TBS samples too slowly for 10 kHz (aliasing)
    "ring_spread_pct": 2.0,  # spread of the 40 ring readings: pass below this
    "ring_spread_fail_pct": 10.0,  # fail above this; 2-10 %: resistor tolerance (5 % parts give ~5 %) or a bad contact
    "distortion_pct": 5.0,  # TP4 left over after the sine fit: above this the amplifier clips or slews
    "drive_mA": 0.5,  # design drive current, mA peak (TP2 = 99 mV pp at 10 V pp from the generator)
    "drive_tol": 0.3,  # fraction off the design current before it is flagged
    "f0_Hz": (9.0e3, 11.5e3),  # generator frequency window
    "noise_good_pct": 0.5,  # spread of one reading repeated: good below this
    "noise_ok_pct": 1.0,  # usable below this
    "tp4_fill_min": 0.25,  # fraction of the 8-division screen TP4 should fill
    "snr_image": 5.0,  # image signal / noise needed before the image means anything
}
READ_RETRIES = 2
VDIV_STEPS = (0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0)
SCREEN_DIV = 8

# ---------------------------------------------------------------- simulated tank
SIM_NOISE_PCT = 0.3  # % noise per reading (one shot)
SIM_DRIFT_PCT = 0.05  # % uniform change from frame to frame
SIM_SECONDS_PER_READING = 0.04
_B, _C = es.WELLS["B"], es.WELLS["C"]
OBJECTS = {  # name: None (uniform) or (x m, y m, radius m, conductivity / gel)
    "uniform gel (no object)": None,
    "plain water in the centre well (r 20 mm)": (0.0, 0.0, 0.020, 0.1),
    "salt water in the centre well, matched": (0.0, 0.0, 0.020, 1.0),
    "plastic peg in the centre (r 10 mm)": (0.0, 0.0, 0.010, 1e-6),
    "plastic peg at B (towards E2)": (_B[0], _B[1], 0.010, 1e-6),
    "plastic peg at C (towards E6)": (_C[0], _C[1], 0.010, 1e-6),
}


class ScanError(Exception):
    """A problem the user can fix (shown in a message box, not as a traceback)."""


def keys1():
    """The 40 readings (drive_a, drive_b, meas_a, meas_b), 1-based, in scan order."""
    return ea.pattern(1)


# ---------------------------------------------------------------- backends
class HardwareBackend:
    """Real scope and Arduino through eit_acquire.py. fake=True: its simulated test ring (same code path)."""

    def __init__(self, port=None, relay=None, resource=None, fake=False):
        args = SimpleNamespace(
            fake=fake,
            fake_model="tbs",
            relay=relay or None,
            resource=resource or None,
            port=port or None,
        )
        try:
            self.scope, self.idn, self.mux = ea.connect(args)
        except (
            SystemExit
        ) as e:  # eit_acquire stops with a message; turn it into one we can show
            raise ScanError(str(e)) from None
        except Exception as e:
            raise ScanError(f"Could not connect: {e}") from None
        self.fake = fake
        self.simulated = fake
        self.name = "Practice: test ring (simulated scope)" if fake else "Real hardware"
        self.scales: dict = {}
        self.settings0 = {}
        self.shots = 1
        self.autorange = True
        self.events: list[str] = []

    def describe(self):
        via = f" (through {ea.VISA_USED})" if ea.VISA_USED and not self.fake else ""
        return f"scope: {self.idn}{via}\narduino ({self.mux.port}): {self.mux.ident}"

    def settings(self):
        try:
            return ea.read_settings(self.scope)
        except Exception as e:
            raise ScanError(f"The scope stopped answering ({e}).") from None

    def problems(self):
        """Scope settings that would spoil a frame."""
        s = self.settings()
        try:
            tdiv = float(s.get("time per division (s)", "nan"))
        except ValueError:
            tdiv = float("nan")
        if s.get("time per division (s)", "?") == "?":
            return [
                "The scope didn't answer when asked its settings. Check its cable, close any menu on its "
                "screen, then Disconnect and Connect again."
            ]
        if not CHECKS["min_time_per_div"] <= tdiv <= CHECKS["max_time_per_div"]:
            return [
                f"The scope is at {s.get('time per division (s)', '?')} s/div. It needs 1 ms/div (about 100 "
                "cycles of 10 kHz per record, sampled fast enough). Press 'Set up scope'."
            ]
        return []

    def setup_scope(self, ch2_vdiv=1.0):
        trig = ea.PROFILE["trig"]
        cmds = [
            "SELect:CH1 ON",
            "SELect:CH2 ON",
            "CH1:COUPling DC",
            "CH2:COUPling DC",
            "CH1:SCAle 0.02",
            f"CH2:SCAle {ch2_vdiv:g}",
            "CH1:POSition 0",
            "CH2:POSition 0",
            "HORizontal:MAIn:SCAle 1E-3",
            "ACQuire:MODe SAMple",
            f"{trig}:EDGE:SOUrce CH1",
            f"{trig}:EDGE:SLOpe RISe",
            f"{trig}:LEVel 0",
            f"{trig}:MODe AUTO",
        ]
        if trig == "TRIGger:A":
            cmds.append("HORizontal:RECOrdlength 10000")
        try:
            for c in cmds:
                self.scope.write(c)
            if trig == "TRIGger:A":
                ea.PROFILE["npts"] = int(
                    float(self.scope.query("HORizontal:RECOrdlength?"))
                )
        except Exception as e:
            raise ScanError(f"The scope didn't take the settings ({e}).") from None
        return self.settings()

    # one frame ------------------------------------------------------------
    def start_frame(self):
        self.settings0 = self.settings()
        try:
            ea.prepare_transfer(self.scope)
            ea.single_shot(self.scope)
            self.scales = {
                ch: ea.channel_scale(self.scope, ch) for ch in ("CH1", "CH2")
            }
        except Exception as e:
            raise ScanError(
                f"The scope didn't start the frame ({e}). Check the trigger is on CH1 in Auto, "
                "then try again."
            ) from None

    def vdiv(self, ch):
        return float(self.scales[ch]["YMUlt"]) * ea.CODES_PER_DIV

    def _set_vdiv(self, ch, v):
        try:
            self.scope.write(f"{ch}:SCAle {v:g}")
            ea.single_shot(self.scope)
            self.scales[ch] = ea.channel_scale(self.scope, ch)
        except Exception as e:
            raise ScanError(f"Could not change the {ch} range ({e}).") from None

    def _take(self):
        """One acquisition and lock-in, retried if the scope hiccups."""
        last = None
        for _attempt in range(READ_RETRIES + 1):
            try:
                return ea.take_reading(self.scope, self.scales)
            except SystemExit as e:
                raise ScanError(str(e)) from None
            except Exception as e:  # trigger timeout, VISA timeout, USB hiccup
                last = e
                self.events.append(
                    f"scope read failed ({type(e).__name__}), trying again"
                )
                time.sleep(0.3)
                try:
                    self.scope.clear()
                except Exception:
                    pass
        raise ScanError(
            f"The scope stopped answering ({last}). Check its cable and that no menu is open on it, "
            "then Disconnect and Connect again."
        )

    def _read_ranged(self):
        """A reading; a channel off the screen gets the next V/div up and the reading is taken again."""
        r = self._take()
        for _ in range(4):
            hit = [
                ch
                for ch, code in (("CH1", r["code1"]), ("CH2", r["code2"]))
                if code >= ea.CLIP_CODE
            ]
            if not hit or not self.autorange:
                break
            changed = False
            for ch in hit:
                up = [v for v in VDIV_STEPS if v > 1.01 * self.vdiv(ch)]
                if up:
                    self._set_vdiv(ch, up[0])
                    changed = True
                    self.events.append(
                        f"{ch} was off the screen: range raised to {up[0]:g} V/div"
                    )
            if not changed:
                break
            r = self._take()
        r["clipped"] = max(r["code1"], r["code2"]) >= ea.CLIP_CODE
        return r

    def read(self, els):
        try:
            old = self.mux.set(*els)
        except SystemExit as e:
            raise ScanError(f"The Arduino didn't take {els}: {e}") from None
        except OSError as e:
            raise ScanError(
                f"Lost the Arduino ({e}). Check its USB cable, or that the relay is still running, "
                "then Disconnect and Connect again."
            ) from None
        time.sleep(
            ea.SETTLE_DRIVE_S if old is None or old[:2] != els[:2] else ea.SETTLE_MEAS_S
        )
        shots = [self._read_ranged() for _ in range(max(1, int(self.shots)))]
        r = dict(shots[-1])
        if len(shots) > 1:
            z = np.array([s["v"] / s["i"] for s in shots])
            for k in ("v", "i", "tp2_pp", "tp4_pp"):
                r[k] = float(np.mean([s[k] for s in shots]))
            r["shot_spread_pct"] = float(100 * z.std(ddof=1) / abs(z.mean()))
            r["clipped"] = any(s["clipped"] for s in shots)
        r["distortion_pct"] = distortion_pct(r["w2"], r["fs"], r["f0"])
        r["ch1_vdiv"], r["ch2_vdiv"] = self.vdiv("CH1"), self.vdiv("CH2")
        r["events"], self.events = self.events, []
        return r

    def end_frame(self):
        try:
            ea.restore_run(self.scope)
        except Exception:
            pass
        return self.settings()

    def close(self):
        try:
            ea.restore_run(self.scope)
        except Exception:
            pass
        for obj in (self.scope, getattr(self.mux, "ser", None)):
            try:
                if hasattr(obj, "close"):
                    obj.close()  # pyright: ignore[reportOptionalMemberAccess]
            except Exception:
                pass


class SimTankBackend:
    """Simulated tank: eit_sim.py's forward model on a fine mesh, noise per reading, a little drift."""

    simulated = True
    fake = True
    name = "Practice: simulated tank"

    def __init__(
        self, noise_pct=SIM_NOISE_PCT, seconds_per_reading=SIM_SECONDS_PER_READING
    ):
        self.noise_pct = noise_pct
        self.dt = seconds_per_reading
        self.object = "uniform gel (no object)"
        self.rng = np.random.default_rng()
        self.mesh = es.make_mesh(0.0012)
        self.k0 = [tuple(e - 1 for e in k) for k in keys1()]
        self._z = {}
        self.scale = 1.0
        self.gain = ea.GAIN
        self.shots = 1
        self.autorange = True
        self.settings0 = {}

    def describe(self):
        return f"simulated tank: 100 mm, gel 0.38 S/m, 8 electrodes; noise {self.noise_pct:g} % per shot"

    def settings(self):
        return {"time per division (s)": "1.0E-3 (simulated)"}

    def problems(self):
        return []

    def setup_scope(self, ch2_vdiv=1.0):
        return self.settings()

    def z_model(self, name):
        if name not in self._z:
            sig = es.sigma_map(self.mesh)
            obj = OBJECTS[name]
            if obj is not None:
                x, y, r, ratio = obj
                c = self.mesh["cent"]
                sig[np.hypot(c[:, 0] - x, c[:, 1] - y) < r] *= ratio
            U = es.solve_fields(self.mesh, sig)[0]
            z = ei.forward(self.mesh, U, self.k0)[0]
            self._z[name] = dict(zip(self.k0, z))
        return self._z[name]

    def start_frame(self):
        self.scale = 1 + SIM_DRIFT_PCT / 100 * self.rng.standard_normal()
        self.zf = self.z_model(self.object)

    def read(self, els):
        n = max(1, int(self.shots))
        time.sleep(self.dt * n)
        z = self.zf[tuple(e - 1 for e in els)] * self.scale
        z *= 1 + self.noise_pct / 100 / np.sqrt(n) * self.rng.standard_normal()
        i = es.I_DRIVE
        return {
            "v": z * i,
            "i": i,
            "phase_deg": 0.0,
            "f0": ea.F0_NOMINAL,
            "tp2_pp": 2 * i * ea.R_SENSE,
            "tp4_pp": 2 * abs(z * i) * self.gain,
            "code1": 0,
            "code2": 0,
            "clipped": False,
            "distortion_pct": 0.0,
            "ch1_vdiv": None,
            "ch2_vdiv": None,
            "events": [],
            "w1": None,
            "w2": None,
            "fs": None,
        }

    def end_frame(self):
        return self.settings()

    def close(self):
        pass


def distortion_pct(w, fs, f0):
    """TP4 left over after removing its mean and the sine at f0, in % of the sine (rms over rms)."""
    if w is None:
        return float("nan")
    w = np.asarray(w, float)
    n0 = int(round(ea.DROP_CYCLES * fs / f0))
    v = w[n0:]
    n = int(round(int(len(v) * f0 / fs) * fs / f0))
    if n < 10:
        return float("nan")
    v = v[:n] - v[:n].mean()
    a = ea.complex_amplitude(v, fs, f0)
    k = np.arange(n)
    fit = (a * np.exp(2j * np.pi * f0 * k / fs)).real
    amp_rms = abs(a) / np.sqrt(2)
    return (
        float(100 * np.sqrt(np.mean((v - fit) ** 2)) / amp_rms)
        if amp_rms > 0
        else float("nan")
    )


# ---------------------------------------------------------------- frames and sets
@dataclass
class Frame:
    label: str
    keys: list  # 1-based (drive_a, drive_b, meas_a, meas_b)
    z: np.ndarray  # V/I, signed (ohm if the gain is right)
    i: np.ndarray  # drive current, A peak
    tp2_pp: np.ndarray
    tp4_pp: np.ndarray
    distortion: np.ndarray  # %
    clipped: np.ndarray  # bool
    gain: float
    simulated: bool
    path: Path | None = None
    seconds: float = 0.0
    note: str = ""
    extra: dict = field(default_factory=dict)


def frame_checks(f: Frame, ring=False):
    """Numbers for the status panel: (name, value text, ok True/False/None)."""
    out = []
    zabs = np.abs(f.z)
    rec = reciprocity_pct(f.keys, f.z)
    out.append(("reciprocity", f"{rec:.2f} %", rec <= CHECKS["reciprocity_pct"]))
    if np.isfinite(f.i).all():
        i_ma = 1e3 * f.i.mean()
        off = abs(i_ma / CHECKS["drive_mA"] - 1)
        out.append(
            (
                "drive current",
                f"{i_ma:.3f} mA peak (design {CHECKS['drive_mA']:g})",
                off <= CHECKS["drive_tol"],
            )
        )
    if np.isfinite(f.distortion).any():
        d = float(np.nanmedian(f.distortion))
        out.append(("TP4 distortion", f"{d:.1f} %", d <= CHECKS["distortion_pct"]))
    nclip = int(f.clipped.sum())
    out.append(("clipped readings", str(nclip), nclip == 0))
    if ring:
        spread = 100 * zabs.std() / zabs.mean()
        out.append(
            (
                "ring spread",
                f"{spread:.2f} % (aim < {CHECKS['ring_spread_pct']:g} %)",
                spread <= CHECKS["ring_spread_pct"],
            )
        )
        out.append(
            (
                "real chain gain",
                f"{f.gain * zabs.mean() / ea.RING_VI_OHM:.1f} (set {f.gain:g})",
                None,
            )
        )
    return out


def reciprocity_pct(keys, z):
    by = dict(zip(map(tuple, keys), np.abs(z)))
    errs = [
        abs(v - by[k[2:] + k[:2]]) / v
        for k, v in by.items()
        if k[2:] + k[:2] in by and v
    ]
    return 100 * float(np.median(errs)) if errs else float("nan")


def set_stats(frames):
    """Average over frames with the same readings: mean z, standard error, spread % per reading."""
    Z = np.array([f.z for f in frames])
    mean = Z.mean(0)
    if len(frames) > 1:
        sd = Z.std(0, ddof=1)
        spread = 100 * sd / np.abs(mean)
        sem = sd / np.sqrt(len(frames))
    else:
        spread = np.full(Z.shape[1], np.nan)
        sem = np.full(Z.shape[1], np.nan)
    return {
        "n": len(frames),
        "mean": mean,
        "sem": sem,
        "spread_pct": spread,
        "median_spread_pct": float(np.nanmedian(spread))
        if len(frames) > 1
        else float("nan"),
    }


# ---------------------------------------------------------------- images
class Imager:
    """eit_image.py's reconstruction on its coarse mesh, for any subset of the 40 readings."""

    def __init__(self):
        self.mesh, U, self.el_ang = ei.coarse_model()
        self.k0 = [tuple(e - 1 for e in k) for k in keys1()]
        Z, J = ei.forward(self.mesh, U, self.k0)
        self.Z_uniform = Z
        self.S = J / Z[:, None]
        self.lam = ei.choose_lambda(self.k0)

    def image(self, y, idx=None):
        """Conductivity change per mesh element from y = (object - baseline) / baseline for readings idx."""
        idx = np.arange(len(y)) if idx is None else np.asarray(idx)
        return es.reconstruct(self.S[idx], np.asarray(y, float), self.lam)

    def expected_pattern(self, ring=False):
        """Reading / mean for a uniform tank (or the test ring)."""
        if ring:
            return np.ones(len(self.k0))
        z = np.abs(self.Z_uniform)
        return z / z.mean()


def difference(base_mean, obj_z, idx=None):
    """(object - baseline) / baseline per reading, as eit_image.py."""
    b = base_mean if idx is None else base_mean[idx]
    return (obj_z - b) / b


def image_snr(y, base_stats, n_obj, obj_spread=None):
    """rms of the change against the noise expected on it from the frame-to-frame spread (%)."""
    s = base_stats["median_spread_pct"]
    if obj_spread is not None and np.isfinite(obj_spread):
        s = np.sqrt(0.5 * (s**2 + obj_spread**2)) if np.isfinite(s) else obj_spread
    if not np.isfinite(s) or s <= 0:
        return float("nan")
    noise = s / 100 * np.sqrt(1 / base_stats["n"] + 1 / max(n_obj, 1))
    return float(np.sqrt(np.mean(np.asarray(y) ** 2)) / noise)


# ---------------------------------------------------------------- saving and loading
def safe_label(label):
    return (
        "".join(
            ch if (ch.isascii() and ch.isalnum()) or ch in "-_" else "_"
            for ch in label.strip()
        )
        or "frame"
    )


def next_path(folder: Path, label: str):
    folder.mkdir(parents=True, exist_ok=True)
    safe = safe_label(label)
    k = 1
    while any(
        (folder / f"{safe}_{k:02d}{ext}").exists() for ext in (".csv", "_raw.npz")
    ):
        k += 1
    return folder / f"{safe}_{k:02d}.csv"


def _replace(src, dst, tries=15):
    """os.replace, tried again for a few seconds: on Windows a virus scanner or OneDrive can hold a file
    that was just written."""
    for k in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if k == tries - 1:
                raise
            time.sleep(0.2)


def save_frame(f: Frame, folder: Path, waveforms=None, settings0=None, ring=False):
    """CSV (+ _raw.npz) written to a temporary name first, then renamed: a crash never leaves half a file."""
    path = next_path(folder, f.label)
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["drive_a", "drive_b", "meas_a", "meas_b", "v", "i"])
            for k, z, i in zip(f.keys, f.z, f.i):
                w.writerow([*k, f"{z * i:.6e}", f"{i:.6e}"])
        if waveforms is not None:
            raw = path.with_name(path.stem + "_raw.npz")
            raw_tmp = path.with_name(path.stem + "_raw.tmp.npz")
            np.savez_compressed(
                raw_tmp,
                readings=np.array(f.keys),
                w1=np.array(waveforms["w1"]),
                w2=np.array(waveforms["w2"]),
                fs=waveforms["fs"],
                f0=np.array(waveforms["f0"]),
                gain=f.gain,
                r_sense=ea.R_SENSE,
                settings=np.array([f"{k}: {v}" for k, v in (settings0 or {}).items()]),
            )
            _replace(raw_tmp, raw)
        _replace(tmp, path)  # the CSV last: if it exists, the frame is complete
    except OSError as e:
        for p in (tmp, path.with_name(path.stem + "_raw.tmp.npz")):
            try:
                p.unlink()
            except OSError:
                pass
        raise ScanError(
            f"Could not save the frame in {folder} ({e.strerror or e}). Is the disk full, or the folder "
            "read-only? Nothing was overwritten."
        ) from None
    log = folder / "log.csv"
    new = not log.exists()
    try:
        with open(log, "a", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(
                    [
                        "time",
                        "file",
                        "pattern",
                        "readings",
                        "seconds",
                        "drive_mA",
                        "median_abs_VI_ohm",
                        "reciprocity_pct",
                        "clipped",
                        "ch2_V_per_div",
                        "note",
                    ]
                )
            w.writerow(
                [
                    datetime.now().isoformat(timespec="seconds"),
                    path.name,
                    "adjacent",
                    len(f.keys),
                    f"{f.seconds:.0f}",
                    f"{1e3 * f.i.mean():.4f}",
                    f"{np.median(np.abs(f.z)):.4f}",
                    f"{reciprocity_pct(f.keys, f.z):.3f}",
                    int(f.clipped.sum()),
                    (settings0 or {}).get("CH2 volts per division", "?"),
                    ("ring; " if ring else "") + f.note,
                ]
            )
    except (
        Exception
    ):  # log.csv open in Excel, odd characters in a note: the frame itself is saved
        pass
    f.path = path
    return path


def load_frame(path, label=None):
    """A saved CSV back as a Frame (only full 40-reading adjacent frames)."""
    try:
        fr = ei.read_frame(path)  # {0-based key: v/i}
    except Exception as e:  # missing columns, short rows, i = 0, unreadable file
        raise ScanError(
            f"{Path(path).name} is not a frame CSV ({type(e).__name__}: {e})."
        ) from None
    ks = keys1()
    k0 = [tuple(e - 1 for e in k) for k in ks]
    missing = [k for k in k0 if k not in fr]
    if missing:
        raise ScanError(
            f"{Path(path).name} is not a full adjacent frame ({len(missing)} readings missing)."
        )
    z = np.array([fr[k] for k in k0])
    if not np.isfinite(z).all():
        raise ScanError(
            f"{Path(path).name} has nan readings (taken at too short a time/div?)."
        )
    cur = {}
    with open(path, newline="") as fh:  # the drive current, if the file has it
        for r in csv.DictReader(fh):
            try:
                key = tuple(
                    int(r[c]) - 1 for c in ("drive_a", "drive_b", "meas_a", "meas_b")
                )
                cur[key] = float(r["i"])
            except (ValueError, KeyError, TypeError):
                pass
    i = np.array([cur.get(k, np.nan) for k in k0])
    nan = np.full(len(ks), np.nan)
    return Frame(
        label or label_of(Path(path)),
        ks,
        z,
        i,
        nan,
        nan,
        nan,
        np.zeros(len(ks), bool),
        float("nan"),
        False,
        Path(path),
    )


def label_of(path: Path):
    """'water_03.csv' -> 'water'."""
    lab, _, nn = path.stem.rpartition("_")
    return lab if lab and nn.isdigit() else path.stem


def load_session(folder):
    """Every frame in a session folder, grouped by label. Returns (sets, problems)."""
    sets, problems = {}, []
    for p in sorted(Path(folder).glob("*.csv")):
        if p.name == "log.csv":
            continue
        try:
            f = load_frame(p)
        except Exception as e:
            problems.append(str(e))
            continue
        sets.setdefault(f.label, []).append(f)
    return sets, problems


def session_folder(session, simulated, data_dir=DATA_DIR):
    """Real frames in data/<session>/, practice frames in data/practice/<session>/ so they never mix."""
    session = (
        safe_label(session)
        if session.strip()
        else datetime.now().strftime("S_%Y-%m-%d")
    )
    return Path(data_dir) / ("practice" if simulated else "") / session


def append_session_log(folder: Path, text: str):
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / "session_log.txt", "a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {text}\n")
    except OSError:
        pass


def free_space_mb(folder):
    """Free space where the data goes, in MB (nan if it can't be read)."""
    import shutil

    p = Path(folder)
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free / 1e6
    except OSError:
        return float("nan")


# ---------------------------------------------------------------- one frame
def run_frame(
    backend, label, gain, folder, note="", ring=False, stop=None, on_reading=None
):
    """Take one 40-reading frame. on_reading(k, key, reading) after each reading; stop: threading.Event.
    Returns the saved Frame, or None if stopped (a partial frame is not saved)."""
    ea.GAIN = gain
    if hasattr(backend, "gain"):
        backend.gain = gain
    probs = backend.problems()
    if probs:
        raise ScanError("\n".join(probs))
    ks = keys1()
    res, t0 = [], time.time()
    backend.start_frame()
    try:
        for k, els in enumerate(ks):
            if stop is not None and stop.is_set():
                return None
            r = backend.read(els)
            res.append(r)
            if on_reading:
                on_reading(k, els, r)
    finally:
        backend.end_frame()
    i = np.array([r["i"] for r in res])
    z = np.array([r["v"] for r in res]) / i
    f = Frame(
        label,
        ks,
        z,
        i,
        np.array([r["tp2_pp"] for r in res]),
        np.array([r["tp4_pp"] for r in res]),
        np.array([r["distortion_pct"] for r in res]),
        np.array([r["clipped"] for r in res]),
        gain,
        backend.simulated,
        seconds=time.time() - t0,
        note=note,
    )
    wav = None
    if res[0].get("w1") is not None:
        wav = {
            "w1": [r["w1"] for r in res],
            "w2": [r["w2"] for r in res],
            "fs": res[0]["fs"],
            "f0": [r["f0"] for r in res],
        }
    if getattr(backend, "shots", 1) > 1:
        f.note = (
            f.note + "; " if f.note else ""
        ) + f"{backend.shots} shots per reading"
    save_frame(f, folder, wav, getattr(backend, "settings0", None), ring)
    return f


# ---------------------------------------------------------------- checks before taking data
@dataclass
class Check:
    name: str
    status: str  # "pass", "warn", "fail", "skip"
    text: str
    advice: str = ""
    value: float | None = None


def bench_readings(backend, els=(1, 2, 3, 4), n=10, stop=None, on_reading=None):
    """The same reading n times in a row (no file saved)."""
    probs = backend.problems()
    if probs:
        raise ScanError("\n".join(probs))
    out = []
    backend.start_frame()
    try:
        for j in range(n):
            if stop is not None and stop.is_set():
                break
            r = backend.read(els)
            out.append(r)
            if on_reading:
                on_reading(j, els, r)
    finally:
        backend.end_frame()
    if len(out) < 2:
        raise ScanError("Stopped before two readings were taken.")
    return out


def check_scope(backend):
    if isinstance(backend, SimTankBackend):
        return Check("Scope settings", "pass", "simulated tank, no scope")
    probs = backend.problems()
    if probs:
        return Check("Scope settings", "fail", probs[0], "Press 'Set up scope'.")
    s = backend.settings()
    notes = []
    for ch in ("CH1", "CH2"):
        c = s.get(f"{ch} coupling", "?").upper()
        if c not in ("DC", "?", "SIMULATED"):
            notes.append(f"{ch} coupling is {c}")
    mode = s.get("acquire mode", "?").upper()
    if mode.startswith(("PEAK", "ENV")):
        notes.append(f"acquire mode is {mode}")
    text = (
        f"{s.get('time per division (s)', '?')} s/div, CH1 {s.get('CH1 volts per division', '?')} V/div, "
        f"CH2 {s.get('CH2 volts per division', '?')} V/div"
    )
    if notes:
        return Check(
            "Scope settings",
            "warn",
            text + "; " + ", ".join(notes),
            "Press 'Set up scope' to put them back.",
        )
    return Check("Scope settings", "pass", text)


def check_mux(backend):
    if isinstance(backend, SimTankBackend):
        return Check("Arduino and multiplexers", "pass", "simulated, no Arduino")
    pats = [(a, a % 8 + 1, (a + 1) % 8 + 1, (a + 2) % 8 + 1) for a in range(1, 9)]
    t0 = time.time()
    for els in pats:
        try:
            backend.mux.set(*els)
        except (SystemExit, OSError) as e:
            return Check(
                "Arduino and multiplexers",
                "fail",
                f"no proper answer to {els}: {e}",
                "Is eit_mux.ino loaded, the Serial Monitor closed, and the relay (if used) running?",
            )
    dt = (time.time() - t0) / len(pats)
    return Check(
        "Arduino and multiplexers",
        "pass",
        f"{backend.mux.ident}; 8 settings answered, {1e3 * dt:.0f} ms each",
    )


def check_drive(rs):
    i_ma = 1e3 * float(np.mean([r["i"] for r in rs]))
    tp2 = float(np.mean([r["tp2_pp"] for r in rs]))
    f0 = float(np.mean([r["f0"] for r in rs]))
    lo, hi = CHECKS["f0_Hz"]
    design = CHECKS["drive_mA"]
    text = f"TP2 {1e3 * tp2:.1f} mV pp = {i_ma:.3f} mA peak (design {design:g}), {f0 / 1e3:.2f} kHz"
    advice = (
        "TP2 should be about 99 mV pp with 10 V pp from the generator (High Z). Check that CH1 is on the top "
        "of the 100 ohm resistor with its ground clip on circuit ground, the generator amplitude, and the "
        "10 kohm resistor."
    )
    if any(r.get("code1", 0) >= ea.CLIP_CODE for r in rs):
        return Check(
            "Drive current (TP2)",
            "fail",
            text + "; CH1 off the screen",
            "CH1 is far bigger than TP2 should be. " + advice,
        )
    if not lo <= f0 <= hi:
        return Check(
            "Drive current (TP2)", "fail", text, "Set the generator to 10 kHz (sine)."
        )
    off = abs(i_ma / design - 1)
    if (
        not 0.5 * design <= i_ma <= 2 * design
    ):  # zero current (CH1 not on TP2) fails too
        return Check("Drive current (TP2)", "fail", text, advice, i_ma)
    if off > CHECKS["drive_tol"]:
        return Check("Drive current (TP2)", "warn", text, advice, i_ma)
    return Check("Drive current (TP2)", "pass", text, "", i_ma)


def check_tp4(rs):
    tp4 = float(np.mean([r["tp4_pp"] for r in rs]))
    d = np.array([r.get("distortion_pct", np.nan) for r in rs], float)
    dmed = float(np.nanmedian(d)) if np.isfinite(d).any() else float("nan")
    vdiv = rs[-1].get("ch2_vdiv")
    fill = tp4 / (SCREEN_DIV * vdiv) if vdiv else float("nan")
    text = f"TP4 {tp4:.2f} V pp"
    if np.isfinite(dmed):
        text += f", distortion {dmed:.1f} %"
    if np.isfinite(fill):
        text += f", fills {100 * fill:.0f} % of the screen at {vdiv:g} V/div"
    if any(r.get("clipped") for r in rs):
        return Check(
            "Amplifier output (TP4)",
            "fail",
            text + "; off the screen",
            "TP4 is bigger than the largest scope range, or the amplifier is at its rails. Check the gain and the supplies.",
        )
    if np.isfinite(dmed) and dmed > CHECKS["distortion_pct"]:
        return Check(
            "Amplifier output (TP4)",
            "fail",
            text,
            "TP4 is not a clean sine: the amplifier clips or slews (a 741 slews into a triangle above about "
            "15 V pp at 10 kHz). Check the supplies and the gain; TP4 should be near 3 V pp.",
        )
    if np.isfinite(fill) and fill < CHECKS["tp4_fill_min"]:
        best = (
            min(v for v in VDIV_STEPS if v * SCREEN_DIV * 0.8 >= tp4)
            if tp4 <= VDIV_STEPS[-1] * 6
            else VDIV_STEPS[-1]
        )
        return Check(
            "Amplifier output (TP4)",
            "warn",
            text,
            f"Small on the screen, so the readings are coarse. Use CH2 at {best:g} V/div ('Set up scope' with that number).",
        )
    return Check("Amplifier output (TP4)", "pass", text)


def check_noise(rs):
    z = np.array([r["v"] / r["i"] for r in rs])
    spread = float(100 * z.std(ddof=1) / abs(z.mean()))
    text = f"{spread:.2f} % spread over {len(rs)} readings of the same pair"
    if spread <= CHECKS["noise_good_pct"]:
        return Check("Reading noise", "pass", text, "", spread)
    advice = (
        "Look for a ground loop (Arduino and scope on one computer without a USB isolator, a charger plugged "
        "in), loose clips, long bundled leads; or average more shots per reading."
    )
    if spread <= CHECKS["noise_ok_pct"]:
        return Check("Reading noise", "warn", text, advice, spread)
    return Check("Reading noise", "fail", text, advice, spread)


def check_ring(f: Frame):
    zabs = np.abs(f.z)
    spread = float(100 * zabs.std() / zabs.mean())
    gain = float(f.gain * zabs.mean() / ea.RING_VI_OHM)
    rec = reciprocity_pct(f.keys, f.z)
    text = f"spread {spread:.2f} %, reciprocity {rec:.2f} %, real chain gain {gain:.1f} (set {f.gain:g})"
    if spread <= CHECKS["ring_spread_pct"] and rec <= CHECKS["reciprocity_pct"]:
        return Check("Test ring frame", "pass", text, "", gain)
    k = int(np.argmax(np.abs(zabs / zabs.mean() - 1)))
    worst = f"Worst: drive {f.keys[k][:2]}, measure {f.keys[k][2:]}."
    if spread <= CHECKS["ring_spread_fail_pct"] and rec <= CHECKS["reciprocity_pct"]:
        return Check(
            "Test ring frame",
            "warn",
            text,
            f"A few % can be the resistors themselves (5 % parts): measure the eight with the ohmmeter. {worst}",
            gain,
        )
    return Check(
        "Test ring frame",
        "fail",
        text,
        f"Eight equal resistors should give 40 equal readings. {worst} Check the ring by hand, then the "
        "multiplexer wiring.",
        gain,
    )


def check_tank(frames):
    st = set_stats(frames)
    s = st["median_spread_pct"]
    rec = float(np.median([reciprocity_pct(f.keys, f.z) for f in frames]))
    text = f"frame-to-frame spread {s:.2f} % over {st['n']} frames, reciprocity {rec:.2f} %"
    if s <= CHECKS["spread_pct"] and rec <= CHECKS["reciprocity_pct"]:
        return Check("Tank repeatability", "pass", text, "", s)
    return Check(
        "Tank repeatability",
        "fail" if s > 2 * CHECKS["spread_pct"] else "warn",
        text,
        "Frames of an unchanged tank should agree to well under 1 %. Wait for the gel to settle, keep the leads "
        "still, check the electrodes are firmly in, and check the reading noise first.",
        s,
    )


def usb_backend_check():
    """pyvisa-py reaches a USB scope (TBS 1052B) through pyusb, which needs a libusb library:
    the system's if there is one (Homebrew), else the copy in the libusb-package wheel."""
    name, fix = (
        "USB for the scope",
        "Run 'Setup (run once)' again, or: python -m pip install pyusb libusb-package",
    )
    try:
        import usb.core
    except ImportError:
        return Check(name, "warn", "pyusb missing, so a TBS on USB won't be seen", fix)
    try:
        usb.core.find()
        return Check(name, "pass", "pyusb with this computer's libusb")
    except Exception:  # NoBackendError: no system libusb, try the bundled one
        pass
    try:
        import libusb_package  # pyright: ignore[reportMissingImports]

        libusb_package.find()
        return Check(name, "pass", "pyusb with libusb-package")
    except Exception as e:  # ImportError, or the bundled library didn't load
        return Check(
            name,
            "warn",
            f"no libusb found ({type(e).__name__}), so a TBS on USB won't be seen",
            fix,
        )


def environment_report(data_dir=DATA_DIR):
    """Software, drivers and disk space on this computer."""
    out = []
    ok = sys.version_info >= (3, 9)
    out.append(
        Check(
            "Python",
            "pass" if ok else "fail",
            f"{platform.python_version()} at {sys.executable}",
            "" if ok else "Install Python 3.9 or newer from python.org.",
        )
    )
    for mod, pipname, need, what in (
        ("numpy", "numpy", True, "numbers"),
        ("scipy", "scipy", True, "the image model"),
        ("matplotlib", "matplotlib", True, "the plots"),
        ("tkinter", None, True, "the window"),
        ("pyvisa", "pyvisa", False, "talking to the scope"),
        ("serial", "pyserial", False, "an Arduino on this computer"),
    ):
        try:
            m = importlib.import_module(mod)
            ver = getattr(m, "__version__", "") or str(getattr(m, "TkVersion", ""))
            out.append(Check(mod, "pass", f"{ver} ({what})"))
        except ImportError:
            fix = (
                f"Run 'Setup (run once)' again, or: python -m pip install {pipname}"
                if pipname
                else "Reinstall Python from python.org with 'tcl/tk and IDLE' ticked."
            )
            out.append(Check(mod, "fail" if need else "warn", f"missing ({what})", fix))
    if sys.platform != "win32":  # Windows talks USB through TekVISA or NI-VISA instead
        out.append(usb_backend_check())
    try:
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            rm = ea.resource_manager()
            res = list(rm.list_resources())
        visa = ea.visa_name(rm)
        found = [r for r in res if not r.upper().startswith("ASRL")] or "none"
        tek = [r for r in res if any(v in r.lower() for v in ea.TEK_IN_RESOURCE)]
        if sys.platform == "win32" and visa == "pyvisa-py":
            out.append(
                Check(
                    "VISA (scope driver)",
                    "warn",
                    "no TekVISA or NI-VISA that works with this Python, so no scope on USB",
                    ea.VISA_NOTE
                    + " Fine if this computer only runs the Arduino relay.",
                )
            )
        else:
            status = (
                "pass"
                if tek or any(r.upper().startswith("GPIB") for r in res)
                else "warn"
            )
            out.append(
                Check(
                    "VISA (scope driver)",
                    status,
                    f"{visa}; instruments: {found}",
                    ""
                    if status == "pass"
                    else "No scope seen: is it on and finished starting, with the USB cable in the square port"
                    " on the back? Close OpenChoice Desktop if it's open.",
                )
            )
    except Exception as e:
        out.append(
            Check(
                "VISA (scope driver)",
                "warn",
                f"not working: {e}",
                "On Windows the scope needs TekVISA (comes with OpenChoice Desktop) or NI-VISA."
                " Run 'Setup (run once)' again.",
            )
        )
    ports = find_arduino_ports()
    out.append(
        Check(
            "Arduino port",
            "pass" if ports else "warn",
            ", ".join(ports) if ports else "none on this computer",
            ""
            if ports
            else "Fine if the Arduino is on the other computer (relay). Otherwise plug it in.",
        )
    )
    mb = free_space_mb(data_dir)
    out.append(
        Check(
            "Disk space",
            "pass" if mb > 1000 else ("warn" if mb > 200 else "fail"),
            f"{mb / 1e3:.1f} GB free where the data goes",
            ""
            if mb > 1000
            else "Free some space: each real frame with waveforms is about 1 MB.",
        )
    )
    return out


def find_arduino_ports():
    try:
        from serial.tools import list_ports

        return [p.device for p in list_ports.comports() if p.vid in ea.ARDUINO_VIDS]
    except ImportError:
        import glob

        return sorted(p for g in ea.SERIAL_GLOBS for p in glob.glob(g))


# ---------------------------------------------------------------- self-test
def take(*args, **kw) -> Frame:
    """run_frame that must give a frame (self-test only)."""
    f = run_frame(*args, **kw)
    assert f is not None
    return f


def selftest():
    tmp = Path(tempfile.mkdtemp(prefix="eit_scan_test_"))
    ok = True

    def check(name, cond, text):
        nonlocal ok
        ok &= bool(cond)
        print(f"  [{'ok' if cond else 'FAIL'}] {name}: {text}")

    print("simulated tank")
    sim = SimTankBackend(seconds_per_reading=0.0)
    folder = session_folder("test", True, tmp)
    base = [take(sim, "baseline", 242.0, folder) for _ in range(3)]
    bs = set_stats(base)
    check(
        "baseline spread",
        0.1 < bs["median_spread_pct"] < 0.6,
        f"{bs['median_spread_pct']:.2f} % (noise set to {sim.noise_pct} %)",
    )
    im = Imager()
    meas = np.abs(bs["mean"]) / np.abs(bs["mean"]).mean()
    r = np.corrcoef(meas, im.expected_pattern())[0, 1]
    check("uniform tank gives the U-shape", r > 0.99, f"r = {r:.4f}")
    sim.object = "plain water in the centre well (r 20 mm)"
    obj = [take(sim, "water", 242.0, folder) for _ in range(2)]
    os_ = set_stats(obj)
    y = difference(bs["mean"], os_["mean"])
    img = im.image(y)
    (ex, ey), sgn = es.localize(im.mesh, img)
    check(
        "water well found in the centre",
        np.hypot(ex, ey) < 0.010 and sgn < 0,
        f"at ({1e3 * ex:.1f}, {1e3 * ey:.1f}) mm, {'less' if sgn < 0 else 'more'} conductive",
    )
    snr = image_snr(y, bs, os_["n"], os_["median_spread_pct"])
    check(
        "image well above noise",
        snr > CHECKS["snr_image"],
        f"signal / noise = {snr:.0f}",
    )
    idx = np.arange(15)
    part = im.image(difference(bs["mean"], obj[0].z[idx], idx), idx)
    check("partial frame image", np.isfinite(part).all(), f"{len(part)} elements")
    sim.object = "uniform gel (no object)"
    nul = [take(sim, "nothing", 242.0, folder) for _ in range(2)]
    ns = set_stats(nul)
    snr0 = image_snr(difference(bs["mean"], ns["mean"]), bs, 2, ns["median_spread_pct"])
    check("no object gives signal / noise near 1", snr0 < 3, f"{snr0:.1f}")
    sim.shots = 4
    rs = bench_readings(sim, n=10)
    for c in (
        check_scope(sim),
        check_mux(sim),
        check_drive(rs),
        check_tp4(rs),
        check_noise(rs),
    ):
        check(c.name, c.status == "pass", c.text)
    sim.shots = 1
    c = check_tank(base)
    check(c.name, c.status == "pass", c.text)
    sets, probs = load_session(folder)
    check(
        "session reloads",
        sorted(sets) == ["baseline", "nothing", "water"]
        and len(sets["baseline"]) == 3
        and not probs,
        str({k: len(v) for k, v in sets.items()}),
    )
    check(
        "CSV reads back",
        np.allclose(sets["baseline"][0].z, base[0].z, rtol=1e-5)
        and np.allclose(sets["baseline"][0].i, base[0].i),
        "same V/I and drive current",
    )
    check(
        "no temporary files left",
        not list(folder.glob("*.tmp")),
        f"{len(list(folder.glob('*.csv')))} CSVs",
    )

    print("test ring through eit_acquire.py (simulated scope and Arduino)")
    hw = HardwareBackend(fake=True)
    hw.setup_scope(1.0)
    rfold = session_folder("test_ring", True, tmp)
    for c in (check_mux(hw), check_scope(hw)):
        check(c.name, c.status == "pass", c.text)
    f = take(hw, "ring", 242.0, rfold, ring=True)
    c = check_ring(f)
    check(c.name, c.status == "pass" and abs((c.value or 0) - 242) < 2, c.text)
    fp = Path(str(f.path))
    check("raw waveforms saved", fp.with_name(fp.stem + "_raw.npz").exists(), fp.name)
    rs = bench_readings(hw, n=8)
    for c in (check_drive(rs), check_tp4(rs), check_noise(rs)):
        check(c.name, c.status == "pass", c.text)

    # auto-range: a real gain of 2000 puts TP4 at 25 V pp, off the screen at 1 V/div
    ea.GAIN = 2000.0
    rs = bench_readings(hw, n=3)
    zz = np.array([r["v"] / r["i"] for r in rs])
    ev = [e for r in rs for e in r["events"]]
    check(
        "auto-range",
        not any(r["clipped"] for r in rs)
        and abs(abs(zz.mean()) - ea.RING_VI_OHM) < 0.05
        and bool(ev),
        f"{'; '.join(ev)}; |V/I| {abs(zz.mean()):.3f} ohm, CH2 now {rs[-1]['ch2_vdiv']:g} V/div",
    )
    ea.GAIN = 242.0
    hw.setup_scope(1.0)

    # a failed read is retried
    real_take, calls = ea.take_reading, {"n": 0}

    def flaky(scope, scales):
        calls["n"] += 1
        if calls["n"] == 1:
            raise TimeoutError("simulated trigger timeout")
        return real_take(scope, scales)

    ea.take_reading = flaky
    try:
        rs = bench_readings(hw, n=2)
        ev = [e for r in rs for e in r["events"]]
        check(
            "retry after a failed read",
            any("trying again" in e for e in ev),
            "; ".join(ev),
        )
    finally:
        ea.take_reading = real_take
    hw.shots = 3
    rs = bench_readings(hw, n=2)
    check(
        "shots per reading",
        "shot_spread_pct" in rs[0],
        f"shot-to-shot {rs[0].get('shot_spread_pct', float('nan')):.3f} %",
    )
    hw.shots = 1
    hw.scope.tdiv = 50e-6
    try:
        run_frame(hw, "ring", 242.0, rfold)
        check("50 us/div refused", False, "frame was taken")
    except ScanError as e:
        check("50 us/div refused", True, str(e).splitlines()[0][:70] + " ...")
    hw.close()

    print("edge cases")

    class _Bottom:  # a scope trace clipped only at the bottom of the screen
        def write(self, _cmd):
            pass

        def query_binary_values(self, *_a, **_k):
            return np.array([-128, -120, 40, 90], dtype=np.int8)

    _, code = ea.read_channel(_Bottom(), "CH2", {"YOFf": 0, "YMUlt": 0.04, "YZEro": 0})
    check("clipping at the bottom is seen", code >= ea.CLIP_CODE, f"code {code}")
    zero = [dict(r, i=1e-7, tp2_pp=2e-5) for r in rs]
    c = check_drive(zero)
    check("no drive current fails", c.status == "fail", c.text)
    hw = HardwareBackend(
        fake=True
    )  # a ring of 5 % resistors: readings spread, reciprocity still holds
    hw.setup_scope(1.0)
    hw.scope.RING = np.array([105.0, 95.0, 104.0, 97.0, 100.0, 103.0, 96.0, 100.0])
    c = check_ring(take(hw, "ring_5pct", 242.0, rfold, ring=True))
    hw.close()
    check("5 % resistors give a warning, not a fail", c.status == "warn", c.text)
    check(
        "labels become plain ASCII",
        safe_label("peg Ω centre") == "peg___centre",
        safe_label("peg Ω centre"),
    )
    f2 = Frame(
        "note",
        base[0].keys,
        base[0].z,
        base[0].i,
        base[0].tp2_pp,
        base[0].tp4_pp,
        base[0].distortion,
        base[0].clipped,
        242.0,
        True,
        note="ring 100 Ω, 25 °C",
    )
    p2 = save_frame(f2, folder)
    check(
        "odd characters in a note",
        p2.exists() and "Ω" in (folder / "log.csv").read_text(encoding="utf-8"),
        p2.name,
    )

    print("software on this computer")
    for c in environment_report(tmp):
        print(f"  [{c.status}] {c.name}: {c.text}")
    print("all checks passed" if ok else "SOME CHECKS FAILED", f"(test files in {tmp})")
    return ok


if __name__ == "__main__":
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        sys.exit(0 if selftest() else 1)
    ap.print_help()
