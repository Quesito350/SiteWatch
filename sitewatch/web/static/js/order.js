// Order by status (1.1.0): the tab pages' cards and the Overview's chips red first, then yellow, grey and
// green - or as listed in devices.xlsx. One choice per browser, for every page.

import { h } from "./dom.js";

const KEY = "sw_order";

export function orderMode() {
  try { return localStorage.getItem(KEY) === "listed" ? "listed" : "status"; } catch { return "status"; }
}

function setOrderMode(mode) {
  try { localStorage.setItem(KEY, mode); } catch { /* private window: this page only */ }
}

// items: [{g, ...}], status(item) -> 0 OK ... 4 Critical (worst first), name for ties; "listed" keeps the order
export function ordered(items, status, name) {
  if (orderMode() === "listed") return items;
  return items.map((x, i) => [x, i]).sort(([a, ia], [b, ib]) => status(b) - status(a) || name(a).localeCompare(name(b)) || ia - ib)
    .map(([x]) => x);
}

// "Order: By status | As listed" - onChange() redraws the page
export function orderToggle(onChange) {
  const btn = (mode, text) => h("button", { type: "button", class: "btn order-btn", text, "aria-pressed": String(orderMode() === mode),
    onclick: () => { setOrderMode(mode); paint(); onChange(); } });
  const byStatus = btn("status", "By status");
  const listed = btn("listed", "As listed");
  function paint() {
    byStatus.setAttribute("aria-pressed", String(orderMode() === "status"));
    listed.setAttribute("aria-pressed", String(orderMode() === "listed"));
  }
  return h("span", { class: "order-toggle", role: "group", "aria-label": "Order" }, h("span", { class: "muted small", text: "Order:" }), byStatus, listed);
}
