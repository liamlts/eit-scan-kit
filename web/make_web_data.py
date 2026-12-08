#!/usr/bin/env python3
"""Write practice_data.js for the browser practice page, from the scan kit's own code.

The page does no physics of its own. Everything it needs comes from here:
  - the simulated tank's 40 readings for each tank choice (eit_scan.SimTankBackend.z_model: eit_sim's
    forward model on the fine mesh), and its noise and drift per frame;
  - the image model (eit_scan.Imager: eit_image's coarse mesh, the sensitivity S = J / Z of each
    reading, the NOSER lambda) and the uniform-tank pattern;
  - the thresholds the scan window uses (eit_scan.CHECKS).

Run it again after changing the model, the tank choices or the checks:

  .venv/bin/python web/make_web_data.py        (Windows: .venv\\Scripts\\python web\\make_web_data.py)
"""

import base64
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "app"))
import eit_acquire as ea  # noqa: E402  # pyright: ignore[reportMissingImports]
import eit_scan as sc  # noqa: E402  # pyright: ignore[reportMissingImports]

OUT = HERE / "practice_data.js"


def f32(a):
    """A float array as base64 little-endian float32 (a third the size of JSON numbers)."""
    return base64.b64encode(np.ascontiguousarray(a, dtype="<f4").tobytes()).decode()


def r(a, nd=4):
    return [round(float(v), nd) for v in np.ravel(a)]


def main():
    print("image model ...", flush=True)
    im = sc.Imager()
    m = im.mesh
    print("simulated tank (one forward solve per tank choice) ...", flush=True)
    tank = sc.SimTankBackend()
    objects = []
    for name in sc.OBJECTS:
        z = tank.z_model(name)
        objects.append({"name": name, "z": [float(z[k]) for k in tank.k0]})
        print("  ", name, flush=True)
    data = {
        "made_by": "web/make_web_data.py from the EIT scan kit",
        "keys": [list(k) for k in sc.keys1()],
        "objects": objects,
        "sim": {
            "noise_pct": sc.SIM_NOISE_PCT,
            "drift_pct": sc.SIM_DRIFT_PCT,
            "seconds_per_reading": sc.SIM_SECONDS_PER_READING,
            "i_drive": sc.es.I_DRIVE,
        },
        "checks": {
            k: sc.CHECKS[k]
            for k in (
                "spread_pct",
                "reciprocity_pct",
                "drive_mA",
                "drive_tol",
                "snr_image",
            )
        },
        "image": {
            "lam": float(im.lam),
            "nodes_mm": r(1e3 * m["p"], 3),
            "tris": [int(v) for v in np.ravel(m["t"])],
            "area_mm2": r(1e6 * m["area"], 4),
            "cent_mm": r(1e3 * m["cent"], 3),
            "S_f32": f32(im.S),
            "n_tri": int(len(m["t"])),
            "el_ang": r(im.el_ang, 6),
            "expected": r(im.expected_pattern(False), 6),
            "colors": ["#2a78d6", "#f0efec", "#e34948"],  # eit_sim.DIV
        },
        "tank_r_mm": 1e3 * sc.es.R,
        "well_r_mm": 20.0,
        "gain": ea.GAIN,
    }
    text = (
        "// Made by web/make_web_data.py from the EIT scan kit's own model. Don't edit: run that again.\n"
        "window.EIT_DATA = " + json.dumps(data, separators=(",", ":")) + ";\n"
    )
    OUT.write_text(text)
    print(
        f"wrote {OUT} ({OUT.stat().st_size / 1e3:.0f} kB): {len(objects)} tank choices, "
        f"{data['image']['n_tri']} triangles, lambda {im.lam:.3g}"
    )


if __name__ == "__main__":
    main()
