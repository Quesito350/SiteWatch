// The All-Stop broker's page (1.1.0): who is connected right now - vehicles, base e-stops, Ignition, others.
// 1.3.0: its licenses (Ignition's trial status, EMQX's license).
// 1.5.0: its second address (the same server reached over WireGuard) and whether it still answers as this server.
// 1.6.0: RUN / STOP from Ignition (asi/stop_cmd over MQTT, read-only login) - the state, the last message, the clock gap.

import { h, setText } from "../dom.js";
import { fmtWhen } from "../fmt.js";
import { runPill, runState } from "../allstop.js";
import { node, store } from "../store.js";

const KIND = { vehicle: "Vehicle", estop: "Base e-stop", ignition: "Ignition", other: "Other client",
  sitewatch: "SiteWatch (reads RUN / STOP)" };

// 1.6.0: how far Ignition's time stamp is from this server's clock (a VCU faults outside +5 s / -0.5 s of its own)
function gapText(ms) {
  if (ms == null) return "–";
  const s = Math.abs(ms) / 1000;
  const n = s < 10 ? s.toFixed(2) : s.toFixed(0);
  return ms >= 0 ? `stamped ${n} s before it arrived here` : `stamped ${n} s after it arrived here (Ignition's clock is ahead)`;
}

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
  const pill = h("div", { class: "run-pill hidden" });
  const run = h("tbody");
  const runEl = h("section", { class: "section" },
    h("h2", {}, "RUN / STOP", h("span", { class: "hint", text: "Ignition's asi/stop_cmd, read over MQTT with a read-only login · APPLIED is red, not an alarm" })),
    pill, h("div", { class: "panel table-scroll" }, h("table", { class: "comps" }, run)));
  const el = h("div", {}, runEl, licEl, h("section", { class: "section" },
    h("h2", {}, "Connected to All-Stop", h("span", { class: "hint", text: "from the broker's EMQX API, every 15 s" })),
    alsoEl, note,
    h("div", { class: "panel table-scroll" }, h("table", { class: "comps" },
      h("thead", {}, h("tr", {}, ...["What", "Vehicle", "Client", "Address", "Connected since", "Messages"].map((t) => h("th", { text: t })))),
      body))));
  function update() {
    const i = node(comp.id).i || {};
    const rows = i.allstop_clients || [];
    const rs = runState(comp.id);
    runPill(pill, rs);
    const r = rs?.run || {};
    const at = (x) => (x ? fmtWhen(x) : "–");
    run.replaceChildren(...[
      ["State", rs?.text || "Not read yet"],
      ["Since", r.state != null && r.since ? at(r.since) : "–"],
      ["Last message", r.last_at ? `${at(r.last_at)}${r.sender ? ` from ${r.sender}` : ""}` : "–"],
      ["Time stamp", gapText(r.offset_ms)],
      ["Messages", r.connected ? `${r.messages ?? 0} since SiteWatch connected ${at(r.connected_since)}`
        + (r.other_messages ? ` · ${r.other_messages} on the topic that weren't RUN / STOP / FAIL` : "") : (r.why || "–")],
    ].map(([k, v]) => h("tr", {}, h("td", { text: k }), h("td", { text: v })))); 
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
    const rioAt = (a) => Object.values(store.comps).find((x) => x.type === "groov_rio" && String(x.host || "").split(":")[0] === a);
    body.replaceChildren(...rows.map((c) => h("tr", {},
      h("td", {}, ((rio) => rio ? h("a", { href: `#/c/${rio.id}`, text: "groov RIO", title: "Its card", onclick: go(`#/c/${rio.id}`) })   // 1.6.0
        : KIND[c.kind] || c.kind)(c.kind === "estop" ? rioAt(c.address) : null)),
      h("td", {}, c.vehicle ? h("a", { href: `#/vehicles/${c.vehicle}`, text: c.vehicle_name, onclick: go(`#/vehicles/${c.vehicle}`) }) : "–"),
      h("td", { class: "num", text: c.client || "–" }), h("td", { class: "num", text: c.address || "–" }),
      h("td", { class: "muted", text: c.since ? fmtWhen(c.since) : "–" }), h("td", { class: "num", text: String(c.messages ?? "–") }))));
  }
  update();
  return { el, update };
}
