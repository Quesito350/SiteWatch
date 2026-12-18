// Vehicle path: Mobius Server -> site network -> Rajant mesh / Celona -> radio -> router -> VCU -> VAI.
// 1.3.0: a branch hop (the E-Stop / All-Stop bubble) hangs on a short line below the VCU, not in the row.
// 1.5.0: one system per vehicle - "All-Stop" (its broker, and whether it is connected) or "E-Stop" (its base E-stop).
// 1.6.0: the network bubble is the link in use (its router's default route, link.js), refreshed on every update;
// the All-Stop bubble is green while Ignition sends RUN, red when APPLIED, FAIL or no RUN - and red when the vehicle
// talks to Mobius but isn't connected to the broker (that VCU would stop).

import { allstopState, clockText, inService, runColour, runState } from "../allstop.js";
import { refreshAccess } from "../link.js";
import { h, s, setClass, setText } from "../dom.js";
import { fmtPct, fmtValue, metricLevel, statusName } from "../fmt.js";
import { node, store } from "../store.js";

const GLYPH = {
  server: "M3 4h14v9H3zM7 16h6M10 13v3",
  core: "M3 7h14v6H3zM6 10h.01M9 10h.01M12 10h.01",
  access: "M10 17V9M6.5 6.5a5 5 0 0 1 7 0M4 4a8.5 8.5 0 0 1 12 0M10 9l-3 8M10 9l3 8",
  radio: "M10 17V8M7 5.5a4 4 0 0 1 6 0M5 3.5a7 7 0 0 1 10 0",
  router: "M3 10h14v5H3zM6 12.5h.01M9 12.5h.01M7 10l-2-5M13 10l2-5",
  vcu: "M6 6h8v8H6zM8 3v3M12 3v3M8 14v3M12 14v3M3 8h3M3 12h3M14 8h3M14 12h3",
  vai: "M2 10s3-5 8-5 8 5 8 5-3 5-8 5-8-5-8-5zM10 12.2a2.2 2.2 0 1 0 0-4.4 2.2 2.2 0 0 0 0 4.4z",
  estop: "M7 2.5h6l4.5 4.5v6L13 17.5H7L2.5 13V7zM6.5 10h7",
};
const EDGE_LABEL = { ping_rtt_ms: "", vcu_comms_latency_ms: "Mobius", vai_heartbeat_age_s: "heartbeat" };

function glyph(key) {
  return s("svg", { viewBox: "0 0 20 20", "aria-hidden": "true" },
    s("path", { d: GLYPH[key] || GLYPH.core, fill: "none", stroke: "var(--ink-2)", "stroke-width": 1.6, "stroke-linecap": "round", "stroke-linejoin": "round" }));
}

function accessState(comps) {
  const sts = comps.map((c) => node(c).s);
  const up = sts.filter((x) => x === 0 || x === 3).length;
  let st = 0;
  if (!comps.length) st = 1;
  else if (up === 0) st = 4;
  else if (sts.some((x) => x >= 3) || up < comps.length) st = 3;
  return { st, text: `${up}/${comps.length} up` };
}

// One line of the branch: its device's status; 1.6.0: an All-Stop line takes the RUN / STOP state while it is read.
function partState(p) {
  if (p.off) return 1;
  let st = p.comp ? node(p.comp).s : 1;
  if (p.label === "All-Stop") {
    const c = runColour(runState(p.comp));
    if (c != null) st = Math.max(st === 1 ? 0 : st, c);
    if (p.gid && inService(p.gid) && allstopState(p.gid)?.connected === false) st = 4;
  }
  return st;
}

// The branch hop's state: the worst of its lines (none on SiteWatch = unknown).
function branchState(hop) {
  const parts = hop.parts || [];
  if (parts.length) return Math.max(...parts.map(partState));
  const sts = (hop.comps || []).map((c) => node(c).s);
  return sts.length ? Math.max(...sts) : 1;
}

const hhmm = clockText;                              // 1.6.0: with the date once it is from before today's shift

function partText(p) {
  if (p.off) return `${p.label} off on this VCU`;
  let text = `${p.label} ${p.host}` + (p.main ? ` (WireGuard address of ${p.main})` : "");
  if (p.label === "All-Stop" && p.gid) {             // 1.5.0: connected to the broker? (its client list)
    const rs = runState(p.comp);                     // 1.6.0: Unapplied / APPLIED since … / FAIL / No RUN
    if (rs?.code != null) text += ` · ${rs.text}`;
    const as = allstopState(p.gid);
    if (as) text += as.connected ? ` · connected${as.since ? ` since ${hhmm(as.since)}` : ""}`
      : inService(p.gid) ? " · not connected (it talks to Mobius)" : " · not connected";
  }
  return text;
}

function branchEl(hop, onOpen) {
  const lines = (hop.parts || []).map((p) => {
    const dot = h("span", { class: "sdot" });
    const txt = h("span", { text: partText(p) });
    const line = h("div", { class: "bl" + (p.comp ? " link" : "") }, dot, txt);
    if (p.comp) line.addEventListener("click", (e) => { e.stopPropagation(); onOpen(`#/c/${p.comp}`); });
    return { p, dot, line, txt };
  });
  const hs = h("div", { class: "hs" });
  const first = hop.comps?.[0];
  const el = h("div", { class: "hop branch", tabindex: 0, role: "link" },
    h("div", { class: "ring" }, glyph("estop")), h("div", { class: "hl", text: hop.label }), hs,
    h("div", { class: "blines" }, ...lines.map((x) => x.line)));
  if (first) {
    el.addEventListener("click", () => onOpen(`#/c/${first}`));
    el.addEventListener("keydown", (e) => { if (e.key === "Enter") onOpen(`#/c/${first}`); });
  }
  return { el, hs, lines };
}

export function pathWidget(hops, onOpen) {
  const row = h("div", { class: "path" });
  const parts = [];
  const branches = hops.filter((x) => x.branch);
  hops = hops.filter((x) => !x.branch);
  const anchor = hops.find((x) => x.key === "vcu") || hops[hops.length - 1];
  hops.forEach((hop, i) => {
    if (i > 0) {
      const el = h("div", { class: "edge" }, h("div", { class: "el" }), h("div", { class: "line" }));
      row.append(el);
      parts.push({ type: "edge", hop, el, lbl: el.firstChild });
    }
    const ring = h("div", { class: "ring" }, glyph(hop.key));
    const hl = h("div", { class: "hl", text: hop.label });
    const hs = h("div", { class: "hs" });
    const el = h("div", { class: "hop", tabindex: 0, role: "link" }, ring, hl, hs);
    const target = () => hop.comp ? `#/c/${hop.comp}` : hop.group ? `#/${store.groups[hop.group]?.tab}/${hop.group}` : "#/infrastructure";
    el.addEventListener("click", () => onOpen(target()));
    el.addEventListener("keydown", (e) => { if (e.key === "Enter") onOpen(target()); });
    parts.push({ type: "hop", hop, el, hl, hs });
    if (hop !== anchor || !branches.length) {
      row.append(el);
      return;
    }
    const stack = h("div", { class: "hop-stack" }, el);
    for (const b of branches) {
      const be = branchEl(b, onOpen);
      stack.append(h("div", { class: "branch-line" }), be.el);
      parts.push({ type: "branch", hop: b, ...be });
    }
    row.append(stack);
  });
  const note = h("div", { class: "path-note" });
  const wrap = h("div", { class: "panel" }, row, note);

  function live() {
    setText(note, "Latency on each link is measured from the dashboard server (ping) or by Mobius (VCU comms latency).");
    for (const hop of hops) if (hop.key === "access") refreshAccess(hop);     // 1.6.0: the link in use
    for (const p of parts) {
      const hop = p.hop;
      if (p.type === "branch") {
        setClass(p.el, "s-", statusName(branchState(hop)));
        for (const x of p.lines) {
          const n = x.p.comp ? node(x.p.comp) : null;
          setClass(x.dot, "s-", statusName(partState(x.p)));
          setText(x.txt, partText(x.p));                  // 1.5.0: "connected since …" stays current
          const rs = x.p.label === "All-Stop" ? runState(x.p.comp) : null;
          x.line.title = x.p.off ? "All-Stop is turned off in this VCU's settings (Mobius)"
            : !n ? "No device on SiteWatch has this address"
            : rs?.code != null ? `RUN / STOP: ${rs.text}` + (rs.run?.sender ? ` (from ${rs.run.sender})` : "")
            : (n.s === 0 ? (rs?.text || "OK") : n.r?.[0] || "");
        }
        setText(p.hs, "");
        continue;
      }
      if (p.type === "hop") {
        let st, sub;
        if (hop.comps) ({ st, text: sub } = accessState(hop.comps));
        else {
          const n = node(hop.comp || hop.group);
          st = n.s;
          const c = hop.comp ? store.comps[hop.comp] : null;
          sub = n.s === 0 ? ((hop.key === "router" && n.i?.router) || c?.host || "OK") : (n.r?.[0] || "");   // 1.4.0
        }
        setClass(p.el, "s-", statusName(st));
        if (hop.key === "access") setText(p.hl, hop.label);
        p.el.title = hop.title ? `${hop.title}\n${sub}` : sub;
        setText(p.hs, sub.length > 38 ? sub.slice(0, 36) + "…" : sub);
      } else {
        const n = hop.comp ? node(hop.comp) : null;
        const v = n && hop.edge ? n.m?.[hop.edge] : null;
        const lvl = v == null ? null : metricLevel(hop.edge, v) || "ok";
        setClass(p.el, "s-", lvl);
        setText(p.lbl, v == null ? "" : `${EDGE_LABEL[hop.edge] ? EDGE_LABEL[hop.edge] + " " : ""}${fmtValue(hop.edge, v)}`);
      }
    }
  }

  function history(hist) {
    setText(note, "History: each box shows availability over the range; each link shows its 95th-percentile latency.");
    const byKey = Object.fromEntries(hist.map((x) => [x.key, x]));
    for (const p of parts) {
      const hh = byKey[p.hop.key] || {};
      if (p.type === "hop" || p.type === "branch") {
        const a = hh.availability;
        const st = a == null ? 1 : a >= 99 ? 0 : a >= 95 ? 3 : 4;
        setClass(p.el, "s-", statusName(st));
        setText(p.hs, a == null ? "no data" : `${fmtPct(a)} available`);
      } else {
        const v = hh.edge_p95;
        const lvl = v == null ? null : metricLevel(p.hop.edge, v) || "ok";
        setClass(p.el, "s-", lvl);
        setText(p.lbl, v == null ? "" : `p95 ${fmtValue(p.hop.edge, v)}`);
      }
    }
  }

  return { el: wrap, live, history };
}

export function miniPath(hops) {
  const row = h("div", { class: "minipath", "aria-label": "Path to the vehicle" });
  const dots = [];
  const branches = hops.filter((x) => x.branch);
  hops = hops.filter((x) => !x.branch);
  const anchor = hops.find((x) => x.key === "vcu") || hops[hops.length - 1];
  hops.forEach((hop, i) => {
    if (i) row.append(h("span", { class: "mp-link" }));
    const d = h("span", { class: "sdot" });
    const name = h("span", { text: { server: "Server", core: "Site", access: hop.short || "Mesh", radio: "Radio", router: "Router", vcu: "VCU", vai: "VAI" }[hop.key] || hop.key });
    const nd = h("span", { class: "mp-node" }, d, name);
    row.append(nd);
    dots.push({ hop, d, name });
    if (hop === anchor && branches.length) {          // 1.3.0: the E-Stop dot hanging off the VCU, its addresses under it
      row.classList.add("has-branch");
      row.style.paddingBottom = `${34 + 11 * Math.max(...branches.map((b) => (b.parts || []).length))}px`;   // its lines
      nd.classList.add("mp-anchor");
      if (i === hops.length - 1) nd.classList.add("mp-last");
      for (const b of branches) {
        const bd = h("span", { class: "sdot" });
        nd.append(h("span", { class: "mp-branch" }, h("span", { class: "mp-bline" }), bd, h("span", { text: b.label === "All-Stop" ? "All-Stop" : "E-Stop" }),
          ...(b.parts || []).map((p) => h("span", { class: "mp-addr", text: p.off ? "All-Stop off" : `${p.label === "All-Stop" ? "AS" : "ES"} ${p.host}` }))));
        dots.push({ hop: b, d: bd });
      }
    }
  });
  function update() {
    for (const { hop, d, name } of dots) {
      if (hop.key === "access") {                       // 1.6.0: the link in use
        refreshAccess(hop);
        setText(name, hop.short || "Network");
        name.classList.toggle("mp-inuse", !!hop.used);
      }
      const st = hop.branch ? branchState(hop) : hop.comps ? accessState(hop.comps).st : node(hop.comp || hop.group).s;
      setClass(d, "s-", statusName(st));
      d.title = hop.branch ? (hop.parts || []).map(partText).join(" · ") : hop.title || hop.label;
    }
  }
  return { el: row, update };
}
