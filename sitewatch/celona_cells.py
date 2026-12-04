"""Celona APs and Edge nodes straight from the Celona Orchestrator (1.4.0) - like the vehicles from Mobius.

Every AP the Orchestrator lists becomes a place of its own on the Infrastructure tab (kind `cell`): its card, and a pin
on the Map where the Orchestrator's map puts it (map_lat / map_long), with its Celona values (drivers/celona.py).
Not one devices.xlsx already has - the same serial, or a Celona AP at its address: that one is linked instead, and its
location gets the AP's position when it has none. Each Edge node joins the Celona card in the Control Room (devices.xlsx's
Sites > Celona customer ID makes that card, with the Orchestrator on it) unless devices.xlsx has it. One Events line per
AP or node added, linked or gone from the Orchestrator.

What the Orchestrator said last is kept in <data>/state/celona.json, so the cards and pins are there at once after a
restart. Nothing about the devices on the network is ever asked or kept (drivers/celona.py `allowed`).
"""

from __future__ import annotations

from pathlib import Path

from .mobius_vehicles import slug
from .state import StateFile

AP_KEEP = ("name", "model", "ip", "pos", "cluster")
NODE_KEEP = ("serial", "name", "model", "ip", "cluster")
TAB_OF = {"control_room": "control", "infrastructure": "infrastructure", "vehicles": "vehicles"}


class CelonaCells:
    def __init__(self, data_dir=None):
        self.file = StateFile(Path(data_dir) / "state" / "celona.json", {"aps": {}, "nodes": {}, "told": {}}) \
            if data_dir else None
        st = self.file.data if self.file else {}
        self.aps: dict[str, dict] = {str(k): dict(v) for k, v in (st.get("aps") or {}).items() if isinstance(v, dict)}
        self.nodes: dict[str, dict] = {str(k): dict(v) for k, v in (st.get("nodes") or {}).items() if isinstance(v, dict)}
        self.told: dict[str, str] = dict(st.get("told") or {})      # serial -> "auto:<name>" | "linked:<group id>"
        self.added = 0
        self.linked = 0

    def update(self, aps: list[dict], nodes: list[dict]) -> bool:
        """The Orchestrator's lists (after a good fetch). True when the inventory needs building again: an AP or node
        added or gone, renamed, moved on the Orchestrator's map or at a new address."""
        new_aps = {a["serial"]: {k: a.get(k) for k in AP_KEEP} for a in aps if a.get("serial")}
        new_nodes = {(n.get("serial") or n.get("name")): {k: n.get(k) for k in NODE_KEEP} for n in nodes
                     if n.get("serial") or n.get("name")}
        if new_aps == self.aps and new_nodes == self.nodes:
            return False
        self.aps, self.nodes = new_aps, new_nodes
        self.save()
        return True

    def save(self) -> None:
        if self.file:
            self.file.update(aps=self.aps, nodes=self.nodes, told=self.told)

    # -- into the inventory ---------------------------------------------------------------------
    def entries(self, raw: dict) -> tuple[list[dict], list[str]]:
        """(entries in added.json's shape for found.merge_added, Events lines) for this site inventory."""
        if not (raw.get("celona") or {}).get("customer_id"):
            return [], []
        rows = [(key, g, c) for key in TAB_OF for g in raw.get(key) or [] for c in g.get("components") or g.get("devices") or []]
        ids = {g.get("id") for key in TAB_OF for g in raw.get(key) or []} | {c.get("id") for _k, _g, c in rows}
        out: list[dict] = []
        lines: list[str] = []
        added = linked = 0
        for serial, a in sorted(self.aps.items()):
            name = a.get("name") or f"Celona AP {serial}"
            hit = _match(rows, "celona_ap", serial, a.get("ip"))
            pos = a.get("pos") if isinstance(a.get("pos"), list) and len(a["pos"]) == 2 else None
            if hit:
                key, g = hit
                linked += 1
                if pos and (g.get("lat") is None or g.get("lon") is None):
                    out.append({"key": f"celona:{serial}:link", "tab": TAB_OF[key], "component": None,
                                "group": {"id": g.get("id"), "lat": pos[0], "lon": pos[1]}})
                said = f"linked:{g.get('id')}"
                if self.told.get(serial) != said:
                    if str(self.told.get(serial, "")).startswith("auto"):
                        lines.append(f"{name}: devices.xlsx has it now ({g.get('name')}) - the card added from Celona is removed")
                    else:
                        lines.append(f"{g.get('name')}: its Celona AP is {name} in the Celona Orchestrator"
                                     + (" - its map position is used" if pos and g.get("lat") is None else ""))
                    self.told[serial] = said
                continue
            gid = f"celona-{slug(serial)}"
            if gid in ids:
                continue
            ids.add(gid)
            added += 1
            group = {"id": gid, "name": name, "kind": "cell"}
            if pos:
                group["lat"], group["lon"] = pos
            comp = {"id": f"{gid}-ap", "type": "celona_ap", "name": "Celona AP", "serial": serial}
            if a.get("model"):
                comp["model"] = a["model"]
            out.append({"key": f"celona:{serial}", "tab": "infrastructure", "group": group, "component": comp})
            if not str(self.told.get(serial, "")).startswith("auto"):
                lines.append(f"Added from Celona: {name}" + (f" ({a['model']})" if a.get("model") else "")
                             + ("" if pos else " - no map position in the Celona Orchestrator yet, so no pin"))
            self.told[serial] = f"auto:{name}"
        edge = _edge_group(raw, ids)
        for key, n in sorted(self.nodes.items()):
            name = n.get("name") or "Celona Edge"
            if _match(rows, "celona_edge", n.get("serial"), n.get("ip")):
                linked += 1
                self.told[f"edge:{key}"] = "linked"
                continue
            cid = f"celona-edge-{slug(key)}"
            if cid in ids:
                continue
            ids.add(cid)
            added += 1
            comp = {"id": cid, "type": "celona_edge", "name": name}
            if n.get("serial"):
                comp["serial"] = n["serial"]
            if n.get("model"):
                comp["model"] = n["model"]
            out.append({"key": f"celona:{cid}", "tab": "control", "group": dict(edge), "component": comp})
            if not str(self.told.get(f"edge:{key}", "")).startswith("auto"):
                lines.append(f"Added from Celona: the Celona Edge {name}" + (f" ({n['model']})" if n.get("model") else ""))
            self.told[f"edge:{key}"] = f"auto:{name}"
        for k in [k for k in self.told if k not in self.aps and not (k.startswith("edge:") and k[5:] in self.nodes)]:
            was = str(self.told.pop(k))
            if was.startswith("auto:"):
                what = "Celona Edge" if k.startswith("edge:") else "Celona AP"
                lines.append(f"{what} {was[5:]} is no longer in the Celona Orchestrator - its card is removed")
        self.added, self.linked = added, linked
        self.save()
        return out, lines

    def counts(self) -> dict:
        """For the problem report - never a name, serial or address."""
        return {"aps": len(self.aps), "edge_nodes": len(self.nodes), "added": self.added, "linked": self.linked,
                "aps_without_position": sum(1 for a in self.aps.values() if not a.get("pos"))}


def _match(rows: list, typ: str, serial: str | None, ip: str | None):
    """(tab key, group) of the device devices.xlsx has for this AP / node: any device with its serial, or one of the
    same type at its address."""
    s = str(serial or "").strip().lower()
    for key, g, c in rows:
        if s and str(c.get("serial") or c.get("celona_serial") or "").strip().lower() == s:
            return key, g
    for key, g, c in rows:
        if ip and c.get("type") == typ and str(c.get("host") or "").split(":")[0] == ip:
            return key, g
    return None


def _edge_group(raw: dict, ids: set) -> dict:
    """The Celona card in the Control Room (the one with the Orchestrator on it), else a new one."""
    for g in raw.get("control_room") or []:
        if any(c.get("type") == "celona_cloud" for c in g.get("components") or g.get("devices") or []):
            return {"id": g.get("id"), "name": g.get("name") or "Celona", "kind": g.get("kind") or "server"}
    gid = "celona" if "celona" not in ids else "celona-edge"
    return {"id": gid, "name": "Celona", "kind": "server"}
