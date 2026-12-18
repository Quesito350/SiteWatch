"""Vehicles straight from Mobius (0.9.7).

Every vehicle Mobius has heard from in the last KEEP_S becomes a vehicle of the dashboard by itself - its
own card, map pin and VCU / GNSS values - with what Mobius says it is (the map's `vehicle` values: IP, MAC,
make, model, type) and its IP pinged ("Vehicle IP", type host). Not the Mobius simulator's vehicles
(drivers/mobius.py `simulated`), and not one devices.xlsx already has:

    by name     its Mobius name is a vehicle's Mobius asset or name (as the Mobius reader matches them)
    by IP       its IP is the address of a device of a vehicle (a Mobius name that is a different name in
                devices.xlsx, whose radio has that address): that vehicle gets the Mobius asset name

A vehicle of the inventory matched either way also gets VCU / GNSS when it has none, and its Mobius IP
pinged when that is none of its devices' addresses. devices.xlsx always wins: once it has a vehicle, the
one added from Mobius is dropped (one Events line), as with the scan's copies (found.py).

1.3.0 - each vehicle's base E-stop and All-Stop broker, from its VCU's settings in Mobius (drivers/vcu_settings.py):
the group gets `estop_base` (the address) and `allstop` (the broker's address, or "off" when the VCU has All-Stop off),
for the bubble beside the VCU. The base E-stop is pinged as the vehicle's "E-Stop base" device (optional - never makes
it Offline) unless a device on SiteWatch has that address already; an All-Stop broker no device has gets a card of its
own in the Control Room (type allstop, one Events line). A device of the site's own at that address always wins.

1.5.0 - only the system the VCU uses (`stop_mode`): All-Stop on with a broker = the group gets `allstop` (the broker);
All-Stop off - or not in Mobius - with a base E-stop = `estop_base` and the "E-Stop base" device to ping; an address
the VCU doesn't use is left out. One card per broker server: a card made here whose client list is the same server's
as another All-Stop card's (`same_brokers`, drivers/allstop.py `same_server`) folds into that card - its address is
kept in `brokers` (address -> the main card's address) and becomes that card's `also_at` (found.apply_also_at), with
the vehicles that use it. Main = a card added by hand (devices.xlsx, Add a device by address), else the address more
VCUs use. A second address that answers twice as a different server gets its card back.

1.6.0 - a groov RIO (the All-Stop's base E-stop box) connected to an All-Stop broker gets a card of its own in that
broker card's group, at its address from the client list (`find_rios`): a client of kind estop whose id or user names
a RIO or groov - unless a device on SiteWatch has that address. Kept in `rios` until it hasn't been seen on a broker
for KEEP_S; Admin can Remove / Put back the card like any other.

What Mobius said last is kept in <data>/state/mobius_vehicles.json, so the vehicles are there at once after
a restart; one unheard of for KEEP_S is dropped there. The entries are worked out again at every load
(found.load_site_inventory) - in added.json's shape, merged by found.merge_added.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from .catalog import VEHICLE_ROUTER_TYPES
from .drivers.mobius import simulated
from .state import StateFile

KEEP_S = 7 * 86400
SAVE_EVERY_S = 600.0
INFO = ("ip", "mac", "make", "model", "type", "comms")
SAFETY = ("allstop_on", "allstop_ip", "estop_ip")      # 1.3.0: from the VCU's settings (fleet.settings)
RIO = re.compile(r"rio|groov", re.IGNORECASE)          # 1.6.0: a base e-stop client that is a groov RIO


def norm(name) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")[:40].strip("-") or "x"


def stop_mode(on, broker, estop) -> str | None:
    """1.5.0: the system the VCU uses. All-Stop on: "allstop" when it has a broker; All-Stop off: "estop" when it has a
    base E-stop; not in Mobius: "estop" with a base E-stop, else "allstop" with a broker. None = neither."""
    if on is not None and on != 0:
        return "allstop" if broker else None
    if on == 0:
        return "estop" if estop else None
    return "estop" if estop else "allstop" if broker else None


def _host(c) -> str:
    return str(c.get("host") if isinstance(c, dict) else c.host).split(":")[0]


class MobiusVehicles:
    def __init__(self, data_dir=None, clock=time.time):
        self.clock = clock
        self.file = StateFile(Path(data_dir) / "state" / "mobius_vehicles.json",
                              {"vehicles": {}, "told": {}, "brokers": {}, "rios": {}}) if data_dir else None
        st = self.file.data if self.file else {}
        self.data: dict[str, dict] = {str(k): dict(v) for k, v in (st.get("vehicles") or {}).items() if isinstance(v, dict)}
        self.told: dict[str, str] = dict(st.get("told") or {})       # name -> what Events last said about it
        self.groups: dict[str, str] = {}                             # Mobius name -> group id (the last load)
        self.auto: set[str] = set()                                  # names that are vehicles of their own
        self.saved_at = 0.0
        # 1.5.0: a broker address that is another All-Stop card's server -> {"main": that card's address, "since"}
        self.brokers: dict[str, dict] = {str(k): dict(v) for k, v in (st.get("brokers") or {}).items()
                                         if isinstance(v, dict) and v.get("main")}
        self.broker_cards: dict[str, str] = {}                       # the last load: card id -> address (made here)
        self.broker_users: dict[str, list[str]] = {}                 # broker address -> the vehicles that use it
        self.also_at: dict[str, list[dict]] = {}                     # main card's address -> [{host, vehicles}]
        # 1.6.0: groov RIOs seen on a broker: address -> {group, group_name, tab, kind, name, first, last}
        self.rios: dict[str, dict] = {str(k): dict(v) for k, v in (st.get("rios") or {}).items()
                                      if isinstance(v, dict) and v.get("group")}
        self.rios_saved = 0.0

    # -- what Mobius said ----------------------------------------------------------------------
    def update(self, fleet, now: float | None = None) -> bool:
        """Takes in the Mobius reader's vehicles (positions, link, identity). True when the inventory needs
        building again: a vehicle to add, or a new IP."""
        now = self.clock() if now is None else now
        changed = False
        settings = getattr(fleet, "settings", None)
        read = settings is not None and settings.enabled and settings.at > 0      # kept from the file until read
        names = set(fleet.positions.data) | set(fleet.identity)
        for name in names:
            pos = fleet.positions.data.get(name) or {}
            info = fleet.identity.get(name) or {}
            last = max([pos.get(k) or 0.0 for k in ("heard", "t", "link_t")] + [info.get("t") or 0.0])
            if now - last > KEEP_S:
                continue
            e = self.data.setdefault(name, {"first": now})
            old_ip = e.get("ip")
            e["last"] = max(e.get("last", 0.0), last)
            for k in INFO:
                if info.get(k):
                    e[k] = info[k]
            e["simulated"] = simulated(name, info)
            if self._wanted(name, e) and (name not in self.groups or e.get("ip") != old_ip):
                changed = True
            if read and self._safety(e, settings.of_vehicle([name])) and self._wanted(name, e):
                changed = True
        self.data = {n: e for n, e in self.data.items() if now - e.get("last", 0.0) <= KEEP_S}
        if changed or now - self.saved_at >= SAVE_EVERY_S:
            self.save()
            self.saved_at = now
        return changed

    @staticmethod
    def _safety(e: dict, vcus: list[dict]) -> bool:
        """The newest VCU's All-Stop and base E-stop settings into `e`; True when one changed."""
        changed = False
        for k in SAFETY:
            val = next((v[k] for v in vcus if v.get(k) is not None), None)
            if e.get(k) != val:
                changed = True
                if val is None:
                    e.pop(k, None)
                else:
                    e[k] = val
        return changed

    def _wanted(self, name: str, e: dict) -> bool:
        return not e.get("simulated")

    def save(self) -> None:
        if self.file:
            self.file.update(vehicles=self.data, told=self.told, brokers=self.brokers, rios=self.rios)

    # -- into the inventory ---------------------------------------------------------------------
    def entries(self, raw: dict, now: float | None = None) -> tuple[list[dict], list[str]]:
        """(entries in added.json's shape for found.merge_added, Events lines) for this site inventory."""
        now = self.clock() if now is None else now
        vehicles = raw.get("vehicles") or []
        by_name: dict[str, dict] = {}
        by_ip: dict[str, dict] = {}
        ids = {g.get("id") for key in ("vehicles", "control_room", "infrastructure") for g in raw.get(key) or []}
        every = [c for key in ("vehicles", "control_room", "infrastructure")
                 for g in raw.get(key) or [] for c in g.get("components") or g.get("devices") or [] if c.get("host")]
        all_hosts = {_host(c) for c in every}
        allstop_hosts = {_host(c) for c in every if c.get("type") == "allstop"}
        brokers: dict[str, list[str]] = {}                       # 1.3.0: All-Stop address -> the vehicles using it
        for g in vehicles:
            for n in (g.get("mobius_asset"), g.get("name")):
                if n:
                    by_name.setdefault(norm(n), g)
            for c in g.get("components") or g.get("devices") or []:
                if c.get("host"):
                    by_ip.setdefault(str(c["host"]).split(":")[0], g)
        out: list[dict] = []
        lines: list[str] = []
        groups: dict[str, str] = {}
        auto: set[str] = set()
        for name, e in sorted(self.data.items()):
            if now - e.get("last", 0.0) > KEEP_S or not self._wanted(name, e):
                continue
            ip = e.get("ip")
            what = " · ".join(x for x in (e.get("type"), e.get("model"), ip) if x)
            g = by_name.get(norm(name))
            how = "name"
            if g is None and ip and ip in by_ip:
                g, how = by_ip[ip], "ip"
            if g is not None:                                    # devices.xlsx has it
                gid = g["id"]
                groups[name] = gid
                types = {c.get("type") for c in g.get("components") or g.get("devices") or []}
                hosts = {str(c.get("host")).split(":")[0] for c in g.get("components") or g.get("devices") or [] if c.get("host")}
                group = {"id": gid, "name": g.get("name") or gid, "kind": "vehicle"}
                if how == "ip" and not g.get("mobius_asset"):
                    group["mobius_asset"] = name
                out += self._safety_entries(group, e, all_hosts, brokers)    # 1.3.0
                for typ, nm in (("vcu", "VCU"), ("gnss", "GNSS")):
                    if typ not in types:
                        out.append(self._entry(group, f"{gid}-{typ}", typ, nm))
                if ip and ip not in hosts and not ip.startswith("127."):     # 1.4.0: its router, unless it has one
                    router = not types & set(VEHICLE_ROUTER_TYPES)
                    out.append(self._entry(group, f"{gid}-mobius-ip", "vehicle_router" if router else "host",
                                           "Router" if router else "Vehicle IP", host=ip, optional=True))
                if any(group.get(k) for k in ("mobius_asset", "allstop", "estop_base")):   # even with nothing to add
                    out.append({"key": f"mobius:{name}:link", "tab": "vehicles", "group": group, "component": None})
                said = f"linked:{gid}"
                if self.told.get(name) != said:
                    if self.told.get(name) == "auto":
                        lines.append(f"{name}: devices.xlsx has it now ({g.get('name')}) - the vehicle added from Mobius "
                                     "is removed")
                    elif how == "ip":
                        lines.append(f"{g.get('name')} is {name} in Mobius (the same IP, {ip})")
                    self.told[name] = said
                continue
            gid = f"mobius-{slug(name)}"
            n = 2
            while gid in ids:
                gid, n = f"mobius-{slug(name)}-{n}", n + 1
            ids.add(gid)
            groups[name] = gid
            auto.add(name)
            group = {"id": gid, "name": name, "kind": "vehicle", "mobius_asset": name}
            if e.get("model"):
                group["model"] = e["model"]
            safety = self._safety_entries(group, e, all_hosts, brokers)   # 1.3.0: sets the group's fields first
            out.append(self._entry(group, f"{gid}-vcu", "vcu", "VCU"))
            out.append(self._entry(group, f"{gid}-gnss", "gnss", "GNSS"))
            if ip and not ip.startswith("127."):
                out.append(self._entry(group, f"{gid}-ip", "vehicle_router", "Router", host=ip, mac=e.get("mac"),
                                       optional=True))                  # 1.4.0: the vehicle's IP is its router
            out += safety
            if self.told.get(name) != "auto":
                lines.append(f"Added from Mobius: {name}" + (f" ({what})" if what else ""))
                self.told[name] = "auto"
        # 1.5.0: a broker address that is another card's server (a card of the site's, or one made here just below)
        main_of = {a: (self.brokers.get(a) or {}).get("main") for a in brokers}
        made_here = {a for a in brokers if a not in all_hosts and not main_of[a]}
        folded = {a: m for a, m in main_of.items()
                  if m and m != a and a not in all_hosts and (m in allstop_hosts or m in made_here)}
        several = len(set(brokers) - set(folded)) > 1
        cards: dict[str, str] = {}
        also: dict[str, list[dict]] = {}
        for addr, users in sorted(brokers.items()):              # 1.3.0: a card for a broker nobody has added
            if addr in all_hosts:
                continue
            if addr in folded:                                   # 1.5.0: shown on that card as its second address
                also.setdefault(folded[addr], []).append({"host": addr, "vehicles": sorted(set(users))})
                continue
            n = len(users)
            bid = f"allstop-{slug(addr)}"
            if bid in ids:
                continue
            ids.add(bid)
            cards[f"{bid}-broker"] = addr
            out.append({"key": f"mobius:{bid}", "tab": "control",
                        "group": {"id": bid, "name": f"All-Stop {addr}" if several else "All-Stop", "kind": "server"},
                        "component": {"id": f"{bid}-broker", "type": "allstop", "name": "All-Stop broker", "host": addr}})
            said = f"allstop:{addr}"
            if self.told.get(said) != "added":
                lines.append(f"Added from the VCUs' settings in Mobius: the All-Stop broker at {addr} "
                             + ("(1 vehicle uses it)" if n == 1 else f"({n} vehicles use it)"))
                self.told[said] = "added"
        for addr, r in sorted(self.rios.items()):                # 1.6.0: a groov RIO seen on a broker
            if addr in all_hosts or r.get("group") not in ids:
                continue
            all_hosts.add(addr)
            out.append({"key": f"mobius:rio-{slug(addr)}", "tab": r.get("tab") or "control",
                        "group": {"id": r["group"], "name": r.get("group_name") or r["group"], "kind": r.get("kind") or "server"},
                        "component": {"id": f"rio-{slug(addr)}", "type": "groov_rio",
                                      "name": r.get("name") or "groov RIO", "host": addr}})
        self.broker_cards, self.also_at = cards, also
        self.broker_users = {a: sorted(set(u)) for a, u in brokers.items()}
        self.groups, self.auto = groups, auto
        self.save()
        return out, lines

    def _safety_entries(self, group: dict, e: dict, hosts: set, brokers: dict) -> list:
        """1.3.0: the vehicle's All-Stop / base E-stop as group fields, and its E-Stop base device to ping - unless
        a device on SiteWatch (or another vehicle's E-Stop base) has that address already. 1.5.0: only the one the VCU
        uses (`stop_mode`) - an All-Stop vehicle gets no E-Stop base, an E-Stop vehicle no broker."""
        out = []
        broker, est = e.get("allstop_ip"), e.get("estop_ip")
        mode = stop_mode(e.get("allstop_on"), broker, est)
        if mode == "allstop":
            group["allstop"] = broker
            brokers.setdefault(broker, []).append(str(group.get("name") or group["id"]))
        elif mode == "estop":
            group["estop_base"] = est
            if est not in hosts:
                hosts.add(est)                                   # one device per address: the next vehicle reuses it
                out.append(self._entry(group, f"{group['id']}-estop", "estop", "E-Stop base", host=est, optional=True))
        return out

    # -- 1.5.0: one card per All-Stop server --------------------------------------------------------
    def same_brokers(self, inv, info_of, now: float | None = None) -> list[str]:
        """A card made here (from the VCUs' settings) that reads the same server as another All-Stop card folds into
        it: its address is kept as that card's second address. A second address that answered twice in a row as a
        different server gets its own card again. Events lines - any line means: build the inventory again."""
        from .drivers.allstop import same_server
        now = self.clock() if now is None else now
        lines: list[str] = []
        cards = [c for c in inv.comps.values() if c.type == "allstop" and c.host]
        info = {c.id: info_of(c.id) or {} for c in cards}
        for c in cards:                                          # split off: a different server after all
            for a in info[c.id].get("allstop_also") or []:
                host = str(a.get("host") or "")
                if (a.get("different") or 0) >= 2 and (self.brokers.get(host) or {}).get("main") == _host(c):
                    self.brokers.pop(host, None)
                    lines.append(f"All-Stop: {host} answers as a different broker from {_host(c)} - "
                                 "a card of its own again")
        rank = lambda c: (c.id in self.broker_cards, -len(self.broker_users.get(_host(c), [])), _host(c))  # noqa: E731
        for a in cards:
            if a.id not in self.broker_cards or _host(a) in self.brokers:
                continue
            mine = info[a.id].get("allstop_ids")
            twins = [c for c in cards if c.id != a.id and same_server(mine, info[c.id].get("allstop_ids"))]
            if not twins:
                continue
            main = min([a, *twins], key=rank)
            if main.id == a.id:                                  # the main one: the other folds into it
                continue
            self.brokers[_host(a)] = {"main": _host(main), "since": now}
            lines.append(f"All-Stop: {_host(a)} is the same broker as {_host(main)} (its WireGuard address) - "
                         "shown on one card")
        if lines:
            self.save()
        return lines

    # -- 1.6.0: groov RIOs from the brokers' client lists -----------------------------------------
    def find_rios(self, inv, info_of, now: float | None = None) -> list[str]:
        """A groov RIO connected to an All-Stop broker gets a card in that broker card's group (entries() adds it);
        one not seen on any broker for KEEP_S is dropped. Events lines - any line means: build the inventory again."""
        now = self.clock() if now is None else now
        lines: list[str] = []
        taken = {_host(c) for c in inv.comps.values() if c.host}
        seen: set[str] = set()
        for b in inv.comps.values():
            if b.type != "allstop":
                continue
            gid = inv.comp_group.get(b.id, "")
            g = inv.groups.get(gid)
            for x in (info_of(b.id) or {}).get("allstop_clients") or []:
                if not isinstance(x, dict) or x.get("kind") != "estop":
                    continue
                addr = str(x.get("address") or "").strip()
                if not addr or addr in seen or not RIO.search(f"{x.get('client') or ''} {x.get('user') or ''}"):
                    continue
                seen.add(addr)
                where = {"group": gid, "group_name": g.name if g else gid, "tab": inv.group_tab.get(gid) or "control",
                         "kind": (g.kind if g else None) or "server"}
                e = self.rios.get(addr)
                if e is None:
                    if addr in taken:                            # a device on SiteWatch has that address already
                        continue
                    name = str(x.get("client") or "").strip()[:40] or "groov RIO"
                    self.rios[addr] = {**where, "name": name, "first": now, "last": now}
                    lines.append(f"groov RIO {name} ({addr}) is connected to {where['group_name']} - a card of its own")
                    continue
                e["last"] = now
                if e.get("group") != gid:
                    e.update(where)
                    lines.append(f"groov RIO {e.get('name') or addr} ({addr}) is connected to {where['group_name']} now")
        for addr in [a for a, e in self.rios.items() if now - float(e.get("last") or 0.0) > KEEP_S]:
            e = self.rios.pop(addr)
            lines.append(f"groov RIO {e.get('name') or addr} ({addr}): not on an All-Stop broker for 7 days - "
                         "its card is removed")
        if lines or (seen and now - self.rios_saved >= SAVE_EVERY_S):
            self.save()
            self.rios_saved = now
        return lines

    @staticmethod
    def _entry(group: dict, cid: str, typ: str, name: str, host: str | None = None, mac: str | None = None,
               optional: bool = False) -> dict:
        comp = {"id": cid, "type": typ, "name": name}
        if host:
            comp["host"] = host
        if optional:                                 # its ping never makes a running vehicle Offline
            comp["optional"] = True
        if mac and re.fullmatch(r"[0-9A-Fa-f]{1,2}([-:][0-9A-Fa-f]{1,2}){5}", mac):
            comp["mac"] = ":".join(x.zfill(2) for x in re.split(r"[-:]", mac.lower()))
        return {"key": f"mobius:{cid}", "tab": "vehicles", "group": dict(group), "component": comp}

    # -- what the pages show --------------------------------------------------------------------
    def public(self, now: float | None = None) -> dict:
        """{"groups": {group id: identity}, "others": [identity of the ones with no vehicle - the simulator's]}.
        identity = {name, ip, mac, make, model, type, comms, last, simulated, auto, allstop_on, allstop_ip, estop_ip}."""
        now = self.clock() if now is None else now
        groups, others = {}, []
        for name, e in sorted(self.data.items()):
            x = {"name": name, **{k: e.get(k) for k in INFO + SAFETY}, "last": e.get("last"),
                 "simulated": bool(e.get("simulated")), "auto": name in self.auto}
            gid = self.groups.get(name)
            if gid:
                groups[gid] = x
            else:
                others.append(x)
        return {"groups": groups, "others": others}

    def counts(self) -> dict:
        """For the problem report - never a name or an address."""
        return {"known": len(self.data), "added": len(self.auto), "linked": len(self.groups) - len(self.auto),
                "simulated": sum(1 for e in self.data.values() if e.get("simulated"))}
