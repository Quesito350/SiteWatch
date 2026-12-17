// The All-Stop broker's page (1.1.0): who is connected right now - vehicles, base e-stops, Ignition, others.
// 1.3.0: its licenses (Ignition's trial status, EMQX's license).
// 1.5.0: its second address (the same server reached over WireGuard) and whether it still answers as this server.

import { h, setText } from "../dom.js";
import { fmtWhen } from "../fmt.js";
import { node, store } from "../store.js";

const KIND = { vehicle: "Vehicle", estop: "Base e-stop", ignition: "Ignition", other: "Other client" };

function alsoText(a) {
  const used = a.vehicles?.length ? ` - used by ${a.vehicles.join(", ")}` : "";
  const state = a.down_since ? `not answering since ${fmtWhen(a.down_since)}`
    : a.same === false ? "answers as a different server - it gets a card of its own if it does again"
    : a.same && a.checked ? `the same server, checked ${fmtWhen(a.checked)}`
    : a.checked ? `answers, checked ${fmtWhen(a.checked)} (nobody connected to compare)` : "not checked yet";
  return `WireGuard ${a.host}${used} · ${state}`;
}

export function allstopPanel(g, nav) {
  const comp = g.components.find((c) => c.type === "allstop");
  if (!comp) return null;
  const note = h("p", { class: "muted small" });
  const alsoEl = h("ul", { class: "plain muted small hidden" });
  const body = h("tbody");
  const go = (href) => (e) => { e.preventDefault(); nav(href); };
  const lic = h("tbody");
  const licEl = h("section", { class: "section" },
    h("h2", {}, "Licenses", h("span", { class: "hint", text: "Ignition's trial status needs no login; EMQX's license is read with the API key" })),
    h("div", { class: "panel table-scroll" }, h("table", { class: "comps" }, lic)),
    h("p", { class: "muted small", text: "An Emergency Activation's 7-day end date can't be seen without a gateway login - check it on the gateway if one is in use." }));
  const el = h("div", {}, licEl, h("section", { class: "section" },
    h("h2", {}, "Connected to All-Stop", h("span", { class: "hint", text: "from the broker's EMQX API, every 15 s · the RUN / STOP state is not read" })),
    alsoEl, note,
    h("div", { class: "panel table-scroll" }, h("table", { class: "comps" },
      h("thead", {}, h("tr", {}, ...["What", "Vehicle", "Client", "Address", "Connected since", "Messages"].map((t) => h("th", { text: t })))),
      body))));
  function update() {
    const i = node(comp.id).i || {};
    const rows = i.allstop_clients || [];
    lic.replaceChildren(...[["Ignition", i.license_ignition], ["EMQX", i.license_emqx]].map(([k, v]) =>
      h("tr", {}, h("td", { text: k }), h("td", { text: v || "Not read yet" }))));
    // 1.5.0: the second address as the reader last saw it, else as the inventory has it
    const also = i.allstop_also?.length ? i.allstop_also : (store.comps[comp.id]?.also_at || comp.also_at || []);
    alsoEl.replaceChildren(...also.map((a) => h("li", { text: alsoText(a) })));
    alsoEl.classList.toggle("hidden", !also.length);
    setText(note, i.allstop_same_as ? `Same server as ${i.allstop_same_as} - its connects and drops are logged on that card only. `
        + "If both cards were added by hand, remove one of them."
      : i.allstop_error ? `The broker's API: ${i.allstop_error}`
      : i.allstop_note ? i.allstop_note
      : rows.length ? "" : "Nobody connected right now - or not read yet.");
    body.replaceChildren(...rows.map((c) => h("tr", {},
      h("td", { text: KIND[c.kind] || c.kind }),
      h("td", {}, c.vehicle ? h("a", { href: `#/vehicles/${c.vehicle}`, text: c.vehicle_name, onclick: go(`#/vehicles/${c.vehicle}`) }) : "–"),
      h("td", { class: "num", text: c.client || "–" }), h("td", { class: "num", text: c.address || "–" }),
      h("td", { class: "muted", text: c.since ? fmtWhen(c.since) : "–" }), h("td", { class: "num", text: String(c.messages ?? "–") }))));
  }
  update();
  return { el, update };
}
