"""Each VCU's settings as Mobius has them (1.3.0): its subsystem ID, its DKS, its All-Stop broker and its base E-stop -
and the VCUs that clash (two vehicles' VCUs with one subsystem ID or one DKS, two VCUs under one vehicle name).

Where they are comes from the site's Mobius map, type `vcu_setting` (devices.xlsx's Mobius map sheet: Type vcu_setting,
the Mobius table, the Field and, in Setting, `<the tag holding the setting's name> = <name>[, <name> ...]`) - the
repo carries no Mobius names:

    vcu_setting:
      subsystem_id: {measurement: <table>, field: <field>, key_tag: <tag>, keys: [<setting name>, ...]}
      dks:          ...                 0 = none
      allstop_on:   ...                 0 / false = All-Stop off on that VCU
      allstop_ip:   ...                 its All-Stop broker (localhost / 127.x = none)
      estop_ip:     ...                 its base E-stop (localhost / 127.x = none)

A setting name matches a tag value equal to it or ending in it after a "/" or "." (Mobius puts the VCU's node in
front, so "<node>/<setting>" reads that node's only - a vehicle's other nodes have their own copies). Read every
EVERY_S: the tag's values (the setting names Mobius has, asked again every KEYS_EVERY_S), then the newest point of
each wanted setting per series over the last WINDOW - one VCU = one series' tags but the setting-name tag (its vehicle
name, its id, its hardware). A setting whose name says user / pass / secret / token / credential is never asked for,
whatever the map says: Mobius keeps the All-Stop login in the same table.

Simulator vehicles (drivers/mobius.py `simulated`) are cloned on purpose and never count as clashes.

1.5.0: a subsystem-ID or DKS clash whose VCUs all name one base E-stop carries `same_base` - most likely one vehicle
under two Mobius names (an old name left behind); the text says so. The Warning rule is the same. Which system a
vehicle uses (All-Stop or the base E-stop) is decided from these settings in mobius_vehicles.stop_mode.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
from collections import defaultdict

from .influx import InfluxClient, InfluxError, q_ident, q_str

log = logging.getLogger("sitewatch.drivers")

SETTINGS = ("subsystem_id", "dks", "allstop_on", "allstop_ip", "estop_ip")
TEXT = ("allstop_ip", "estop_ip")
WINDOW = "7d"
RECENT_WINDOW = "1d"        # 1.7.2: once read, later reads look back a day, merged into what is kept ...
RECENT_S = 86400.0          # ... while the last good read is younger than this
KEEP_S = 7 * 86400.0        # a VCU whose newest setting is older goes (what a WINDOW read gives)
EVERY_S = 600.0
KEYS_EVERY_S = 3600.0
TIMEOUT_S = 20.0
NEVER = re.compile(r"pass|user|secret|token|credential|private|api_?key|login", re.IGNORECASE)
LABEL = {"subsystem_id": "Subsystem ID", "dks": "DKS", "vehicle": "Vehicle name"}


def safe(key: str) -> bool:
    """Never a setting that holds a login, whatever the map says."""
    return not NEVER.search(str(key))


def matches(key: str, name: str) -> bool:
    """`name` is the whole key, or its end after a "/" or "." - so "<node>/<setting>" picks one node's setting."""
    return key == name or (key.endswith(name) and key[-len(name) - 1] in "/.")


def address(v) -> str | None:
    """A broker / E-stop address as Mobius has it: an IPv4 or a host name; None for empty, localhost and 127.x."""
    t = str(v or "").strip()
    if not t or t.lower() in ("localhost", "none", "null", "0.0.0.0"):
        return None
    try:
        ip = ipaddress.ip_address(t)
    except ValueError:
        return t[:80] if re.fullmatch(r"[A-Za-z0-9.-]+", t) else None
    return None if ip.is_loopback or ip.is_unspecified or ip.version != 4 else str(ip)


def number(v) -> float | None:
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v or "").strip().lower()
    if t in ("true", "on", "yes", "enabled"):
        return 1.0
    if t in ("false", "off", "no", "disabled"):
        return 0.0
    try:
        return float(t)
    except ValueError:
        return None


def specs_of(type_map: dict | None) -> dict[str, dict]:
    """The map's `vcu_setting` values that can be read: {setting: {measurement, field, key_tag, keys}}."""
    out = {}
    for name in SETTINGS:
        s = (type_map or {}).get(name)
        if not isinstance(s, dict) or not s.get("measurement") or not s.get("key_tag"):
            continue
        keys = [k for k in (s.get("keys") or []) if isinstance(k, str) and k.strip() and safe(k)]
        if keys:
            out[name] = {"measurement": str(s["measurement"]), "field": str(s.get("field") or "Value"),
                         "key_tag": str(s["key_tag"]), "keys": [k.strip() for k in keys]}
    return out


class VcuSettings:
    def __init__(self, type_map: dict | None, asset_tag: str):
        self.specs = specs_of(type_map)
        self.asset_tag = asset_tag
        self.names: dict[tuple[str, str], dict[str, list[str]]] = {}   # (table, key tag) -> {Mobius key: [settings]}
        self.names_at = -1e18
        self.at = -1e18                     # the last read that worked
        self.tried = -1e18
        self.error: str | None = None
        self.vcus: dict[str, dict] = {}     # one per VCU: {vehicle, ident, t, simulated, <settings>}
        self.told: dict[str, str] = {}      # clash key -> its Events text (to say when it clears)
        self.lines: list[str] = []          # Events lines not yet taken (runtime)

    @property
    def enabled(self) -> bool:
        return bool(self.specs)

    def due(self, now: float) -> bool:
        return self.enabled and now - self.tried >= EVERY_S

    # -- reading ---------------------------------------------------------------------------------
    async def _names(self, c: InfluxClient, now: float) -> None:
        if now - self.names_at < KEYS_EVERY_S and self.names:
            return
        out: dict[tuple[str, str], dict[str, list[str]]] = {}
        if getattr(c, "version", "") is None:                         # its version: 3.x gets a time limit
            await c.ping()
        where = f" WHERE time > now() - {WINDOW}" if getattr(c, "v3", False) else ""   # 1.7.2: never over all time
        for table, tag in {(s["measurement"], s["key_tag"]) for s in self.specs.values()}:
            rows = await c.query(f"SHOW TAG VALUES FROM {q_ident(table)} WITH KEY = {q_ident(tag)}{where}",
                                 timeout=TIMEOUT_S)
            have = [str(v[1]) for s in rows for v in (s.get("values") or []) if len(v) > 1 and v[1]]
            found: dict[str, list[str]] = {}
            for name, s in self.specs.items():
                if (s["measurement"], s["key_tag"]) != (table, tag):
                    continue
                for key in have:
                    if safe(key) and any(matches(key, k) for k in s["keys"]):
                        found.setdefault(key, []).append(name)
            out[(table, tag)] = found
        self.names, self.names_at = out, now

    async def read(self, c: InfluxClient, simulated, now: float) -> bool:
        """Reads every VCU's settings (`simulated(name)` says which vehicles are the Mobius simulator's). False when
        Mobius didn't answer - tried again at the next EVERY_S, never a reason to fail the poll."""
        self.tried = now
        recent = now - self.at < RECENT_S                       # 1.7.2: a day's look-back, merged
        window = RECENT_WINDOW if recent else WINDOW
        try:
            await self._names(c, now)
            vcus: dict[str, dict] = ({k: {**v, "_t": dict(v.get("_t") or {})} for k, v in self.vcus.items()}
                                     if recent else {})
            for (table, tag), found in self.names.items():
                if not found:
                    continue
                fields = sorted({self.specs[n]["field"] for names in found.values() for n in names})
                where = " OR ".join(f"{q_ident(tag)} = {q_str(k)}" for k in sorted(found))
                q = (f"SELECT {', '.join(q_ident(f) for f in fields)} FROM {q_ident(table)} WHERE ({where}) "
                     f"AND time > now() - {window} GROUP BY * ORDER BY time DESC LIMIT 1")
                for ser in await c.query(q, timeout=TIMEOUT_S):
                    self._take(ser, tag, found, vcus)
        except InfluxError as e:
            self.error = str(e)[:160]
            log.warning("VCU settings not read from Mobius (%s) - trying again in %.0f min", e, EVERY_S / 60)
            return False
        vcus = {k: v for k, v in vcus.items() if now - v["t"] <= KEEP_S}     # as a 7-day read would give
        for v in vcus.values():
            v["simulated"] = bool(simulated(v["vehicle"]))
        self.vcus, self.at, self.error = vcus, now, None
        self._tell()
        return True

    def _take(self, ser: dict, tag: str, found: dict[str, list[str]], vcus: dict[str, dict]) -> None:
        tags = dict(ser.get("tags") or {})
        key = str(tags.pop(tag, "") or "")
        name = str(tags.get(self.asset_tag) or "")
        if not name or key not in found or not ser.get("values"):
            return
        row = dict(zip(ser.get("columns") or [], ser["values"][0]))
        t = float(row["time"]) if isinstance(row.get("time"), (int, float)) else 0.0
        ident = json.dumps(sorted(tags.items()))
        v = vcus.setdefault(ident, {"vehicle": name, "ident": {k: str(x) for k, x in tags.items() if k != self.asset_tag},
                                    "t": 0.0})
        v["t"] = max(v["t"], t)
        for setting in found[key]:
            raw = row.get(self.specs[setting]["field"])
            val = address(raw) if setting in TEXT else number(raw)
            stamp = v.setdefault("_t", {})
            if setting in TEXT and raw not in (None, "") and val is None:
                val = ""                                     # set, but none (localhost): says "none", not unknown
            if val is None or t < stamp.get(setting, -1.0):
                continue
            v[setting], stamp[setting] = val, t

    # -- what it means ---------------------------------------------------------------------------
    def clashes(self) -> list[dict]:
        """[{kind: subsystem_id | dks | vehicle, value, vehicles: [names], count}] - simulator vehicles left out;
        a subsystem ID or DKS clashes when 2+ vehicle names have it, a name when 2+ VCUs report under it."""
        real = [v for v in self.vcus.values() if not v.get("simulated")]
        out = []
        for kind in ("subsystem_id", "dks"):
            by: dict[float, list[dict]] = defaultdict(list)
            for v in real:
                x = v.get(kind)
                if x is None or (kind == "dks" and x == 0):
                    continue
                by[x].append(v)
            for x, vs in sorted(by.items()):
                names = sorted({v["vehicle"] for v in vs})
                if len(names) > 1:
                    item = {"kind": kind, "value": _num_text(x), "vehicles": names, "count": len(vs)}
                    # 1.5.0: all of them on one base E-stop - most likely one vehicle under two Mobius names
                    bases = {v.get("estop_ip") for v in vs}
                    if len(bases) == 1 and next(iter(bases)):
                        item["same_base"] = next(iter(bases))
                    out.append(item)
        by_name: dict[str, list[dict]] = defaultdict(list)
        for v in real:
            by_name[v["vehicle"]].append(v)
        for name, vs in sorted(by_name.items()):
            if len(vs) > 1:
                ids = ", ".join(_num_text(v["subsystem_id"]) for v in vs if v.get("subsystem_id") is not None)
                out.append({"kind": "vehicle", "value": name, "vehicles": [name], "count": len(vs),
                            "subsystems": ids})
        return out

    @staticmethod
    def text(x: dict) -> str:
        if x["kind"] == "vehicle":
            return (f"{x['count']} VCUs report as {x['value']} in Mobius"
                    + (f" (subsystem IDs {x['subsystems']})" if x.get("subsystems") else ""))
        return (f"{LABEL[x['kind']]} {x['value']} is on {len(x['vehicles'])} vehicles' VCUs: {', '.join(x['vehicles'])}"
                + (f" - {'both' if len(x['vehicles']) == 2 else 'all'} use base E-stop {x['same_base']}: probably one vehicle under two Mobius names"
                   " (the old name can be retired in Mobius)" if x.get("same_base") else ""))

    def _tell(self) -> None:
        now = {f"{x['kind']}:{x['value']}": self.text(x) for x in self.clashes()}
        for k, text in now.items():
            if k not in self.told:
                self.lines.append(text)
        for k in self.told:
            if k not in now:
                kind, _, value = k.partition(":")
                self.lines.append(f"{value}: no longer two VCUs under that name" if kind == "vehicle"
                                  else f"{LABEL.get(kind, kind)} {value} is no longer shared between VCUs")
        self.told = now

    def take_lines(self) -> list[str]:
        out, self.lines = self.lines, []
        return out

    def of_vehicle(self, names) -> list[dict]:
        """The VCUs reporting under these Mobius names (a vehicle's asset name and name), newest first."""
        want = {str(n) for n in names if n}
        return sorted((v for v in self.vcus.values() if v["vehicle"] in want), key=lambda v: -v["t"])

    def notes(self, names) -> dict:
        """For a vehicle's VCU card: {subsystem_id, dks, subsystem_dup, dks_dup, name_dup: (shared?, note)}."""
        mine = self.of_vehicle(names)
        if not mine:
            return {}
        own = {v["vehicle"] for v in mine}
        out = {"subsystem_id": mine[0].get("subsystem_id"), "dks": mine[0].get("dks")}
        cl = self.clashes()
        for kind in ("subsystem_id", "dks"):
            vals = {_num_text(v[kind]) for v in mine if v.get(kind) is not None}
            hit = [x for x in cl if x["kind"] == kind and x["value"] in vals]
            if any(v.get(kind) is not None for v in mine):
                out[f"{kind}_dup"] = (bool(hit), "; ".join(
                    f"{x['value']} is also {', '.join(n for n in x['vehicles'] if n not in own)}" for x in hit))
        name = [x for x in cl if x["kind"] == "vehicle" and x["value"] in own]
        out["name_dup"] = (bool(name), "; ".join(self.text(x) for x in name))
        return out

    def public(self) -> dict:
        """For the Vehicles page: every VCU (vehicle, ids, All-Stop, E-stop), the clashes, when read."""
        rows = [{"vehicle": v["vehicle"], "ident": v["ident"], "t": v["t"], "simulated": v.get("simulated", False),
                 **{k: (_num_text(v[k]) if k in ("subsystem_id", "dks") and v.get(k) is not None else v.get(k))
                    for k in SETTINGS}} for v in sorted(self.vcus.values(), key=lambda v: (v["vehicle"].lower(), -v["t"]))]
        return {"enabled": self.enabled, "at": self.at if self.at > 0 else None, "error": self.error,
                "vcus": rows, "clashes": self.clashes()}

    def counts(self) -> dict:
        """For the problem report - never a name, an id or an address."""
        cl = self.clashes()
        return {"enabled": self.enabled, "vcus": len(self.vcus), "error": bool(self.error),
                **{f"clash_{k}": sum(1 for x in cl if x["kind"] == k) for k in ("subsystem_id", "dks", "vehicle")}}


def _num_text(x) -> str:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return str(x)
    return str(int(f)) if f == int(f) and abs(f) < 1e15 else f"{f:g}"
