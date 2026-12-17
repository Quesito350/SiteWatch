// VCU settings check (1.3.0): each VCU's subsystem ID, DKS, All-Stop broker and base E-stop as Mobius has them,
// and the clashes - one subsystem ID or one DKS on two vehicles' VCUs, two VCUs under one vehicle name. On the
// Vehicles tab, live mode, when the site's Mobius map has the `vcu_setting` values. Simulator vehicles never clash.

import { get } from "../api.js";
import { clear, h, setText } from "../dom.js";
import { fmtWhen } from "../fmt.js";
import { dot } from "../status.js";
import { store } from "../store.js";

const EVERY_MS = 60000;
const LABEL = { subsystem_id: "Subsystem ID", dks: "DKS" };

export function vcuSettingsPanel(nav) {
  if (store.meta.mode !== "live") return null;
  const hint = h("span", { class: "hint" });
  const body = h("div", {});
  const el = h("section", { class: "section hidden" }, h("h2", {}, "VCU settings check ", hint), body);
  let timer = null;
  let open = false;                                  // the table stays open across the refresh

  const link = (name, gid) => {
    const g = gid && store.groups[gid];
    return g ? h("a", { href: `#/vehicles/${gid}`, text: name, onclick: (e) => { e.preventDefault(); nav(`#/vehicles/${gid}`); } })
      : h("span", { text: name });
  };

  function clashLine(x, groupOf) {
    const names = (list) => list.flatMap((n, i) => [i ? ", " : "", link(n, groupOf[n])]);
    if (x.kind === "vehicle") {
      return h("li", {}, dot(3), h("span", {}, `${x.count} VCUs report as `, link(x.value, groupOf[x.value]),
        ` in Mobius${x.subsystems ? ` (subsystem IDs ${x.subsystems})` : ""} - one of them has the wrong vehicle name, or a VCU was swapped`));
    }
    return h("li", {}, dot(3), h("span", {}, `${LABEL[x.kind]} ${x.value} is on ${x.vehicles.length} vehicles' VCUs: `, ...names(x.vehicles),
      x.same_base ? ` - ${x.vehicles.length === 2 ? "both" : "all"} use base E-stop ${x.same_base}: probably one vehicle under two Mobius names (the old name can be retired in Mobius)` : ""));
  }

  async function load() {
    let d;
    try { d = await get("/api/vcu-settings"); } catch { return; }       // restarting: keep what is shown
    if (!d.enabled) { el.classList.add("hidden"); return; }
    el.classList.remove("hidden");
    const groupOf = {};
    for (const v of d.vcus) if (v.group) groupOf[v.vehicle] = v.group;
    const clashes = d.clashes || [];
    setText(hint, `${d.vcus.length} VCUs · from Mobius${d.at ? `, read ${fmtWhen(d.at)}` : ""} · simulator vehicles left out`);
    clear(body);
    if (d.error) body.append(h("p", { class: "muted", text: `Not read from Mobius this time: ${d.error}` }));
    if (!d.vcus.length) {
      body.append(h("p", { class: "muted", text: d.at ? "Mobius has no VCU settings from the last 7 days." : "Not read yet - it is read every 10 minutes." }));
      return;
    }
    body.append(clashes.length ? h("ul", { class: "vcu-clashes" }, clashes.map((x) => clashLine(x, groupOf)))
      : h("p", {}, dot(0), " No subsystem ID or DKS on two vehicles' VCUs, and no vehicle name on two VCUs."));
    const hit = new Set(clashes.filter((x) => x.kind !== "vehicle").map((x) => `${x.kind}:${x.value}`));
    const twice = new Set(clashes.filter((x) => x.kind === "vehicle").map((x) => x.value));
    const cell = (kind, v) => {
      const val = v[kind];
      const bad = !v.simulated && val != null && hit.has(`${kind}:${val}`);
      return h("td", { class: "num" + (bad ? " vcu-bad" : ""), text: val == null ? "–" : String(val), title: bad ? "Shared with another vehicle's VCU" : "" });
    };
    const addr = (v, k, offKey) => offKey && v[offKey] === 0 ? "Off" : v[k] === "" ? "None" : v[k] || "–";
    const det = h("details", { class: "vcu-all" }, h("summary", { text: `Every VCU (${d.vcus.length})` }),
      h("div", { class: "panel table-scroll" }, h("table", { class: "comps" },
        h("thead", {}, h("tr", {}, ...["Vehicle in Mobius", "Subsystem ID", "DKS", "All-Stop", "Base E-stop", "Settings last written"].map((t) => h("th", { text: t })))),
        h("tbody", {}, d.vcus.map((v) => h("tr", { class: v.simulated ? "muted" : "" },
          h("td", {}, link(v.vehicle, v.group), v.simulated ? h("span", { class: "muted small", text: " (simulator)" }) : null,
            twice.has(v.vehicle) && !v.simulated ? h("span", { class: "vcu-bad small", text: " · 2+ VCUs" }) : null),
          cell("subsystem_id", v), cell("dks", v),
          h("td", { class: "num", text: addr(v, "allstop_ip", "allstop_on") }),
          h("td", { class: "num", text: addr(v, "estop_ip") }),
          h("td", { class: "muted", text: v.t ? fmtWhen(v.t) : "–" })))))));
    det.open = open;
    det.addEventListener("toggle", () => { open = det.open; });
    body.append(det, h("p", { class: "muted small", text: "From each VCU's settings in Mobius (its newest values over 7 days). "
      + "A subsystem ID or DKS on two vehicles' VCUs is a Warning on those VCUs while the vehicle is on; DKS 0 counts as none. "
      + "Which settings are read comes from devices.xlsx's Mobius map sheet (Type vcu_setting)." }));
  }

  return {
    el,
    start() { load(); timer = setInterval(load, EVERY_MS); },
    destroy() { if (timer) clearInterval(timer); },
  };
}
