// Tendryl People Counter dashboard. Plain JavaScript, no build step and no
// libraries, so it is easy to read, fork and serve from a camera with no internet.
"use strict";

const $ = (sel) => document.querySelector(sel);
const SVG_NS = "http://www.w3.org/2000/svg";
const REGION_COLORS = ["#e07f2a", "#a9b897", "#d6a54a", "#c77d9b", "#7fa8d1", "#e0b37a"];
const TRIPWIRE_COLOR = "#ef6f6c";

const ui = {
  page: "overview",
  state: null,          // latest /api/state
  stateAt: 0,           // when it arrived (ms)
  today: {},            // /api/today
  ovRange: "24h",
  ovSeries: "total",    // series shown in the Overview history chart
  rgRange: {},          // Regions page: range per card, by series
  cfg: null,            // /api/config response
  cfgFmt: "yaml",
  cfgDirty: false,
  cfgPreviewRegions: null, // regions from the last validation of the editor text
  video: false,         // live video is showing on the current page
  ed: {                 // region and tripwire editor on the Config page
    regions: [],        // working copy: [{name, polygon: [[x, y]…], min_dwell_s}]
    tripwires: [],      // working copy: [{name, points: [[x, y], [x, y]]}]
    sel: null,          // selected shape: {kind: "region" | "tripwire", i}
    drawing: null,      // {kind, points} while drawing a new shape
    drag: null,
    undo: [],
    cursor: null,       // pointer position in frame pixels
    sig: "",            // what the frame was last drawn with
  },
};

// ── small helpers ─────────────────────────────────────────────────────────────

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else node.setAttribute(k, v);
  }
  for (const c of children) node.append(c);
  return node;
}

function svg(tag, attrs = {}, text) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (text !== undefined) node.textContent = text;
  return node;
}

async function api(path, options = {}) {
  const opts = { ...options };
  if (opts.json !== undefined) {
    opts.method = opts.method || "POST";
    opts.headers = { "Content-Type": "application/json" };
    opts.body = JSON.stringify(opts.json);
    delete opts.json;
  }
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok && !(res.status === 422 && data.problems)) {
    throw new Error(data.error || `${res.status} ${res.statusText}`);
  }
  return data;
}

const fmtTime = (t) =>
  new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const fmtDay = (t) =>
  new Date(t * 1000).toLocaleDateString([], { weekday: "short", day: "numeric" });
const fmtNum = (v) => (v === null || v === undefined ? "–" : String(Math.round(v)));
const regionName = (series) => series.slice("region:".length);

let toastTimer;
function toast(message) {
  const t = $("#toast");
  t.textContent = message;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 3500);
}

function setPill(node, kind, text) {
  node.classList.remove("ok", "bad");
  if (kind) node.classList.add(kind);
  node.querySelector("span:last-child").textContent = text;
}

// ── routing ───────────────────────────────────────────────────────────────────

function route() {
  const page = (location.hash.replace(/^#\/?/, "") || "overview").split("?")[0];
  ui.page = ["overview", "regions", "config"].includes(page) ? page : "overview";
  for (const s of document.querySelectorAll("[data-page]")) s.hidden = s.dataset.page !== ui.page;
  for (const a of document.querySelectorAll("[data-nav]")) {
    a.classList.toggle("on", a.dataset.nav === ui.page);
    if (a.dataset.nav === ui.page) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  const titles = { overview: "Overview", regions: "Regions & Tripwires", config: "Config" };
  document.title = `${titles[ui.page]} · People Counter`;
  if (ui.page === "overview") loadOverviewChart();
  if (ui.page === "regions") loadRegionCharts();
  if (ui.page === "config") loadConfig();
  renderAll();
}

// ── live state polling (FR-4: at least once a second) ─────────────────────────

async function pollState() {
  try {
    ui.state = await api("/api/state");
    ui.stateAt = Date.now();
  } catch {
    /* shown as offline below */
  }
  renderAll();
}

async function pollToday() {
  try {
    ui.today = await api("/api/today");
  } catch {
    /* keep the last values */
  }
  renderAll();
}

function online() {
  return ui.state && Date.now() - ui.stateAt < 5000;
}

function regionsFromState() {
  return (ui.state && ui.state.regions) || [];
}

function liveVideoWanted() {
  const s = ui.state;
  return Boolean(online() && s.fps > 0 && s.live_video);
}

function renderAll() {
  ui.video = updateLiveVideo(liveVideoWanted());
  renderDevice();
  if (ui.page === "overview") renderOverview();
  if (ui.page === "regions") renderRegionCards();
  if (ui.page === "config") renderConfigFrame();
  renderBanner();
}

function renderDevice() {
  const s = ui.state;
  const up = online();
  $("#dev-dot").className = "dot " + (up ? "ok" : "bad");
  $("#dev-name").textContent = s ? `${s.hostname} · ${up ? "online" : "offline"}` : "connecting…";
  $("#dev-addr").textContent = location.host;
  if (s) {
    const cpu = s.cpu_percent === null || s.cpu_percent === undefined ? "–" : `${Math.round(s.cpu_percent)}%`;
    $("#dev-stats").textContent = `Hailo-8 · ${Math.round(s.fps)} fps · CPU ${cpu}`;
  }
}

function renderBanner() {
  const b = $("#banner");
  const s = ui.state;
  if (ui.state && !online()) {
    b.className = "banner";
    b.textContent = "Lost contact with the camera. Retrying…";
    b.hidden = false;
  } else if (s && s.config_error) {
    b.className = "banner";
    const first = s.config_error[0];
    b.textContent = `The config file has ${s.config_error.length} problem(s), so the last valid config is still running. First: line ${first.line ?? "?"}: ${first.message}`;
    b.hidden = false;
  } else if (s && s.fps === 0 && Date.now() - ui.stateAt < 5000 && s.uptime_s > 15) {
    b.className = "banner";
    b.textContent = "No frames from the camera. The app is restarting the pipeline.";
    b.hidden = false;
  } else {
    b.hidden = true;
  }
}

// ── Overview ──────────────────────────────────────────────────────────────────

/** Browser storage for small per-viewer preferences; may be unavailable. */
function pref(key, value) {
  try {
    if (value === undefined) return localStorage.getItem(`people-counter.${key}`);
    localStorage.setItem(`people-counter.${key}`, value);
  } catch { /* private window or blocked storage: just don't remember */ }
  return null;
}

/** The getting-started guide. It opens by itself until the first region or tripwire
 *  is drawn (unless hidden), and the Help button under the history chart opens it any
 *  time. Help shows only while the guide doesn't. */
function renderStart(s) {
  const card = $("#ov-start");
  const nRegions = regionsFromState().length, nTripwires = tripwiresFromState().length;
  const drawn = nRegions + nTripwires > 0;
  card.hidden = !(ui.helpOpen || (!drawn && pref("hideStart") !== "1"));
  $("#ov-help").hidden = !card.hidden;
  if (card.hidden) return;
  const live = online() && s.fps > 0;
  card.querySelector('[data-step="live"]').classList.toggle("done", live);
  card.querySelector('[data-step="draw"]').classList.toggle("done", drawn);
  card.querySelector('[data-step="save"]').classList.toggle("done", drawn);
  $("#ov-start-live").textContent = live
    ? `Camera is live · ${Math.round(s.fps)} fps`
    : online() ? "Waiting for the camera…" : "Can't reach the counter.";
  $("#ov-start-draw").textContent = drawn
    ? `${plural(nRegions, "region", "regions")} · ${plural(nTripwires, "tripwire", "tripwires")} drawn`
    : "Nothing drawn yet";
  $("#ov-start-save").textContent = drawn ? "Saved and counting" : "";
}

function renderOverview() {
  const s = ui.state;
  if (!s) return;
  renderStart(s);
  $("#ov-eyebrow").textContent = `${s.name} · ${online() && s.fps > 0 ? "live" : "offline"}`;
  $("#ov-now").textContent = fmtNum(s.series.total);
  const t = ui.today.total;
  $("#ov-peak").textContent = t ? fmtNum(t.peak) : "–";
  $("#ov-peak-at").textContent = t && t.peak_at ? `people in view at ${fmtTime(t.peak_at)}` : " ";
  $("#ov-unique").textContent = t ? fmtNum(t.unique) : "–";
  $("#ov-unique-since").textContent = t && t.since ? `different people seen, ${fmtTime(t.since)}–now` : " ";

  const live = online() && s.fps > 0;
  const video = ui.video;
  setPill($("#live-pill"), live ? "ok" : "bad",
    live ? `${video ? "Live video" : "Live"} · ${s.frame_size[0]}×${s.frame_size[1]}` : "No signal");
  $("#live-note").textContent = video
    ? "Live video, streamed to this page only while it is open and never stored."
    : "No live video (web.live_video is off, or the source is a recording), so boxes are drawn on a blank frame.";

  // Regions now
  const list = $("#ov-regions");
  list.replaceChildren();
  const regions = regionsFromState();
  regions.forEach((r, i) => {
    const sw = el("span", { class: "swatch" });
    sw.style.background = REGION_COLORS[i % REGION_COLORS.length];
    list.append(el("li", {}, el("span", {}, sw, r.name), el("b", { text: String(r.count) })));
  });
  const tripwires = tripwiresFromState();
  updateOverviewSeries();
  if (regions.length) {
    list.append(el("li", { class: "muted" }, el("span", { text: "Outside any region" }),
      el("b", { text: fmtNum(s.series.outside) })));
  } else if (!tripwires.length) {
    list.append(el("li", { class: "muted" }, el("span", { text: "No regions or tripwires configured" })));
  }
  if (tripwires.length) {
    list.append(el("li", { class: "kv-head" }, el("span", { text: "Crossings today" }), el("span", { text: "in · out" })));
    for (const l of tripwires) {
      const sw = el("span", { class: "swatch tripwire" });
      list.append(el("li", {}, el("span", {}, sw, l.name), el("b", { text: `${l.in} · ${l.out}` })));
    }
  }

  drawFrame($("#live-svg"), {
    size: s.frame_size,
    regions,
    tripwires,
    people: s.people,
    showCounts: true,
    background: !video,
  });
}

const LIVE_IMAGES = { overview: "#live-img", config: "#cf-live-img" };

/** Connect the live video stream only while it is wanted, visible and on a page that shows it.
 *  Returns whether the current page is showing live video. */
function updateLiveVideo(enabled) {
  let showing = false;
  for (const [page, sel] of Object.entries(LIVE_IMAGES)) {
    const img = $(sel);
    const want = enabled && ui.page === page && document.visibilityState === "visible";
    if (want && !img.dataset.on && !img.dataset.failedAt) {
      img.dataset.on = "1";
      img.src = `/api/live.mjpg?t=${Date.now()}`;
      img.hidden = false;
    } else if (!want && img.dataset.on) {
      delete img.dataset.on;
      img.removeAttribute("src");   // closes the HTTP stream
      img.hidden = true;
    }
    // After a refused or dropped stream, wait a few seconds before trying again.
    if (img.dataset.failedAt && Date.now() - Number(img.dataset.failedAt) > 5000) delete img.dataset.failedAt;
    if (page === ui.page) showing = Boolean(img.dataset.on);
  }
  return showing;
}

/** Draw a grid, regions, tripwires and people into an <svg>, over live video or a blank frame. */
function drawFrame(root, { size, regions, tripwires = [], people = [], showCounts = false, grid = 240, background = true }) {
  const [w, h] = size;
  root.setAttribute("viewBox", `0 0 ${w} ${h}`);
  root.replaceChildren();
  if (background) {
    // No live video underneath: label the blank frame.
    root.append(svg("text", { x: 28, y: 52, class: "frame-label" }, `No live video · ${w}×${h}`));
  }
  const g = svg("g", { stroke: `rgba(255,255,255,${background ? 0.08 : 0})`, "stroke-width": 2 });
  for (let x = grid; x < w; x += grid) g.append(svg("line", { x1: x, y1: 0, x2: x, y2: h }));
  for (let y = grid; y < h; y += grid) g.append(svg("line", { x1: 0, y1: y, x2: w, y2: y }));
  root.append(g);

  regions.forEach((r, i) => {
    const color = REGION_COLORS[i % REGION_COLORS.length];
    const pts = r.polygon.map((p) => p.join(",")).join(" ");
    root.append(svg("polygon", {
      points: pts, fill: color, "fill-opacity": 0.1, stroke: color, "stroke-width": 5,
      "stroke-dasharray": showCounts ? "18 12" : "none",
    }));
    const [lx, ly] = r.polygon.reduce(([ax, ay], [x, y]) => (y < ay || (y === ay && x < ax) ? [x, y] : [ax, ay]),
      [Infinity, Infinity]);
    const label = showCounts ? `${r.name.toUpperCase()} · ${r.count}` : r.name;
    const text = svg("text", { x: lx + 22, y: ly + 46, fill: "#15191d", "font-size": 30,
      "font-family": "ui-monospace, Menlo, monospace" }, label);
    const bg = svg("rect", { x: lx + 8, y: ly + 12, rx: 22, height: 46, fill: color });
    root.append(bg, text);
    // Size the label background to the text once it is laid out.
    requestAnimationFrame(() => {
      try { bg.setAttribute("width", text.getBBox().width + 28); } catch { /* hidden */ }
    });
  });

  for (const l of tripwires) {
    root.append(...tripwireShapes(l, { k: w / 720, label: showCounts ? `${l.name.toUpperCase()} · IN ${l.in} · OUT ${l.out}` : l.name }));
  }

  for (const p of people) {
    const [x1, y1, x2, y2] = p.bbox;
    root.append(svg("rect", {
      x: x1, y: y1, width: x2 - x1, height: y2 - y1, rx: 8, fill: "none",
      stroke: "#8cc4d2", "stroke-width": 5,
    }));
    root.append(svg("circle", { cx: p.ground_point[0], cy: p.ground_point[1], r: 9, fill: "#8cc4d2" }));
    const tag = `#${p.id}`;
    root.append(svg("rect", { x: x1, y: Math.max(0, y1 - 40), width: 22 * tag.length + 16, height: 38, fill: "#8cc4d2" }));
    root.append(svg("text", { x: x1 + 8, y: Math.max(0, y1 - 40) + 29, "font-size": 30, fill: "#0e1216",
      "font-family": "ui-monospace, Menlo, monospace" }, tag));
  }
}

/** SVG for a tripwire: the line, an arrow on its "in" side, and a label.
 *  k is frame pixels per screen pixel, so strokes look the same at any size. */
function tripwireShapes(tripwire, { k, label, selected = false, role = null, index = null }) {
  const [[ax, ay], [bx, by]] = tripwire.points;
  const len = Math.hypot(bx - ax, by - ay) || 1;
  const [nx, ny] = [-(by - ay) / len, (bx - ax) / len];   // unit normal towards "in"
  const [mx, my] = [(ax + bx) / 2, (ay + by) / 2];
  const a = 34 * k;                                        // arrow length
  const tipX = mx + nx * a, tipY = my + ny * a;
  const head = 10 * k;
  const ux = (bx - ax) / len, uy = (by - ay) / len;
  const data = role ? { "data-role": role, "data-i": index } : {};
  const out = [
    // A wide transparent stroke makes the line easy to grab in the editor.
    svg("line", { x1: ax, y1: ay, x2: bx, y2: by, stroke: "transparent", "stroke-width": 18 * k, ...data }),
    svg("line", { x1: ax, y1: ay, x2: bx, y2: by, stroke: TRIPWIRE_COLOR, "stroke-width": (selected ? 4 : 3) * k,
      "stroke-linecap": "round", "pointer-events": "none" }),
    svg("line", { x1: mx, y1: my, x2: tipX, y2: tipY, stroke: TRIPWIRE_COLOR, "stroke-width": 2.5 * k, "pointer-events": "none" }),
    svg("polygon", { points: `${tipX + nx * head},${tipY + ny * head} ${tipX + ux * head * 0.8},${tipY + uy * head * 0.8} ${tipX - ux * head * 0.8},${tipY - uy * head * 0.8}`,
      fill: TRIPWIRE_COLOR, "pointer-events": "none" }),
    svg("text", { x: tipX + nx * head * 2.2, y: tipY + ny * head * 2.2 + 4 * k, fill: TRIPWIRE_COLOR, "font-size": 11 * k, "font-weight": 700,
      "text-anchor": "middle", "font-family": "ui-monospace, Menlo, monospace", "pointer-events": "none" }, "IN"),
  ];
  // Label at the end of the line nearer the top of the picture.
  const [lx, ly] = ay <= by ? [ax, ay] : [bx, by];
  const fs = 13 * k;
  const text = svg("text", { x: lx + 8 * k, y: ly - 10 * k, fill: "#15191d", "font-size": fs,
    "font-family": "ui-monospace, Menlo, monospace", "pointer-events": "none" }, label);
  const bg = svg("rect", { x: lx + 2 * k, y: ly - 10 * k - fs - 2 * k, rx: 8 * k, height: fs + 8 * k, fill: TRIPWIRE_COLOR, "pointer-events": "none" });
  requestAnimationFrame(() => {
    try {
      const width = text.getBBox().width + 12 * k;
      bg.setAttribute("width", width);
      // Keep the label inside the frame for tripwires near its right edge.
      const frameW = Number((text.ownerSVGElement?.getAttribute("viewBox") || "").split(" ")[2]) || Infinity;
      const shift = Math.min(0, frameW - (lx + 2 * k + width) - 4 * k);
      if (shift < 0) {
        bg.setAttribute("x", lx + 2 * k + shift);
        text.setAttribute("x", lx + 8 * k + shift);
      }
    } catch { /* hidden */ }
  });
  out.push(bg, text);
  return out;
}

/** Keep the Overview chart's "Show" list in step with the configured regions and tripwires. */
function updateOverviewSeries() {
  const choices = [["total", "All"], ...chartChoices()];
  const sel = $("#ov-series");
  const key = JSON.stringify(choices);
  if (sel.dataset.key === key) return;
  sel.dataset.key = key;
  sel.replaceChildren(...choices.map(([value, text]) => el("option", { value, text })));
  if (!choices.some(([v]) => v === ui.ovSeries)) {
    ui.ovSeries = "total";
    loadOverviewChart();
  }
  sel.value = ui.ovSeries;
}

async function loadOverviewChart() {
  const range = ui.ovRange;
  const series = ui.ovSeries;
  const crossings = isTripwireSeries(series);
  $("#ov-export").href = `/api/history.csv?range=${range}`;
  $("#ov-chart-title").textContent = crossings ? "Crossings · history" : "People seen · history";
  $("#ov-chart-note").textContent = crossings
    ? "Each bar is the number of people who crossed the tripwire that way in that period."
    : "Each bar is the number of different people seen in that period. Someone the tracker loses and picks up again is counted twice, so busy scenes read slightly high.";
  try {
    const data = await api(`/api/chart?series=${encodeURIComponent(series)}&range=${range}`);
    barChart($("#ov-chart"), data, { range, crossings });
  } catch (e) {
    $("#ov-chart").replaceChildren(el("div", { class: "chart-empty", text: `Could not load history: ${e.message}` }));
  }
}

// ── charts ────────────────────────────────────────────────────────────────────

/** Bar chart of bucketed history: different people seen per bucket, busiest bucket highlighted. */
function barChart(node, data, { range, small = false, trimLeading = false, crossings = false }) {
  // Buckets recorded before unique counting have an average but no unique count.
  const val = (b) => (b.average === null ? null : b.unique ?? null);
  let buckets = data.buckets;
  if (trimLeading) {
    const first = buckets.findIndex((b) => val(b) !== null);
    if (first > 0) {
      // Start on the hour before the first data, like the wireframe's 08:00 start.
      const hourStart = Math.floor(buckets[first].t / 3600) * 3600;
      buckets = buckets.filter((b) => b.t >= hourStart);
    }
  }
  node.replaceChildren();
  if (!buckets.some((b) => val(b) !== null)) {
    node.append(el("div", { class: small ? "chart-empty small" : "chart-empty",
      text: "No history yet" }));
    if (small) node.firstChild.style.height = "64px";
    return;
  }
  const max = Math.max(1, ...buckets.map((b) => val(b) ?? 0));
  const maxIdx = buckets.reduce((best, b, i) => ((val(b) ?? -1) > (val(buckets[best]) ?? -1) ? i : best), 0);
  const bars = el("div", { class: small ? "bars small" : "bars" });
  buckets.forEach((b, i) => {
    const v = val(b);
    const bar = el("div", { class: "bar" + (v === null ? " empty" : "") + (!small && i === maxIdx ? " max" : "") });
    bar.style.height = v === null ? "0" : `${Math.max(2, (v / max) * 100)}%`;
    const when = range === "7d" ? `${fmtDay(b.t)} ${fmtTime(b.t)}` : fmtTime(b.t);
    const unit = crossings ? ["crossing", "crossings"] : ["person", "people"];
    bar.dataset.tip = v !== null ? `${when} · ${v} ${v === 1 ? unit[0] : unit[1]}`
      : b.average === null ? `${when} · no data` : `${when} · not recorded`;
    bars.append(bar);
  });
  node.append(bars);
  if (small) return;

  // Five evenly spaced time labels.
  const labels = el("div", { class: "xlabels" });
  const n = buckets.length;
  for (let k = 0; k < 5; k++) {
    const b = buckets[Math.min(n - 1, Math.round((k * (n - 1)) / 4))];
    labels.append(el("span", { text: range === "7d" ? fmtDay(b.t) : fmtTime(b.t) }));
  }
  node.append(labels);
}

// One tooltip for the whole page: chart bars, ⓘ buttons and anything with data-tip.
function showTip(text, x, y) {
  const tip = $("#tip");
  tip.textContent = text;
  tip.hidden = false;
  const left = Math.max(8, Math.min(x + 12, window.innerWidth - tip.offsetWidth - 8));
  const top = y - tip.offsetHeight - 12 < 8 ? y + 20 : y - tip.offsetHeight - 12;
  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;
}
function hideTip() { $("#tip").hidden = true; }
function tipFor(node) { return node && node.closest && node.closest("[data-tip]"); }

document.addEventListener("mousemove", (e) => {
  if (ui.pinnedTip) return;
  const el = tipFor(e.target);
  if (el && el.dataset.tip) showTip(el.dataset.tip, e.clientX, e.clientY);
  else hideTip();
});
// Keyboard users: show an ⓘ's explanation while it has focus.
document.addEventListener("focusin", (e) => {
  const el = e.target.closest && e.target.closest(".info");
  if (!el) return;
  const r = el.getBoundingClientRect();
  showTip(el.dataset.tip, r.left, r.top);
});
document.addEventListener("focusout", (e) => { if (e.target.closest && e.target.closest(".info")) hideTip(); });
// Touch screens have no hover: tapping an ⓘ shows its text until the next tap.
document.addEventListener("click", (e) => {
  const el = e.target.closest && e.target.closest(".info");
  if (el) {
    e.preventDefault();
    const r = el.getBoundingClientRect();
    showTip(el.dataset.tip, r.left, r.top);
    ui.pinnedTip = true;
  } else if (ui.pinnedTip) {
    ui.pinnedTip = false;
    hideTip();
  }
});

// ── Regions page ──────────────────────────────────────────────────────────────


function tripwiresFromState() {
  return (ui.state && ui.state.tripwires) || [];
}

/** Everything the Regions page shows: regions, then tripwires, each with its chart series. */
function pageItems() {
  return [
    ...regionsFromState().map((r) => ({ kind: "region", name: r.name, data: r, spark: `region:${r.name}` })),
    ...tripwiresFromState().map((l) => ({ kind: "tripwire", name: l.name, data: l, spark: `tripwire:${l.name}:in` })),
  ];
}

/** Series the detail chart can show, as [series, label]. */
function chartChoices() {
  return pageItems().flatMap((it) => (it.kind === "region"
    ? [[it.spark, it.name]]
    : [[`tripwire:${it.name}:in`, `${it.name} · in`], [`tripwire:${it.name}:out`, `${it.name} · out`]]));
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const isTripwireSeries = (series) => series.startsWith("tripwire:");

const RANGES = [["1h", "1 h", "last hour"], ["24h", "24 h", "last 24 h"], ["7d", "7 d", "last 7 days"]];

/** What each Regions & Tripwires card tag means, shown on hover. */
function tagTip(tag) {
  if (tag === "Region") return "Counts the people standing in this area.";
  if (tag === "Tripwire") return "Counts the people crossing this line. In is the way its arrow points.";
  if (tag.startsWith("Min dwell")) return "Only people who stay at least this long count, so passers-by are ignored.";
  return "";
}

/** One card per region, and one per direction of each tripwire. */
function seriesCards() {
  const cards = [];
  for (const r of regionsFromState()) {
    const tags = ["Region"];
    if (r.min_dwell_s > 0) tags.push(`Min dwell ${r.min_dwell_s} s`);
    cards.push({ kind: "region", series: `region:${r.name}`, title: r.name, tags, data: r });
  }
  for (const l of tripwiresFromState()) {
    for (const dir of ["in", "out"]) {
      cards.push({ kind: "tripwire", dir, series: `tripwire:${l.name}:${dir}`, title: `${l.name} · ${dir}`, tags: ["Tripwire"], data: l });
    }
  }
  return cards;
}

const fmtWhen = (t, range) => (range === "7d" ? `${fmtDay(t)} ${fmtTime(t)}` : fmtTime(t));

/** A small ⓘ button whose explanation shows on hover, focus or tap. */
function infoButton(text) {
  return el("button", { type: "button", class: "info", "data-tip": text, "aria-label": text, text: "i" });
}

function stat(key, label, tip) {
  return el("div", { class: "mini-stat" },
    el("div", { class: "mini-label" }, label, " ", infoButton(tip)),
    el("div", { class: "mini-value", "data-stat": key, text: "–" }),
    el("div", { class: "mini-note", "data-note": key, text: " " }));
}

function renderRegionCards() {
  const cards = seriesCards();
  const nRegions = regionsFromState().length;
  const nTripwires = tripwiresFromState().length;
  $("#rg-eyebrow").textContent = `${plural(nRegions, "region", "regions")} · ${plural(nTripwires, "tripwire", "tripwires")} · defined in ${ui.cfg ? ui.cfg.path.split("/").pop() : "the config file"}`;
  $("#rg-empty").hidden = cards.length > 0;
  $("#rg-note").hidden = cards.length === 0;

  const wrap = $("#rg-cards");
  const key = JSON.stringify(cards.map((c) => [c.series, c.tags]));
  if (wrap.dataset.key !== key) {
    wrap.dataset.key = key;
    wrap.replaceChildren();
    for (const c of cards) {
      const range = ui.rgRange[c.series] || "24h";
      const seg = el("div", { class: "seg", role: "group", "aria-label": "Range" },
        ...RANGES.map(([value, text]) => {
          const b = el("button", { text, class: value === range ? "on" : "" });
          b.addEventListener("click", () => {
            ui.rgRange[c.series] = value;
            for (const o of seg.children) o.classList.toggle("on", o === b);
            loadSeriesCard(c);
          });
          return b;
        }));
      const isLine = c.kind === "tripwire";
      const card = el("div", { class: "card series-card", "data-series": c.series },
        el("div", { class: "card-head" },
          el("div", { class: "head-group" }, el("h2", { text: c.title }), seg),
          el("div", { class: "tags" }, ...c.tags.map((t) => el("span", { class: "pill tag", text: t, "data-tip": tagTip(t) })))),
        el("div", { class: "mini-stats" },
          isLine
            ? stat("live", "Crossings today", "Crossings in this direction since midnight.")
            : stat("live", "In region now", "People whose feet are inside the region right now (after the minimum dwell, if one is set)."),
          isLine
            ? stat("peak", "Busiest period", "The chart bar below with the most crossings in this direction, and its time.")
            : stat("peak", "Peak in region", "The most people in the region at the same moment in the chosen period, and when."),
          isLine
            ? stat("total", "Crossings", "Crossings in this direction in the chosen period.")
            : stat("total", "People seen", "Different people counted in the region in the chosen period. Someone who stays counts once.")),
        el("div", { class: "chart", "data-chart": "" }));
      wrap.append(card);
    }
    loadRegionCharts();
  }
  // Live numbers, every second.
  for (const c of cards) {
    const card = wrap.querySelector(`[data-series="${CSS.escape(c.series)}"]`);
    if (!card) continue;
    const live = c.kind === "tripwire" ? c.data[c.dir] : c.data.count;
    card.querySelector('[data-stat="live"]').textContent = String(live);
    card.querySelector('[data-note="live"]').textContent = c.kind === "tripwire" ? "since midnight" : "updated every second";
  }
}

async function loadSeriesCard(c) {
  const card = document.querySelector(`#rg-cards [data-series="${CSS.escape(c.series)}"]`);
  if (!card) return;
  const range = ui.rgRange[c.series] || "24h";
  const rangeText = RANGES.find(([v]) => v === range)[2];
  const isLine = c.kind === "tripwire";
  try {
    const data = await api(`/api/chart?series=${encodeURIComponent(c.series)}&range=${range}`);
    barChart(card.querySelector("[data-chart]"), data, { range, crossings: isLine });
    const set = (key, value, note) => {
      card.querySelector(`[data-stat="${key}"]`).textContent = value;
      card.querySelector(`[data-note="${key}"]`).textContent = note;
    };
    const sum = data.summary || {};
    set("total", fmtNum(sum.unique), rangeText);
    if (isLine) {
      // The bar with the most crossings in the range.
      const best = data.buckets.reduce((b, x) => ((x.unique ?? -1) > (b ? b.unique ?? -1 : -1) ? x : b), null);
      if (best && best.unique) {
        set("peak", fmtNum(best.unique), `${fmtWhen(best.t, range)}–${fmtTime(best.t + data.bucket_s)}`);
      } else {
        set("peak", "0", rangeText);
      }
    } else {
      set("peak", fmtNum(sum.peak), sum.peak && sum.peak_at ? `at ${fmtWhen(sum.peak_at, range)}` : rangeText);
    }
  } catch (e) {
    card.querySelector("[data-chart]").replaceChildren(el("div", { class: "chart-empty", text: `Could not load history: ${e.message}` }));
  }
}

async function loadRegionCharts() {
  await Promise.all(seriesCards().map(loadSeriesCard));
}

// ── Config page ───────────────────────────────────────────────────────────────

async function loadConfig(force = false) {
  if (ui.cfgDirty && !force) { renderConfigFrame(); return; }
  try {
    ui.cfg = await api("/api/config");
  } catch (e) {
    setPill($("#cf-status"), "bad", "Unavailable");
    $("#cf-text").value = `# ${e.message}`;
    return;
  }
  ui.cfgFmt = ui.cfg.format;
  ui.cfgDirty = false;
  ui.cfgPreviewRegions = ui.cfg.regions;
  setEditorShapes(ui.cfg);
  $("#cf-path").textContent = ui.cfg.path;
  $("#cf-text").value = ui.cfg.text;
  for (const b of document.querySelectorAll("#cf-tabs button")) b.classList.toggle("on", b.dataset.fmt === ui.cfgFmt);
  applyReadOnly();
  showValidation(ui.cfg);
  updateGutter();
  renderConfigFrame(true);
}

function applyReadOnly() {
  const ro = ui.cfg && ui.cfg.read_only;
  const viewingOther = ui.cfg && ui.cfgFmt !== ui.cfg.format;
  $("#cf-text").readOnly = Boolean(ro || viewingOther);
  $("#cf-save").hidden = Boolean(ro);
  $("#dt-card").hidden = Boolean(ro);
  $("#cf-save").disabled = Boolean(viewingOther);
  $("#cf-note").textContent = ro
    ? "This page is read-only (web.config_read_only: true). Edit the file over SSH; the app reloads it when it changes."
    : viewingOther
      ? `Read-only ${ui.cfgFmt.toUpperCase()} view of the same settings. The file on the camera is ${ui.cfg.format.toUpperCase()}; switch back to edit it.`
      : "This is the same file the app reads at start-up. You can also edit it over SSH; the app reloads when it changes. Invalid files are rejected and the last good config keeps running.";
}

function showValidation(info) {
  const problems = $("#cf-problems");
  problems.replaceChildren();
  if (info.valid) {
    const n = (info.regions || []).length;
    setPill($("#cf-status"), "ok", `Valid · ${n} region${n === 1 ? "" : "s"}`);
    problems.hidden = true;
    ui.errorLines = new Set();
  } else {
    setPill($("#cf-status"), "bad", `${info.problems.length} problem${info.problems.length === 1 ? "" : "s"}`);
    for (const p of info.problems) {
      const li = el("li", { text: `${p.line ? "Line " + p.line : "File"}${p.path ? " (" + p.path + ")" : ""}: ${p.message}` });
      if (p.line) li.addEventListener("click", () => goToLine(p.line));
      problems.append(li);
    }
    problems.hidden = false;
    ui.errorLines = new Set(info.problems.map((p) => p.line).filter(Boolean));
  }
  updateGutter();
}

function updateGutter() {
  const lines = $("#cf-text").value.split("\n").length;
  const gutter = $("#cf-gutter");
  gutter.replaceChildren();
  for (let i = 1; i <= lines; i++) {
    const span = el("span", { text: String(i) });
    if (ui.errorLines && ui.errorLines.has(i) && ui.cfgFmt === (ui.cfg && ui.cfg.format)) span.className = "err";
    gutter.append(span, "\n");
  }
  gutter.scrollTop = $("#cf-text").scrollTop;
}

function goToLine(line) {
  const ta = $("#cf-text");
  const lines = ta.value.split("\n");
  const start = lines.slice(0, line - 1).reduce((n, l) => n + l.length + 1, 0);
  ta.focus();
  ta.setSelectionRange(start, start + (lines[line - 1] || "").length);
  ta.scrollTop = Math.max(0, (line - 5) * 22);
}

async function validateEditor() {
  if (ui.cfgFmt !== ui.cfg.format) return;
  try {
    const info = await api("/api/config/validate", { json: { text: $("#cf-text").value } });
    showValidation(info);
    if (info.valid) {
      ui.cfgPreviewRegions = info.regions;
      setEditorShapes(info);
    }
    renderConfigFrame();
    return info;
  } catch (e) {
    toast(`Validation failed: ${e.message}`);
  }
}

async function saveConfig() {
  await commitChain;   // let any region edit reach the text first
  const info = await validateEditor();
  if (!info || !info.valid) { toast("Fix the problems listed under the editor, then save again."); return; }
  const before = ui.state ? ui.state.config_loaded_at : 0;
  try {
    const res = await api("/api/config", { json: { text: $("#cf-text").value } });
    if (!res.saved) { showValidation(res); return; }
  } catch (e) {
    toast(`Not saved: ${e.message}`);
    return;
  }
  ui.cfgDirty = false;
  toast("Saved. Reloading…");
  // The app picks up the file within about a second; confirm it did.
  for (let i = 0; i < 10; i++) {
    await new Promise((r) => setTimeout(r, 500));
    await pollState();
    if (ui.state && ui.state.config_loaded_at !== before) { toast("Saved and reloaded."); break; }
  }
  await loadConfig(true);
}

async function switchFormat(fmt) {
  if (!ui.cfg || fmt === ui.cfgFmt) return;
  const ta = $("#cf-text");
  if (fmt === ui.cfg.format) {
    ta.value = ui.cfgEditText ?? ui.cfg.text;
  } else {
    ui.cfgEditText = ta.value;
    if (fmt === "json") {
      try {
        ta.value = (await api("/api/config/convert", { json: { text: ta.value } })).text;
      } catch (e) {
        toast(e.message);
        return;
      }
    } else {
      ta.value = "# The file on the camera is JSON. Edit it in the JSON tab.\n";
    }
  }
  ui.cfgFmt = fmt;
  for (const b of document.querySelectorAll("#cf-tabs button")) b.classList.toggle("on", b.dataset.fmt === fmt);
  applyReadOnly();
  updateGutter();
  renderConfigFrame(true);
}

// ── Region and tripwire editor ────────────────────────────────────────────────
//
// The editor works on a copy of the regions and tripwires. Every finished change (a
// drag, a new or deleted shape, a rename) is sent with the editor text to the
// camera, which rewrites only the `regions:` and `tripwires:` blocks of the text and
// validates the result. The text goes back into the editor, so the file is always
// what you see, and nothing is written to disk until Save & reload.

const clone = (v) => JSON.parse(JSON.stringify(v));

function frameSize() {
  return (ui.cfg && ui.cfg.frame_size) || (ui.state && ui.state.frame_size) || [1920, 1080];
}

/** Why the editor can't be used right now, or "" if it can. */
function editorLocked() {
  if (!ui.cfg) return "Loading…";
  if (ui.cfg.read_only) return "Read-only (web.config_read_only: true).";
  if (ui.cfgFmt !== ui.cfg.format) return `Switch to the ${ui.cfg.format.toUpperCase()} tab to edit regions and tripwires.`;
  return "";
}

/** Load regions and tripwires from a validated config (unless the user is mid-change). */
function setEditorShapes(info) {
  const ed = ui.ed;
  if (ed.drag || ed.pending || !info || !info.regions) return;
  ed.regions = clone(info.regions || []);
  ed.tripwires = clone(info.tripwires || []);
  if (ed.sel && !selected()) ed.sel = null;
  renderConfigFrame(true);
}

/** The selected shape, or null. */
function selected() {
  const ed = ui.ed;
  if (!ed.sel) return null;
  return (ed.sel.kind === "tripwire" ? ed.tripwires : ed.regions)[ed.sel.i] || null;
}

function shapePoints(kind, i) {
  const ed = ui.ed;
  return kind === "tripwire" ? ed.tripwires[i].points : ed.regions[i].polygon;
}

function setShapePoints(kind, i, pts) {
  const ed = ui.ed;
  if (kind === "tripwire") ed.tripwires[i].points = pts;
  else ed.regions[i].polygon = pts;
}

function renderConfigFrame(force = false) {
  if (ui.page !== "config") return;
  const size = frameSize();
  const ed = ui.ed;
  const sig = JSON.stringify([size, ui.video]);
  if (force || sig !== ed.sig) {
    ed.sig = sig;
    $("#cf-axis").replaceChildren(...[0, 0.25, 0.5, 0.75, 1].map((f) => el("span", { text: String(Math.round(size[0] * f)) })));
    const root = $("#cf-svg");
    drawFrame(root, { size, regions: [], grid: Math.round(size[0] / 16), background: !ui.video });
    ed.layer = svg("g", {});
    root.append(ed.layer);
    $("#cf-bg-note").textContent = ui.video ? "" : "No live video (web.live_video is off, or the source is a recording), so boxes are drawn on a blank frame.";
    $("#cf-bg-note").hidden = ui.video;
    force = true;
  }
  // Only redraw the editor when something changed, never on the once-a-second poll:
  // replacing the handles under the pointer would break clicks and drags.
  if (force) renderEditor();
}

/** Pointer position in frame pixels, clamped to the frame. */
function toFrame(e) {
  const root = $("#cf-svg");
  const pt = root.createSVGPoint();
  pt.x = e.clientX;
  pt.y = e.clientY;
  const p = pt.matrixTransform(root.getScreenCTM().inverse());
  const [w, h] = frameSize();
  return [Math.round(Math.min(w, Math.max(0, p.x))), Math.round(Math.min(h, Math.max(0, p.y)))];
}

/** Frame pixels per screen pixel, so handles stay the same size on screen. */
function pxScale() {
  const r = $("#cf-svg").getBoundingClientRect();
  const [w, h] = frameSize();
  return r.width ? Math.max(w / r.width, h / r.height) : 3;
}

function renderEditor() {
  const ed = ui.ed;
  const layer = ed.layer;
  if (!layer) return;
  const k = pxScale();
  const locked = editorLocked();
  const root = $("#cf-svg");
  root.classList.toggle("locked", Boolean(locked));
  root.classList.toggle("drawing", Boolean(ed.drawing));
  layer.replaceChildren();
  const isSel = (kind, i) => ed.sel && ed.sel.kind === kind && ed.sel.i === i;

  ed.regions.forEach((r, i) => {
    const color = REGION_COLORS[i % REGION_COLORS.length];
    const sel = isSel("region", i);
    layer.append(svg("polygon", {
      points: r.polygon.map((p) => p.join(",")).join(" "),
      fill: color, "fill-opacity": sel ? 0.25 : 0.12, stroke: color,
      "stroke-width": (sel ? 3.5 : 2.5) * k, "stroke-linejoin": "round",
      "data-role": "body", "data-kind": "region", "data-i": i,
    }));
    const [lx, ly] = r.polygon.reduce(([ax, ay], [x, y]) => (y < ay || (y === ay && x < ax) ? [x, y] : [ax, ay]), [Infinity, Infinity]);
    const fs = 13 * k;
    const text = svg("text", { x: lx + 8 * k, y: ly + 6 * k + fs, fill: "#15191d", "font-size": fs,
      "font-family": "ui-monospace, Menlo, monospace", "pointer-events": "none" }, r.name || "(no name)");
    const bg = svg("rect", { x: lx + 2 * k, y: ly + 4 * k, rx: 9 * k, height: fs + 8 * k, fill: color, "pointer-events": "none" });
    layer.append(bg, text);
    requestAnimationFrame(() => { try { bg.setAttribute("width", text.getBBox().width + 12 * k); } catch { /* hidden */ } });
  });

  ed.tripwires.forEach((l, i) => {
    for (const shape of tripwireShapes(l, { k, label: l.name || "(no name)", selected: isSel("tripwire", i), role: "body", index: i })) {
      if (shape.dataset.role) shape.dataset.kind = "tripwire";
      layer.append(shape);
    }
  });

  const s = selected();
  if (s && !locked && !ed.drawing) {
    const { kind, i } = ed.sel;
    const color = kind === "tripwire" ? TRIPWIRE_COLOR : REGION_COLORS[i % REGION_COLORS.length];
    const pts = shapePoints(kind, i);
    if (kind === "region") {
      pts.forEach((p, v) => {
        const q = pts[(v + 1) % pts.length];
        layer.append(svg("circle", { cx: (p[0] + q[0]) / 2, cy: (p[1] + q[1]) / 2, r: 5 * k,
          fill: color, stroke: "#fff", "stroke-width": 1.5 * k, opacity: 0.85,
          "data-role": "mid", "data-kind": kind, "data-i": i, "data-v": v }));
      });
    }
    pts.forEach((p, v) => {
      layer.append(svg("circle", { cx: p[0], cy: p[1], r: 8 * k, fill: "#fff", stroke: color,
        "stroke-width": 3 * k, "data-role": "vertex", "data-kind": kind, "data-i": i, "data-v": v }));
    });
  }

  if (ed.drawing) {
    const isLine = ed.drawing.kind === "tripwire";
    const color = isLine ? TRIPWIRE_COLOR : "#e07f2a";
    const pts = ed.drawing.points.concat(ed.cursor ? [ed.cursor] : []);
    layer.append(svg("polyline", { points: pts.map((p) => p.join(",")).join(" "), fill: isLine ? "none" : "rgba(224,127,42,0.12)",
      stroke: color, "stroke-width": 3 * k, "stroke-dasharray": `${8 * k} ${6 * k}`, "pointer-events": "none" }));
    ed.drawing.points.forEach((p, n) => {
      layer.append(svg("circle", { cx: p[0], cy: p[1], r: (n === 0 && !isLine ? 10 : 6) * k,
        fill: n === 0 ? color : "#fff", stroke: color, "stroke-width": 2.5 * k, "pointer-events": "none" }));
    });
  }
  renderEditorForm();
}

function renderEditorForm() {
  const ed = ui.ed;
  const locked = editorLocked();
  const s = selected();
  const kind = ed.sel && ed.sel.kind;
  const drawing = ed.drawing && ed.drawing.kind;
  $("#ed-new").disabled = Boolean(locked) || drawing === "tripwire";
  $("#ed-new-tripwire").disabled = Boolean(locked) || drawing === "region";
  $("#ed-new").textContent = drawing === "region" ? "Cancel" : "New region";
  $("#ed-new-tripwire").textContent = drawing === "tripwire" ? "Cancel" : "New tripwire";
  $("#ed-undo").disabled = Boolean(locked) || !ed.undo.length;
  let hint;
  if (locked) hint = locked;
  else if (drawing === "tripwire") hint = ed.drawing.points.length ? "Click where the tripwire ends. Esc cancels." : "Click where the tripwire starts, across the floor where people walk.";
  else if (drawing === "region") hint = ed.drawing.points.length < 3 ? "Click to place each corner." : "Click the first corner (or press Enter) to finish. Esc cancels.";
  else if (s && kind === "tripwire") hint = `${s.name}: people crossing towards the arrow count as "in".`;
  else if (s) hint = `${s.name}: ${s.polygon.length} corners`;
  else hint = "Click a region or tripwire to edit it, or draw a new one.";
  $("#ed-hint").textContent = hint;
  const form = $("#ed-form");
  form.hidden = !s || Boolean(locked) || Boolean(ed.drawing);
  if (!s) return;
  $("#ed-dwell-label").hidden = kind !== "region";
  $("#ed-flip").hidden = kind !== "tripwire";
  $("#ed-delete").textContent = kind === "tripwire" ? "Delete tripwire" : "Delete region";
  if (document.activeElement !== $("#ed-name")) $("#ed-name").value = s.name;
  if (kind === "region" && document.activeElement !== $("#ed-dwell")) $("#ed-dwell").value = s.min_dwell_s ? String(s.min_dwell_s) : "0";
}

function pushUndo() {
  const ed = ui.ed;
  ed.undo.push(clone({ regions: ed.regions, tripwires: ed.tripwires }));
  if (ed.undo.length > 50) ed.undo.shift();
}

let commitChain = Promise.resolve();

/** Write the editor's regions and tripwires into the file text (not saved). */
function commitShapes() {
  const ed = ui.ed;
  ed.pending = (ed.pending || 0) + 1;
  const body = { text: null, regions: clone(ed.regions), tripwires: clone(ed.tripwires) };
  commitChain = commitChain.then(async () => {
    try {
      body.text = $("#cf-text").value;
      const res = await api("/api/config/shapes", { json: body });
      $("#cf-text").value = res.text;
      ui.cfgDirty = true;
      updateGutter();
      showValidation(res);
      if (res.valid) {
        ui.cfgPreviewRegions = res.regions;
        setPill($("#cf-status"), null, "Edited · not saved");
      }
    } catch (e) {
      toast(`Couldn't update the file text: ${e.message}`);
    } finally {
      ed.pending -= 1;
    }
  });
  renderEditor();
}

function uniqueName(base) {
  const ed = ui.ed;
  const names = new Set([...ed.regions, ...ed.tripwires].map((r) => r.name));
  let n = (base === "Tripwire" ? ed.tripwires : ed.regions).length + 1;
  while (names.has(`${base} ${n}`)) n++;
  return `${base} ${n}`;
}

function finishDrawing() {
  const ed = ui.ed;
  const k = pxScale();
  const { kind } = ed.drawing;
  // Drop repeated points (a double-click places two).
  const pts = ed.drawing.points.filter((p, n, a) => n === 0 || Math.hypot(p[0] - a[n - 1][0], p[1] - a[n - 1][1]) > 4 * k);
  ed.drawing = null;
  if (kind === "tripwire") {
    if (pts.length < 2 || Math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]) < 20) {
      toast("Click two points a little further apart."); renderEditor(); return;
    }
    pushUndo();
    ed.tripwires.push({ name: uniqueName("Tripwire"), points: pts.slice(0, 2) });
    ed.sel = { kind: "tripwire", i: ed.tripwires.length - 1 };
  } else {
    if (pts.length < 3) { toast("A region needs at least 3 corners."); renderEditor(); return; }
    pushUndo();
    ed.regions.push({ name: uniqueName("Region"), polygon: pts, min_dwell_s: 0 });
    ed.sel = { kind: "region", i: ed.regions.length - 1 };
  }
  commitShapes();
  $("#ed-name").focus();
  $("#ed-name").select();
}

function deleteVertex(i, v) {
  const r = ui.ed.regions[i];
  if (!r) return;
  if (r.polygon.length <= 3) { toast("A region needs at least 3 corners. Use Delete region to remove it."); return; }
  pushUndo();
  r.polygon.splice(v, 1);
  commitShapes();
}

function startDrawing(kind) {
  const ed = ui.ed;
  ed.drawing = ed.drawing && ed.drawing.kind === kind ? null : { kind, points: [] };
  ed.sel = null;
  renderEditor();
}

function wireEditor() {
  const root = $("#cf-svg");
  const ed = ui.ed;

  root.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || editorLocked()) return;
    const p = toFrame(e);
    if (ed.drawing) {
      const pts = ed.drawing.points;
      if (ed.drawing.kind === "tripwire") {
        pts.push(p);
        if (pts.length === 2) finishDrawing(); else renderEditor();
      } else if (pts.length >= 3 && Math.hypot(p[0] - pts[0][0], p[1] - pts[0][1]) < 14 * pxScale()) {
        finishDrawing();
      } else {
        pts.push(p);
        renderEditor();
      }
      return;
    }
    const t = e.target.dataset || {};
    const kind = t.kind, i = Number(t.i), v = Number(t.v);
    if (t.role === "vertex") {
      // Double-click a region corner to remove it. (Detected here because the pointer
      // capture below means the browser's dblclick lands on the <svg>, not the corner.)
      const last = ed.lastVertexDown;
      ed.lastVertexDown = { kind, i, v, at: e.timeStamp };
      if (kind === "region" && last && last.kind === kind && last.i === i && last.v === v && e.timeStamp - last.at < 400) {
        ed.lastVertexDown = null;
        e.preventDefault();
        deleteVertex(i, v);
        return;
      }
      pushUndo();
      ed.drag = { kind: "vertex", shape: kind, i, v, moved: false };
      root.setPointerCapture(e.pointerId);
      e.preventDefault();
      return;   // no redraw, so a second click hits the same corner
    }
    if (t.role === "mid") {
      pushUndo();
      ed.regions[i].polygon.splice(v + 1, 0, p);
      ed.drag = { kind: "vertex", shape: "region", i, v: v + 1, moved: true };
    } else if (t.role === "body") {
      ed.sel = { kind, i };
      pushUndo();
      ed.drag = { kind: "move", shape: kind, i, start: p, orig: clone(shapePoints(kind, i)), moved: false };
    } else {
      ed.sel = null;
    }
    if (ed.drag) root.setPointerCapture(e.pointerId);
    e.preventDefault();
    renderEditor();
  });

  root.addEventListener("pointermove", (e) => {
    const p = toFrame(e);
    ed.cursor = p;
    $("#cf-cursor").textContent = `Cursor: x ${p[0]} · y ${p[1]}`;
    const d = ed.drag;
    if (d && d.kind === "vertex") {
      const pts = shapePoints(d.shape, d.i);
      pts[d.v] = p;
      d.moved = true;
    } else if (d && d.kind === "move") {
      // Move the whole shape, but keep every point inside the frame.
      const [w, h] = frameSize();
      const xs = d.orig.map((q) => q[0]), ys = d.orig.map((q) => q[1]);
      const dx = Math.min(w - Math.max(...xs), Math.max(-Math.min(...xs), p[0] - d.start[0]));
      const dy = Math.min(h - Math.max(...ys), Math.max(-Math.min(...ys), p[1] - d.start[1]));
      setShapePoints(d.shape, d.i, d.orig.map(([x, y]) => [x + dx, y + dy]));
      d.moved = d.moved || dx !== 0 || dy !== 0;
    } else if (!ed.drawing) {
      return;
    }
    renderEditor();
  });

  const endDrag = () => {
    const d = ed.drag;
    if (!d) return;
    ed.drag = null;
    if (d.moved) commitShapes();
    else ed.undo.pop();   // just a click: nothing changed
  };
  root.addEventListener("pointerup", endDrag);
  root.addEventListener("pointercancel", endDrag);
  root.addEventListener("pointerleave", () => {
    ed.cursor = null;
    $("#cf-cursor").textContent = "Cursor: –";
    if (ed.drawing) renderEditor();
  });
  root.addEventListener("contextmenu", (e) => {
    const t = e.target.dataset || {};
    if (t.role === "vertex" && t.kind === "region" && !editorLocked()) {
      e.preventDefault();
      deleteVertex(Number(t.i), Number(t.v));
    }
  });

  $("#ed-new").addEventListener("click", () => startDrawing("region"));
  $("#ed-new-tripwire").addEventListener("click", () => startDrawing("tripwire"));
  $("#ed-undo").addEventListener("click", () => {
    if (!ed.undo.length) return;
    const prev = ed.undo.pop();
    ed.regions = prev.regions;
    ed.tripwires = prev.tripwires;
    if (!selected()) ed.sel = null;
    commitShapes();
  });
  $("#ed-delete").addEventListener("click", () => {
    if (!ed.sel) return;
    pushUndo();
    (ed.sel.kind === "tripwire" ? ed.tripwires : ed.regions).splice(ed.sel.i, 1);
    ed.sel = null;
    commitShapes();
  });
  $("#ed-flip").addEventListener("click", () => {
    const s = selected();
    if (!s || ed.sel.kind !== "tripwire") return;
    pushUndo();
    s.points.reverse();
    commitShapes();
  });
  $("#ed-name").addEventListener("change", (e) => {
    const s = selected();
    const name = e.target.value.trim();
    if (!s || name === s.name) return;
    if (!name) { e.target.value = s.name; return; }
    pushUndo();
    s.name = name;
    commitShapes();
  });
  $("#ed-dwell").addEventListener("change", (e) => {
    const s = selected();
    const value = Number(e.target.value);
    if (!s || ed.sel.kind !== "region") return;
    if (!Number.isFinite(value) || value < 0) { e.target.value = String(s.min_dwell_s || 0); return; }
    if (value === (s.min_dwell_s || 0)) return;
    pushUndo();
    s.min_dwell_s = value;
    commitShapes();
  });
  for (const input of [$("#ed-name"), $("#ed-dwell")]) {
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") e.target.blur(); });
  }

  document.addEventListener("keydown", (e) => {
    if (ui.page !== "config") return;
    const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
    if (ed.drawing && e.key === "Escape") { ed.drawing = null; renderEditor(); return; }
    if (ed.drawing && e.key === "Enter" && ed.drawing.kind === "region") { e.preventDefault(); finishDrawing(); return; }
    if (typing) return;
    if (e.key === "Escape" && ed.sel) { ed.sel = null; renderEditor(); }
    if ((e.metaKey || e.ctrlKey) && e.key === "z" && ed.undo.length && !editorLocked()) {
      e.preventDefault();
      $("#ed-undo").click();
    }
  });
  window.addEventListener("resize", () => renderConfigFrame(true));
}

async function clearHistory() {
  if (!window.confirm(`Permanently delete all stored history?\n\nCharts, peaks, today's totals and tripwire crossings all start again from zero. This can't be undone.`)) return;
  const btn = $("#dt-clear");
  btn.disabled = true;
  try {
    const res = await api("/api/history/clear", { json: {} });
    toast(`History cleared (${res.deleted} rows deleted).`);
    await Promise.all([pollToday(), pollState()]);
    renderConfigFrame(true);
  } catch (e) {
    toast(`Not cleared: ${e.message}`);
  } finally {
    btn.disabled = false;
  }
}

// ── wiring ────────────────────────────────────────────────────────────────────

function wire() {
  window.addEventListener("hashchange", route);

  for (const b of document.querySelectorAll("#ov-range button")) {
    b.addEventListener("click", () => {
      ui.ovRange = b.dataset.range;
      for (const o of document.querySelectorAll("#ov-range button")) o.classList.toggle("on", o === b);
      loadOverviewChart();
    });
  }
  $("#ov-start-hide").addEventListener("click", () => {
    pref("hideStart", "1");
    ui.helpOpen = false;
    renderAll();
  });
  $("#ov-help").addEventListener("click", () => {
    ui.helpOpen = true;
    renderAll();
    $("#ov-start").scrollIntoView({ behavior: "smooth", block: "start" });
  });
  $("#ov-series").addEventListener("change", (e) => { ui.ovSeries = e.target.value; loadOverviewChart(); });

  const ta = $("#cf-text");
  let validateTimer;
  ta.addEventListener("input", () => {
    ui.cfgDirty = true;
    setPill($("#cf-status"), null, "Edited · not validated");
    updateGutter();
    // Validate shortly after typing stops, so the region outlines follow the text.
    clearTimeout(validateTimer);
    validateTimer = setTimeout(validateEditor, 700);
  });
  ta.addEventListener("scroll", () => { $("#cf-gutter").scrollTop = ta.scrollTop; });
  ta.addEventListener("keydown", (e) => {
    if (e.key === "Tab" && !ta.readOnly) {   // YAML uses spaces, so Tab inserts two
      e.preventDefault();
      ta.setRangeText("  ", ta.selectionStart, ta.selectionEnd, "end");
      ta.dispatchEvent(new Event("input"));
    }
    if ((e.metaKey || e.ctrlKey) && e.key === "s") { e.preventDefault(); saveConfig(); }
  });
  $("#cf-validate").addEventListener("click", validateEditor);
  $("#cf-save").addEventListener("click", saveConfig);
  $("#dt-clear").addEventListener("click", clearHistory);
  for (const b of document.querySelectorAll("#cf-tabs button")) b.addEventListener("click", () => switchFormat(b.dataset.fmt));

  wireEditor();

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") ui.video = updateLiveVideo(false);
    renderAll();
  });
  for (const sel of Object.values(LIVE_IMAGES)) {
    $(sel).addEventListener("error", (e) => {
      // Stream refused or dropped (e.g. too many viewers): retry on a later poll.
      const img = e.currentTarget;
      if (!img.dataset.on) return;   // we closed it ourselves
      delete img.dataset.on;
      img.dataset.failedAt = String(Date.now());
      img.hidden = true;
    });
  }

  window.addEventListener("beforeunload", (e) => { if (ui.cfgDirty) e.preventDefault(); });
}

async function start() {
  wire();
  await Promise.all([pollState(), pollToday()]);
  route();
  setInterval(pollState, 1000);
  setInterval(pollToday, 15000);
  setInterval(() => { if (ui.page === "overview") loadOverviewChart(); }, 30000);
  setInterval(() => { if (ui.page === "regions") loadRegionCharts(); }, 30000);
}

start();
