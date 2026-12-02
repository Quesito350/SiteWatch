// The All-Stop broker's page (1.1.0): who is connected right now - vehicles, base e-stops, Ignition, others.

import { h, setText } from "../dom.js";
import { fmtWhen } from "../fmt.js";
import { node } from "../store.js";

const KIND = { vehicle: "Vehicle", estop: "Base e-stop", ignition: "Ignition", other: "Other client" };

export function allstopPanel(g, nav) {
  const comp = g.components.find((c) => c.type === "allstop");
  if (!comp) return null;
  const note = h("p", { class: "muted small" });
  const body = h("tbody");
  const go = (href) => (e) => { e.preventDefault(); nav(href); };
  const el = h("section", { class: "section" },
    h("h2", {}, "Connected to All-Stop", h("span", { class: "hint", text: "from the broker's EMQX API, every 15 s · the RUN / STOP state is not read" })),
    note,
    h("div", { class: "panel table-scroll" }, h("table", { class: "comps" },
      h("thead", {}, h("tr", {}, ...["What", "Vehicle", "Client", "Address", "Connected since", "Messages"].map((t) => h("th", { text: t })))),
      body)));
  function update() {
    const i = node(comp.id).i || {};
    const rows = i.allstop_clients || [];
    setText(note, i.allstop_error ? `The broker's API: ${i.allstop_error}`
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
