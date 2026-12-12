// Dashboard logic. Data files are built by GitHub Actions into ./data/.
const state = { market: null, status: null, index: [], weekly: [], focus: "ust:10y", range: 365, password: null };
const TILES = ["ust:2y", "ust:10y", "jgb:10y", "cgb:10y", "spr:ust-cgb", "spr:ust-jgb", "hibor:1M", "y:^VIX", "f:BAMLH0A0HYM2",
  "y:JPY=X", "y:CNH=X", "y:DX-Y.NYB", "y:CL=F", "y:GC=F"];
const RANGES = [["1M", 31], ["3M", 92], ["6M", 183], ["1Y", 365]];
const GROUPS = { fi: "Fixed income", macro: "Macro", chinahk: "China & HK", commodity: "Commodity" };
function inGroup(s, g) { return Array.isArray(s.group) ? s.group.includes(g) : s.group === g; }
const HKT = { timeZone: "Asia/Hong_Kong", hour12: false };

async function getJSON(path) {
  const r = await fetch(path + "?t=" + Date.now(), { cache: "no-store" });
  if (!r.ok) throw new Error(path + " " + r.status);
  return r.json();
}

function esc(s) { return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
function hkt(iso) { return iso ? new Date(iso).toLocaleString("en-GB", { ...HKT, day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) + " HKT" : "n/a"; }

function fmtVal(s, v = s.last) {
  if (v == null) return "n/a";
  if (s.unit === "spread") return (v * 100).toFixed(0) + "bp";
  const a = Math.abs(v);
  if (s.unit === "yield" || s.unit === "pct") return v.toFixed(a < 10 ? 3 : 2) + "%";
  return a >= 1000 ? v.toLocaleString("en-US", { maximumFractionDigits: 1 }) : v.toFixed(a < 10 ? 4 : 2);
}
function fmtChg(s, v) {
  if (v == null) return '<span class="flat">–</span>';
  const cls = v > 0 ? "up" : v < 0 ? "down" : "flat";
  const sign = v > 0 ? "+" : "";
  const txt = s.unit === "yield" || s.unit === "spread" ? `${sign}${v.toFixed(1)}bp` : s.unit === "price" ? `${sign}${v.toFixed(2)}%`
    : s.unit === "pct" ? `${sign}${v.toFixed(1)}pp` : `${sign}${Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(2)}`;
  return `<span class="${cls}">${txt}</span>`;
}
function yFmtFor(s) { return v => (s.unit === "yield" || s.unit === "pct") ? v.toFixed(2) + "%" : fmtVal(s, v); }
function isBp(u) { return u === "yield" || u === "spread"; }
function pts(s, days) {
  const h = s.hist || [];
  if (!h.length) return [];
  const end = Date.parse(h[h.length - 1][0]);
  return h.map(([d, v]) => [Date.parse(d), v]).filter(p => p[0] >= end - days * 864e5);
}

// ------------------------------------------------------------------ tabs
function showTab(name) {
  document.querySelectorAll(".tabs button").forEach(b => b.setAttribute("aria-selected", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach(t => t.hidden = t.id !== "tab-" + name);
  if (location.hash !== "#" + name) history.replaceState(null, "", "#" + name);
  renderVisible();
}

// ------------------------------------------------------------------ market
function renderTiles() {
  const S = state.market.series;
  document.getElementById("tiles").innerHTML = TILES.filter(k => S[k]).map(k => {
    const s = S[k];
    return `<div class="tile" data-key="${k}"><div class="label">${esc(s.name)}</div><div class="value">${fmtVal(s)}</div>
      <div class="chg">1d ${fmtChg(s, s.chg_1d)} · 1w ${fmtChg(s, s.chg_1w)}</div></div>`;
  }).join("") || '<p class="hint">Market data not available yet.</p>';
}

function renderCurve(id, c) {
  const el = document.getElementById(id);
  if (!c) { el.innerHTML = '<div class="empty">Curve not available.</div>'; return; }
  const labels = c.tenors.map(t => t < 1 ? Math.round(t * 12) + "m" : t + "y");
  lineChart(el, {
    xType: "cat", xLabels: labels, title: c.name,
    series: c.lines.map(l => ({ label: l.label, points: l.values.map((v, i) => [i, v]) })),
    yFmt: v => v.toFixed(2) + "%",
  });
}

function renderGlobal() {
  const S = state.market.series;
  const line = (k, label, mult = 1) => S[k] ? { label, points: pts(S[k], 365).map(([x, y]) => [x, y * mult]) } : null;
  lineChart(document.getElementById("g10"), {
    series: [line("ust:10y", "UST 10y"), line("jgb:10y", "JGB 10y"), line("cgb:10y", "CGB 10y"), line("ecb:10y", "Euro AAA 10y")].filter(Boolean),
    yFmt: v => v.toFixed(2) + "%",
  });
  lineChart(document.getElementById("g10spr"), {
    series: [line("spr:ust-jgb", "UST − JGB", 100), line("spr:ust-cgb", "UST − CGB", 100), line("spr:cgb-jgb", "CGB − JGB", 100)].filter(Boolean),
    yFmt: v => v.toFixed(0) + "bp",
  });
}

function renderFocus() {
  const s = state.market.series[state.focus];
  document.getElementById("focus-title").textContent = s ? `${s.name} (${s.source})` : "Select a series";
  document.getElementById("focus-ranges").innerHTML = RANGES.map(([l, d]) =>
    `<button data-range="${d}" aria-pressed="${d === state.range}">${l}</button>`).join("");
  if (s) lineChart(document.getElementById("focus-chart"), { series: [{ label: s.name, points: pts(s, state.range) }], yFmt: yFmtFor(s), title: s.name });
}

function renderGroup(group) {
  const sec = document.getElementById("tab-" + group);
  const rows = Object.entries(state.market.series).filter(([, s]) => inGroup(s, group));
  if (!rows.length) { sec.innerHTML = '<div class="card"><p class="hint">No data for this group yet.</p></div>'; return; }
  sec.innerHTML = `<div class="card"><h2>${GROUPS[group]}</h2><div class="tablewrap"><table>
    <thead><tr><th>Series</th><th>Last</th><th title="Monthly data: change vs prior release">1d / prior</th><th>1w</th><th>1m</th><th>YTD</th><th>As of</th><th class="src">Source</th></tr></thead>
    <tbody>${rows.map(([k, s]) => `<tr data-key="${k}"><td>${esc(s.name)}</td><td>${fmtVal(s)}</td><td>${fmtChg(s, s.chg_1d)}</td>
      <td>${fmtChg(s, s.chg_1w)}</td><td>${fmtChg(s, s.chg_1m)}</td><td>${fmtChg(s, s.chg_ytd)}</td><td>${s.last_date}</td><td class="src">${esc(s.source)}</td></tr>`).join("")}</tbody>
    </table></div><p class="hint">Changes: yields and spreads in bp, prices in %. Click a row to chart it on Overview.</p></div>
    <div class="grid3">${rows.map(([k, s], i) => `<div class="mini" data-key="${k}"><div class="head"><b>${esc(s.name)}</b><span>${fmtVal(s)} ${fmtChg(s, s.chg_1d)}</span></div>
      <div class="chart small" id="mini-${group}-${i}"></div></div>`).join("")}</div>`;
  rows.forEach(([k, s], i) => lineChart(document.getElementById(`mini-${group}-${i}`), { series: [{ label: s.name, points: pts(s, s.freq ? 1830 : 183) }], yFmt: yFmtFor(s) }));
}

function renderVisible() {
  if (!state.market) return;
  const tab = (location.hash || "#overview").slice(1);
  if (tab === "overview") {
    renderTiles(); renderGlobal();
    renderCurve("curve-ust", state.market.curves.ust); renderCurve("curve-jgb", state.market.curves.jgb); renderCurve("curve-cgb", state.market.curves.cgb);
    renderFocus();
  }
  else if (GROUPS[tab]) renderGroup(tab);
}

// ------------------------------------------------------------------ status
function renderStatus() {
  const meta = document.getElementById("meta");
  const m = state.market, st = state.status;
  const parts = [];
  if (m) parts.push("Market data " + hkt(m.generated_utc));
  if (state.index[0]) parts.push("Latest note " + state.index[0].date);
  meta.textContent = parts.join(" · ") || "No data yet";

  const banner = document.getElementById("banner");
  const lr = st && st.last_run;
  if (lr && lr.status === "failed") {
    banner.className = "banner crit"; banner.hidden = false;
    banner.innerHTML = `⚠ Morning note FAILED (${esc(lr.run_date)}, stage <b>${esc(lr.stage_failed)}</b>): ${esc(lr.error_text)}`;
  } else if (lr && lr.status === "warning") {
    banner.className = "banner warn"; banner.hidden = false;
    banner.textContent = `⚠ ${lr.run_date}: ${lr.error_text}`;
  } else banner.hidden = true;

  const runs = (st && st.runs || []).slice().reverse().slice(0, 30);
  document.getElementById("runs").innerHTML = runs.length ? `<thead><tr><th>Date</th><th>Started</th><th>Status</th><th>Stage</th><th>Letters</th><th>Tokens in/out</th><th class="src">Model</th><th class="src">Error</th></tr></thead><tbody>` +
    runs.map(r => `<tr><td>${esc(r.run_date)}</td><td>${hkt(r.started_at)}</td><td class="status-${esc(r.status)}">${esc(r.status)}</td><td>${esc(r.stage_failed || "")}</td>
      <td>${r.newsletters_ingested}</td><td>${r.input_tokens}/${r.output_tokens}</td><td class="src">${esc(r.model || "")}</td><td class="src">${esc((r.error_text || "").slice(0, 120))}</td></tr>`).join("") + "</tbody>"
    : "<tr><td>No runs yet.</td></tr>";

  const wl = st && st.weekly && st.weekly.last_run;
  if (wl) document.getElementById("runs").insertAdjacentHTML("beforeend",
    `<tfoot><tr><td>Weekly ${esc(wl.week)}</td><td>${hkt(wl.started_at)}</td><td class="status-${esc(wl.status)}">${esc(wl.status)}</td><td></td><td>${wl.notes_used ?? ""} notes</td>
     <td>${wl.input_tokens ?? ""}/${wl.output_tokens ?? ""}</td><td class="src">${esc(wl.model || "")}</td><td class="src">${esc((wl.error_text || "").slice(0, 120))}</td></tr></tfoot>`);
  const errs = m ? m.errors || {} : {};
  const src = ["Yahoo Finance (delayed quotes)", "FRED (St. Louis Fed)", "US Treasury par yield curve", "Japan MOF JGB curve",
    "HKMA (HIBOR, aggregate balance, HKD TWI)", "Eastmoney data center (CGB curve from ChinaBond; China CPI/PPI/PMI/M2/LPR/trade/GDP)",
    "HK Census and Statistics Dept (CPI, unemployment)", "ECB (euro area AAA 10y)"];
  document.getElementById("sources").innerHTML = `<ul>${src.map(s => `<li>${s}</li>`).join("")}</ul>` +
    (Object.keys(errs).length ? `<p class="status-warning">Last refresh issues:</p><ul>${Object.entries(errs).map(([k, v]) => `<li>${esc(k)}: ${esc(v)}</li>`).join("")}</ul>` : '<p class="status-ok">All sources OK in last refresh.</p>');
}

// ------------------------------------------------------------------ digests
function renderDigestList() {
  document.getElementById("digest-list").innerHTML = state.index.map(e =>
    `<li data-date="${esc(e.date)}"><span>${esc(e.date)}</span><small>${e.kind === "notice" ? "notice" : e.newsletters + " letters"}</small></li>`).join("")
    || '<li class="hint">No notes yet.</li>';
}

function formatDigest(text) {
  return esc(text)
    .replace(/^(FI WRAP.*|THEME OF THE DAY:|CROWDED TRADE \/ PAIN:|DESK NOTES:|TODAY'S CATALYSTS \(HKT\):|CONTRARIAN \/ TENSION:|LINKS:)/gm, '<span class="h">$1</span>')
    .replace(/(https?:\/\/[^\s<)\]]+)/g, '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>');
}

const ASSET_LABEL = { rates: "Bond yields", usd: "USD", jpy: "JPY", equities: "Equities", credit: "Credit spreads", oil: "Oil", gold: "Gold" };
const TONE = { "-2": "Strong risk-off", "-1": "Risk-off", "0": "Neutral", "1": "Risk-on", "2": "Strong risk-on" };
function arrows(v) { return v > 0 ? "▲".repeat(v) : v < 0 ? "▼".repeat(-v) : "–"; }
function heatBg(v) {
  if (!v) return "var(--zero-fill)";
  const c = v > 0 ? "231,102,36" : "51,140,237";
  return `rgba(${c},${Math.abs(v) === 1 ? 0.45 : 0.9})`;
}

function renderDay(a) {
  const d = a.day || {}, assets = a.assets || Object.keys(ASSET_LABEL);
  const bars = assets.map(k => {
    const v = (d.impacts || {})[k] || 0, w = Math.abs(v) * 50;
    return `<span class="lab">${ASSET_LABEL[k] || k}</span>
      <span class="neg">${v < 0 ? `<i style="width:${w}%"></i>` : ""}</span>
      <span class="pos">${v > 0 ? `<i style="width:${w}%"></i>` : ""}</span>
      <span class="val">${arrows(v)}</span>`;
  }).join("");
  return `<div class="dayview">
    <div><div class="kicker">Today's view</div><h3>${esc(d.headline || "")}</h3><p>${esc(d.outlook || "")}</p></div>
    <div><div class="kicker">Expected direction (all newsletters)</div><div class="impact-bars">${bars}</div>
      <p class="hint">▲ up / ▼ down. Bond yields ▲ = prices down. Credit spreads ▲ = wider.</p></div>
  </div>`;
}

function renderHeat(a) {
  const assets = a.assets || Object.keys(ASSET_LABEL);
  const rows = a.letters.filter(c => c.relevance > 0);
  if (!rows.length) return "";
  return `<div class="kicker">Effect map: newsletter × market</div><div class="tablewrap"><table class="heat">
    <thead><tr><th>Newsletter</th>${assets.map(k => `<th>${ASSET_LABEL[k] || k}</th>`).join("")}</tr></thead>
    <tbody>${rows.map(c => `<tr><td>${esc(c.headline)}<br><small class="hint">${esc(c.edition)}</small></td>${assets.map(k => {
      const v = c.impacts[k] || 0;
      return `<td style="background:${heatBg(v)}" title="${ASSET_LABEL[k]}: ${v}">${arrows(v)}</td>`;
    }).join("")}</tr>`).join("")}</tbody></table></div>`;
}

function renderCards(a) {
  return `<div class="cards">${a.letters.map(c => {
    const chips = Object.entries(c.impacts).filter(([, v]) => v).map(([k, v]) => `<span class="chip">${ASSET_LABEL[k] || k} ${arrows(v)}</span>`).join("");
    const dots = "●".repeat(c.relevance) + `<s>${"●".repeat(3 - c.relevance)}</s>`;
    return `<article class="ncard${c.relevance === 0 ? " dim" : ""}">
      <div class="mrow"><span>${esc(c.edition)} · ${esc(c.received_hkt)} HKT</span><span title="Fixed-income relevance"><span class="dots">${dots}</span> · ${TONE[c.tone] || ""}</span></div>
      <h3>${esc(c.headline)}</h3>
      <p><span class="lbl">What happened</span>${esc(c.summary)}</p>
      <p class="effect"><span class="lbl">What it means for markets</span>${esc(c.market_effect)}</p>
      <p><span class="lbl">Outlook</span>${esc(c.outlook)}</p>
      ${chips ? `<div class="chips">${chips}</div>` : ""}
      <div class="mrow"><span>${esc(c.subject)}</span><span>confidence: ${esc(c.confidence)}</span></div>
    </article>`;
  }).join("")}</div>`;
}

function renderNote(plain) {
  let p;
  try { p = plain.trim().startsWith("{") ? JSON.parse(plain) : { note: plain }; } catch (e) { p = { note: plain }; }
  let html = "";
  if (p.analysis && p.analysis.letters && p.analysis.letters.length) {
    html += renderDay(p.analysis) + renderHeat(p.analysis) + renderCards(p.analysis);
  } else if (p.analysis_error) {
    html += `<p class="status-warning">Newsletter cards are not available for this day (${esc(p.analysis_error)}).</p>`;
  }
  html += `<details class="fullnote" ${p.analysis ? "" : "open"}><summary>Full desk note</summary><div class="digest-view">${formatDigest(p.note || "")}</div></details>`;
  return html;
}

// ------------------------------------------------------------------ weekly
function renderWeeklyList() {
  document.getElementById("weekly-list").innerHTML = state.weekly.map(e =>
    `<li data-week="${esc(e.week)}"><span>${esc(e.week)}</span><small>${esc((e.start || "").slice(5))}–${esc((e.end || "").slice(5))}</small></li>`).join("")
    || '<li class="hint">No weekly reports yet.</li>';
}

function moveBars(moves) {
  const block = (list, unit, title) => {
    if (!list.length) return "";
    const max = Math.max(...list.map(m => Math.abs(m.chg_1w))) || 1;
    return `<div class="kicker">${title}</div><div class="movebars">${list.map(m => {
      const w = Math.abs(m.chg_1w) / max * 100, v = m.chg_1w;
      const txt = unit === "yield" ? `${v > 0 ? "+" : ""}${v.toFixed(1)}bp` : `${v > 0 ? "+" : ""}${v.toFixed(2)}%`;
      return `<span class="lab" title="${esc(m.name)}">${esc(m.name)}</span><span class="neg">${v < 0 ? `<i style="width:${w}%"></i>` : ""}</span>
        <span class="pos">${v > 0 ? `<i style="width:${w}%"></i>` : ""}</span><span class="val">${txt}</span>`;
    }).join("")}</div>`;
  };
  return `<div class="grid2">
    <div>${block(moves.filter(m => isBp(m.unit)), "yield", "Rates and spreads: 1-week change (bp)")}</div>
    <div>${block(moves.filter(m => m.unit === "price"), "price", "FX, equities, commodities: 1-week change (%)")}</div></div>`;
}

function renderWeekly(p) {
  const r = p.report || {};
  const REG = { us: "United States", china_hk: "China & Hong Kong", japan: "Japan", europe: "Europe" };
  return `<div class="wk-head"><div class="kicker">${esc(p.week_start)} to ${esc(p.week_end)}</div><h3>${esc(r.headline)}</h3><p>${esc(r.summary)}</p></div>
    <div class="card">${moveBars(p.moves || [])}<p class="hint">Bars are scaled within each panel. Yields ▲ = bond prices ▼.</p></div>
    <div class="kicker">Themes of the week</div>
    <div class="cards">${(r.themes || []).map(t => `<article class="ncard"><h3>${esc(t.title)}</h3><p>${esc(t.detail)}</p>
      ${t.direction ? `<p class="effect"><span class="lbl">Direction</span>${esc(t.direction)}</p>` : ""}
      <div class="chips">${(t.markets || []).map(m => `<span class="chip">${esc(m)}</span>`).join("")}</div></article>`).join("")}</div>
    <div class="kicker">By region</div>
    <div class="wk-grid">${Object.entries(REG).filter(([k]) => r.regions && r.regions[k]).map(([k, n]) => `<div class="wk-box"><h4>${n}</h4><p>${esc(r.regions[k])}</p></div>`).join("")}</div>
    ${(r.what_moved || []).length ? `<div class="kicker">What moved and why</div><div class="tablewrap"><table><thead><tr><th>Market</th><th>Move</th><th class="src">Why</th></tr></thead><tbody>
      ${r.what_moved.map(w => `<tr><td>${esc(w.market)}</td><td>${esc(w.move)}</td><td class="src" style="white-space:normal">${esc(w.why)}</td></tr>`).join("")}</tbody></table></div>` : ""}
    <div class="wk-grid">
      <div class="wk-box"><h4>Calls review: what the daily views got right and wrong</h4><p>${esc(r.calls_review)}</p></div>
      <div class="wk-box"><h4>Risks</h4><p>${(r.risks || []).map(esc).join("<br>")}</p></div>
    </div>
    ${(r.next_week || []).length ? `<div class="kicker">Next week</div><div class="tablewrap"><table><thead><tr><th>When</th><th class="src">Event</th><th class="src">Why it matters</th></tr></thead><tbody>
      ${r.next_week.map(e => `<tr><td>${esc(e.when)}</td><td class="src" style="white-space:normal">${esc(e.event)}</td><td class="src" style="white-space:normal">${esc(e.why)}</td></tr>`).join("")}</tbody></table></div>` : ""}`;
}

async function openWeekly(week) {
  const view = document.getElementById("weekly-view");
  document.querySelectorAll("#weekly-list li").forEach(li => li.classList.toggle("active", li.dataset.week === week));
  if (!state.password) { view.innerHTML = '<p class="hint">Enter the password on the Morning note tab to unlock.</p>'; return; }
  view.textContent = "Decrypting…";
  try {
    const blob = await getJSON(`data/weekly/${week}.json`);
    view.innerHTML = renderWeekly(JSON.parse(await decryptBlob(blob, state.password)));
  } catch (e) {
    view.innerHTML = '<p class="status-failed">Cannot decrypt. Wrong password?</p>';
  }
}

async function openDigest(date) {
  const view = document.getElementById("digest-view");
  document.querySelectorAll("#digest-list li").forEach(li => li.classList.toggle("active", li.dataset.date === date));
  if (!state.password) { view.innerHTML = '<p class="hint">Enter the password to unlock.</p>'; return; }
  view.textContent = "Decrypting…";
  let plain;
  try {
    const blob = await getJSON(`data/digests/${date}.json`);
    plain = await decryptBlob(blob, state.password);
  } catch (e) {
    view.innerHTML = '<p class="status-failed">Cannot decrypt. Wrong password?</p>';
    return;
  }
  view.innerHTML = renderNote(plain);
}

function setupDigest() {
  const saved = localStorage.getItem("digest_pw") || sessionStorage.getItem("digest_pw");
  if (saved) state.password = saved;
  document.getElementById("pw-form").addEventListener("submit", ev => {
    ev.preventDefault();
    const pw = document.getElementById("pw").value;
    if (!pw) return;
    state.password = pw;
    sessionStorage.setItem("digest_pw", pw);
    if (document.getElementById("pw-remember").checked) localStorage.setItem("digest_pw", pw);
    document.getElementById("pw").value = "";
    if (state.index[0]) openDigest(state.index[0].date);
    if (state.weekly[0]) openWeekly(state.weekly[0].week);
  });
  document.getElementById("pw-forget").addEventListener("click", () => {
    state.password = null; localStorage.removeItem("digest_pw"); sessionStorage.removeItem("digest_pw");
    document.getElementById("digest-view").innerHTML = '<p class="hint">Locked.</p>';
  });
  document.getElementById("digest-list").addEventListener("click", ev => {
    const li = ev.target.closest("li[data-date]"); if (li) openDigest(li.dataset.date);
  });
  document.getElementById("weekly-list").addEventListener("click", ev => {
    const li = ev.target.closest("li[data-week]"); if (li) openWeekly(li.dataset.week);
  });
}

// ------------------------------------------------------------------ boot
async function load() {
  const [m, st, idx, wk] = await Promise.allSettled([getJSON("data/market.json"), getJSON("data/status.json"),
    getJSON("data/digests/index.json"), getJSON("data/weekly/index.json")]);
  if (wk.status === "fulfilled") state.weekly = wk.value;
  if (m.status === "fulfilled") state.market = m.value;
  if (st.status === "fulfilled") state.status = st.value;
  if (idx.status === "fulfilled") state.index = idx.value;
  renderStatus(); renderDigestList(); renderWeeklyList(); renderVisible();
  if (state.password && state.index[0] && !document.querySelector("#digest-list li.active")) openDigest(state.index[0].date);
  if (state.password && state.weekly[0] && !document.querySelector("#weekly-list li.active")) openWeekly(state.weekly[0].week);
}

document.addEventListener("click", ev => {
  const tab = ev.target.closest(".tabs button"); if (tab) return showTab(tab.dataset.tab);
  const r = ev.target.closest("[data-range]"); if (r) { state.range = +r.dataset.range; return renderFocus(); }
  const k = ev.target.closest("[data-key]");
  if (k && state.market && state.market.series[k.dataset.key]) { state.focus = k.dataset.key; showTab("overview"); document.getElementById("focus-chart").scrollIntoView({ behavior: "smooth", block: "center" }); }
});
let resizeT; window.addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(renderVisible, 200); });
setupDigest();
showTab((location.hash || "#overview").slice(1) in { overview: 1, fi: 1, macro: 1, chinahk: 1, commodity: 1, digest: 1, weekly: 1, pipeline: 1 } ? (location.hash || "#overview").slice(1) : "overview");
load();
setInterval(load, 5 * 60 * 1000); // site redeploys about every 30 min
