// Detail pages: a vehicle, an infrastructure location, a control-room station, one component.

import { get, post } from "../api.js";
import { h, setText } from "../dom.js";
import { fmtValue, fmtWhen, metricLevel, typeSpec } from "../fmt.js";
import { badge } from "../status.js";
import { isQuiet, quietText } from "../quiet.js";
import { indexInventory, node, store, window_ } from "../store.js";
import { admin } from "../updates.js";
import { pathWidget } from "../widgets/path.js";
import { battery } from "../widgets/small.js";
import { linkInUse } from "../link.js";
import { chartsSection, compTable, detailHeader, eventsSection, NETWORKS, TAB_TITLE, vehicleHops, vehicleNetwork } from "./common.js";
import { allstopPanel } from "./allstop.js";
import { clientsPanel } from "./clients.js";
import { mobiusEverything, mobiusPanel } from "./mobius.js";
import { snmpAllPanel } from "./snmpall.js";

function groupFacts(g) {
  return () => {
    const f = [];
    if (g.tab === "vehicles") {
      const id = store.mobiusVehicles?.groups?.[g.id];               // what Mobius says it is (0.9.7)
      const net = vehicleNetwork(store.groups[g.id] || g);           // 1.3.0: set on this page, or devices.xlsx's
      const used = linkInUse(store.groups[g.id] || g);               // 1.6.0: from its router's default route
      f.push(["Type", id && [id.type, id.make].filter(Boolean).join(" · ")], ["Model", g.model || id?.model],
        ["Network", net ? `${NETWORKS[net]} - ${NETWORKS[String((store.groups[g.id] || g).access || "").toLowerCase()]
          ? "set" : "from its devices"}` : "Not set (Admin: Network, below the path)"],
        ["Link in use", used ? `${used.label}${used.stale ? " (router offline - last seen)" : ""} - ${used.how}` : null],
        ["Mobius asset", g.mobius_asset], ["IP (Mobius)", id?.ip], ["MAC (Mobius)", id?.mac], ["Comms", id?.comms],
        ["Added", id?.auto ? "from Mobius, by itself (not in devices.xlsx)" : null]);
      if (g.expected_online) f.push(["Expected online", g.expected_online]);
    } else {
      f.push(["Components", String(g.components.length)]);
      if (g.expected_online) f.push(["Expected online", g.expected_online]);
    }
    const seen = g.components.map((c) => node(c.id).seen).filter(Boolean);
    if (seen.length) f.push(["Last data", fmtWhen(Math.max(...seen))]);
    if (isQuiet(g, { always: true })) f.push(["Live view", `hidden while quiet - ${quietText(g)}`]);
    return f;
  };
}

function simTools(targetId, label, hasLink = false) {
  if (store.meta.mode !== "sim") return null;
  const kind = h("select", { class: "btn", "aria-label": "Fault type" },
    h("option", { value: "outage", text: "Outage" }), h("option", { value: "degrade", text: "Degraded link" }),
    hasLink ? h("option", { value: "link", text: "60 GHz link down (radios stay up)" }) : null);
  const mins = h("select", { class: "btn", "aria-label": "Duration" },
    ...[2, 5, 15, 30].map((m) => h("option", { value: m, text: `${m} min` })));
  const msg = h("span");
  const btn = h("button", { class: "btn", type: "button", text: "Inject" });
  btn.addEventListener("click", async () => {
    try {
      await post("/api/sim/fault", { target: targetId, kind: kind.value, minutes: Number(mins.value) });
      setText(msg, `Injected for ${mins.value} min - ${label} changes within about 30 s (3 missed polls).`);
    } catch (e) { setText(msg, String(e)); }
  });
  return h("div", { class: "panel sim-tools" }, h("b", { text: "Simulator:" }), "test a fault on", h("b", { text: label }), kind, mins, btn, msg);
}

// 1.2.0: an admin leaves a device or a whole card out of SiteWatch - devices.xlsx's too, which has no Remove of
// its own (Admin → Found on the network → Removed from SiteWatch: Put back). Live mode only.
function removeTool(id, { label, question, after }) {
  const msg = h("span", { class: "muted small" });
  const btn = h("button", { class: "btn", type: "button", text: label });
  btn.addEventListener("click", async () => {
    if (!confirm(question)) return;
    btn.disabled = true;
    try {
      await post(`/api/admin/remove/${encodeURIComponent(id)}`);
      indexInventory(await get("/api/inventory"));
      after();
    } catch (e) {
      setText(msg, e.message);
      btn.disabled = false;
    }
  });
  const el = h("section", { class: "section remove-tool hidden" }, h("h2", { text: "Admin" }),
    h("p", { class: "muted small", text: "It stops being checked and leaves every page and the reports; its history stays. "
      + "devices.xlsx is not changed - Admin → Found on the network → Removed from SiteWatch puts it back." }), btn, " ", msg);
  return { el, update() { el.classList.toggle("hidden", !(admin.signedIn && store.meta.mode === "live")); } };
}

// 1.3.0: an admin says which network a vehicle is on (Mobius can't: it says "Jaus" for every vehicle) - it wins
// over devices.xlsx's Access column, and the path, the card and the reports follow it. Live mode only.
function networkTool(g, nav) {
  const pick = h("select", { class: "btn", "aria-label": "Network" },
    h("option", { value: "", text: "As devices.xlsx says (or not set)" }),
    ...Object.entries(NETWORKS).map(([k, text]) => h("option", { value: k, text })));
  pick.value = NETWORKS[String(g.access || "").toLowerCase()] ? String(g.access).toLowerCase() : "";
  const msg = h("span", { class: "muted small", role: "status" });
  pick.addEventListener("change", async () => {
    pick.disabled = true;
    try {
      await post("/api/admin/vehicle-network", { group: g.id, network: pick.value || null }, "PUT");
      indexInventory(await get("/api/inventory"));
      nav(location.hash);                        // the path drawn again with its new network
    } catch (e) {
      setText(msg, e.message);
      pick.disabled = false;
    }
  });
  const el = h("div", { class: "network-tool hidden" }, h("label", { class: "field inline" },
    h("span", { text: "Network (admin)" }), pick), " ", msg);
  return { el, update() { el.classList.toggle("hidden", !(admin.signedIn && store.meta.mode === "live")); } };
}

function mount(root, parts) {
  for (const p of parts) if (p) root.append(p.el || p);
}

// ---------------------------------------------------------------------------
export function groupView(root, gid, nav) {
  const g = store.groups[gid];
  if (!g) {
    root.append(h("p", { text: "Not found." }));
    return {};
  }
  const head = detailHeader({ id: gid, title: g.name, crumbHref: `#/${g.tab}`, crumbText: TAB_TITLE[g.tab], facts: groupFacts(g) });
  const table = compTable(g.components, nav);
  const parts = [head];
  let path = null;
  let pathHops = null;
  let netTool = null;
  if (g.tab === "vehicles") {
    pathHops = vehicleHops(gid);
    path = pathWidget(pathHops, nav);
    netTool = networkTool(g, nav);
    parts.push(h("section", { class: "section" }, h("h2", { text: "Path from the Mobius Server" }), path.el, netTool.el));
  }
  const gx = g.components.find((c) => c.type === "victron_cerbo");
  let power = null;
  if (gx) power = powerPanel(gx);
  if (power) parts.push(power);
  const links = linksPanel(g, nav);
  if (links) parts.push(links);
  parts.push(h("section", { class: "section" }, h("h2", { text: "Components" }), table.el));
  const mob = mobiusPanel(gid);
  if (mob) parts.push(mob);
  const isServer = g.components.some((c) => c.type === "mobius_server");
  const clients = isServer ? clientsPanel(nav) : null;
  if (clients) parts.push(clients.el);
  const allstop = allstopPanel(g, nav);                  // 1.1.0: who is connected to All-Stop
  if (allstop) parts.push(allstop.el);
  const mobAll = isServer ? mobiusEverything(nav) : null;
  if (mobAll) parts.push(mobAll);
  const chartItems = g.components.filter((c) => c.type !== "victron_cerbo").map((c) => ({ comp: c.id, label: c.name }));
  const charts = chartsSection(chartItems, { primary: true, title: "Key charts" });
  parts.push(charts.el);
  const ev = eventsSection(gid, nav);
  parts.push(ev.el);
  parts.push(simTools(gid, g.name));
  const n = g.components.length;
  const rm = removeTool(gid, { label: "Remove this card",
    question: `Remove the card ${g.name} (${n} device${n === 1 ? "" : "s"}) from SiteWatch? It can be put back from Admin.`,
    after: () => nav(`#/${g.tab}`) });
  parts.push(rm.el);
  mount(root, parts);

  function update() {
    head.update();
    table.update();
    rm.update();
    netTool?.update();
    if (path && window_().live) path.live();
    power?.update?.();
    links?.update();
    allstop?.update();
  }
  async function loadHist() {
    head.history();
    ev.load();
    if (path && !window_().live) {
      const w = window_();
      path.history(await get(`/api/path/${gid}`, { from: w.from, to: w.to }));
    }
  }
  update();
  charts.start();
  power?.start?.();
  mob?.start();
  mobAll?.start();
  clients?.start();
  loadHist();
  return {
    update,
    destroy() { charts.destroy(); power?.destroy?.(); mob?.destroy(); mobAll?.destroy(); clients?.destroy(); },
  };
}

// 60 GHz point-to-point links: both ends side by side, against the signal measured at install.
function linksPanel(g, nav) {
  const ends = g.components.filter((c) => c.link);
  if (!ends.length) return null;
  const rows = ends.map((c) => {
    const partner = c.partner ? store.comps[c.partner] : null;
    const cells = { st: h("td"), here: h("td", { class: "num" }), far: h("td", { class: "num" }), mcs: h("td", { class: "num" }) };
    let farCell = h("span", { class: "muted", text: "not in the inventory" });
    if (partner) {
      const href = `#/${partner.tab}/${partner.group}`;
      farCell = h("a", { href, text: `${store.groups[partner.group].name} · ${partner.name}` });
      farCell.addEventListener("click", (e) => { e.preventDefault(); nav(href); });
    }
    const tr = h("tr", {}, cells.st,
      h("td", {}, h("b", { text: c.link }), h("div", { class: "muted", style: "font-size:12px", text: `${c.name}, ${c.role || "?"} end` })),
      cells.here, h("td", {}, farCell), cells.far, cells.mcs,
      h("td", { class: "num ink2", text: c.install_rssi != null ? `${c.install_rssi} dBm` : "–" }));
    return { c, partner, cells, tr };
  });
  const redundant = store.inv.site.backhaul === "redundant";
  const sig = (id) => {
    const n = node(id);
    if (n.m?.tachyon_link_up === 0) {
      return h("span", { class: "ink2", text: redundant ? "link down - traffic on the Rajant mesh" : "link down" });
    }
    const v = n.m?.tachyon_rssi_dbm;
    if (v == null) return h("span", { class: "muted", text: "–" });
    const q = n.m?.tachyon_link_quality;          // 1.1.0: the link's quality, coloured from Casey's table
    const lvl = metricLevel("tachyon_link_quality", q);
    return h("span", {}, fmtValue("tachyon_rssi_dbm", v),
      q != null ? h("span", { class: `qchip s-${lvl}`, text: fmtValue("tachyon_link_quality", q), style: "margin-left:6px" }) : null);
  };
  const el = h("section", { class: "section" },
    h("h2", {}, "60 GHz links", h("span", { class: "hint", text: "Tachyon pairs · link quality from RSSI, SNR and MCS: Excellent (blue), Good (green), Marginal (yellow, a warning), Near drop (red, critical)"
      + (redundant ? " · management also runs over the Rajant mesh, so a link down is a Warning" : "") })),
    h("div", { class: "panel table-scroll" }, h("table", { class: "comps links" },
      h("thead", {}, h("tr", {}, ...["Status", "Link", "Signal here", "Far end", "Signal there", "MCS here", "At install"].map((t) => h("th", { text: t })))),
      h("tbody", {}, rows.map((r) => r.tr)))));
  return {
    el,
    update() {
      for (const r of rows) {
        const n = node(r.c.id);
        const worst = r.partner ? Math.max(n.s, node(r.partner.id).s) : n.s;
        r.cells.st.replaceChildren(badge(worst, { small: true }));
        r.cells.here.replaceChildren(sig(r.c.id));
        r.cells.far.replaceChildren(r.partner ? sig(r.partner.id) : "–");
        setText(r.cells.mcs, n.m?.tachyon_tx_mcs == null ? "–" : String(Math.round(n.m.tachyon_tx_mcs)));
      }
    },
  };
}

// Solar + battery from the Cerbo GX: big figures, then SOC, solar vs load, charger, daily yield.
function powerPanel(gx) {
  const battWrap = h("div", {});
  const figs = {};
  const top = h("div", { class: "power-top" }, battWrap);
  for (const [k, label] of [["power_pv_w", "Solar now"], ["power_load_w", "Load now"], ["power_batt_v", "Battery voltage"],
    ["power_batt_a", "Battery current"], ["power_mppt_state", "Charger"], ["power_yield_today_kwh", "Solar today"]]) {
    const v = h("div", { class: "v num" });
    figs[k] = v;
    top.append(h("div", { class: "fig" }, h("div", { class: "k", text: label }), v));
  }
  const charts = chartsSection([{ comp: gx.id, label: gx.name }], { primary: false, title: "Solar and battery charts" });
  const why = h("p", { class: "muted small hidden" });            // 1.4.0: why the charger values are empty
  const loadWhy = h("p", { class: "muted small hidden" });        // 1.4.2: where the load comes from / why it is empty
  const el = h("section", { class: "section" }, h("h2", {}, "Solar and battery", h("span", { class: "hint", text: `${gx.name} · Victron` })),
    h("div", { class: "panel", style: "margin-bottom:12px" }, top, why, loadWhy), charts.el);
  return {
    el,
    update() {
      const m = node(gx.id).m || {};
      battWrap.replaceChildren(h("div", {}, h("div", { class: "k", style: "font-size:12px;color:var(--ink-2)", text: "Battery" }),
        battery(m.power_soc_pct, { big: true })));
      for (const [k, v] of Object.entries(figs)) {
        setText(v, m[k] == null ? "–" : fmtValue(k, m[k]));
        v.style.color = metricLevel(k, m[k]) === "critical" ? "var(--s-critical)" : "";
      }
      const i = node(gx.id).i || {};
      const none = m.power_mppt_state == null && m.power_batt_v != null;
      setText(why, none ? `Charger and solar today: ${i.mppt_error || `solar charger - ${i.solar_charger || "not looked for yet"}`}` : "");
      why.classList.toggle("hidden", !none);
      const lw = i.batt_check ? `Load not worked out - the battery reading doesn't add up: ${i.batt_check}`
        : (i.load_from && i.load_from !== "Cerbo" ? `Load ${i.load_from}` : "");
      setText(loadWhy, lw);
      loadWhy.classList.toggle("hidden", !lw);
    },
    start: charts.start,
    destroy: charts.destroy,
  };
}

// ---------------------------------------------------------------------------
export function componentView(root, cid, nav) {
  const c = store.comps[cid];
  if (!c) {
    root.append(h("p", { text: "Not found." }));
    return {};
  }
  const g = store.groups[c.group];
  const head = detailHeader({
    id: cid, title: `${g.name} · ${c.name}`, crumbHref: `#/${g.tab}/${g.id}`, crumbText: g.name,
    facts: () => {
      const n = node(cid);
      const addr = n.i?.address || c.host;
      const partner = c.partner ? store.comps[c.partner] : null;
      const f = [["Type", typeSpec(c.type).label], ["Model", c.model],
        ["Address", addr ? `${addr} (${c.address === "dhcp" ? "DHCP" : "static"})` : n.i?.celona_ip
          ? `${n.i.celona_ip} (from the Celona Orchestrator - not pinged)` : (c.source === "mobius" ? null : "none yet")],
        ["Serial", c.serial], ["MAC", c.mac],
        ["Link", c.link ? `${c.link}, ${c.role || "?"} end${partner ? ` - far end ${store.groups[partner.group].name} · ${partner.name}` : ""}` : null],
        ["Install signal", c.install_rssi != null ? `${c.install_rssi} dBm` : null], ["Switch port", c.port],
        ["Data from", c.source === "mobius" ? "Mobius InfluxDB" : n.i?.celona_serial
          ? (c.host ? "ping, and the Celona Orchestrator" : "the Celona Orchestrator") : "the device"], ["Notes", c.notes]];
      const skip = new Set(["address", "link", "role", "celona_ip", "load_from", "batt_check",   // 1.4.2: the power panel says those
        "broker_card", "link_device", "link_net"]);                                            // 1.6.0: ids, shown by name
      for (const [k, v] of Object.entries(n.i || {})) {
        if (skip.has(k) || v === "" || v == null || typeof v === "object") continue;           // lists / tables: their own panels
        f.push([k.replace(/_/g, " "), v]);
      }
      if (n.seen) f.push(["Last seen", fmtWhen(n.seen)]);
      if (n.err) f.push(["Last error", n.err]);
      return f;
    },
  });
  const now = h("div", { class: "panel table-scroll", style: "padding:6px 14px" });
  const charts = chartsSection([{ comp: cid, label: "" }], { primary: false, title: "Charts" });
  const ev = eventsSection(cid, nav);
  const snmpAll = snmpAllPanel(c);                  // 0.11.0: every SNMP value, on demand
  const rm = removeTool(cid, { label: "Remove from SiteWatch",
    question: `Remove ${g.name} · ${c.name} from SiteWatch? It can be put back from Admin.`,
    after: () => nav(store.groups[g.id] ? `#/${g.tab}/${g.id}` : `#/${g.tab}`) });
  mount(root, [head, h("section", { class: "section" }, h("h2", { text: "Current readings" }), now), snmpAll?.el, charts.el, ev.el,
    simTools(cid, c.name, Boolean(c.link)), rm.el]);
  function update() {
    head.update();
    rm.update();
    const n = node(cid);
    const rows = Object.entries(n.m || {}).map(([k, v]) => h("tr", {}, h("td", { text: (store.meta.catalog.metrics[k.split("{")[0]]?.label) || k }),
      h("td", { class: "num" }, h("b", { text: fmtValue(k, v) }), metricLevel(k, v) ? h("span", { class: `mdot s-${metricLevel(k, v)}`, style: "margin-left:6px" }) : null)));
    now.replaceChildren(rows.length ? h("table", { class: "info-table" }, h("tbody", {}, rows))
      : h("p", { class: "muted", text: n.s === 2 ? "Not responding." : "No readings yet." }));
  }
  update();
  charts.start();
  head.history();
  ev.load();
  snmpAll?.start();
  return { update, destroy() { charts.destroy(); snmpAll?.destroy(); } };
}
