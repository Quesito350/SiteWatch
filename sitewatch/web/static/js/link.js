// A vehicle's network (1.3.0) and, 1.6.0, the link it is using right now: its router's default route, named on the
// server (vehicle_link.py: info link_in_use / link_net / link_how / link_device on the router's node). Without that
// reading the bubble keeps the network the vehicle is set to (its page, devices.xlsx's Access) or the device that is
// its link, marked "not checked". Used by the path (widgets/path.js), the Overview's mini-path and the vehicle's facts.

import { node, store } from "./store.js";

export const NETWORKS = { rajant: "Rajant mesh", celona: "Celona private LTE", starlink: "Starlink", cell: "Cell modem" };
export const NET_SHORT = { rajant: "Mesh", celona: "LTE", starlink: "Starlink", cell: "Cell", site: "Site", other: "WAN" };
export const SITE_NODES = { rajant: ["rajant"], celona: ["celona_ap", "celona_edge"] };
export const OWN_LINK = { starlink: ["starlink"], cell: ["cell_modem"] };
export const ROUTER = ["mikrotik", "westermo", "vehicle_router"];

// The network a vehicle is set to, else the device that is its link; null = not set.
export function vehicleNetwork(g) {
  const a = String(g.access || "").toLowerCase();
  if (NETWORKS[a]) return a;
  const types = new Set(g.components.map((c) => c.type));
  return types.has("rajant") ? "rajant" : types.has("cell_modem") ? "cell" : types.has("starlink") ? "starlink" : null;
}

// {net, label, how, device, router, stale} from the vehicle's router - null when it gives no default route.
export function linkInUse(g) {
  const r = g.components.find((c) => ROUTER.includes(c.type));
  const n = r ? node(r.id) : null;
  if (!n?.i?.link_net) return null;
  const net = n.i.link_net;
  return { net, label: n.i.link_in_use || NETWORKS[net] || net, how: n.i.link_how || "", device: n.i.link_device || null,
    router: r.id, stale: n.s === 2 };
}

// The access bubble right now: {net, label, name, short, title, used} + comps (site nodes) | comp (+ edge).
export function accessNow(g, all = Object.values(store.comps)) {
  const set = vehicleNetwork(g);
  const seen = linkInUse(g);
  const used = seen && !seen.stale ? seen : null;          // an offline router's last route is not "in use"
  const net = used ? used.net : set;
  let at;
  if (SITE_NODES[net]) {
    at = { comps: all.filter((c) => SITE_NODES[net].includes(c.type) && c.tab === "infrastructure").map((c) => c.id) };
  } else if (OWN_LINK[net]) {                                // the vehicle's own dish / modem, else its IP's ping
    const own = (used?.device && g.components.find((c) => c.id === used.device))
      || g.components.find((c) => OWN_LINK[net].includes(c.type)) || g.components.find((c) => c.type === "host") || null;
    at = own ? { comp: own.id, edge: "ping_rtt_ms" } : { comps: [] };
  } else if (used) {
    at = { comp: used.router };                              // the site network / an unknown WAN: the router that sees it
  } else {
    at = { comps: [] };
  }
  const name = used ? used.label : set ? NETWORKS[set] : "Network not set";
  const router = g.components.some((c) => ROUTER.includes(c.type));
  const why = !router ? "no vehicle router on SiteWatch" : seen?.stale ? "its router is offline" : "its router's default route isn't read";
  let title;
  if (used) {
    title = `${used.label} · in use - ${used.how}` + (set && set !== used.net ? `. Set to ${NETWORKS[set]}.` : "");
  } else if (!set) {
    title = `Network not set (Admin: Network, below the path) - not checked: ${why}`;
  } else {
    const how = NETWORKS[String(g.access || "").toLowerCase()] ? "set on the vehicle" : "from its devices";
    title = `${NETWORKS[set]} - ${how}, not checked: ${why}` + (seen?.stale ? ` (last seen in use: ${seen.label})` : "");
  }
  return { net, name, label: used ? `${name} · in use` : name, short: NET_SHORT[net] || "Network", title, used: !!used, ...at };
}

// Bring a path's access hop (from vehicleHops, with gid) up to date in place - its edge shares the object.
export function refreshAccess(hop) {
  const g = hop.key === "access" && hop.gid ? store.groups[hop.gid] : null;
  if (!g) return hop;
  delete hop.comps;
  delete hop.comp;
  delete hop.edge;
  return Object.assign(hop, accessNow(g));
}
