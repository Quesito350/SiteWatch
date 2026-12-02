// All-Stop (1.1.0): is this vehicle connected to the All-Stop broker? From the broker's reader (drivers/allstop.py).

import { node, store } from "./store.js";

// {connected, since, client} - or null while no All-Stop broker is set up and read
export function allstopState(gid) {
  let read = false;
  for (const c of Object.values(store.comps || {})) {
    if (c.type !== "allstop") continue;
    const v = node(c.id).i?.allstop_vehicles;
    if (!v) continue;
    read = true;
    if (v[gid]) return { connected: true, ...v[gid] };
  }
  return read ? { connected: false } : null;
}
