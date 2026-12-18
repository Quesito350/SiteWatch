// Firmware (1.6.0): every Rajant, router, Starlink, cell modem, Tachyon and groov RIO with the firmware it runs,
// per type and version (newest first), so an odd one out stands out. A device not read yet says why. On the
// Infrastructure tab. The server builds the list from the live readings (firmware.py, GET /api/firmware).

import { get } from "../api.js";
import { clear, h, setText } from "../dom.js";
import { store } from "../store.js";

const EVERY_MS = 60000;

// The firmware's family - the words before its number (RouterOS, ALEOS, WeOS; "" for a bare number): only versions of
// one family are older or newer than each other (a MikroTik LTE's RouterOS isn't newer than a Sierra's ALEOS).
const family = (v) => String(v).split(/\d/)[0].trim().toLowerCase();

// For each version (newest first from the server): {old, newest} - older than another of its family on this type.
function ages(t) {
  const top = new Map();
  return t.versions.map((v) => {
    const f = family(v.version);
    if (!top.has(f)) { top.set(f, v.version); return { old: false }; }
    return { old: true, newest: top.get(f) };
  });
}

export function firmwarePanel(nav) {
  if (store.meta.mode !== "live" && store.meta.mode !== "sim") return null;
  const hint = h("span", { class: "hint" });
  const body = h("div", {});
  const el = h("section", { class: "section hidden" }, h("h2", {}, "Firmware ", hint), body);
  let timer = null;
  const open = new Set();                               // which types are open stays open across the refresh

  const link = (d) => {
    const href = `#/c/${d.id}`;
    const text = d.group_name && d.group_name !== d.name ? `${d.group_name} · ${d.name}` : d.name;
    return h("a", { href, text, onclick: (e) => { e.preventDefault(); nav(href); } });
  };
  const names = (list) => list.flatMap((d, i) => [i ? ", " : "", link(d), d.offline ? h("span", { class: "muted", text: " (offline - last read)" }) : ""]);

  async function load() {
    let d;
    try { d = await get("/api/firmware"); } catch { return; }      // restarting: keep what is shown
    const types = d.types || [];
    el.classList.toggle("hidden", !types.length);
    if (!types.length) return;
    const read = types.reduce((n, t) => n + t.versions.reduce((m, v) => m + v.devices.length, 0), 0);
    const all = types.reduce((n, t) => n + t.versions.reduce((m, v) => m + v.devices.length, 0) + t.unread.length, 0);
    setText(hint, `${read} of ${all} devices read · a changed version is an Events line`);
    clear(body);
    for (const t of types) {
      const count = t.versions.reduce((m, v) => m + v.devices.length, 0);
      const age = ages(t);
      const mixed = age.some((a) => a.old);
      const summary = t.versions.length
        ? `${t.label}: ${t.versions.map((v) => `${v.version} ×${v.devices.length}`).join(" · ")}${t.unread.length ? ` · ${t.unread.length} not read` : ""}`
        : `${t.label}: none read (${t.unread.length})`;
      const det = h("details", { class: "fw-type" }, h("summary", {}, summary, mixed ? h("span", { class: "fw-mixed", text: " · mixed versions" }) : ""));
      const rows = t.versions.map((v, i) => h("tr", {},
        h("td", { class: "num" + (age[i].old ? " fw-old" : ""), text: v.version, title: age[i].old ? `Older than ${age[i].newest}` : "" }),
        h("td", { class: "num", text: String(v.devices.length) }),
        h("td", {}, ...names(v.devices))));
      for (const u of t.unread) rows.push(h("tr", { class: "muted" }, h("td", { text: "–" }), h("td", {}), h("td", {}, link(u), ` - ${u.why}`)));
      det.append(h("div", { class: "panel table-scroll" }, h("table", { class: "comps" },
        h("thead", {}, h("tr", {}, ...["Version", "Devices", "Which"].map((x) => h("th", { text: x })))), h("tbody", {}, rows))));
      det.open = open.has(t.type);
      det.addEventListener("toggle", () => { if (det.open) open.add(t.type); else open.delete(t.type); });
      body.append(det);
    }
    body.append(h("p", { class: "muted small", text: `Read from each device: a Rajant's from its SNMP description, RouterOS / WeOS on a router (with `
      + "RouterBOOT on a MikroTik), the Starlink dish's software, ALEOS / RouterOS on a cell modem, the groov RIO's when its API key is set. "
      + `${count0(types)}` }));
  }

  function count0(types) {
    const n = types.reduce((m, t) => { const age = ages(t); return m + t.versions.filter((v, i) => age[i].old).reduce((k, v) => k + v.devices.length, 0); }, 0);
    return n ? `${n} device${n === 1 ? " runs" : "s run"} an older version than others of its type.` : "None runs an older version than others of its type.";
  }

  return {
    el,
    start() { load(); timer = setInterval(load, EVERY_MS); },
    destroy() { if (timer) clearInterval(timer); },
  };
}
