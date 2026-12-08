// The browser practice page: the scan window's practice mode (app/eit_scan_gui.py with the simulated tank),
// with the same steps, hints, checks and plots. Maths in eit_core.js, numbers in practice_data.js.
(function () {
  "use strict";
  const D = window.EIT_DATA, E = window.EIT;
  const M = E.makeModel(D);
  const N = D.keys.length;
  const tank = new E.SimTank(D);
  const LABEL_COLORS = ["#1f4e9c", "#e07b39", "#2e7d32", "#8e44ad", "#c62828", "#5d6d7e", "#b7950b"];
  const C_NOW = "#111111", C_EXP = "#737373", MUTED = "#5b6577", FG = "#1d2433", GOOD = "#2e7d32", BAD = "#c62828";
  const FONT = '-apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", Arial, sans-serif';
  const $ = (id) => document.getElementById(id);

  const st = {
    sets: new Map(), // label -> [frame]
    order: [], // every frame in the order taken
    baseline: null,
    partial: null, // {label, z: Map k -> z} while a frame comes in
    busy: false,
    stop: false,
    lastSnr: null,
    lastFail: false,
    readTop: 0, // readings panel y top during a frame (only grows)
    t0: 0,
  };

  // ------------------------------------------------------------ small helpers
  const safeLabel = (s) => s.trim().replace(/[^A-Za-z0-9_-]/g, "_") || "frame";
  const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  function labelColor(label) {
    const labels = [...new Set(st.order.map((f) => f.label))];
    const j = labels.includes(label) ? labels.indexOf(label) : labels.length;
    return LABEL_COLORS[j % LABEL_COLORS.length];
  }
  function currentLabel() {
    return st.partial ? st.partial.label : $("label").value.trim();
  }
  function status(t) {
    $("status").textContent = t;
  }

  // ------------------------------------------------------------ the next step
  function nextStep() {
    const label = $("label").value.trim();
    const nrep = $("nrep").value;
    if (st.busy) return [`Scanning '${st.partial ? st.partial.label : label}' ... (in the lab: keep the tank and the leads still).`, null];
    if (st.lastFail) return ["The last frame failed a check (red, under the plots). Fix that before taking more data.", null];
    const n = (st.sets.get(label) || []).length;
    if (st.baseline === null) {
      if (n === 0) return [`Scan the tank as it is: label 'baseline', then Repeat (${nrep} frames).`, "repeat"];
      if (n < 3) return [`'${label}' has ${plural(n, "frame")}. Repeat until there are 3-5, then 'Use this set as baseline'.`, "repeat"];
      return [`'${label}' has ${n} frames. Press 'Use this set as baseline'.`, "usebase"];
    }
    if (label === st.baseline) return ["Change the tank in card 1 (water in the well, a peg), type a new label, and scan.", null];
    if (n === 0) return [`Change the tank, then scan '${label}' (Repeat 3-5 times).`, "repeat"];
    if (n < 2 || st.lastSnr === null || !Number.isFinite(st.lastSnr)) {
      return [`Scan '${label}' again: signal / noise needs 2 or more frames in each set.`, "repeat"];
    }
    if (st.lastSnr >= D.checks.snr_image) {
      return [`signal / noise ${st.lastSnr.toFixed(0)}: the image is real. Scan the baseline again at the end to check for drift.`, null];
    }
    return [`signal / noise ${st.lastSnr.toFixed(1)}: still noise. Add frames, make the change bigger, or lower the noise.`, "repeat"];
  }

  function updateHint() {
    const [text, key] = nextStep();
    $("hint").textContent = text;
    for (const id of ["repeat", "usebase"]) $(id).classList.toggle("next", id === key);
  }

  function updateButtons() {
    for (const id of ["scan1", "repeat", "usebase", "forget", "csv", "restart", "object", "noise", "label", "nrep"]) {
      $(id).disabled = st.busy;
    }
    $("stop").disabled = !st.busy;
  }

  function baseInfo() {
    const n = st.baseline === null ? 0 : (st.sets.get(st.baseline) || []).length;
    $("baseinfo").textContent = st.baseline === null ? "Baseline: none yet" : `Baseline: '${st.baseline}' (${plural(n, "frame")})`;
  }

  // ------------------------------------------------------------ scanning
  async function scan(nFrames) {
    if (st.busy) return;
    const noise = Number($("noise").value);
    if (!(noise >= 0 && noise <= 20)) {
      alert("Noise per reading: a number from 0 to 20 (%).");
      return;
    }
    const raw = $("label").value;
    const label = safeLabel(raw);
    if (label !== raw.trim()) {
      $("label").value = label;
      status(`Label '${raw.trim()}' kept as '${label}' (letters, numbers, - and _ only).`);
    }
    tank.object = $("object").value;
    tank.noisePct = noise;
    st.busy = true;
    st.stop = false;
    st.t0 = performance.now();
    updateButtons();
    const dt = 1000 * D.sim.seconds_per_reading;
    let done = 0;
    for (let j = 0; j < nFrames && !st.stop; j++) {
      st.partial = { label, z: new Map() };
      st.readTop = 0;
      tank.startFrame();
      const t1 = performance.now();
      for (let k = 0; k < N; k++) {
        await sleep(dt);
        if (st.stop) break;
        st.partial.z.set(k, tank.read(k));
        progress(j * N + k + 1, nFrames * N, `'${label}': frame ${j + 1} of ${nFrames}, reading ${k + 1} of ${N}`);
        if ((k + 1) % 5 === 0) drawImage();
        drawReadings();
        updateHint();
      }
      if (st.stop) {
        st.partial = null;
        status("Stopped. The unfinished frame was not kept.");
        break;
      }
      const z = Array.from({ length: N }, (_, k) => st.partial.z.get(k));
      const set = st.sets.get(label) || [];
      const frame = {
        label, z, name: `${label}_${String(set.length + 1).padStart(2, "0")}`, object: tank.object, noise,
        seconds: (performance.now() - t1) / 1000,
      };
      set.push(frame);
      st.sets.set(label, set);
      st.order.push(frame);
      st.partial = null;
      done++;
      const s = E.setStats(set.map((f) => f.z));
      status(`Saved ${frame.name} (${frame.seconds.toFixed(0)} s); ${set.length} in set '${label}'` +
        (s.n > 1 ? `, frame-to-frame spread ${s.medianSpread.toFixed(2)} %` : ""));
      showChecks(frame);
      addLabelOption(label);
      baseInfo();
      drawAll();
    }
    st.busy = false;
    st.partial = null;
    progress(1, 1, done ? `'${label}': done in ${((performance.now() - st.t0) / 1000).toFixed(0)} s` : "");
    updateButtons();
    drawAll();
  }

  function progress(k, total, text) {
    $("bar").style.width = `${(100 * k) / total}%`;
    $("progtext").textContent = text;
  }

  function addLabelOption(label) {
    const dl = $("labels");
    if (![...dl.options].some((o) => o.value === label)) dl.appendChild(new Option(label));
  }

  function showChecks(f) {
    const set = st.sets.get(f.label);
    const s = E.setStats(set.map((x) => x.z));
    const rec = E.reciprocityPct(D.keys, f.z);
    const iMa = 1e3 * D.sim.i_drive;
    const rows = [
      s.n > 1
        ? ["frame-to-frame spread", `${s.medianSpread.toFixed(2)} % over ${s.n} frames`, s.medianSpread <= D.checks.spread_pct]
        : ["frame-to-frame spread", "repeat to measure", null],
      ["reciprocity", `${rec.toFixed(2)} %`, rec <= D.checks.reciprocity_pct],
      ["drive current", `${iMa.toFixed(3)} mA peak (design ${D.checks.drive_mA})`,
        Math.abs(iMa / D.checks.drive_mA - 1) <= D.checks.drive_tol],
      ["TP4 distortion", "0.0 %", true],
      ["clipped readings", "0", true],
    ];
    st.lastFail = rows.some((r) => r[2] === false);
    const box = $("checks");
    box.textContent = "";
    const head = document.createElement("b");
    head.textContent = `${f.name}:`;
    box.appendChild(head);
    for (const [name, txt, ok] of rows) {
      const sp = document.createElement("span");
      sp.className = ok === null ? "na" : ok ? "ok" : "fail";
      sp.textContent = `${ok === null ? "●" : ok ? "✓" : "✗"} ${name}: ${txt}`;
      box.appendChild(sp);
    }
  }

  function useBaseline() {
    const label = safeLabel($("label").value);
    if (!(st.sets.get(label) || []).length) {
      alert(`No frames labelled '${label}' yet. Scan the baseline first.`);
      return;
    }
    st.baseline = label;
    const n = st.sets.get(label).length;
    status(`Baseline is now '${label}' (${plural(n, "frame")}). Change the tank, give it a new label, then scan.` +
      (n < 3 ? " Tip: 3-5 baseline frames give the noise level; 'signal / noise' needs at least 2." : ""));
    $("label").value = st.sets.has("water") ? "object" : "water";
    baseInfo();
    drawAll();
  }

  function forgetSet() {
    const label = $("label").value.trim();
    const set = st.sets.get(label);
    if (!set || !confirm(`Forget the ${plural(set.length, "frame")} labelled '${label}'?`)) return;
    st.sets.delete(label);
    st.order = st.order.filter((f) => f.label !== label);
    if (st.baseline === label) st.baseline = null;
    st.lastFail = false;
    baseInfo();
    drawAll();
  }

  function startOver() {
    if (st.order.length && !confirm("Forget every frame on this page and start again?")) return;
    st.sets.clear();
    st.order = [];
    st.baseline = null;
    st.lastSnr = null;
    st.lastFail = false;
    $("label").value = "baseline";
    const note = document.createElement("span");
    note.className = "muted";
    note.textContent = "Checks of the last frame appear here.";
    $("checks").replaceChildren(note);
    progress(0, 1, "");
    baseInfo();
    status("Ready.");
    drawAll();
  }

  function downloadCsv() {
    if (!st.order.length) {
      alert("No frames yet.");
      return;
    }
    // the kit's frame-file columns (drive_a ... v, i), one block of 40 rows per frame
    const i = D.sim.i_drive;
    const lines = ["frame,label,tank,noise_pct,drive_a,drive_b,meas_a,meas_b,v,i"];
    for (const f of st.order) {
      D.keys.forEach((k, j) =>
        lines.push([f.name, f.label, `"${f.object}"`, f.noise, ...k, (f.z[j] * i).toExponential(6), i.toExponential(6)].join(",")));
    }
    const d = new Date(), pad = (v) => String(v).padStart(2, "0");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n") + "\n"], { type: "text/csv" }));
    a.download = `eit_practice_${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  // ------------------------------------------------------------ drawing helpers
  function canvas(id) {
    const cv = $(id);
    const dpr = window.devicePixelRatio || 1;
    const w = cv.clientWidth, h = cv.clientHeight;
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
      cv.width = Math.round(w * dpr);
      cv.height = Math.round(h * dpr);
    }
    const g = cv.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);
    return { g, w, h };
  }

  function niceTicks(lo, hi, target) {
    const raw = (hi - lo) / target;
    const mag = 10 ** Math.floor(Math.log10(raw));
    const f = raw / mag;
    const step = (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * mag;
    const ticks = [];
    for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + 1e-9 * (hi - lo); v += step) ticks.push(v);
    const dec = Math.max(0, -Math.floor(Math.log10(step) + 1e-9));
    return { ticks, fmt: (v) => (Math.abs(v) < step / 1e6 ? 0 : v).toFixed(dec) };
  }

  function text(g, s, x, y, opt = {}) {
    g.font = `${opt.bold ? "600 " : ""}${opt.size || 12}px ${FONT}`;
    g.fillStyle = opt.color || FG;
    g.textAlign = opt.align || "center";
    g.textBaseline = opt.base || "middle";
    g.fillText(s, x, y);
  }

  function marker(g, x, y, kind, color, r) {
    g.beginPath();
    g.arc(x, y, r, 0, 2 * Math.PI);
    if (kind === "hollow") {
      g.strokeStyle = color;
      g.lineWidth = 1;
      g.stroke();
    } else {
      g.fillStyle = color;
      g.fill();
    }
  }

  /** A titled panel with its legend under the title (never on the data) and left/bottom axes. */
  function axes(c, o) {
    const { g, w, h } = c;
    const legRows = o.legend && o.legend.length ? Math.ceil(o.legend.length / (o.ncol || 3)) : 0;
    const box = { x: 58, y: 30 + 18 * legRows, w: w - 58 - 14, h: 0 };
    box.h = h - box.y - 44;
    text(g, o.title, box.x + box.w / 2, 13, { bold: true, size: 13 });
    if (legRows) {
      const ncol = o.ncol || 3;
      for (let r = 0; r < legRows; r++) {
        const items = o.legend.slice(r * ncol, r * ncol + ncol);
        g.font = `12px ${FONT}`;
        const widths = items.map((it) => 16 + g.measureText(it.label).width);
        const total = widths.reduce((a, b) => a + b, 0) + 22 * (items.length - 1);
        let x = box.x + box.w / 2 - total / 2;
        const y = 32 + 18 * r;
        items.forEach((it, i) => {
          marker(g, x + 5, y, it.kind, it.color, it.r || 3.5);
          text(g, it.label, x + 14, y, { align: "left", size: 12 });
          x += widths[i] + 22;
        });
      }
    }
    const X = (v) => box.x + ((v - o.x[0]) / (o.x[1] - o.x[0])) * box.w;
    const Y = (v) => box.y + box.h - ((v - o.y[0]) / (o.y[1] - o.y[0])) * box.h;
    g.strokeStyle = "#8a94a6";
    g.lineWidth = 1;
    g.beginPath();
    g.moveTo(box.x, box.y);
    g.lineTo(box.x, box.y + box.h);
    g.lineTo(box.x + box.w, box.y + box.h);
    g.stroke();
    if (!o.empty) {
      const yt = niceTicks(o.y[0], o.y[1], 6);
      for (const v of yt.ticks) {
        g.beginPath();
        g.moveTo(box.x - 4, Y(v));
        g.lineTo(box.x, Y(v));
        g.stroke();
        text(g, yt.fmt(v), box.x - 7, Y(v), { align: "right", size: 11, color: MUTED });
      }
      const xt = o.xticks ? { ticks: o.xticks, fmt: String } : niceTicks(o.x[0], o.x[1], 6);
      for (const v of xt.ticks) {
        g.beginPath();
        g.moveTo(X(v), box.y + box.h);
        g.lineTo(X(v), box.y + box.h + 4);
        g.stroke();
        text(g, xt.fmt(v), X(v), box.y + box.h + 14, { size: 11, color: MUTED });
      }
    }
    text(g, o.xlabel, box.x + box.w / 2, box.y + box.h + 33, { size: 12 });
    g.save();
    g.translate(15, box.y + box.h / 2);
    g.rotate(-Math.PI / 2);
    text(g, o.ylabel, 0, 0, { size: 12 });
    g.restore();
    return { X, Y, box };
  }

  // colours of eit_sim.DIV, linear in RGB on each side of 0 (TwoSlopeNorm(0, -lim, lim))
  const DIV = D.image.colors.map((h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)));
  function divColor(v, lim) {
    let t = Math.max(0, Math.min(1, 0.5 + v / (2 * lim)));
    const [a, b] = t < 0.5 ? [DIV[0], DIV[1]] : [DIV[1], DIV[2]];
    t = t < 0.5 ? t * 2 : (t - 0.5) * 2;
    return `rgb(${a.map((c, i) => Math.round(c + (b[i] - c) * t)).join(",")})`;
  }

  // ------------------------------------------------------------ the image
  function imageData() {
    if (st.baseline === null || !st.sets.get(st.baseline)) return null;
    const base = E.setStats(st.sets.get(st.baseline).map((f) => f.z));
    const label = currentLabel();
    if (st.partial && label !== st.baseline && st.partial.z.size) {
      const idx = [...st.partial.z.keys()].sort((a, b) => a - b);
      const y = E.difference(base.mean, idx.map((k) => st.partial.z.get(k)), idx);
      return { live: true, y, img: E.reconstruct(M, y, idx), base,
        title: `'${label}' vs baseline: frame coming in (${idx.length} of ${N} readings)` };
    }
    const frames = label !== st.baseline ? st.sets.get(label) || [] : [];
    if (!frames.length) return { none: true, base };
    const s = E.setStats(frames.map((f) => f.z));
    const y = E.difference(base.mean, s.mean);
    return { y, img: E.reconstruct(M, y, y.map((_, j) => j)), base, s,
      snr: E.imageSnr(y, base, s.n, s.medianSpread),
      title: `'${label}' (${s.n} frames) vs baseline '${st.baseline}' (${base.n})` };
  }

  function drawImage() {
    const c = canvas("img");
    const { g, w, h } = c;
    const d = imageData();
    let title = "Image", msg = "", msgColor = MUTED;
    st.lastSnr = null;
    const R = D.tank_r_mm;
    const sc = Math.min(w, h - 26) / (2 * 66);
    const cx = w / 2, cy = 26 + (h - 26) / 2;
    const P = (x, y) => [cx + x * sc, cy - y * sc];
    let lim = 1;
    if (d === null) {
      msg = "The image appears once a baseline set is chosen.";
    } else if (d.none) {
      title = `Baseline: '${st.baseline}'`;
      msg = "Change the tank, give it a new label, and scan.";
    } else {
      title = d.title;
      lim = E.percentileAbs(d.img, 99.5) || 1;
      g.lineWidth = 0.6;
      g.lineJoin = "round";
      for (let t = 0; t < M.n; t++) {
        const col = divColor(d.img[t], lim);
        g.fillStyle = col;
        g.strokeStyle = col; // closes the hairline gaps between triangles
        g.beginPath();
        for (let v = 0; v < 3; v++) {
          const q = M.tris[3 * t + v];
          const [x, y] = P(M.nodes[2 * q], M.nodes[2 * q + 1]);
          v ? g.lineTo(x, y) : g.moveTo(x, y);
        }
        g.closePath();
        g.fill();
        g.stroke();
      }
      const big = 100 * Math.max(...d.y.map(Math.abs));
      if (d.live) {
        msg = `largest change so far ${big.toFixed(1)} %`;
      } else if (!Number.isFinite(d.snr)) {
        msg = `largest change ${big.toFixed(1)} %. Repeat both sets (2 or more frames each) to measure the noise.`;
      } else {
        st.lastSnr = d.snr;
        const good = d.snr >= D.checks.snr_image;
        msgColor = good ? GOOD : BAD;
        msg = `largest change ${big.toFixed(1)} %,  signal / noise = ${d.snr.toFixed(0)}  (${d.s.n} vs ${d.base.n} frames)\n`;
        if (good) {
          const loc = E.localize(M, d.img);
          const [px, py] = P(loc.x, loc.y);
          g.strokeStyle = "#111";
          g.lineWidth = 2.2;
          g.beginPath();
          g.moveTo(px - 9, py);
          g.lineTo(px + 9, py);
          g.moveTo(px, py - 9);
          g.lineTo(px, py + 9);
          g.stroke();
          msg += `Object at x = ${Math.round(loc.x) + 0} mm, y = ${Math.round(loc.y) + 0} mm, ${loc.sign < 0 ? "less" : "more"} conductive.`;
        } else {
          msg += "Below 5 the image is mostly noise: more frames, or a bigger change.";
        }
      }
    }
    // tank, centre well, electrodes
    g.strokeStyle = "#444";
    g.lineWidth = 1.2;
    g.beginPath();
    g.arc(cx, cy, R * sc, 0, 2 * Math.PI);
    g.stroke();
    g.setLineDash([4, 3]);
    g.strokeStyle = "#888";
    g.lineWidth = 0.8;
    g.beginPath();
    g.arc(cx, cy, D.well_r_mm * sc, 0, 2 * Math.PI);
    g.stroke();
    g.setLineDash([]);
    M.elAng.forEach((a, k) => {
      const [x, y] = P(R * Math.cos(a), R * Math.sin(a));
      g.fillStyle = "#222";
      g.fillRect(x - 4, y - 4, 8, 8);
      const [lx, ly] = P(58.5 * Math.cos(a), 58.5 * Math.sin(a));
      text(g, `E${k + 1}`, lx, ly, { size: 12 });
    });
    text(g, title, w / 2, 12, { bold: true, size: 13 });
    drawColorbar(d && !d.none ? lim : null);
    const res = $("result");
    res.style.color = msgColor;
    res.textContent = "";
    msg.split("\n").forEach((line, i) => {
      if (i) res.appendChild(document.createElement("br"));
      res.appendChild(document.createTextNode(line));
    });
  }

  function drawColorbar(lim) {
    const { g, w } = canvas("cbar");
    if (lim === null) return;
    const x0 = 30, x1 = w - 30, y0 = 4, hh = 14;
    for (let x = x0; x < x1; x++) {
      g.fillStyle = divColor(-lim + (2 * lim * (x - x0)) / (x1 - x0), lim);
      g.fillRect(x, y0, 1.5, hh);
    }
    g.strokeStyle = "#8a94a6";
    g.strokeRect(x0, y0, x1 - x0, hh);
    const t = niceTicks(-lim, lim, 8);
    for (const v of t.ticks) {
      const x = x0 + ((v + lim) / (2 * lim)) * (x1 - x0);
      g.beginPath();
      g.moveTo(x, y0 + hh);
      g.lineTo(x, y0 + hh + 3);
      g.stroke();
      text(g, t.fmt(v), x, y0 + hh + 11, { size: 10, color: MUTED });
    }
    text(g, "conductivity change (arb. units): red = more conductive, blue = less", w / 2, y0 + hh + 28, { size: 11 });
  }

  // ------------------------------------------------------------ readings and history
  function drawReadings() {
    const c = canvas("read");
    const label = currentLabel();
    const frames = st.sets.get(label) || [];
    const s = frames.length ? E.setStats(frames.map((f) => f.z)) : null;
    const ref = s ? E.mean(Array.from(s.mean, Math.abs)) : st.partial && st.partial.z.size
      ? E.mean([...st.partial.z.values()].map(Math.abs)) : 1;
    const now = st.partial ? [...st.partial.z.entries()].map(([k, z]) => [k + 1, Math.abs(z) / ref]) : [];
    let top = Math.max(...M.expected, 1.2);
    if (s) top = Math.max(top, ...Array.from(s.mean, (v, j) => (Math.abs(v) + (s.n > 1 ? s.sem[j] : 0)) / ref));
    for (const [, v] of now) top = Math.max(top, v);
    let ytop = 1.1 * top;
    if (st.partial) ytop = st.readTop = Math.max(st.readTop, ytop); // no jumping during a frame
    const color = labelColor(label);
    let title = `Readings: '${label}'`;
    if (s) title += `, ${plural(s.n, "frame")}` + (s.n > 1 ? `, spread ${s.medianSpread.toFixed(2)} %` : "");
    const legend = [{ label: "uniform tank (model)", kind: "hollow", color: C_EXP }, { label: "this frame", kind: "dot", color: C_NOW, r: 2.5 }];
    if (s) legend.push({ label: `average of ${s.n}`, kind: "dot", color, r: 4 });
    const { X, Y, box } = axes(c, {
      title, legend, x: [0.5, N + 0.5], y: [0, ytop], xticks: [5, 10, 15, 20, 25, 30, 35, 40],
      xlabel: "Reading (5 per drive pair)", ylabel: "Reading / mean",
    });
    const g = c.g;
    g.strokeStyle = "#cccccc";
    g.lineWidth = 0.7;
    g.setLineDash([3, 3]);
    for (let k = 5; k < N; k += 5) {
      g.beginPath();
      g.moveTo(X(k + 0.5), box.y);
      g.lineTo(X(k + 0.5), box.y + box.h);
      g.stroke();
    }
    g.setLineDash([]);
    M.expected.forEach((v, j) => marker(g, X(j + 1), Y(v), "hollow", C_EXP, 3.2));
    if (s) {
      g.strokeStyle = color;
      g.lineWidth = 1;
      for (let j = 0; j < N; j++) {
        const v = Math.abs(s.mean[j]) / ref;
        if (s.n > 1) {
          const e = s.sem[j] / ref;
          g.beginPath();
          g.moveTo(X(j + 1), Y(v - e));
          g.lineTo(X(j + 1), Y(v + e));
          g.stroke();
        }
        marker(g, X(j + 1), Y(v), "dot", color, 4);
      }
    }
    for (const [x, v] of now) marker(g, X(x), Y(v), "dot", C_NOW, 2.5);
  }

  function drawHistory() {
    const c = canvas("hist");
    const labels = [...new Set(st.order.map((f) => f.label))];
    const pts = st.order.map((f, i) => [i + 1, E.mean(f.z.map(Math.abs)), labelColor(f.label)]);
    let y = [0, 1];
    if (pts.length) {
      const vs = pts.map((p) => p[1]);
      const lo = Math.min(...vs), hi = Math.max(...vs);
      const pad = Math.max((hi - lo) * 0.08, 0.002 * hi);
      y = [lo - pad, hi + pad];
    }
    const { X, Y, box } = axes(c, {
      title: "Every frame: drift shows up here",
      legend: labels.map((l) => ({ label: l, kind: "dot", color: labelColor(l), r: 4 })), ncol: 5,
      x: [0.5, Math.max(pts.length, 1) + 0.5], y,
      xticks: pts.length <= 12 ? pts.map((p) => p[0]) : undefined,
      xlabel: "Frame (in the order taken)", ylabel: "Mean |V/I| (ohm)", empty: !pts.length,
    });
    if (!pts.length) {
      text(c.g, "Each frame is added here as it is taken.", box.x + box.w / 2, box.y + box.h / 2, { color: MUTED, size: 13 });
      return;
    }
    for (const [x, v, col] of pts) marker(c.g, X(x), Y(v), "dot", col, 4);
  }

  function drawAll() {
    drawImage();
    drawReadings();
    drawHistory();
    updateHint();
  }

  // ------------------------------------------------------------ start
  for (const o of D.objects) $("object").appendChild(new Option(o.name, o.name));
  $("noise").value = D.sim.noise_pct;
  $("scan1").onclick = () => scan(1);
  $("repeat").onclick = () => scan(Math.max(1, Math.min(100, Math.round(Number($("nrep").value) || 5))));
  $("stop").onclick = () => {
    st.stop = true;
    status("Stopping after this reading ...");
  };
  $("usebase").onclick = useBaseline;
  $("forget").onclick = forgetSet;
  $("restart").onclick = startOver;
  $("csv").onclick = downloadCsv;
  for (const id of ["label", "nrep"]) $(id).addEventListener("input", () => (st.busy ? null : drawAll()));
  window.EIT_PAGE = { st, scan, useBaseline }; // for tests and the console
  new ResizeObserver(() => drawAll()).observe(document.querySelector(".plots"));
  updateButtons();
  baseInfo();
  drawAll();
})();
