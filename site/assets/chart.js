// Minimal SVG line chart with crosshair tooltip. No dependencies.
// lineChart(el, {series:[{label, color, points:[[x, y]]}], xType:"date"|"cat", xLabels, yFmt,
//            band:{label, color, lo:[[x, y]], hi:[[x, y]]}})  band = shaded min-max range behind the lines
const SVGNS = "http://www.w3.org/2000/svg";
const SERIES_COLORS = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)"];

function _el(tag, attrs, parent) {
  const e = document.createElementNS(SVGNS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(e);
  return e;
}

function _niceTicks(min, max, n) {
  if (min === max) { min -= 1; max += 1; }
  const step0 = (max - min) / n;
  const mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= step0);
  const ticks = [];
  for (let v = Math.ceil(min / step) * step; v <= max + 1e-9; v += step) ticks.push(+v.toFixed(10));
  return ticks;
}

function _fmtDate(ms, span) {
  const d = new Date(ms);
  const m = d.toLocaleString("en-GB", { month: "short", timeZone: "UTC" });
  return span > 200 * 864e5 ? `${m} ${String(d.getUTCFullYear()).slice(2)}` : `${d.getUTCDate()} ${m}`;
}

function lineChart(el, opts) {
  el.innerHTML = "";
  const series = (opts.series || []).filter(s => s.points && s.points.some(p => p[1] != null));
  if (!series.length) { el.innerHTML = '<div class="empty">No data.</div>'; return; }
  const yFmt = opts.yFmt || (v => v.toFixed(2));
  const isDate = opts.xType !== "cat";
  const band = opts.band && opts.band.lo && opts.band.lo.length ? opts.band : null;
  let lgH = 0;
  if (series.length > 1 || band) {
    const lg = document.createElement("div");
    lg.className = "legend";
    series.forEach((s, i) => {
      const c = s.color || SERIES_COLORS[i];
      lg.insertAdjacentHTML("beforeend", `<span><i style="background:${c}"></i>${s.label}</span>`);
    });
    if (band) lg.insertAdjacentHTML("beforeend", `<span><i style="background:${band.color || "var(--text-secondary)"};opacity:.35;height:10px"></i>${band.label || "range"}</span>`);
    el.appendChild(lg);
    lgH = lg.offsetHeight + 6;
  }
  const W = el.clientWidth || 600, H = (el.clientHeight || 240) - lgH;
  const m = { l: 8, r: 52, t: 8, b: 22 };
  const svg = _el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": opts.title || "chart" }, el);
  const xs = series.flatMap(s => s.points.map(p => p[0]));
  const ys = series.flatMap(s => s.points.map(p => p[1]).filter(v => v != null));
  if (band) [...band.lo, ...band.hi].forEach(p => { if (p[1] != null) { ys.push(p[1]); xs.push(p[0]); } });
  const x0 = Math.min(...xs), x1 = Math.max(...xs);
  let y0 = Math.min(...ys), y1 = Math.max(...ys);
  const pad = (y1 - y0) * 0.08 || Math.abs(y0) * 0.02 || 1;
  y0 -= pad; y1 += pad;
  const X = v => m.l + (x1 === x0 ? 0.5 : (v - x0) / (x1 - x0)) * (W - m.l - m.r);
  const Y = v => m.t + (1 - (v - y0) / (y1 - y0)) * (H - m.t - m.b);

  const grid = _el("g", { class: "grid" }, svg), axis = _el("g", { class: "axis" }, svg);
  _niceTicks(y0, y1, 4).forEach(t => {
    _el("line", { x1: m.l, x2: W - m.r, y1: Y(t), y2: Y(t) }, grid);
    _el("text", { x: W - m.r + 6, y: Y(t) + 4 }, axis).textContent = yFmt(t);
  });
  if (isDate) {
    const n = Math.max(2, Math.floor((W - m.l - m.r) / 90));
    for (let i = 0; i <= n; i++) {
      const v = x0 + (x1 - x0) * i / n;
      _el("text", { x: X(v), y: H - 6, "text-anchor": i === 0 ? "start" : i === n ? "end" : "middle" }, axis).textContent = _fmtDate(v, x1 - x0);
    }
  } else {
    const labs = opts.xLabels || [];
    const every = Math.max(1, Math.ceil(26 / ((W - m.l - m.r) / Math.max(labs.length - 1, 1))));
    labs.forEach((lab, i) => {
      if (i % every === 0 || i === labs.length - 1) _el("text", { x: X(i), y: H - 6, "text-anchor": "middle" }, axis).textContent = lab;
    });
  }
  if (band) {
    const lo = band.lo.filter(p => p[1] != null), hi = band.hi.filter(p => p[1] != null).reverse();
    const d = [...lo, ...hi].map((p, i) => (i ? "L" : "M") + X(p[0]).toFixed(1) + "," + Y(p[1]).toFixed(1)).join("") + "Z";
    _el("path", { d, fill: band.color || "var(--text-secondary)", "fill-opacity": 0.18, stroke: "none" }, svg);
  }
  series.forEach((s, i) => {
    const c = s.color || SERIES_COLORS[i];
    let d = "", pen = false;
    s.points.forEach(([x, y]) => {
      if (y == null) { pen = false; return; }
      d += (pen ? "L" : "M") + X(x).toFixed(1) + "," + Y(y).toFixed(1);
      pen = true;
    });
    _el("path", { d, fill: "none", stroke: c, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round", opacity: i === 0 ? 1 : 0.9 }, svg);
    if (!isDate) s.points.forEach(([x, y]) => { if (y != null) _el("circle", { cx: X(x), cy: Y(y), r: 3, fill: c, stroke: "var(--surface-1)", "stroke-width": 2 }, svg); });
  });
  // Direct label for the last value of the first series.
  const s0 = series[0], last = [...s0.points].reverse().find(p => p[1] != null);
  if (last && isDate) _el("circle", { cx: X(last[0]), cy: Y(last[1]), r: 4, fill: s0.color || SERIES_COLORS[0], stroke: "var(--surface-1)", "stroke-width": 2 }, svg);

  // Hover layer
  const cross = _el("line", { y1: m.t, y2: H - m.b, stroke: "var(--text-secondary)", "stroke-width": 1, "stroke-dasharray": "3 3", visibility: "hidden" }, svg);
  const dots = series.map((s, i) => _el("circle", { r: 4, fill: s.color || SERIES_COLORS[i], stroke: "var(--surface-1)", "stroke-width": 2, visibility: "hidden" }, svg));
  const hit = _el("rect", { x: m.l, y: 0, width: W - m.l - m.r, height: H, fill: "transparent" }, svg);
  const tip = document.getElementById("tooltip");
  const allX = [...new Set(xs)].sort((a, b) => a - b);
  function move(ev) {
    const r = svg.getBoundingClientRect();
    const px = (ev.clientX - r.left) * (W / r.width);
    let best = allX[0];
    for (const v of allX) if (Math.abs(X(v) - px) < Math.abs(X(best) - px)) best = v;
    cross.setAttribute("x1", X(best)); cross.setAttribute("x2", X(best)); cross.setAttribute("visibility", "visible");
    const head = isDate ? new Date(best).toISOString().slice(0, 10) : (opts.xLabels || [])[best];
    let html = `<div><b>${head}</b></div>`;
    series.forEach((s, i) => {
      const p = s.points.find(q => q[0] === best);
      if (p && p[1] != null) {
        dots[i].setAttribute("cx", X(p[0])); dots[i].setAttribute("cy", Y(p[1])); dots[i].setAttribute("visibility", "visible");
        html += `<div><span class="sw" style="background:${s.color || SERIES_COLORS[i]}"></span>${series.length > 1 ? s.label + ": " : ""}${yFmt(p[1])}</div>`;
      } else dots[i].setAttribute("visibility", "hidden");
    });
    tip.innerHTML = html; tip.hidden = false;
    const tx = Math.min(ev.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
    tip.style.left = tx + "px"; tip.style.top = (ev.clientY - tip.offsetHeight - 10) + "px";
  }
  function leave() { cross.setAttribute("visibility", "hidden"); dots.forEach(d => d.setAttribute("visibility", "hidden")); tip.hidden = true; }
  hit.addEventListener("pointermove", move);
  hit.addEventListener("pointerleave", leave);
}
