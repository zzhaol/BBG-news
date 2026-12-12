// Dashboard logic. Data files are built by GitHub Actions into ./data/.
const state = { market: null, status: null, index: [], focus: "ust:10y", range: 365, password: null };
const TILES = ["ust:2y", "ust:10y", "ust:2s10s", "jgb:10y", "f:BAMLH0A0HYM2", "y:JPY=X", "y:DX-Y.NYB", "y:CL=F", "y:GC=F", "hibor:1M"];
const RANGES = [["1M", 31], ["3M", 92], ["6M", 183], ["1Y", 365]];
const GROUPS = { fi: "Fixed income", macro: "Macro", commodity: "Commodity" };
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
  const a = Math.abs(v);
  if (s.unit === "yield" || s.unit === "pct") return v.toFixed(a < 10 ? 3 : 2) + "%";
  return a >= 1000 ? v.toLocaleString("en-US", { maximumFractionDigits: 1 }) : v.toFixed(a < 10 ? 4 : 2);
}
function fmtChg(s, v) {
  if (v == null) return '<span class="flat">–</span>';
  const cls = v > 0 ? "up" : v < 0 ? "down" : "flat";
  const sign = v > 0 ? "+" : "";
  const txt = s.unit === "yield" ? `${sign}${v.toFixed(1)}bp` : s.unit === "price" ? `${sign}${v.toFixed(2)}%` : `${sign}${Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(2)}`;
  return `<span class="${cls}">${txt}</span>`;
}
function yFmtFor(s) { return v => (s.unit === "yield" || s.unit === "pct") ? v.toFixed(2) + "%" : fmtVal(s, v); }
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

function renderFocus() {
  const s = state.market.series[state.focus];
  document.getElementById("focus-title").textContent = s ? `${s.name} (${s.source})` : "Select a series";
  document.getElementById("focus-ranges").innerHTML = RANGES.map(([l, d]) =>
    `<button data-range="${d}" aria-pressed="${d === state.range}">${l}</button>`).join("");
  if (s) lineChart(document.getElementById("focus-chart"), { series: [{ label: s.name, points: pts(s, state.range) }], yFmt: yFmtFor(s), title: s.name });
}

function renderGroup(group) {
  const sec = document.getElementById("tab-" + group);
  const rows = Object.entries(state.market.series).filter(([, s]) => s.group === group);
  if (!rows.length) { sec.innerHTML = '<div class="card"><p class="hint">No data for this group yet.</p></div>'; return; }
  sec.innerHTML = `<div class="card"><h2>${GROUPS[group]}</h2><div class="tablewrap"><table>
    <thead><tr><th>Series</th><th>Last</th><th>1d</th><th>1w</th><th>1m</th><th>YTD</th><th>As of</th><th class="src">Source</th></tr></thead>
    <tbody>${rows.map(([k, s]) => `<tr data-key="${k}"><td>${esc(s.name)}</td><td>${fmtVal(s)}</td><td>${fmtChg(s, s.chg_1d)}</td>
      <td>${fmtChg(s, s.chg_1w)}</td><td>${fmtChg(s, s.chg_1m)}</td><td>${fmtChg(s, s.chg_ytd)}</td><td>${s.last_date}</td><td class="src">${esc(s.source)}</td></tr>`).join("")}</tbody>
    </table></div><p class="hint">Changes: yields and spreads in bp, prices in %. Click a row to chart it on Overview.</p></div>
    <div class="grid3">${rows.map(([k, s], i) => `<div class="mini" data-key="${k}"><div class="head"><b>${esc(s.name)}</b><span>${fmtVal(s)} ${fmtChg(s, s.chg_1d)}</span></div>
      <div class="chart small" id="mini-${group}-${i}"></div></div>`).join("")}</div>`;
  rows.forEach(([k, s], i) => lineChart(document.getElementById(`mini-${group}-${i}`), { series: [{ label: s.name, points: pts(s, 183) }], yFmt: yFmtFor(s) }));
}

function renderVisible() {
  if (!state.market) return;
  const tab = (location.hash || "#overview").slice(1);
  if (tab === "overview") { renderTiles(); renderCurve("curve-ust", state.market.curves.ust); renderCurve("curve-jgb", state.market.curves.jgb); renderFocus(); }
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

  const errs = m ? m.errors || {} : {};
  const src = ["Yahoo Finance (delayed quotes)", "FRED (St. Louis Fed)", "US Treasury par yield curve", "Japan MOF JGB curve", "HKMA HIBOR"];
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

async function openDigest(date) {
  const view = document.getElementById("digest-view");
  document.querySelectorAll("#digest-list li").forEach(li => li.classList.toggle("active", li.dataset.date === date));
  if (!state.password) { view.innerHTML = '<p class="hint">Enter the password to unlock.</p>'; return; }
  view.textContent = "Decrypting…";
  try {
    const blob = await getJSON(`data/digests/${date}.json`);
    view.innerHTML = formatDigest(await decryptBlob(blob, state.password));
  } catch (e) {
    view.innerHTML = '<p class="status-failed">Cannot decrypt. Wrong password?</p>';
  }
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
  });
  document.getElementById("pw-forget").addEventListener("click", () => {
    state.password = null; localStorage.removeItem("digest_pw"); sessionStorage.removeItem("digest_pw");
    document.getElementById("digest-view").innerHTML = '<p class="hint">Locked.</p>';
  });
  document.getElementById("digest-list").addEventListener("click", ev => {
    const li = ev.target.closest("li[data-date]"); if (li) openDigest(li.dataset.date);
  });
}

// ------------------------------------------------------------------ boot
async function load() {
  const [m, st, idx] = await Promise.allSettled([getJSON("data/market.json"), getJSON("data/status.json"), getJSON("data/digests/index.json")]);
  if (m.status === "fulfilled") state.market = m.value;
  if (st.status === "fulfilled") state.status = st.value;
  if (idx.status === "fulfilled") state.index = idx.value;
  renderStatus(); renderDigestList(); renderVisible();
}

document.addEventListener("click", ev => {
  const tab = ev.target.closest(".tabs button"); if (tab) return showTab(tab.dataset.tab);
  const r = ev.target.closest("[data-range]"); if (r) { state.range = +r.dataset.range; return renderFocus(); }
  const k = ev.target.closest("[data-key]");
  if (k && state.market && state.market.series[k.dataset.key]) { state.focus = k.dataset.key; showTab("overview"); document.getElementById("focus-chart").scrollIntoView({ behavior: "smooth", block: "center" }); }
});
let resizeT; window.addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(renderVisible, 200); });
setupDigest();
showTab((location.hash || "#overview").slice(1) in { overview: 1, fi: 1, macro: 1, commodity: 1, digest: 1, pipeline: 1 } ? (location.hash || "#overview").slice(1) : "overview");
load();
setInterval(load, 5 * 60 * 1000); // site redeploys about every 30 min
