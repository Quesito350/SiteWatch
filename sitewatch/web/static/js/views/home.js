// Overview (0.9.3, the start page): a panel each for Vehicles, Control Room and Infrastructure - the tab's
// status, counts, a few headline numbers and a chip per vehicle / station / location (worst first). In Live,
// groups that have gone quiet are left out as on the tabs (quiet.js); History colours the chips by the worst
// status of the range and hides the numbers (they are live).
// 0.9.9: the map under the panels (map.js, embedded) instead of the "Needs attention now" list - new problems
// are toasts (toasts.js) and the Errors button lists them all; "Full screen" (app.js: the wall layout).
// 1.0.0: fluid and resizable - drag the handles between the panels (their widths) and the bar above the map (how
// much of the height it gets); A- / A+ size the panels' text and chips; Reset layout. Kept in this browser, for
// the normal page and full screen apart (a wall screen and a laptop each keep their own). In full screen the
// panels' text also grows with the screen.

import { get } from "../api.js";
import { h, s, setClass, setText } from "../dom.js";
import { fmtValue, metricLevel, statusName, STATUS_LABEL } from "../fmt.js";
import { ordered, orderToggle } from "../order.js";
import { isQuiet, quietText, setShowHidden, showHidden } from "../quiet.js";
import { badge, countsLine, dot, updateBadge, updateDot } from "../status.js";
import { node, rangeLabel, store, window_ } from "../store.js";
import { chooseView, inView } from "../view.js";
import { splitter } from "../widgets/splitter.js";
import { TAB_TITLE } from "./common.js";
import { mapView } from "./map.js";

const LAYOUT_KEY = "sw_home_layout";
const SIZES = [0.8, 0.9, 1, 1.12, 1.25, 1.4, 1.6, 1.8];          // A- / A+ steps (1 = normal)
const DEFAULTS = { normal: { cols: null, mapVh: 52, size: 2 }, wall: { cols: null, panelsVh: 36, size: 2 } };
const MIN_COL = 0.14;

function loadLayout() {
  try {
    const got = JSON.parse(localStorage.getItem(LAYOUT_KEY) || "{}");
    return { normal: { ...DEFAULTS.normal, ...(got.normal || {}) }, wall: { ...DEFAULTS.wall, ...(got.wall || {}) } };
  } catch { return structuredClone(DEFAULTS); }
}
function saveLayout(l) { try { localStorage.setItem(LAYOUT_KEY, JSON.stringify(l)); } catch { /* private window */ } }
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

const TABS = ["vehicles", "control", "infrastructure"];
const NOUN = { vehicles: ["vehicle", "vehicles"], control: ["station", "stations"], infrastructure: ["location", "locations"] };
const ANSWERING = (s) => s !== 1 && s !== 2;          // not Unknown, not Offline

const compsOf = (type) => Object.values(store.comps).filter((c) => c.type === type);
const metric = (cid, m) => (cid ? node(cid).m?.[m] ?? null : null);
const firstMetric = (type, m) => compsOf(type).map((c) => metric(c.id, m)).find((v) => v != null) ?? null;
// 1.2.0: the site's own Mobius server - another server's assets and clients are its own, not the site's
const siteMobius = (m) => (store.meta.mobius_main && store.comps[store.meta.mobius_main]
  ? metric(store.meta.mobius_main, m) : firstMetric("mobius_server", m));
const count = (v) => (v == null ? { text: "–" } : { text: String(Math.round(v)) });

function measured(m, v, sub = "") {
  return v == null ? { text: "–" } : { text: fmtValue(m, v), level: metricLevel(m, v), sub };
}

function worstLatency(groups) {
  let best = null;
  for (const g of groups) {
    const vcu = g.components.find((c) => c.type === "vcu");
    const radio = g.components.find((c) => c.type === "rajant" || c.type === "cell_modem");
    const [m, v] = metric(vcu?.id, "vcu_comms_latency_ms") != null ? ["vcu_comms_latency_ms", metric(vcu.id, "vcu_comms_latency_ms")]
      : ["ping_rtt_ms", metric(radio?.id, "ping_rtt_ms")];
    if (v != null && (!best || v > best.v)) best = { m, v, g };
  }
  return best ? measured(best.m, best.v, best.g.name) : { text: "–" };
}

function lowestBattery(groups) {
  let low = null;
  const ids = new Set(groups.map((g) => g.id));             // 1.2.0: the places in this browser's view
  for (const c of compsOf("victron_cerbo").filter((x) => ids.has(x.group))) {
    const v = metric(c.id, "power_soc_pct");
    if (v != null && (!low || v < low.v)) low = { v, c };
  }
  return low ? measured("power_soc_pct", low.v, store.groups[low.c.group]?.name || "") : { text: "–" };
}

function linksDown(groups) {
  const seen = new Set();
  const ids = new Set(groups.map((g) => g.id));             // 1.2.0: a link with an end in this browser's view
  let pairs = 0, down = 0;
  for (const c of Object.values(store.comps)) {
    if (!c.partner || !store.comps[c.partner]) continue;
    if (!ids.has(c.group) && !ids.has(store.comps[c.partner].group)) continue;
    const key = [c.id, c.partner].sort().join("|");
    if (seen.has(key)) continue;
    seen.add(key);
    pairs += 1;
    if ([c.id, c.partner].some((id) => node(id).s === 2 || node(id).s === 4)) down += 1;
  }
  return pairs ? { text: `${down} of ${pairs}`, level: down ? "critical" : null } : { text: "–" };
}

const answering = (groups) => ({ text: `${groups.filter((g) => ANSWERING(node(g.id).s)).length} of ${groups.length}` });

const NUMBERS = {
  vehicles: [
    { label: "In service", value: answering },
    { label: "Talking to Mobius", value: () => count(siteMobius("mobius_assets")) },
    { label: "On All-Stop", value: () => count(firstMetric("allstop", "allstop_vehicles")) },
    { label: "Worst comms latency", value: worstLatency },
  ],
  control: [
    { label: "Mobius assets", value: () => count(siteMobius("mobius_assets")) },
    { label: "Mobius clients", value: () => count(siteMobius("mobius_clients")) },
    { label: "All-Stop vehicles", value: () => count(firstMetric("allstop", "allstop_vehicles")) },
    { label: "InfluxDB data age", value: () => measured("influx_write_age_s", firstMetric("influxdb", "influx_write_age_s")) },
  ],
  infrastructure: [
    { label: "Locations answering", value: answering },
    { label: "Lowest battery", value: lowestBattery },
    { label: "60 GHz links down", value: linksDown },
  ],
};

function numberCell(spec) {
  const md = h("span", { class: "mdot hidden" });
  const v = h("div", { class: "v num" });
  const sub = h("div", { class: "k home-sub" });
  return {
    el: h("div", {}, h("div", { class: "k" }, spec.label, md), v, sub),
    update(groups) {
      const r = spec.value(groups);
      setText(v, r.text);
      v.classList.toggle("na", r.text === "–");
      setText(sub, r.sub || "");
      setClass(md, "s-", r.level || "");
      md.classList.toggle("hidden", !r.level);
      md.title = r.level ? STATUS_LABEL[r.level] : "";
    },
  };
}

function panel(tabId, nav) {
  const tab = store.inv.tabs.find((t) => t.id === tabId);
  const groups = (tab?.groups || []).map((g) => store.groups[g.id]);
  const b = badge(1, { small: true });
  const go = (href) => (e) => { e.preventDefault(); nav(href); };
  const head = h("a", { class: "home-head", href: `#/${tabId}`, onclick: go(`#/${tabId}`) },
    h("h2", { text: TAB_TITLE[tabId] }), b);
  const counts = h("div", { class: "home-counts" });
  const cells = NUMBERS[tabId].map(numberCell);
  const nums = h("div", { class: "kv home-nums" }, cells.map((c) => c.el));
  const liveNote = h("p", { class: "muted small hidden", text: "Numbers are live - History shows the worst status of the range." });
  const chipsBox = h("div", { class: "home-chips" });
  const more = h("p", { class: "muted small home-more hidden" });
  const viewNote = h("p", { class: "muted small home-more hidden" });        // 1.2.0: "N not in your view · Edit"
  const chips = {};
  for (const g of groups) {
    const d = dot(1);
    const a = h("a", { class: "chip", href: `#/${tabId}/${g.id}`, onclick: go(`#/${tabId}/${g.id}`) }, d, h("span", { text: g.name }));
    chips[g.id] = { a, d };
  }
  const el = h("section", { class: "panel home-panel" }, head, counts, nums, liveNote, chipsBox, more, viewNote);
  return { tabId, groups, el, b, counts, cells, nums, liveNote, chipsBox, more, viewNote, chips, order: "" };
}

export function homeView(root, nav, { full = null } = {}) {
  const panels = TABS.filter((t) => store.inv.tabs.some((x) => x.id === t)).map((t) => panel(t, nav));
  const all = panels.flatMap((p) => p.groups);
  const sub = h("span", { class: "sub" });
  const quietBar = h("div", { class: "quiet-bar hidden" });
  const fullBtn = full ? h("button", { type: "button", class: "btn home-full", title: "The Overview on the whole screen (Esc to leave)",
    onclick: () => full() },
  s("svg", { viewBox: "0 0 16 16", "aria-hidden": "true" },
    s("path", { d: "M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4", fill: "none", stroke: "currentColor", "stroke-width": 1.8 })),
  "Full screen") : null;
  const mapBox = h("section", { class: "home-map", "aria-label": "Map" });

  // the layout (1.0.0): column widths, the map's share, the size - for the normal page and full screen apart
  let layout = loadLayout();
  const mode = () => (document.body.classList.contains("wall") ? "wall" : "normal");
  const cur = () => layout[mode()];
  const cols = () => {
    const c = cur().cols;
    return Array.isArray(c) && c.length === panels.length ? c : panels.map(() => 1 / panels.length);
  };
  const panelsEl = h("div", { class: "home-panels" });
  panels.forEach((p, i) => {
    if (i) {
      let startCols = null, width = 1;
      panelsEl.append(splitter({ orientation: "vertical", label: `Width of ${TAB_TITLE[panels[i - 1].tabId]} and ${TAB_TITLE[p.tabId]}`,
        onStart: () => { startCols = cols(); width = panelsEl.getBoundingClientRect().width || 1; },
        onMove: (dx) => setCols(i, startCols, dx / width), onDone: () => saveLayout(layout),
        onKey: (dir) => { setCols(i, cols(), dir * 0.03); saveLayout(layout); } }));
    }
    panelsEl.append(p.el);
  });
  function setCols(i, start, d) {
    const c = [...start];
    const pair = c[i - 1] + c[i];
    c[i - 1] = clamp(start[i - 1] + d, MIN_COL, pair - MIN_COL);
    c[i] = pair - c[i - 1];
    cur().cols = c;
    apply();
  }
  let startSplit = null;
  const mapBar = splitter({ orientation: "horizontal", label: "Height of the map",
    onStart: () => { startSplit = mode() === "wall" ? cur().panelsVh : cur().mapVh; },
    onMove: (dy) => setSplit(startSplit, (dy / window.innerHeight) * 100), onDone: () => saveLayout(layout),
    onKey: (dir) => { setSplit(mode() === "wall" ? cur().panelsVh : cur().mapVh, dir * 3); saveLayout(layout); } });
  function setSplit(start, dvh) {
    if (mode() === "wall") cur().panelsVh = clamp(start + dvh, 12, 75);     // down: the panels get more
    else cur().mapVh = clamp(start - dvh, 25, 90);                          // down: the map gets less
    apply();
  }
  const sizeLabel = h("span", { class: "home-size-val num", "aria-live": "polite" });
  const sizeBtn = (dir, text, title) => h("button", { type: "button", class: "btn home-size", text, title,
    onclick: () => { cur().size = clamp(cur().size + dir, 0, SIZES.length - 1); apply(); saveLayout(layout); } });
  const resetBtn = h("button", { type: "button", class: "btn home-size", text: "Reset layout",
    title: "Widths, map height and size back to normal (for this page in this browser)",
    onclick: () => { layout[mode()] = structuredClone(DEFAULTS[mode()]); apply(); saveLayout(layout); } });
  // 1.2.0: Choose what to show - this browser's view (view.js)
  const choose = () => chooseView(panels.map((p) => ({ tabId: p.tabId, groups: p.groups })), () => update());
  const chooseBtn = h("button", { type: "button", class: "btn home-size", text: "Choose what to show",
    title: "Pick the vehicles, servers and locations this browser's Overview shows", onclick: choose });
  const tools = h("span", { class: "home-tools" }, chooseBtn, orderToggle(() => update()), sizeBtn(-1, "A−", "Smaller text and chips"), sizeLabel,
    sizeBtn(1, "A+", "Bigger text and chips"), resetBtn);
  function apply() {
    const L = cur();
    const c = cols();
    panelsEl.style.gridTemplateColumns = c.map((f) => `minmax(0, ${f.toFixed(4)}fr)`).join(" 14px ");
    panelsEl.style.setProperty("--home-scale", String(SIZES[clamp(L.size, 0, SIZES.length - 1)] ?? 1));
    setText(sizeLabel, `${Math.round((SIZES[L.size] ?? 1) * 100)}%`);
    if (mode() === "wall") {
      panelsEl.style.height = `${L.panelsVh}vh`;
      mapBox.style.removeProperty("--home-map-h");
    } else {
      panelsEl.style.height = "";
      mapBox.style.setProperty("--home-map-h", `${L.mapVh}vh`);
    }
  }
  // entering or leaving full screen switches to that mode's layout
  const watch = new MutationObserver(() => apply());
  watch.observe(document.body, { attributes: true, attributeFilter: ["class"] });
  apply();

  root.append(
    h("div", { class: "page-head" }, h("h1", { text: "Overview" }), sub, fullBtn, tools),
    panelsEl,
    quietBar,
    mapBar,
    mapBox);
  const map = mapView(mapBox, nav, { embedded: true });

  let rangeWorst = null;              // History: worst status per group over the range

  function update() {
    const live = !rangeWorst;
    const hide = !showHidden("overview");
    const quiet = new Set(all.filter((g) => inView(g.id) && isQuiet(g)).map((g) => g.id));
    const hidden = hide ? quiet : new Set();
    for (const p of panels) {
      const st = (g) => (rangeWorst ? rangeWorst[g.id] ?? 1 : node(g.id).s);
      const mine = p.groups.filter((g) => inView(g.id));          // 1.2.0: Choose what to show
      const out = p.groups.length - mine.length;
      const shown = mine.filter((g) => !hidden.has(g.id));
      const c = {};
      for (const g of shown) c[statusName(st(g))] = (c[statusName(st(g))] || 0) + 1;
      // the tab's status - or, with some left out of the view, the worst of what's shown (parked ones don't colour it)
      const onDuty = shown.map(st).filter((s) => s !== 2);
      updateBadge(p.b, live && !out ? node(p.tabId).s : !shown.length ? 1 : !live ? Math.max(...shown.map(st))
        : onDuty.length ? Math.max(...onDuty) : 2);
      p.counts.replaceChildren(...(shown.length ? countsLine(c) : [h("span", { class: "muted", text: `No ${NOUN[p.tabId][1]}` })]));
      p.nums.classList.toggle("hidden", !live);
      p.liveNote.classList.toggle("hidden", live);
      if (live) p.cells.forEach((x) => x.update(mine));
      p.viewNote.classList.toggle("hidden", !out);
      if (out !== p.out) {                         // rebuilt only when it changes (keeps the button under the mouse)
        p.out = out;
        p.viewNote.replaceChildren(`${out} not in your view · `,
          h("button", { type: "button", class: "linkish", text: "Edit", title: "Choose what to show", onclick: choose }));
      }
      for (const g of p.groups) {
        const { a, d } = p.chips[g.id];
        const name = statusName(st(g));
        setClass(a, "s-", name);
        a.classList.toggle("quiet", quiet.has(g.id));
        updateDot(d, st(g), `${g.name}: ${STATUS_LABEL[name]}`);
        a.title = quiet.has(g.id) ? `${g.name} - ${quietText(g)}` : `${g.name}: ${(node(g.id).r || [])[0] || STATUS_LABEL[name]}`;
      }
      const order = ordered(shown, st, (g) => g.name);          // 1.1.0: By status or As listed
      const key = order.map((g) => g.id).join(",");
      if (key !== p.order) {                       // re-order only when it changes (keeps focus and hover)
        p.order = key;
        p.chipsBox.replaceChildren(...order.map((g) => p.chips[g.id].a));
      }
      const away = p.groups.filter((g) => hidden.has(g.id));
      const worstAway = away.length ? Math.max(...away.map(st)) : 0;
      const faded = !hide && mine.some((g) => quiet.has(g.id));
      p.more.classList.toggle("hidden", !away.length && !faded);
      // 1.1.0: a button - Show the hidden ones (faded) or Hide them again; the whole Overview and its map follow
      p.more.replaceChildren(away.length
        ? h("button", { type: "button", class: "linkish", text: `Show ${away.length} hidden`,
          title: "Gone quiet - no answer for a while" + (worstAway >= 3 ? ` (${STATUS_LABEL[statusName(worstAway)]} among them)` : ""),
          onclick: () => { setShowHidden("overview", true); update(); } })
        : faded ? h("button", { type: "button", class: "linkish", text: "Hide the quiet ones",
          onclick: () => { setShowHidden("overview", false); update(); } }) : "");
    }
    setText(sub, `${store.inv.site.name} · ${live ? "status now" : `worst status during the ${rangeLabel()}`}`);
    quietBar.classList.toggle("hidden", !quiet.size);
    if (quiet.size) {
      const mins = store.meta.hide_quiet?.min || 60;
      const what = `${quiet.size} with no answer for over ${mins >= 120 ? `${Math.round(mins / 60)} hours` : `${mins} minute${mins === 1 ? "" : "s"}`}`;
      quietBar.replaceChildren(h("span", { text: hide ? `${what} - hidden from Live.` : `${what} - shown (faded).` }),
        h("button", { type: "button", class: "linkish", text: hide ? "Show them" : "Hide them",
          onclick: () => { setShowHidden("overview", hide); update(); } }));
    }
    map.update();
  }

  let timer = null;
  let gen = 0;
  async function loadHistory() {
    const my = ++gen;
    const w = window_();
    if (w.live) {
      rangeWorst = null;
      update();
      return;
    }
    let st;
    try { st = await get("/api/history/status", { ids: all.map((g) => g.id).join(","), from: w.from, to: w.to }); } catch (e) { console.error(e); return; }
    if (my !== gen) return;
    rangeWorst = {};
    for (const g of all) {
      const segs = st[g.id] || [];
      const inService = segs.filter((x) => x[2] !== 1 && x[2] !== 2).map((x) => x[2]);
      rangeWorst[g.id] = inService.length ? Math.max(...inService) : segs.some((x) => x[2] === 2) ? 2 : 1;
    }
    update();
  }

  update();
  loadHistory();
  if (!window_().live) timer = setInterval(loadHistory, 60000);
  return {
    update,
    refreshRange() { loadHistory(); },
    destroy() {
      if (timer) clearInterval(timer);
      watch.disconnect();
      map.destroy();
    },
  };
}
