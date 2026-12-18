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

// 1.6.0: RUN / STOP from Ignition, read by the broker card over MQTT (drivers/allstop.py StopState).
// {code: 0 Unapplied | 1 APPLIED | 2 FAIL | 3 No RUN | null (not read), text, run} - APPLIED is red, but no alarm.
// 06:42 - with the date once it is from before today's shift (a connection or a STOP that is days old).
export function clockText(t) {
  const d = new Date(t * 1000);
  const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return Date.now() / 1000 - t > 72000 ? `${d.toLocaleDateString([], { month: "short", day: "numeric" })} ${time}` : time;
}

export const RUN_WORD = { 0: "Unapplied", 1: "APPLIED", 2: "FAIL", 3: "No RUN" };

export function runState(compId) {
  if (!compId) return null;
  const n = node(compId);
  const v = n.m?.allstop_state;
  const code = v == null || n.s === 2 ? null : Math.round(v);        // an offline card's last state isn't now
  return { code, text: code == null && n.s === 2 ? "RUN / STOP not read - the broker is offline" : (n.i?.allstop_state || ""),
    run: n.i?.allstop_run || null };
}

// The status colour for it: green while Unapplied, red otherwise (Status 4's colour), null = not read.
export function runColour(rs) {
  return rs?.code == null ? null : rs.code === 0 ? 0 : 4;
}

// A vehicle that is talking to Mobius (its VCU answers) - "not connected to the All-Stop" is red only then.
export function inService(gid) {
  const g = store.groups[gid];
  const vcu = g?.components.find((c) => c.type === "vcu");
  const s = vcu ? node(vcu.id).s : 1;
  return s !== 1 && s !== 2;
}

// The pill on the All-Stop card and the vehicle card: "All-Stop: Unapplied" (green) / "APPLIED since 13:02:11" (red).
export function runPill(el, rs) {
  const c = runColour(rs);
  el.classList.toggle("hidden", !rs);
  el.classList.toggle("ok", c === 0);
  el.classList.toggle("red", c === 4);
  el.textContent = rs ? `All-Stop: ${rs.text || "not read"}` : "";
  el.title = rs?.run?.last_at ? `Last message ${new Date(rs.run.last_at * 1000).toLocaleTimeString()}` +
    (rs.run.sender ? ` from ${rs.run.sender}` : "") : (rs?.text || "");
}
