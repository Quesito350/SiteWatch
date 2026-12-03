// "My view" (1.2.0): the vehicles, stations and locations this browser's Overview leaves out - Choose what to
// show on the Overview. Kept as what was UNchecked, so anything added later shows until it is unchecked too.
// The Overview's panels, their numbers and its map, the pop-up toasts and the Errors list follow it; the Vehicles /
// Control Room / Infrastructure pages, the Map page, alerts and the reports still have everything.

import { dot } from "./status.js";
import { h, setText } from "./dom.js";
import { modal } from "./modal.js";
import { node, notify } from "./store.js";
import { TAB_TITLE } from "./views/common.js";

const KEY = "sw_view";
let cache = null;

function load() {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) || "{}");
    return new Set(Array.isArray(v.hidden) ? v.hidden.filter((x) => typeof x === "string") : []);
  } catch { return new Set(); }
}

export function viewHidden() {
  if (!cache) cache = load();
  return cache;
}

export const inView = (gid) => !viewHidden().has(gid);

export function setViewHidden(ids) {
  cache = new Set(ids);
  try { localStorage.setItem(KEY, JSON.stringify({ hidden: [...cache] })); } catch { /* private window: this page only */ }
  notify("live");                      // the Errors count and the toasts follow at once
}

// The chooser: a checklist per panel (All / None), a filter, Show everything. Each tick is saved at once.
// `panels`: [{ tabId, groups }]; `changed()`: redraw the Overview behind it.
export function chooseView(panels, changed) {
  const hidden = new Set(viewHidden());
  const save = () => { setViewHidden([...hidden]); changed(); };
  const cols = panels.map((p) => {
    const boxes = p.groups.map((g) => {
      const cb = h("input", { type: "checkbox" });
      cb.checked = !hidden.has(g.id);
      const row = h("label", { class: "view-row" }, cb, dot(node(g.id).s), h("span", { text: g.name }));
      return { g, cb, row };
    });
    const cnt = h("span", { class: "muted small view-count" });
    const count = () => setText(cnt, `${boxes.filter((b) => b.cb.checked).length} of ${boxes.length} shown`);
    const set = (on) => {
      for (const b of boxes) {
        if (b.row.classList.contains("hidden")) continue;        // the filter's matches only
        b.cb.checked = on;
        if (on) hidden.delete(b.g.id);
        else hidden.add(b.g.id);
      }
      count();
      save();
    };
    for (const b of boxes) {
      b.cb.addEventListener("change", () => {
        if (b.cb.checked) hidden.delete(b.g.id);
        else hidden.add(b.g.id);
        count();
        save();
      });
    }
    count();
    const el = h("section", { class: "view-col" },
      h("div", { class: "view-col-head" }, h("h3", { text: TAB_TITLE[p.tabId] }), cnt),
      h("div", { class: "view-btns" },
        h("button", { type: "button", class: "linkish", text: "All", onclick: () => set(true) }),
        h("button", { type: "button", class: "linkish", text: "None", onclick: () => set(false) })),
      h("div", { class: "view-list" }, boxes.length ? boxes.map((b) => b.row) : h("p", { class: "muted small", text: "None on this site." })));
    return { el, boxes, count };
  });
  const filter = h("input", { type: "search", class: "view-filter", placeholder: "Filter by name", "aria-label": "Filter by name" });
  filter.addEventListener("input", () => {
    const q = filter.value.trim().toLowerCase();
    for (const c of cols) for (const b of c.boxes) b.row.classList.toggle("hidden", Boolean(q) && !b.g.name.toLowerCase().includes(q));
  });
  const everything = h("button", { type: "button", class: "btn", text: "Show everything", onclick: () => {
    hidden.clear();
    for (const c of cols) {
      for (const b of c.boxes) b.cb.checked = true;
      c.count();
    }
    save();
  } });
  modal("Choose what to show", h("div", { class: "view-chooser" },
    h("p", { class: "muted small", text: "Saved in this browser. What you uncheck leaves the Overview, its map, the pop-ups and the "
      + "Errors list. The Vehicles, Control Room and Infrastructure pages, alerts and reports still have everything. "
      + "Anything new shows until you uncheck it." }),
    h("div", { class: "view-top" }, filter, everything),
    h("div", { class: "view-cols" }, cols.map((c) => c.el))));
  filter.focus();
}
