"""Fill devices.xlsx from real site data, and turn it into inventory.yaml.

    import_ipam(sheet, rows, site)        IPAM sheet rows (trailers, COW, switches, Cerbo, Tachyon pairs)
    import_rajant(sheet, nodes, site)     BC|Commander snapshot (serial, firmware, MAC, IP, DHCP/static)
    import_csv(sheet, rows, site)         V&V radio-monitor devices.csv (+ optional group/kind columns)
    build_inventory(sheet, site, ...)     -> (inventory dict, report lines)
"""

from __future__ import annotations

import datetime as dt
import re

from ..catalog import TYPES, norm_network
from ..drivers.cellular import kind as cell_kind
from .ipam import IpamRow, device_name, device_type, is_spare, location_group
from .rajant_snapshot import RajantNode
from .sheet import Sheet, _in_nets

TAB_OF_KIND = {"vehicle": "vehicles", "server": "control_room", "client": "control_room"}
TACHYON_MODEL = "TNA-303X"          # from the post-install material inventory
# a site's name, time zone, location, InfluxDB and subnets are on the Sites sheet of devices.xlsx;
# these are only used for a site without a Sites row
DEFAULT_TZ = "America/Denver"
DEFAULT_LAT, DEFAULT_LON = 40.76, -111.89      # Salt Lake City
# ports checked in live mode, by type (the service the device is there for)
TYPE_CHECKS = {"mobius_server": ["tcp:18080"], "influxdb": ["tcp:8086"], "gnss_base": ["tcp:2101"],
               "groov_rio": ["tcp:443"]}           # 1.6.0: groov Manage
# login names per device type - values are typed on the server into secrets.env, never stored here
TYPE_DEFAULTS = {
    "rajant": {"snmp_version": "3", "snmp_user_ref": "RAJANT_SNMP_USER", "snmp_auth_ref": "RAJANT_SNMP_AUTH",
               "snmp_priv_ref": "RAJANT_SNMP_PRIV"},
    "tachyon": {"snmp_version": "2c", "snmp_community_ref": "TACHYON_SNMP_RO"},
    "switch": {"snmp_version": "2c", "snmp_community_ref": "SWITCH_SNMP_RO"},
}
# 1.4.0: vehicle routers - the read-only SNMPv3 user the Router Config Tool (3.28.0) puts on them
_ROUTER_SNMP = {"snmp_version": "3", "snmp_user_ref": "VEHICLE_ROUTER_SNMP_USER",
                "snmp_auth_ref": "VEHICLE_ROUTER_SNMP_AUTH", "snmp_priv_ref": "VEHICLE_ROUTER_SNMP_PRIV"}
TYPE_DEFAULTS.update({t: dict(_ROUTER_SNMP) for t in ("vehicle_router", "mikrotik", "westermo")})
# cell modems: by how the model is read (drivers/cellular.py)
CELL_DEFAULTS = {
    "snmp": {"snmp_version": "2c", "snmp_community_ref": "CELL_SNMP_RO"},
    "alms": {"alms_client_id_ref": "ALMS_CLIENT_ID", "alms_client_secret_ref": "ALMS_CLIENT_SECRET"},
}


def slug(text: str, n: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:n].strip("-") or "x"


def classify(name: str, address: str, infra_subnet: str = "") -> str:
    """The kind of a group named in a snapshot or CSV. infra_subnet: the site's Infrastructure
    subnet (Sites sheet) - an unnamed radio there is a tower."""
    low = (name or "").lower()
    if "trailer" in low:
        return "trailer"
    if "building" in low:
        return "building"
    if "repeater" in low:
        return "repeater"
    if "base" in low:
        return "core"
    if "cow" in low:
        return "cow"
    if "dirt track" in low or "tower" in low:
        return "tower"
    if _in_nets(address, infra_subnet):
        return "tower"
    return "vehicle"


# ---------------------------------------------------------------------------
def import_ipam(sheet: Sheet, rows: list[IpamRow], site: str) -> None:
    for r in rows:
        typ = device_type(r.device, r.location)
        gname, kind = location_group(r.location, r.device)
        sheet.upsert_group(site, gname, kind)
        notes = "; ".join(x for x in (r.notes, f"ch {r.channel}" if r.channel else "",
                                       f"cable {r.cable}" if r.cable else "") if x)
        sheet.upsert_device({
            "Site": site, "Group": gname, "Type": typ, "Name": device_name(r.device, typ),
            "Model": TACHYON_MODEL if typ == "tachyon" else "", "IP": r.ip, "Link": r.ssid,
            "Role": {"M": "master", "S": "slave"}.get(r.ms.strip().upper(), ""),
            "Install RSSI": r.rssi if r.rssi is not None else "", "Switch port": r.port,
            "Monitor": "no" if is_spare(r) else "yes", "Notes": notes,
        }, owned=("IP", "Link", "Role", "Install RSSI", "Switch port"))


def import_rajant(sheet: Sheet, nodes: list[RajantNode], site: str) -> None:
    for n in nodes:
        nsite = sheet.site_of(n.address) or site                 # Sites sheet: Subnets
        row = {"Site": nsite, "Type": "rajant", "Serial": n.serial, "Model": n.model, "Firmware": n.firmware,
               "MAC": n.mac, "IP": n.address, "Address": "dhcp" if n.ip_mode == "DHCP" else "static"}
        existing = sheet.find_device(nsite, serial=n.serial, ip=n.address)
        owned = ("IP", "Firmware", "MAC", "Serial", "Address", "Model")
        if existing:
            sheet.upsert_device({**row, "Group": existing["Group"], "Name": existing["Name"]}, owned=owned)
            _place(sheet, nsite, existing["Group"], n)
            continue
        kind = classify(n.name, n.address, _infra(sheet, nsite))
        gname = n.name.strip() or n.serial
        sheet.upsert_group(nsite, gname, kind, **({"Access": "rajant"} if kind == "vehicle" else {}))
        sheet.upsert_device({**row, "Group": gname, "Name": f"Rajant {n.platform or 'BreadCrumb'}"}, owned=owned)
        _place(sheet, nsite, gname, n)


def _place(sheet: Sheet, site: str, group: str, n: RajantNode) -> None:
    """A location's map position from its radio's GPS - only when the sheet has none (a typed one wins).
    Vehicles get none: they move."""
    g = sheet.group(site, group)
    if g is None or g["Kind"].strip().lower() == "vehicle" or g["Lat"] or g["Lon"]:
        return
    if n.lat is None or n.lon is None or (abs(n.lat) < 1e-6 and abs(n.lon) < 1e-6):
        return
    g["Lat"], g["Lon"] = f"{n.lat:.6f}", f"{n.lon:.6f}"
    sheet.log.append(f"~ group {site}/{group}: position from {n.serial}")


def import_csv(sheet: Sheet, rows: list[dict], site: str) -> None:
    for r in rows:
        name = r.get("name", "")
        rsite = (r.get("site") or site).strip()
        if rsite.lower() in ("durability", "durability mesh"):
            rsite = site
        typ = (r.get("type") or "").strip().lower()
        typ = typ if typ in TYPES else device_type(typ or name)
        gname = r.get("group") or name
        kind = r.get("kind") or classify(gname, r.get("ip", ""), _infra(sheet, rsite))
        sheet.upsert_group(rsite, gname, kind, **{"Mobius asset": r.get("mobius_asset", "")})
        sheet.upsert_device({
            "Site": rsite, "Group": gname, "Type": typ, "Name": r.get("device") or name, "Model": r.get("model", ""),
            "Serial": r.get("serial", ""), "MAC": r.get("mac", ""), "IP": r.get("ip", ""),
            "Firmware": r.get("firmware", ""), "Address": r.get("address", ""),
        }, owned=("IP", "Firmware"))


# ---------------------------------------------------------------------------
def build_inventory(sheet: Sheet, site: str, name: str | None = None, timezone: str | None = None,
                    lat: float | None = None, lon: float | None = None,
                    backhaul: str = "redundant") -> tuple[dict, list[str]]:
    """backhaul: 'redundant' - trailers are reached over the Tachyon links AND the Rajant mesh (Mendon);
    'tachyon' - the 60 GHz links are the only path, so trailers chain off each other."""
    if backhaul not in ("redundant", "tachyon"):
        raise ValueError("backhaul must be redundant or tachyon")
    report: list[str] = []
    meta = sheet.site(site) or {}
    if not meta:
        report.append(f"! no Sites row for '{site}' in the sheet - the name, time zone and location are defaults; add one")
    lat = lat if lat is not None else _num(meta.get("Lat"), DEFAULT_LAT, "Lat", report)
    lon = lon if lon is not None else _num(meta.get("Lon"), DEFAULT_LON, "Lon", report)
    influx = (meta.get("Mobius InfluxDB URL") or "").strip()
    mobius = {"influx_url": influx} if influx else {}
    if influx and (meta.get("Mobius database") or "").strip():
        mobius["database"] = meta["Mobius database"].strip()
    if influx and (meta.get("Mobius vehicle tag") or "").strip():
        mobius["asset_tag"] = meta["Mobius vehicle tag"].strip()
    mobius_map = _mobius_map(sheet, site, report) if influx else {}
    if mobius_map:
        mobius["map"] = mobius_map
    netmaker = (meta.get("Netmaker URL") or "").strip().rstrip("/")
    celona = (meta.get("Celona customer ID") or "").strip()       # 1.4.0
    if celona and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", celona):
        report.append(f"! Sites sheet: Celona customer ID '{celona}' is not an ID - left out")
        celona = ""
    subnets = [n.strip() for n in (meta.get("Subnets") or "").replace(";", ",").split(",") if n.strip()]
    if netmaker and not re.match(r"^https?://[^\s/]+", netmaker):
        report.append(f"! Sites sheet: Netmaker URL '{netmaker}' does not start with https:// - left out")
        netmaker = ""
    groups = [g for g in sheet.groups if g["Site"].strip().lower() == site.lower()]
    devices = [d for d in sheet.devices if d["Site"].strip().lower() == site.lower()]
    known = {g["Group"].strip().lower() for g in groups}
    for d in devices:
        if d["Group"].strip().lower() not in known:
            report.append(f"! device {d['Name']} ({d['IP']}): group '{d['Group']}' is not on the Groups sheet - skipped")
    used_ids: set[str] = set()

    def unique(base: str) -> str:
        i, cand = 2, base
        while cand in used_ids:
            cand, i = f"{base}-{i}"[:62], i + 1
        used_ids.add(cand)
        return cand

    tabs: dict[str, list] = {"vehicles": [], "control_room": [], "infrastructure": []}
    comp_rows: list[tuple[dict, dict, dict]] = []          # (group entry, component entry, sheet row)
    skipped = 0
    for g in groups:
        kind = g["Kind"].strip().lower() or "tower"
        gid = unique(slug(g["Group"]))
        entry: dict = {"id": gid, "name": g["Group"].strip(), "kind": kind, "components": []}
        if kind == "vehicle":
            entry["access"] = norm_network(g["Access"]) or (g["Access"] or "rajant").strip().lower()   # 1.3.0: + starlink, cell
            if g["Mobius asset"]:
                entry["mobius_asset"] = g["Mobius asset"]
        if g["Expected online"]:
            entry["expected_online"] = g["Expected online"]
        if g["Lat"] or g["Lon"]:
            where = _position(g["Lat"], g["Lon"])
            if where:
                entry["lat"], entry["lon"] = where
            else:
                report.append(f"! {g['Group']}: Lat/Lon '{g['Lat']}' / '{g['Lon']}' is not a position - not on the map")
        if kind != "vehicle":
            entry.update(_coverage(g, report))
        for d in devices:
            if d["Group"].strip().lower() != g["Group"].strip().lower():
                continue
            if d["Monitor"].strip().lower() == "no":
                skipped += 1
                continue
            typ = d["Type"].strip().lower()
            if typ not in TYPES:
                report.append(f"! {g['Group']} / {d['Name']}: unknown type '{d['Type']}' - skipped")
                continue
            c: dict = {"id": unique(f"{gid}-{slug(d['Name'], 20)}"[:62]), "type": typ, "name": d["Name"]}
            for col, key in (("IP", "host"), ("API address", "target"), ("Model", "model"), ("Serial", "serial"),
                             ("MAC", "mac"), ("Link", "link"), ("Role", "role"), ("Switch port", "port"),
                             ("Notes", "notes"), ("Firmware", "firmware")):
                if d[col]:
                    c[key] = d[col]
            if typ == "cell_modem":
                how = cell_kind(d["Model"])
                c.update(CELL_DEFAULTS["alms" if how == "alms" else "snmp"])
                if not how:
                    report.append(f"! {g['Group']} / {d['Name']}: cell modem model '{d['Model']}' not recognised - "
                                  "ping only (Model: RV55, XR80, MikroTik or OpenWrt)")
                elif how == "alms" and not d["Serial"]:
                    report.append(f"! {g['Group']} / {d['Name']}: an XR modem is found in ALMS by its Serial - add it")
            if typ == "starlink" and not d["API address"]:
                report.append(f"! {g['Group']} / {d['Name']}: Starlink needs its API address (router address:NAT port)")
            if (d["Address"] or "static").lower() == "dhcp":
                c["address"] = "dhcp"
            if typ in TYPE_CHECKS and d["IP"]:
                c["checks"] = list(TYPE_CHECKS[typ])
            if d["Modbus unit"]:
                if d["Modbus unit"].strip().isdigit():
                    c["mppt_unit"] = int(d["Modbus unit"])
                else:
                    report.append(f"! {g['Group']} / {d['Name']}: Modbus unit '{d['Modbus unit']}' is not a number")
            if d["Install RSSI"]:
                try:
                    c["install_rssi"] = float(d["Install RSSI"])
                except ValueError:
                    report.append(f"! {g['Group']} / {d['Name']}: Install RSSI '{d['Install RSSI']}' is not a number")
            entry["components"].append(c)
            comp_rows.append((entry, c, d))
        if kind == "vehicle" and g["Mobius asset"]:
            for typ, nm in (("vcu", "VCU"), ("gnss", "GNSS")) + ((("vai", "VAI"),) if g["Has VAI"].lower() == "yes" else ()):
                entry["components"].append({"id": unique(f"{gid}-{typ}"), "type": typ, "name": nm})
        if g["Netmaker host"]:
            if not netmaker:
                report.append(f"! {g['Group']}: Netmaker host '{g['Netmaker host']}' but no Netmaker URL on the Sites sheet")
            entry["components"].append({"id": unique(f"{gid}-wg"), "type": "wireguard", "name": "WireGuard",
                                        "netmaker_host": g["Netmaker host"].strip()})
        if not entry["components"]:
            report.append(f"- {g['Group']}: no monitored devices yet - left out")
            continue
        tabs[TAB_OF_KIND.get(kind, "infrastructure")].append(entry)

    _wire_backhaul(tabs["infrastructure"], comp_rows, report, backhaul)
    if netmaker:                                   # the gateway itself: its API, on a cloud server
        host, _, port = netmaker.split("://", 1)[1].split("/", 1)[0].partition(":")
        port = port or ("443" if netmaker.startswith("https") else "80")
        tabs["infrastructure"].append({"id": unique("netmaker-gateway"), "name": "Netmaker gateway", "kind": "core",
                                       "components": [{"id": unique("netmaker-api"), "type": "netmaker",
                                                       "name": "Netmaker API", "host": host,
                                                       "checks": [f"tcp:{port}"]}]})
    if celona:                                     # 1.4.0: the Orchestrator; its APs and Edge nodes come by themselves
        tabs["control_room"].append({"id": unique("celona"), "name": "Celona", "kind": "server",
                                     "components": [{"id": unique("celona-orchestrator"), "type": "celona_cloud",
                                                     "name": "Celona Orchestrator", "host": "cso.celona.io",
                                                     "checks": ["tcp:443"]}]})
    data = {
        "site": {"id": slug(site), "name": name or meta.get("Name") or site.title(),
                 "timezone": timezone or meta.get("Time zone") or DEFAULT_TZ, "lat": lat, "lon": lon},
        "defaults": {"backhaul": backhaul, "types": TYPE_DEFAULTS},
        **({"mobius": mobius} if mobius else {}),
        **({"netmaker": {"url": netmaker, "token_ref": "NETMAKER_TOKEN"}} if netmaker else {}),
        **({"celona": {"customer_id": celona, "key_ref": "CELONA_API_KEY"}} if celona else {}),
        **({"discovery": {"ranges": subnets}} if subnets else {}),
        "control_room": tabs["control_room"], "infrastructure": tabs["infrastructure"], "vehicles": tabs["vehicles"],
    }
    n_comp = sum(len(g["components"]) for t in tabs.values() for g in t)
    report.insert(0, f"{len(tabs['infrastructure'])} locations, {len(tabs['vehicles'])} vehicles, "
                     f"{len(tabs['control_room'])} control-room stations, {n_comp} components "
                     f"({skipped} spare/turned-off devices not monitored)")
    return data, report


def _position(lat: str, lon: str) -> tuple[float, float] | None:
    try:
        la, lo = float(lat), float(lon)
    except ValueError:
        return None
    return (round(la, 6), round(lo, 6)) if -90 <= la <= 90 and -180 <= lo <= 180 else None


def _coverage(g: dict, report: list[str]) -> dict:
    """Coverage m / Antenna bearing / Beam width (0.10.0): the map's planned coverage of a tower.
    A bad value is a report line and is left out; a bearing needs a width and the other way round."""
    out: dict = {}
    checks = (("Coverage m", "coverage_m", 1, 100_000), ("Antenna bearing", "bearing", 0, 360), ("Beam width", "beamwidth", 1, 360))
    for col, key, lo, hi in checks:
        text = str(g.get(col) or "").strip()
        if not text:
            continue
        try:
            v = float(text)
        except ValueError:
            v = None
        if v is None or not lo <= v <= hi:
            report.append(f"! {g['Group']}: {col} '{text}' is not {lo}-{hi:g} - left out")
            continue
        out[key] = round(v, 1)
    if "coverage_m" not in out:
        if "bearing" in out or "beamwidth" in out:
            report.append(f"! {g['Group']}: Antenna bearing / Beam width without Coverage m - left out")
        return {}
    if ("bearing" in out) != ("beamwidth" in out):
        report.append(f"! {g['Group']}: a sector needs both Antenna bearing and Beam width - drawn as an omni")
        out.pop("bearing", None)
        out.pop("beamwidth", None)
    return out


def _infra(sheet: Sheet, site: str) -> str:
    return (sheet.site(site) or {}).get("Infrastructure subnet", "")


def _mobius_map(sheet: Sheet, site: str, report: list[str]) -> dict:
    """The Mobius map sheet's rows for this site -> inventory `mobius.map` ({type: {value: {measurement, ...}}})."""
    from ..drivers.mobius_map import parse_values
    from .sheet import MOBIUS_TYPES, MOBIUS_VALUES
    out: dict[str, dict] = {}
    for r in sheet.map_rows(site):
        typ, value, table = r["Type"].strip().lower(), r["Value"].strip(), r["Mobius table"].strip()
        if not (typ or value or table):
            continue
        if typ not in MOBIUS_TYPES or value not in MOBIUS_VALUES or not table:
            report.append(f"! Mobius map: row '{typ or '-'} / {value or '-'} / {table or '-'}' left out - the Type must be "
                          f"one of {', '.join(MOBIUS_TYPES)}, the Value a dashboard value name, and the table given")
            continue
        spec = {"measurement": table}
        if r["Field"].strip() and r["Field"].strip() != "Value":
            spec["field"] = r["Field"].strip()
        if typ == "vcu_setting":                    # 1.3.0: Setting = "<tag> = <name>[, <name>]"
            tag, eq, names = (r.get("Setting") or "").partition("=")
            keys = [k.strip() for k in names.split(",") if k.strip()]
            if not eq or not tag.strip() or not keys:
                report.append(f"! Mobius map: row 'vcu_setting / {value}' left out - Setting must be "
                              "'<the tag holding the setting's name> = <setting name>[, <name>]'")
                continue
            spec.update(key_tag=tag.strip(), keys=keys)
        values = parse_values(r["Text values"])
        if values:
            spec["values"] = values
        out.setdefault(typ, {})[value] = spec
    if out:
        report.append(f"  Mobius map: {sum(len(v) for v in out.values())} values for {', '.join(sorted(out))}")
    return out


def _num(text, default: float, what: str, report: list[str]) -> float:
    if text in (None, ""):
        return default
    try:
        return float(text)
    except ValueError:
        report.append(f"! Sites sheet: {what} '{text}' is not a number - using {default}")
        return default


def _wire_backhaul(locations: list[dict], comp_rows, report: list[str], mode: str = "redundant") -> None:
    """How a trailer / the COW is reached.

    redundant (Mendon): management runs over the Tachyon links AND the Rajant mesh, so no
      trailer depends on another. Everything on a trailer hangs off its switch (it powers the
      radios over PoE); the switch itself has no upstream - either backhaul reaches it.
    tachyon: the 60 GHz links are the only path. The trailer's slave Tachyon is its uplink and
      hangs off the master at the far end; switch -> uplink; everything else -> switch."""
    by_link: dict[str, list[dict]] = {}
    for _g, c, _d in comp_rows:
        if c.get("link"):
            by_link.setdefault(c["link"], []).append(c)
    for loc in locations:
        comps = loc["components"]
        uplink = next((c for c in comps if c["type"] == "tachyon" and c.get("role") == "slave"), None)
        switch = next((c for c in comps if c["type"] == "switch"), None)
        if mode == "redundant":
            if uplink:
                uplink["uplink"] = True
            if switch:
                for c in comps:
                    if c is not switch and "depends_on" not in c:
                        c["depends_on"] = switch["id"]
            continue
        if uplink:
            uplink["uplink"] = True
            partner = next((x for x in by_link.get(uplink.get("link", ""), []) if x is not uplink), None)
            if partner:
                uplink["depends_on"] = partner["id"]
            else:
                report.append(f"- {loc['name']}: uplink link {uplink.get('link')} has no far end in the sheet")
        if switch and uplink:
            switch["depends_on"] = uplink["id"]
        hub = switch or uplink
        if hub:
            for c in comps:
                if c is not hub and c is not uplink and "depends_on" not in c:
                    c["depends_on"] = hub["id"]


def inventory_yaml(data: dict, source: str) -> str:
    import yaml
    head = (f"# SiteWatch inventory - generated {dt.datetime.now():%Y-%m-%d %H:%M} from {source}\n"
            "# Edit the spreadsheet and run build-inventory again rather than editing this file.\n"
            "# No passwords here: *_ref names are looked up in the server's secrets.env.\n\n")
    return head + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)
