// The scan kit's maths for the browser practice page, step for step as in the kit:
//   simulated tank          app/eit_scan.py SimTankBackend (start_frame, read)
//   set statistics          app/eit_scan.py set_stats, difference, image_snr, reciprocity_pct
//   image and object        app/eit_sim.py reconstruct (NOSER, 40 x 40 form) and localize
// The numbers it works on (tank readings, image model, thresholds) come from practice_data.js, made by
// make_web_data.py from the kit's own code. No page code here, so tests can run it in node.
(function (root) {
  "use strict";

  function decodeF32(b64) {
    const bin = typeof atob === "function" ? atob(b64) : Buffer.from(b64, "base64").toString("binary");
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    const view = new DataView(bytes.buffer);
    const out = new Float32Array(bytes.length / 4);
    for (let i = 0; i < out.length; i++) out[i] = view.getFloat32(4 * i, true);
    return out;
  }

  /** The image model: mesh in mm, and S (40 rows x n triangles, row-major). */
  function makeModel(D) {
    const im = D.image;
    const S = decodeF32(im.S_f32);
    const n = im.n_tri;
    if (S.length !== D.keys.length * n) throw new Error("image model: S has the wrong size");
    return {
      n,
      S,
      lam: im.lam,
      nodes: Float64Array.from(im.nodes_mm),
      tris: Uint32Array.from(im.tris),
      area: Float64Array.from(im.area_mm2),
      cent: Float64Array.from(im.cent_mm),
      elAng: im.el_ang,
      expected: im.expected,
    };
  }

  /** Standard normal numbers (Box-Muller); rand() is uniform on [0, 1). */
  function normal(rand) {
    let u = 0;
    while (u === 0) u = rand();
    return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * rand());
  }

  /** The simulated tank: the kit's readings for each tank choice, a drift per frame, noise per reading. */
  class SimTank {
    constructor(D, rand) {
      this.D = D;
      this.rand = rand || Math.random;
      this.z = Object.fromEntries(D.objects.map((o) => [o.name, o.z]));
      this.noisePct = D.sim.noise_pct;
      this.object = D.objects[0].name;
      this.scale = 1;
      this.zf = this.z[this.object];
    }
    startFrame() {
      this.scale = 1 + (this.D.sim.drift_pct / 100) * normal(this.rand);
      this.zf = this.z[this.object];
    }
    /** Reading k (0-based, scan order): V/I in ohm, signed. */
    read(k) {
      return this.zf[k] * this.scale * (1 + (this.noisePct / 100) * normal(this.rand));
    }
  }

  function mean(a) {
    let s = 0;
    for (const v of a) s += v;
    return s / a.length;
  }

  /** numpy's median, ignoring NaN. */
  function nanmedian(a) {
    const v = Array.from(a).filter((x) => !Number.isNaN(x)).sort((p, q) => p - q);
    if (!v.length) return NaN;
    const h = v.length >> 1;
    return v.length % 2 ? v[h] : 0.5 * (v[h - 1] + v[h]);
  }

  /** numpy's percentile (linear) of |a|. */
  function percentileAbs(a, q) {
    const v = Array.from(a, Math.abs).sort((p, r) => p - r);
    if (!v.length) return NaN;
    const x = (q / 100) * (v.length - 1);
    const lo = Math.floor(x), hi = Math.ceil(x);
    return v[lo] + (v[hi] - v[lo]) * (x - lo);
  }

  /** set_stats: per reading the mean, the standard error and the frame-to-frame spread (%). */
  function setStats(frames) {
    const n = frames.length, m = frames[0].length;
    const mu = new Float64Array(m), sem = new Float64Array(m).fill(NaN), spread = new Float64Array(m).fill(NaN);
    for (let j = 0; j < m; j++) {
      let s = 0;
      for (const f of frames) s += f[j];
      mu[j] = s / n;
      if (n > 1) {
        let ss = 0;
        for (const f of frames) ss += (f[j] - mu[j]) ** 2;
        const sd = Math.sqrt(ss / (n - 1));
        spread[j] = (100 * sd) / Math.abs(mu[j]);
        sem[j] = sd / Math.sqrt(n);
      }
    }
    return { n, mean: mu, sem, spread, medianSpread: n > 1 ? nanmedian(spread) : NaN };
  }

  /** (object - baseline) / baseline, for readings idx (all when idx is omitted). */
  function difference(baseMean, z, idx) {
    return Array.from(z, (v, j) => {
      const b = baseMean[idx ? idx[j] : j];
      return (v - b) / b;
    });
  }

  /** rms of the change against the noise expected on it from the frame-to-frame spread (%). */
  function imageSnr(y, base, nObj, objSpread) {
    let s = base.medianSpread;
    if (objSpread !== undefined && Number.isFinite(objSpread)) {
      s = Number.isFinite(s) ? Math.sqrt(0.5 * (s * s + objSpread * objSpread)) : objSpread;
    }
    if (!Number.isFinite(s) || s <= 0) return NaN;
    const noise = (s / 100) * Math.sqrt(1 / base.n + 1 / Math.max(nObj, 1));
    return Math.sqrt(mean(y.map((v) => v * v))) / noise;
  }

  /** Median reciprocity error (%) of a frame: reading (a b c d) against (c d a b). */
  function reciprocityPct(keys, z) {
    const by = new Map(keys.map((k, j) => [k.join(","), Math.abs(z[j])]));
    const errs = [];
    for (const k of keys) {
      const v = by.get(k.join(",")), w = by.get([k[2], k[3], k[0], k[1]].join(","));
      if (w !== undefined && v) errs.push(Math.abs(v - w) / v);
    }
    return errs.length ? 100 * nanmedian(errs) : NaN;
  }

  /** Solves A x = b for symmetric positive definite A (k x k, row-major, overwritten). */
  function solveSpd(A, b, k) {
    for (let j = 0; j < k; j++) {
      let d = A[j * k + j];
      for (let p = 0; p < j; p++) d -= A[j * k + p] ** 2;
      if (!(d > 0)) throw new Error("image: singular matrix");
      const l = Math.sqrt(d);
      A[j * k + j] = l;
      for (let i = j + 1; i < k; i++) {
        let s = A[i * k + j];
        for (let p = 0; p < j; p++) s -= A[i * k + p] * A[j * k + p];
        A[i * k + j] = s / l;
      }
    }
    const x = Float64Array.from(b);
    for (let i = 0; i < k; i++) {
      for (let p = 0; p < i; p++) x[i] -= A[i * k + p] * x[p];
      x[i] /= A[i * k + i];
    }
    for (let i = k - 1; i >= 0; i--) {
      for (let p = i + 1; p < k; p++) x[i] -= A[p * k + i] * x[p];
      x[i] /= A[i * k + i];
    }
    return x;
  }

  /**
   * Conductivity change per triangle (+ more conductive) from y[j], the change of reading idx[j]:
   * NOSER, W^-1 S^T (S W^-1 S^T + lam I)^-1 y with W = diag(S^T S) over the readings in hand.
   */
  function reconstruct(m, y, idx) {
    const k = idx.length, n = m.n;
    const rows = idx.map((r) => m.S.subarray(r * n, r * n + n));
    const winv = new Float64Array(n);
    for (let t = 0; t < n; t++) {
      let w = 0;
      for (const s of rows) w += s[t] * s[t];
      winv[t] = w > 0 ? 1 / w : 0;
    }
    const A = new Float64Array(k * k);
    for (let a = 0; a < k; a++) {
      for (let b = a; b < k; b++) {
        let s = 0;
        const ra = rows[a], rb = rows[b];
        for (let t = 0; t < n; t++) s += ra[t] * rb[t] * winv[t];
        A[a * k + b] = s;
        A[b * k + a] = s;
      }
      A[a * k + a] += m.lam;
    }
    const x = solveSpd(A, Float64Array.from(y), k);
    const img = new Float64Array(n);
    for (let a = 0; a < k; a++) {
      const ra = rows[a], xa = x[a];
      for (let t = 0; t < n; t++) img[t] += ra[t] * xa;
    }
    for (let t = 0; t < n; t++) img[t] *= winv[t];
    return img;
  }

  /** Where the object is: area-weighted centre of the triangles within frac of the largest change. */
  function localize(m, img, frac = 0.25) {
    let top = 0;
    for (let t = 1; t < m.n; t++) if (Math.abs(img[t]) > Math.abs(img[top])) top = t;
    const sign = img[top] < 0 ? -1 : 1;
    const cut = frac * Math.abs(img[top]);
    let sx = 0, sy = 0, sw = 0;
    for (let t = 0; t < m.n; t++) {
      if (sign * img[t] < cut) continue;
      sx += m.cent[2 * t] * m.area[t];
      sy += m.cent[2 * t + 1] * m.area[t];
      sw += m.area[t];
    }
    return { x: sx / sw, y: sy / sw, sign };
  }

  const api = {
    decodeF32, makeModel, normal, SimTank, mean, nanmedian, percentileAbs, setStats, difference,
    imageSnr, reciprocityPct, reconstruct, localize,
  };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.EIT = api;
})(typeof window !== "undefined" ? window : globalThis);
