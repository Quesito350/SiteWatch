"""The discovery scan on the server (0.9.0): the review list, devices that moved, devices an admin added.

Files in <data>/state/ (the site's inventory.yaml stays read-only):
    discovery.json   the last scan, the review list (new / changed / moved / added items), ignored keys,
                     identities learned from the scan (a Mobius PC's NetBIOS name + MAC ...), recent moves
    addresses.json   devices followed to a new address: {comp id: {address, was, ts, how}} - applied at
                     start; dropped when the inventory itself has the new address (or changed otherwise)
    added.json       devices an admin added from the review list, in inventory format - merged into the
                     inventory at start; one the sheet now also has (serial / MAC / address) is removed
                     from it, with a system event (0.9.4; it was a note at every start before)
"""

from __future__ import annotations

import asyncio
import ipaddress
import copy
import csv
import io
import json
import logging
import time
from pathlib import Path

from .catalog import TYPES, norm_network
from .daily import DailyJob, local_date
from .discovery import (ROLE_LABEL, SCAN_LIMIT_S, Scanner, ScanError, _ip, is_private, match, norm_mac, ranges,
                        site_logins)
from .inventory import parse_inventory, load_raw
from .state import StateFile

log = logging.getLogger("sitewatch.discovery")

TAB_KEYS = {"vehicles": "vehicles", "control": "control_room", "infrastructure": "infrastructure"}
KINDS = ["vehicle", "trailer", "cow", "tower", "building", "repeater", "core", "server", "client"]
ONE_TIMEOUT_S = 3.0             # one address (1.1.0): a slow route gets 3 s a port, not the range scan's 1 s
PORT_WORDS = {"open": "open", "refused": "refused - the host is there, the port is closed", "timeout": "no answer",
              "error": "no route"}
SERVER_TYPES = ("mobius_server", "influxdb", "host", "mobius_client", "allstop", "groov_rio")   # 1.6.0: + groov RIO
PING_FREE = (3389, 22, 443, 80, 5985, 445)      # a host that blocks ping: checked on the first two of these it has open (1.0.0)
KEEP_NEW_S = 7 * 86400          # a new device not seen again stays on the list this long
MAX_OTHERS = 300


def tab_of_kind(kind: str) -> str:
    return "vehicles" if kind == "vehicle" else "control" if kind in ("server", "client") else "infrastructure"


def _state(data_dir, name: str, defaults: dict | None = None) -> StateFile:
    return StateFile(Path(data_dir) / "state" / name, defaults or {})


# -- the inventory as the server uses it -------------------------------------------------------
def merge_added(raw: dict, entries: list[dict]) -> tuple[dict, list[dict], list[str]]:
    """(the site inventory + the devices added from the scan - a copy, the file is never changed; the entries
    to keep; what was removed: one line per added device the inventory has itself now)."""
    raw = copy.deepcopy(raw)
    kept: list[dict] = []
    removed: list[str] = []
    ids, serials, macs, places = set(), set(), set(), set()
    for key in TAB_KEYS.values():
        raw[key] = raw.get(key) or []
        for g in raw[key]:
            ids.add(g.get("id"))
            for c in g.get("components") or g.get("devices") or []:
                ids.add(c.get("id"))
                if c.get("serial"):
                    serials.add(str(c["serial"]).strip().lower())
                if norm_mac(c.get("mac")):
                    macs.add(norm_mac(c.get("mac")))
                if c.get("host"):
                    places.add((str(c["host"]), c.get("type")))
    for e in entries:
        c = dict(e.get("component") or {})
        if not c.get("id") or not c.get("type"):
            _fill_group(raw, e)                     # a Mobius link: the vehicle's Mobius name (0.9.7)
            kept.append(e)
            continue
        dup = (c.get("serial") and str(c["serial"]).strip().lower() in serials) or \
              (norm_mac(c.get("mac")) and norm_mac(c.get("mac")) in macs) or (c.get("host"), c.get("type")) in places
        if dup:
            removed.append(f"{c.get('name') or c['id']} ({c.get('host')}): the site inventory has it now - the copy "
                           "added from the network scan is removed")
            continue
        kept.append(e)
        if c["id"] in ids:
            continue
        groups = raw[TAB_KEYS.get(e.get("tab"), "infrastructure")]
        gid = e["group"]["id"]
        g = next((x for x in groups if x.get("id") == gid), None)
        if g is None:
            if gid in ids:                          # the id is used on another tab
                continue
            g = {"id": gid, "name": e["group"].get("name") or gid, "kind": e["group"].get("kind") or "", "components": []}
            g.update({k: e["group"][k] for k in GROUP_FIELDS if e["group"].get(k)})
            groups.append(g)
            ids.add(gid)
        else:
            _fill_group(raw, e)
        (g["components"] if "components" in g else g.setdefault("devices", [])).append(c)
        ids.add(c["id"])
    return raw, kept, removed


GROUP_FIELDS = ("mobius_asset", "model",       # what an entry may give a group (vehicles from Mobius, 0.9.7)
                "allstop", "estop_base",        # 1.3.0: from the VCU's settings in Mobius
                "lat", "lon")                   # 1.4.0: a Celona AP's place on the Orchestrator's map


def _fill_group(raw: dict, e: dict) -> None:
    """An entry's group fields the site inventory leaves empty (it always wins where it has them)."""
    grp = e.get("group") or {}
    g = next((x for x in raw.get(TAB_KEYS.get(e.get("tab"), "infrastructure")) or [] if x.get("id") == grp.get("id")), None)
    if g is not None:
        for k in GROUP_FIELDS:
            if grp.get(k) and not g.get(k):
                g[k] = grp[k]


OWN_CARD_TYPES = ("mobius_server", "influxdb")    # a server of its own: its own card in the Control Room (1.1.0)


def _ids_of(raw: dict, entries: list[dict]) -> set:
    ids = set()
    for key in TAB_KEYS.values():
        for g in raw.get(key) or []:
            ids.add(g.get("id"))
            ids.update(c.get("id") for c in g.get("components") or g.get("devices") or [])
    for e in entries:
        ids.add((e.get("group") or {}).get("id"))
        ids.add((e.get("component") or {}).get("id"))
    return ids


def own_group(c: dict, ids: set, kind: str = "server") -> dict:
    """A card of its own for an added device, named after it (its id never clashes)."""
    from .importers.build import slug
    name = (c.get("name") or f"{c.get('type')} {c.get('host')}").strip()[:60]
    gid, i = slug(name), 2
    while gid in ids:
        gid, i = f"{slug(name)}-{i}", i + 1
    ids.add(gid)
    return {"id": gid, "name": name, "kind": kind}


def own_cards(raw: dict, entries: list[dict]) -> tuple[list[dict], list[str]]:
    """1.1.0, once: a Mobius server or InfluxDB added from the scan into a card of the site inventory (the Add
    dialog offered the Mobius Server card) gets a card of its own; a second copy of the same address and type is
    dropped. Device ids stay, so their history does too."""
    site_groups = {g.get("id") for key in TAB_KEYS.values() for g in raw.get(key) or []}
    ids = _ids_of(raw, entries)
    out, seen, moved, dropped = [], set(), 0, 0
    for e in entries:
        c = e.get("component") or {}
        place = (c.get("host"), c.get("type"))
        if c.get("host") and place in seen:
            dropped += 1
            continue
        if c.get("host"):
            seen.add(place)
        if c.get("type") in OWN_CARD_TYPES and (e.get("group") or {}).get("id") in site_groups:
            e = {**e, "tab": "control", "group": own_group(c, ids)}
            moved += 1
        out.append(e)
    lines = []
    if moved:
        lines.append(f"{moved} Mobius server{'s' if moved != 1 else ''} added from the network scan now "
                     f"{'have a card' if moved != 1 else 'has a card'} of {'their' if moved != 1 else 'its'} own "
                     "in the Control Room")
    if dropped:
        lines.append(f"{dropped} second cop{'ies' if dropped != 1 else 'y'} of a device added from the network scan "
                     "removed (the same address and type twice)")
    return out, lines


def apply_overlay(inv, overlay: dict) -> tuple[dict, list[str]]:
    """Point followed devices at their new address. Returns the entries still needed."""
    keep, notes = {}, []
    for cid, e in overlay.items():
        c = inv.comps.get(cid)
        if c is None or not e.get("address"):
            continue
        if c.host == e["address"]:
            continue                                         # the inventory has caught up
        if e.get("was") is not None and c.host != e["was"]:
            notes.append(f"{inv.node_name(cid)}: the inventory now says {c.host} - its address from the scan "
                         f"({e['address']}) is dropped")
            continue
        c.host = e["address"]
        keep[cid] = e
    return keep, notes


REMOVED_FILE = "removed.json"         # 1.2.0: devices and cards an admin removed from SiteWatch


def apply_removed(raw: dict, entries: list[dict]) -> dict:
    """1.2.0: the devices and cards an admin removed (removed.json) left out - a copy; devices.xlsx and the
    inventory file are never changed. A card left with no devices goes too; a device that depended on a removed
    one gets its default upstream device again."""
    ids = {e.get("id") for e in entries if e.get("id")}
    if not ids:
        return raw
    raw = copy.deepcopy(raw)
    for key in TAB_KEYS.values():
        kept = []
        for g in raw.get(key) or []:
            if g.get("id") in ids:
                continue
            ck = "components" if "components" in g else "devices" if "devices" in g else None
            if ck:
                before = g[ck] or []
                g[ck] = [c for c in before if c.get("id") not in ids]
                if before and not g[ck]:
                    continue
                for c in g[ck]:
                    if c.get("depends_on") in ids:
                        c.pop("depends_on")
            kept.append(g)
        raw[key] = kept
    return raw


def apply_networks(raw: dict, nets: dict) -> dict:
    """1.3.0: the network an admin set on a vehicle's page (settings.json `vehicle_network`: {group id: rajant |
    celona | starlink | cell}) - it wins over devices.xlsx's Access column. A copy."""
    nets = {k: v for k, v in (nets or {}).items() if norm_network(v)}
    if not nets:
        return raw
    raw = copy.deepcopy(raw)
    for g in raw.get("vehicles") or []:
        if g.get("id") in nets:
            g["access"] = norm_network(nets[g["id"]])
    return raw


def apply_also_at(raw: dict, also: dict) -> dict:
    """1.5.0: an All-Stop card's second addresses (mobius_vehicles.py `same_brokers`: the same server, e.g. its
    WireGuard address) as `also_at: [{host, vehicles}]` on the card at the main address. A copy."""
    if not also:
        return raw
    raw = copy.deepcopy(raw)
    for key in TAB_KEYS.values():
        for g in raw.get(key) or []:
            for c in g.get("components") or g.get("devices") or []:
                if c.get("type") == "allstop" and c.get("host") and str(c["host"]).split(":")[0] in also:
                    c["also_at"] = [dict(a) for a in also[str(c["host"]).split(":")[0]]]
    return raw


def _settings(data_dir) -> dict:
    """settings.json, read only (the runtime's own StateFile writes it)."""
    try:
        data = json.loads((Path(data_dir) / "state" / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_site_inventory(path, data_dir, added: StateFile | None = None, mobius=None, celona=None):
    """(inventory, the addresses the files gave each device, changes) - live mode's inventory. Added devices
    the inventory has itself now and followed addresses it overrides are dropped from their files; `changes`
    says which, for the Events list. `added`: the Discovery's own added.json (so it never writes them back).
    `mobius`: the vehicles straight from Mobius (mobius_vehicles.MobiusVehicles, 0.9.7). `celona`: the APs and Edge
    nodes straight from the Celona Orchestrator (celona_cells.CelonaCells, 1.4.0)."""
    added = added or _state(data_dir, "added.json", {"entries": []})
    entries = added.get("entries") or []
    site = load_raw(path)
    first: list[str] = []
    if not added.get("own_cards"):                  # 1.1.0, once: added servers into their own cards
        entries, first = own_cards(site, entries)
        added.update(entries=entries, own_cards=True)
    raw, kept, changes = merge_added(site, entries)
    changes = first + changes
    if len(kept) != len(entries):
        added.update(entries=kept)
    if mobius is not None:
        more, lines = mobius.entries(raw)
        raw, _kept, _gone = merge_added(raw, more)
        raw = apply_also_at(raw, getattr(mobius, "also_at", None) or {})                               # 1.5.0
        changes = changes + lines
    if celona is not None:
        more, lines = celona.entries(raw)
        raw, _kept, _gone = merge_added(raw, more)
        changes = changes + lines
    raw = apply_networks(raw, _settings(data_dir).get("vehicle_network") or {})                       # 1.3.0
    raw = apply_removed(raw, _state(data_dir, REMOVED_FILE, {"entries": []}).get("entries") or [])   # 1.2.0, last
    inv = parse_inventory(raw, str(path))
    base = {cid: c.host for cid, c in inv.comps.items()}
    ov = _state(data_dir, "addresses.json")
    keep, more = apply_overlay(inv, dict(ov.data))
    if keep != ov.data:
        ov.replace(keep)
    return inv, base, changes + more


async def port_report(address: str, can_ping: bool, ports) -> list[dict]:
    """What each check did on one address (1.1.0): ping, the Mobius and InfluxDB ports, the usual server ports."""
    from . import discovery as D             # the scan's own checks (tests replace them there)
    plist = [ports.mobius, ports.influx, *[p for p in ports.alive_extra if p not in (ports.mobius, ports.influx)]]
    jobs = [D.tcp_check(address, p, ONE_TIMEOUT_S) for p in plist]
    if can_ping:
        jobs.append(D.ping(address, 2))
    got = await asyncio.gather(*jobs, return_exceptions=True)
    out = []
    if can_ping:
        r = got[-1]
        out.append({"port": "ping", "state": "answered" if not isinstance(r, BaseException) and r else "no answer"})
    for p, r in zip(plist, got):
        st = "error" if isinstance(r, BaseException) else r[0]
        out.append({"port": p, "state": PORT_WORDS.get(st, st)})
    return out


# -- the service -------------------------------------------------------------------------------
class Discovery:
    def __init__(self, rt, ports=None):
        self.rt = rt
        d = rt.settings.data_dir
        self.state = _state(d, "discovery.json", {"last": None, "date": None, "items": {}, "ignored": [],
                                                  "learned": {}, "moves": [], "others": []})
        self.overlay = _state(d, "addresses.json")
        self.added = _state(d, "added.json", {"entries": []})
        self.removed = _state(d, REMOVED_FILE, {"entries": []})
        self.ports = ports
        self.allow_loopback = False             # tests and the lab only: fake devices on 127.0.0.x
        self.task: asyncio.Task | None = None
        self.scanner: Scanner | None = None

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def daily_job(self) -> DailyJob:
        return DailyJob("discovery", self.rt.pipeline.tz, lambda: self.rt.settings_state.get("discovery_time", "02:00") or "",
                        lambda date: self.state.get("date") == date, lambda date, late: self.scan("nightly"),
                        catchup_s=3 * 3600)

    def nets(self) -> list:
        """What a scan covers: the /24s around the inventory, the Sites sheet Subnets and the Admin page's
        'Also scan these networks'."""
        return ranges(self.rt.inv, extra=self.rt.settings_state.get("discovery_ranges") or [],
                      allow_loopback=self.allow_loopback)

    def start(self, who: str, address: str = "") -> bool:
        """A scan of every range - or of one address (1.0.0). ValueError: not a private IPv4 address."""
        if address:
            ip = _ip(address)
            if ip is None or ip.version != 4 or not is_private(ipaddress.ip_network(f"{ip}/32"), self.allow_loopback):
                raise ValueError("give one private IPv4 address, e.g. 10.0.0.15")
            address = str(ip)
        if self.running:
            return False
        self.task = asyncio.create_task(self.scan(who, address))
        return True

    async def scan(self, who: str = "nightly", address: str = "") -> dict:
        t0 = time.time()
        last = {"ts": t0, "who": who, "ranges": [], "addresses": 0, "answered": 0, "duration_s": 0,
                "counts": {}, "error": None}
        try:
            nets = [ipaddress.ip_network(f"{address}/32")] if address else self.nets()
            last["ranges"] = [str(n) for n in nets]
            kw = {"ports": self.ports} if self.ports else {}
            if address:
                kw["timeout"] = ONE_TIMEOUT_S
            self.scanner = Scanner(site_logins(self.rt.inv), can_ping=self.rt.can_ping, **kw)
            found, tried = await asyncio.wait_for(self.scanner.run(nets), SCAN_LIMIT_S)
            last["addresses"], last["answered"] = tried, len(found)
            last["counts"] = self.apply(found, t0, partial=bool(address))
            if address:                          # 1.1.0: what each check did
                last["ports"] = await port_report(address, self.rt.can_ping, self.ports or Scanner(()).ports)
            if address and not found:
                said = "; ".join(f"{x['port']}: {x['state']}" for x in last["ports"])
                last["error"] = (f"{address} did not answer from this server ({said}) - a firewall drops what this "
                                 "server sends, or it has no route to that network. Add a device by address still "
                                 "watches it: it shows Offline until a port answers")
        except ScanError as e:
            last["error"] = str(e)
        except (TimeoutError, asyncio.TimeoutError):
            last["error"] = f"the scan took longer than {SCAN_LIMIT_S / 60:.0f} minutes and was stopped"
        except Exception as e:  # noqa: BLE001
            log.exception("discovery scan failed")
            last["error"] = f"scan error ({type(e).__name__})"
        last["duration_s"] = round(time.time() - t0)
        self.state.update(last=last, date=local_date(t0, self.rt.pipeline.tz))
        c = last["counts"]
        what = f"Network scan of {address}" if address else "Network scan"
        text = (f"{what}: {last['error']}" if last["error"] else
                f"{what}: {c.get('new', 0)} new, {c.get('moved', 0)} moved, {c.get('changed', 0)} changed "
                f"({last['answered']} of {last['addresses']} addresses answered)")
        if self.rt.events is not None:
            self.rt.events.add_system_event(time.time(), "discovery", text,
                                            3 if last["error"] or c.get("new") or c.get("changed") else 0,
                                            None if who == "nightly" else who)
        return last

    def apply(self, found, now: float, partial: bool = False) -> dict:
        """Sort a scan's finds into the review list; follow moved devices; learn identities."""
        learned = dict(self.state.get("learned") or {})
        prev = dict(self.state.get("items") or {})
        items, counts, moves = {}, {}, list(self.state.get("moves") or [])
        for it in match(found, self.rt.inv, learned):
            old = prev.get(it["key"], {})
            it["first"], it["last"] = old.get("first", now), now
            if old.get("outcome") == "added" and it["outcome"] in ("new", "changed"):
                it["outcome"], it["comp"] = "added", old.get("comp")
            learn = it.pop("learn", None)
            if learn and it["comp"]:
                learned[it["comp"]] = {**learned.get(it["comp"], {}), **learn}
            if it["outcome"] == "moved":
                how = (f"serial {it['serial']}" if it["serial"] else f"MAC {it['mac']}" if it["mac"] else f"name {it['name']}")
                self.follow(it["comp"], it["address"], how, now)
                moves.append({"comp": it["comp"], "name": self.rt.inv.node_name(it["comp"]), "old": it["old"],
                              "new": it["address"], "ts": now, "how": how})
            counts[it["outcome"]] = counts.get(it["outcome"], 0) + 1
            items[it["key"]] = it
        for key, old in prev.items():                     # new ones not seen this time stay a while
            if key not in items and old.get("outcome") in ("new", "changed", "added") and now - old.get("last", 0) < KEEP_NEW_S:
                items[key] = old
        others = [{"key": f"other:{f.address}", "address": f.address, "name": f.name, "mac": norm_mac(f.mac),
                   "how": f.how[:3], "ports": f.ports, "ping": f.ping}
                  for f in found if not f.roles]
        if partial:                            # one address: the rest of the last full scan stays
            prev_others = [o for o in self.state.get("others") or [] if o["address"] not in {f.address for f in found}]
            items = {**{k: v for k, v in prev.items() if v.get("address") not in {f.address for f in found}}, **items}
            others = others + prev_others
        hosts = {c.host.split(":")[0] for c in self.rt.inv.comps.values() if c.host}
        others = [o for o in others if o["address"] not in hosts][:MAX_OTHERS]      # already checked: nothing to add
        self.state.update(items=items, learned=learned, moves=moves[-50:], others=others)
        return counts

    def follow(self, cid: str, address: str, how: str, now: float | None = None) -> None:
        comp = self.rt.inv.comps.get(cid)
        if comp is None:
            return
        comp.host = address
        poller = self.rt.scheduler.poller_of(cid) if self.rt.scheduler else None
        if poller is not None and hasattr(poller, "retarget"):
            poller.retarget(address)
        ov = dict(self.overlay.data)
        ov[cid] = {"address": address, "was": self.rt.base_hosts.get(cid), "ts": now or time.time(), "how": how}
        self.overlay.replace(ov)
        log.info("discovery: %s followed to a new address (%s)", cid, how)

    # -- the admin's actions ----------------------------------------------------------------------
    def ignore(self, key: str, on: bool = True) -> None:
        ign = [k for k in (self.state.get("ignored") or []) if k != key]
        if on:
            ign.append(key)
        self.state.update(ignored=ign)

    def add(self, key: str, *, name: str, ctype: str, group_id: str | None = None, group_name: str = "",
            kind: str = "", who: str = "") -> str:
        from .importers.build import CELL_DEFAULTS, TYPE_CHECKS, slug
        items = dict(self.state.get("items") or {})
        it = items.get(key)
        if it is None and key.startswith("other:"):         # a host that answered but said nothing about itself (1.0.0)
            o = next((x for x in self.state.get("others") or [] if x.get("key") == key), None)
            if o is not None:
                it = {"key": key, "address": o["address"], "type": "host", "how": list(o.get("how") or []),
                      "name": o.get("name") or "", "serial": "", "mac": o.get("mac") or "", "model": "",
                      "ports": list(o.get("ports") or []), "ping": o.get("ping"), "outcome": "new", "comp": None,
                      "old": None, "first": time.time(), "last": time.time()}
        if it is None:
            raise ValueError("that device is not on the list (scan again)")
        if it.get("outcome") not in ("new", "changed"):
            raise ValueError("only a new device can be added")
        name = (name or "").strip()[:60]
        if not name:
            raise ValueError("give it a name")
        if ctype not in TYPES:
            raise ValueError(f"unknown type '{ctype}'")
        inv = self.rt.inv
        same = next((c for c in inv.comps.values() if c.host == it["address"] and c.type == ctype), None)
        if same is not None:                     # 1.1.0: never the same device twice
            raise ValueError(f"{it['address']} is already on the dashboard as {inv.node_name(same.id)}")
        ids = set(inv.comps) | set(inv.groups)
        if group_id:
            if group_id not in inv.groups:
                raise ValueError("that group is not in the inventory")
            g = inv.groups[group_id]
            group = {"id": g.id, "name": g.name, "kind": g.kind}
            tab = inv.group_tab[group_id]
        else:
            group_name = (group_name or "").strip()[:60]
            if not group_name:
                raise ValueError("pick a group or give the new group a name")
            if kind not in KINDS:
                raise ValueError(f"kind must be one of {', '.join(KINDS)}")
            gid, i = slug(group_name), 2
            while gid in ids:
                gid, i = f"{slug(group_name)}-{i}", i + 1
            group, tab = {"id": gid, "name": group_name, "kind": kind}, tab_of_kind(kind)
            ids.add(gid)
        base = slug(f"{group['id']}-{name}", 62)
        cid, i = base, 2
        while cid in ids:
            cid, i = f"{base}-{i}"[:62], i + 1
        comp = {"id": cid, "type": ctype, "name": name, "host": it["address"]}
        for k in ("serial", "mac", "model"):
            if it.get(k):
                comp[k] = it[k]
        if it.get("name") and ctype in ("mobius_server", "influxdb", "mobius_client", "host", "gnss_base"):
            comp["hostname"] = it["name"]
        if ctype in TYPE_CHECKS:
            comp["checks"] = list(TYPE_CHECKS[ctype])
        if not comp.get("checks") and it.get("ping") is False and it.get("ports"):
            pref = [p for p in PING_FREE if p in it["ports"]] or list(it["ports"])
            comp["checks"] = [f"tcp:{p}" for p in pref[:2]]      # it blocks ping: watched by its open ports
        if ctype == "cell_modem":
            from .drivers.cellular import kind as cell_kind
            comp.update(CELL_DEFAULTS["alms" if cell_kind(comp.get("model")) == "alms" else "snmp"])
        entries = list(self.added.get("entries") or [])
        entries.append({"key": key, "tab": tab, "group": group, "component": comp, "ts": time.time(), "by": who})
        self.added.update(entries=entries)
        new_inv, base_hosts, changes = load_site_inventory(self.rt.settings.inventory, self.rt.settings.data_dir,
                                                           added=self.added, mobius=self.rt.mobius_vehicles,
                                                           celona=self.rt.celona_cells)
        if cid not in new_inv.comps:
            self.added.update(entries=[e for e in self.added.get("entries") or []
                                       if (e.get("component") or {}).get("id") != cid])
            raise ValueError("; ".join(changes) or "it could not be added to the inventory")
        for text in changes:
            self.rt.events.add_system_event(time.time(), "discovery", text)
        self.rt.swap_inventory(new_inv, base_hosts)
        it["outcome"], it["comp"] = "added", cid
        items[key] = it
        others = [o for o in self.state.get("others") or [] if o.get("key") != key]   # off the "other hosts" list
        self.state.update(items=items, others=others)
        return cid

    def add_address(self, address: str, *, name: str, ctype: str, ports=(), who: str = "") -> str:
        """1.1.0: a device the scan cannot find (its firewall drops this server) - added by its address, with a
        card of its own, checked by its ports from now on (Offline until one answers)."""
        from .importers.build import TYPE_CHECKS, slug
        ip = _ip(address)
        if ip is None or ip.version != 4 or not is_private(ipaddress.ip_network(f"{ip}/32"), self.allow_loopback):
            raise ValueError("give one private IPv4 address, e.g. 10.200.0.15")
        address = str(ip)
        name = (name or "").strip()[:60]
        if not name:
            raise ValueError("give it a name")
        if ctype not in TYPES:
            raise ValueError(f"unknown type '{ctype}'")
        try:
            plist = sorted({int(p) for p in ports if str(p).strip()})
        except ValueError:
            raise ValueError("ports are numbers, e.g. 18080, 3389") from None
        if any(not 0 < p < 65536 for p in plist) or len(plist) > 6:
            raise ValueError("up to 6 ports, each 1-65535")
        inv = self.rt.inv
        same = next((c for c in inv.comps.values() if c.host == address and c.type == ctype), None)
        if same is not None:
            raise ValueError(f"{address} is already on the dashboard as {inv.node_name(same.id)}")
        entries = list(self.added.get("entries") or [])
        ids = set(inv.comps) | set(inv.groups) | _ids_of({}, entries)
        kind = "server" if ctype in SERVER_TYPES else "tower"
        group = own_group({"name": name, "type": ctype, "host": address}, ids, kind)
        base = slug(f"{group['id']}-{ctype}", 59)
        cid, i = base, 2
        while cid in ids:
            cid, i = f"{base}-{i}", i + 1
        checks = [f"tcp:{p}" for p in plist] or list(TYPE_CHECKS.get(ctype) or [])
        comp = {"id": cid, "type": ctype, "name": name, "host": address}
        if checks:
            comp["checks"] = checks
        if ctype == "allstop":                    # its API key: named here, typed into secrets.env (never a file)
            from .drivers.allstop import (DEFAULT_KEY_REF, DEFAULT_MQTT_PASSWORD_REF, DEFAULT_MQTT_USER_REF,
                                          DEFAULT_SECRET_REF)
            comp.update(api_key_ref=DEFAULT_KEY_REF, api_secret_ref=DEFAULT_SECRET_REF,
                        mqtt_user_ref=DEFAULT_MQTT_USER_REF, mqtt_password_ref=DEFAULT_MQTT_PASSWORD_REF)   # 1.6.0
        if ctype == "groov_rio":                  # 1.6.0: its read-only API key, the same way
            from .drivers.groov import DEFAULT_KEY_REF as GROOV_KEY_REF
            comp.update(api_key_ref=GROOV_KEY_REF)
        entries.append({"key": f"addr:{address}:{ctype}", "tab": tab_of_kind(kind), "group": group, "component": comp,
                        "ts": time.time(), "by": who})
        self.added.update(entries=entries)
        self._reload()
        if cid not in self.rt.inv.comps:
            self.added.update(entries=[e for e in self.added.get("entries") or [] if (e.get("component") or {}).get("id") != cid])
            raise ValueError("it could not be added to the inventory")
        return cid

    # -- added devices (1.1.0): a card of their own, or off the dashboard again ----------------------
    def _entry(self, cid: str) -> tuple[list[dict], int]:
        entries = list(self.added.get("entries") or [])
        i = next((n for n, e in enumerate(entries) if (e.get("component") or {}).get("id") == cid), None)
        if i is None:
            raise ValueError("that device was not added from the network scan")
        return entries, i

    def _reload(self) -> None:
        new_inv, base_hosts, changes = load_site_inventory(self.rt.settings.inventory, self.rt.settings.data_dir,
                                                           added=self.added, mobius=self.rt.mobius_vehicles,
                                                           celona=self.rt.celona_cells)
        for text in changes:
            self.rt.events.add_system_event(time.time(), "discovery", text)
        self.rt.swap_inventory(new_inv, base_hosts)

    def reload(self) -> None:
        """The inventory built again now (1.3.0: after a vehicle's network is set)."""
        self._reload()

    def own_card(self, cid: str) -> str:
        entries, i = self._entry(cid)
        inv = self.rt.inv
        gid = inv.comp_group.get(cid)
        if gid and len(inv.groups[gid].components) == 1:
            raise ValueError("it already has a card of its own")
        e = entries[i]
        c = e.get("component") or {}
        kind = "server" if c.get("type") in OWN_CARD_TYPES + ("host", "mobius_client") else (e.get("group") or {}).get("kind") or "tower"
        if kind not in KINDS:
            kind = "server"
        entries[i] = {**e, "tab": tab_of_kind(kind),
                      "group": own_group(c, set(inv.comps) | set(inv.groups) | _ids_of({}, entries), kind)}
        self.added.update(entries=entries)
        self._reload()
        return entries[i]["group"]["id"]

    def remove_added(self, cid: str) -> str:
        entries, i = self._entry(cid)
        e = entries.pop(i)
        self.added.update(entries=entries)
        items = dict(self.state.get("items") or {})
        it = items.get(e.get("key") or "")
        if it is not None and it.get("outcome") == "added":     # back on the New list, can be added again
            it["outcome"], it["comp"] = "new", None
            self.state.update(items=items)
        self._reload()
        c = e.get("component") or {}
        return f"{c.get('name') or cid} ({c.get('host')})"

    # -- 1.2.0: remove any device or card (devices.xlsx's too), put it back --------------------------
    def remove_node(self, node_id: str, who: str) -> str:
        """Leave a device or a whole card out of SiteWatch (removed.json). A device added from the scan is deleted
        instead (remove_added). Returns what was removed, for the Events line."""
        inv = self.rt.inv
        if node_id in inv.comps:
            if any((e.get("component") or {}).get("id") == node_id for e in self.added.get("entries") or []):
                return self.remove_added(node_id) + " (it was added from the network scan)"
            c, gid = inv.comps[node_id], inv.comp_group[node_id]
            entry = {"id": node_id, "kind": "device", "name": inv.node_name(node_id), "address": c.host or "",
                     "label": TYPES[c.type].label if c.type in TYPES else c.type}
        elif node_id in inv.groups:
            gid = node_id
            g = inv.groups[gid]
            hosts = sorted({c.host.split(":")[0] for c in g.components if c.host})
            entry = {"id": node_id, "kind": "card", "name": g.name, "address": ", ".join(hosts[:3]),
                     "label": f"card with {len(g.components)} device{'s' if len(g.components) != 1 else ''}"}
        else:
            raise ValueError("no such device or card")
        entries = [e for e in self.removed.get("entries") or [] if e.get("id") != node_id]
        entries.append({**entry, "tab": inv.group_tab.get(gid, ""), "by": who, "ts": time.time()})
        self.removed.update(entries=entries)
        self._reload()
        return f"{entry['name']}" + (f" ({entry['address']})" if entry["address"] else "")

    def put_back(self, node_id: str) -> tuple[str, bool]:
        """(its name, whether the inventory has it again - a row deleted from devices.xlsx since stays gone)."""
        entries = list(self.removed.get("entries") or [])
        e = next((x for x in entries if x.get("id") == node_id), None)
        if e is None:
            raise ValueError("that was not removed")
        self.removed.update(entries=[x for x in entries if x.get("id") != node_id])
        self._reload()
        back = node_id in self.rt.inv.comps or node_id in self.rt.inv.groups
        return e.get("name") or node_id, back

    def removed_list(self) -> list[dict]:
        return sorted((dict(e) for e in self.removed.get("entries") or []), key=lambda e: -(e.get("ts") or 0))

    def added_list(self) -> list[dict]:
        inv = self.rt.inv
        out = []
        for e in self.added.get("entries") or []:
            c = e.get("component") or {}
            if not c.get("id") or c["id"] not in inv.comps:
                continue
            gid = inv.comp_group[c["id"]]
            out.append({"comp": c["id"], "name": c.get("name") or c["id"], "address": c.get("host") or "",
                        "label": ROLE_LABEL.get(c.get("type"), c.get("type")), "group": inv.groups[gid].name,
                        "group_id": gid, "tab": inv.group_tab[gid], "own": len(inv.groups[gid].components) == 1,
                        "by": e.get("by") or "", "ts": e.get("ts")})
        return out

    # -- what the Admin page shows -------------------------------------------------------------
    def public(self) -> dict:
        st = self.state.data
        ign = set(st.get("ignored") or [])
        items = sorted((dict(v, ignored=k in ign) for k, v in (st.get("items") or {}).items()),
                       key=lambda x: (x["outcome"], tuple(int(p) for p in x["address"].split(".")), x["type"]))
        inv = self.rt.inv
        for x in items:
            x["label"] = ROLE_LABEL.get(x["type"], x["type"])
            x["comp_name"] = inv.node_name(x["comp"]) if x.get("comp") in inv.comps else None
        return {"enabled": True, "running": self.running,
                "progress": dict(self.scanner.progress) if self.running and self.scanner else None,
                "last": st.get("last"), "time": self.rt.settings_state.get("discovery_time", "02:00"),
                "ranges": list(self.rt.settings_state.get("discovery_ranges") or []),
                "items": [x for x in items if x["outcome"] != "known"],
                "known": sum(1 for x in items if x["outcome"] == "known"),
                "moves": list(reversed(st.get("moves") or []))[:20], "others": st.get("others") or [],
                "groups": [{"id": g.id, "name": g.name, "kind": g.kind, "tab": inv.group_tab[g.id]}
                           for g in inv.groups.values()],
                "kinds": KINDS, "types": {k: t.label for k, t in TYPES.items()}, "added": self.added_list(),
                "removed": self.removed_list()}

    def export_csv(self) -> str:
        """The new devices as rows for `import-devices` (then build-inventory), so devices.xlsx catches up."""
        buf = io.StringIO()
        w = csv.DictWriter(buf, ["name", "site", "type", "ip", "serial", "model", "mac", "group", "kind"], lineterminator="\n")
        w.writeheader()
        ign = set(self.state.get("ignored") or [])
        inv = self.rt.inv
        for k, it in sorted((self.state.get("items") or {}).items()):
            if it["outcome"] in ("new", "changed", "added") and k not in ign:
                comp = inv.comps.get(it.get("comp") or "") if it["outcome"] == "added" else None
                group = inv.groups[inv.comp_group[comp.id]] if comp else None
                w.writerow({"name": (comp.name if comp else it.get("name")) or f"{ROLE_LABEL.get(it['type'], it['type'])} {it['address']}",
                            "site": inv.site.id, "type": comp.type if comp else it["type"], "ip": it["address"],
                            "serial": it.get("serial") or "", "model": it.get("model") or "", "mac": it.get("mac") or "",
                            "group": group.name if group else "", "kind": group.kind if group else ""})
        return buf.getvalue()
