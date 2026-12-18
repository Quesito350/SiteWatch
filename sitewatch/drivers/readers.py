"""Device readers: the part of a live poll that asks the device itself for its values.

    rajant, tachyon, switch   SNMP (v3 for Rajant, v2c community for Tachyon and the switches)
    vehicle_router, mikrotik, westermo   SNMPv3 (1.4.0; the Router Config Tool 3.28.0's read-only user)
    cell_modem                by model (cellular.py): SNMP for Sierra ALEOS / MikroTik / OpenWrt,
                              ALMS (alms.py) for the Sierra XR80 / XR90
    starlink                  the dish's status API through the router's NAT (starlink.py)
    netmaker                  the gateway's node counts (netmaker.py)
    victron_cerbo             Modbus TCP (Victron register list); 1.4.0: its solar chargers found by themselves
    influxdb                  the newest write time in the Mobius InfluxDB (influx_write_age_s)
    mobius_server             its communicating vehicles and connected clients, from the Mobius InfluxDB

Logins are named on the component (`*_ref`, from the inventory's per-type defaults) and read from
secrets.env on every read, so adding them later needs no restart. A reader whose secrets are
missing is "not set up": it is skipped, the device is still pinged.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import time
from urllib.parse import urlsplit

from ..config import secret
from ..mobius_clients import MobiusClients
from ..model import Metric
from . import cellular, snmp_profiles, victron
from .influx import InfluxClient, InfluxError, find_database, forget_database, q_ident
from .mobius_map import as_number, map_tables, mobius_map
from .modbus import ModbusClient, ModbusError
from .snmp import SnmpClient, SnmpError

log = logging.getLogger("sitewatch.drivers")

SNMP_TYPES = ("rajant", "tachyon", "switch", "vehicle_router", "mikrotik", "westermo")
ROUTER_TYPES = ("vehicle_router", "mikrotik", "westermo")
NO_SNMP_YET = ("SNMP not answering - configured before Router Config Tool 3.28.0? (it needs SNMP on, the SiteWatch "
               "SNMPv3 user and UDP 161 allowed from this server)")
READ_EVERY_S = 30.0
SWEEP_AGAIN_S = 3600.0          # 1.4.0: a Cerbo with no solar charger found is asked again every hour
SWEEP_RETRY_S = 120.0           # 1.4.1: a sweep Modbus broke off: again after 2 min, doubling up to the hour
AGE_LONG_EVERY_S = 600.0
LINK_RSSI: dict[str, dict[str, tuple[float, float]]] = {}    # Tachyon link -> {comp id: (time, rssi)}
REFUSED = ("no access", "authorization error", "no such name")     # snmp.ERROR_STATUS texts: the agent said no


class ReadError(Exception):
    quiet = False          # 1.2.0: True = nothing to read there - a note on the device, never read_ok 0


class NothingToRead(ReadError):
    """1.2.0: e.g. another Mobius server whose own InfluxDB doesn't answer - its status comes from its ports."""
    quiet = True


def _host(c) -> str:
    return (c.host or "").split(":")[0].strip()


def _site_comp(inv, ctype: str) -> str | None:
    """The site's own component of this type: the one at the Mobius InfluxDB's address, else the inventory's first
    (devices.xlsx's own come before the ones added from the scan or by address)."""
    url = inv.data.mobius.influx_url
    want = (urlsplit(url).hostname or "") if url else ""
    cs = [c for c in inv.comps.values() if c.type == ctype]
    return next((c.id for c in cs if want and _host(c) == want), cs[0].id if cs else None)


def reads_site_db(comp, inv) -> bool:
    """1.2.0: does this component read the site's Mobius InfluxDB (the inventory's mobius influx_url)? Yes for the
    site's own Mobius server / InfluxDB (_site_comp) and one with no address; another one reads its own, on port
    8086 - before, every one read the site's, so each Mobius server card showed the site's assets and clients."""
    if not inv.data.mobius.influx_url or not _host(comp):
        return True
    return comp.id == _site_comp(inv, comp.type)


def site_mobius_server(inv) -> str | None:
    """The site's own Mobius server component (its assets and clients are the site's), or None."""
    return _site_comp(inv, "mobius_server")


class SnmpReader:
    via = "snmp"

    def __init__(self, comp, profile: str | None = None):
        self.comp = comp
        self.profile = profile or comp.type                  # a cell modem: its kind (cellular.KINDS)
        ex = dict(comp.model_extra or {})
        if not any(k.startswith("snmp_") for k in ex):       # a hand-written inventory: the standard names
            from ..importers.build import CELL_DEFAULTS, TYPE_DEFAULTS
            ex.update(TYPE_DEFAULTS.get(comp.type) or (CELL_DEFAULTS["snmp"] if comp.type == "cell_modem" else {}))
        self.version = str(ex.get("snmp_version") or "2c")
        self.port = int(ex.get("snmp_port") or 161)
        self.refs = {k: ex[k] for k in ("snmp_community_ref", "snmp_user_ref", "snmp_auth_ref", "snmp_priv_ref")
                     if isinstance(ex.get(k), str) and ex[k]}
        self.state: dict = {}
        self._client: SnmpClient | None = None
        self._key = None

    @property
    def label(self) -> str:
        kind = cellular.KINDS.get(self.profile)
        return f"SNMP v{self.version}" + (f" ({kind})" if kind else "")

    def needed(self) -> list[str]:
        want = ("snmp_user_ref", "snmp_auth_ref", "snmp_priv_ref") if self.version == "3" else ("snmp_community_ref",)
        return [self.refs.get(k, f"({k} not set in the inventory)") for k in want]

    def missing(self) -> list[str]:
        return [n for n in self.needed() if n.startswith("(") or not secret(n)]

    def _client_for(self) -> SnmpClient:
        values = tuple(secret(self.refs[k]) if k in self.refs else None
                       for k in ("snmp_community_ref", "snmp_user_ref", "snmp_auth_ref", "snmp_priv_ref"))
        key = (self.comp.host, self.version, values)
        if self._client is None or key != self._key:          # logins changed: start again
            if self._client:
                self._client.close()
            community, user, auth, priv = values
            self._client = SnmpClient(self.comp.host.split(":")[0], self.port, version=self.version, community=community,
                                      user=user, auth_password=auth, priv_password=priv)
            self._key = key
        return self._client

    async def read(self, now: float) -> tuple[list[Metric], dict]:
        try:
            metrics, info = await snmp_profiles.read(self._client_for(), self.profile, self.state, now)
        except SnmpError as e:
            if self._client:                                   # a fresh discovery next time
                self._client.close()
                self._client = None
            if self.comp.type in ROUTER_TYPES and "no SNMP answer" in str(e):
                raise NothingToRead(NO_SNMP_YET) from None     # 1.4.0: routers not set up yet stay quiet
            raise ReadError(f"{e}{self.hint(str(e))}") from None
        if self.comp.type == "tachyon" and self.comp.link:
            metrics.extend(self._remote(metrics, now))
        return metrics, info

    def hint(self, msg: str) -> str:
        """What to change, after a failed read's message (0.9.8). Names the secrets.env entry, never its value.
        v2c: a wrong community gets no answer at all, and a device with SNMPv2 off (v3 only) may refuse instead."""
        no_answer = "no SNMP answer" in msg
        if self.version == "3":
            return " - check the SNMP login and that UDP 161 is allowed from this server" if no_answer else ""
        refused = any(w in msg for w in REFUSED)
        if not (no_answer or refused):
            return ""
        ref = self.refs.get("snmp_community_ref") or "its community entry"
        if refused:
            text = (f" - the device refused the read: SNMPv2 is off on it (v3 only?) or its community is not "
                    f"the value of {ref} in secrets.env")
        else:
            text = (f" - SNMP or SNMPv2 is off on it, its community is not the value of {ref} (a wrong community "
                    f"gets no answer), or UDP 161 is blocked from this server")
        if self.comp.type == "tachyon":
            text += (". On the Tachyon's SNMP settings: SNMPv2 on (v3 can stay on - the dashboard reads Tachyons "
                     "with v2), Community = that value.")
        return text

    def _remote(self, metrics: list[Metric], now: float) -> list[Metric]:
        """The other end of the 60 GHz link hears us at this level (both ends are read)."""
        ends = LINK_RSSI.setdefault(self.comp.link, {})
        mine = next((m.value for m in metrics if m.name == "tachyon_rssi_dbm"), None)
        if mine is not None:
            ends[self.comp.id] = (now, mine)
        other = [v for cid, (t, v) in ends.items() if cid != self.comp.id and now - t < 120]
        return [Metric("tachyon_remote_rssi_dbm", other[0])] if other else []


def _wait_text(s: float) -> str:
    return "an hour" if s >= 3600 else f"{round(s / 60)} minutes"


class ModbusReader:
    via = "modbus"
    label = "Modbus TCP"

    def __init__(self, comp):
        self.comp = comp
        ex = comp.model_extra or {}
        self.port = int(ex.get("modbus_port") or 502)
        mu = ex.get("mppt_unit")
        self.mppt_unit = int(mu) if str(mu or "").strip().isdigit() else None
        self.chargers: list[int] | None = None      # 1.4.0: found by the sweep (None = not looked yet)
        self.swept_at = -1e18
        self.wait_s = SWEEP_AGAIN_S                 # 1.4.1: until the next sweep (shorter after a broken-off one)
        self.retry_s = SWEEP_RETRY_S
        self.sweep_note: str | None = None
        self._sweep: asyncio.Task | None = None

    def missing(self) -> list[str]:
        return []

    @property
    def host(self) -> str:
        return self.comp.host.split(":")[0]

    def _look(self, now: float) -> None:
        """1.4.0: no unit in devices.xlsx - look for the solar chargers on their own connection, beside the reads
        (a whole sweep takes seconds; the reads go on meanwhile). Again every hour while none is found.
        1.4.1: only after a read worked - a Cerbo with Modbus TCP off is not swept, so its chargers are looked for
        as soon as Modbus is switched on (in 1.4.0 the sweep had failed on the refusal and waited an hour); a sweep
        Modbus broke off is tried again after 2 minutes, doubling up to the hour."""
        if self.mppt_unit or self.chargers or (self._sweep and not self._sweep.done()):
            return
        if now - self.swept_at < self.wait_s:
            return
        self.swept_at = now
        self._sweep = asyncio.get_running_loop().create_task(self._find())

    async def _find(self) -> None:
        try:
            async with ModbusClient(self.host, self.port) as m:
                self.chargers = await victron.find_chargers(m)
            self.sweep_note, self.wait_s, self.retry_s = None, SWEEP_AGAIN_S, SWEEP_RETRY_S
        except ModbusError as e:
            self.wait_s, self.retry_s = self.retry_s, min(self.retry_s * 2, SWEEP_AGAIN_S)
            self.sweep_note = f"Not looked for yet ({e}) - tried again in {_wait_text(self.wait_s)}"
        except Exception:  # noqa: BLE001 - never stops the Cerbo's own reads
            log.exception("solar charger sweep failed on %s", self.comp.id)
            self.wait_s = SWEEP_AGAIN_S
            self.sweep_note = "Not looked for yet (an error) - tried again in an hour"

    def charger_text(self) -> str:
        if self.mppt_unit:
            return f"Modbus unit {self.mppt_unit} (devices.xlsx)"
        if self.chargers:
            return f"Modbus unit{'s' if len(self.chargers) > 1 else ''} {', '.join(map(str, self.chargers))} (found by itself)"
        if self._sweep and not self._sweep.done():
            return "Looking for it on Modbus..."
        if self.sweep_note:
            return self.sweep_note
        return "None answered on Modbus - asked again every hour" if self.chargers == [] else "Not looked for yet"

    async def read(self, now: float) -> tuple[list[Metric], dict]:
        units = [self.mppt_unit] if self.mppt_unit else list(self.chargers or [])
        try:
            async with ModbusClient(self.host, self.port) as m:
                metrics, info = await victron.read(m, units)
        except ModbusError as e:
            raise ReadError(str(e)) from None
        self._look(now)                              # 1.4.1: after a read that worked
        info["solar_charger"] = self.charger_text()
        return metrics, info


class _MobiusDb:
    """A reader of the Mobius InfluxDB (the login, if it has one, from secrets.env). Every query has a time limit."""
    via = "influx"
    label = "Mobius data"

    def __init__(self, comp, inv):
        self.comp, self.inv = comp, inv
        self.cfg = inv.data.mobius
        self.map = mobius_map(inv)
        self.tables = map_tables(self.map)
        self.tag = self.cfg.asset_tag or "asset"
        self.site = reads_site_db(comp, inv)          # 1.2.0: the site's InfluxDB, or its own on port 8086

    def missing(self) -> list[str]:
        ex = self.cfg.model_extra or {}
        return [ex[k] for k in ("user_ref", "password_ref") if isinstance(ex.get(k), str) and not secret(ex[k])]

    def own_url(self) -> str:
        return f"http://{self.comp.host.split(':')[0]}:8086"

    def client(self) -> InfluxClient:
        ex = self.cfg.model_extra or {}
        if self.site and self.cfg.influx_url:
            url, db = self.cfg.influx_url, self.cfg.database
        else:                                          # its own InfluxDB: find its database (find_database)
            url, db = self.own_url(), (self.cfg.database if self.site else None)
        return InfluxClient(url, db, secret(ex.get("user_ref") or ""), secret(ex.get("password_ref") or ""))

    async def pick(self, c: InfluxClient) -> None:
        """The database: the configured one, else the one holding the map's tables (find_database)."""
        await find_database(c, self.tables)

    def failed(self, c: InfluxClient | None, e: InfluxError) -> ReadError:
        forget_database(c.url if c else self.cfg.influx_url)
        return ReadError(str(e))


class InfluxAgeReader(_MobiusDb):
    """How old the newest Mobius write is: the map's influxdb / influx_write_age_s table (else the first
    mapped value) in the last hour; when the last hour has none, the last 7 days - asked at most every
    AGE_LONG_EVERY_S. Never over all time."""

    def __init__(self, comp, inv):
        super().__init__(comp, inv)
        self.spec = (self.map.get("influxdb") or {}).get("influx_write_age_s") or \
            next((s for values in self.map.values() for s in values.values()), None)
        self.newest: float | None = None
        self.long_asked = -1e18

    async def read(self, now: float) -> tuple[list[Metric], dict]:
        if not self.spec:
            return [], {}
        sel = f"SELECT {q_ident(self.spec['field'])} FROM {q_ident(self.spec['measurement'])}"
        c = None
        try:
            async with self.client() as c:
                await self.pick(c)
                t = await _newest(c, sel, "1h")
                if t is None and self.newest is None and now - self.long_asked >= AGE_LONG_EVERY_S:
                    self.long_asked = now
                    t = await _newest(c, sel, "7d")
        except InfluxError as e:
            raise self.failed(c, e) from None
        if t is not None:
            self.newest = max(self.newest or 0.0, t)
        if self.newest is None:
            raise ReadError("no Mobius data in the last 7 days")
        return [Metric("influx_write_age_s", max(0.0, time.time() - self.newest))], {}


async def _newest(c: InfluxClient, select: str, window: str) -> float | None:
    rows = await c.query(f"{select} WHERE time > now() - {window} ORDER BY time DESC LIMIT 1")
    t = rows[0]["values"][0][0] if rows and rows[0].get("values") else None
    return float(t) if isinstance(t, (int, float)) else None


class MobiusServerReader(_MobiusDb):
    """The Mobius server's counts from its InfluxDB (the map's mobius_server values):
    mobius_assets   vehicles whose newest link value of the last day is true
    mobius_clients  how many different values the clients table's field had in the last 5 minutes
    0.9.6: each of those PCs' newest values of the map's mobius_client values in the same table go to
    `clients` (mobius_clients.py) - the Control Room's list of Mobius clients."""

    def __init__(self, comp, inv):
        super().__init__(comp, inv)
        self.clients = MobiusClients()
        self.conn_seeded = False

    async def read(self, now: float) -> tuple[list[Metric], dict]:
        ours = self.map.get("mobius_server") or {}
        out = []
        c = None
        try:
            async with self.client() as c:
                await self.pick(c)
                spec = ours.get("mobius_assets")
                if spec:
                    tag, f = spec.get("asset_tag") or self.tag, spec["field"]
                    rows = await c.query(f"SELECT {q_ident(f)} FROM {q_ident(spec['measurement'])} WHERE time > now() - 24h "
                                         f"GROUP BY {q_ident(tag)} ORDER BY time DESC LIMIT 1")
                    live = sum(1 for s in rows if s.get("values")
                               and (as_number(spec, dict(zip(s.get("columns") or [], s["values"][0])).get(f)) or 0) >= 0.5)
                    out.append(Metric("mobius_assets", float(live)))
                spec = ours.get("mobius_clients")
                if spec:
                    out.append(Metric("mobius_clients", float(await self._clients(c, spec))))
                if self.site and ours.get("client_address"):
                    await self._connections(c, ours["client_address"], ours.get("client_state"))
        except InfluxError as e:
            if not self.site:          # 1.2.0: another Mobius server - its card's status comes from its ports
                self.failed(c, e)
                why = "no InfluxDB answers there" if "cannot reach" in str(e) else str(e)[:120]
                raise NothingToRead(f"Assets and clients not read from {self.own_url().split('//')[1]} - {why}") from None
            raise self.failed(c, e) from None
        return out, {}

    async def _connections(self, c: InfluxClient, addr: dict, state: dict | None) -> None:
        """The client connections (0.9.7): each address's newest connect / disconnect - a day back on the first
        ask, then the last 5 minutes. Fields only: the user of a connection (a tag) is never asked for."""
        fields = [addr["field"]] + ([state["field"]] if state and state["measurement"] == addr["measurement"]
                                    and state["field"] != addr["field"] else [])
        window = "5m" if self.conn_seeded else "24h"
        rows = await c.query(f"SELECT {', '.join(q_ident(f) for f in fields)} FROM {q_ident(addr['measurement'])} "
                             f"WHERE time > now() - {window} ORDER BY time DESC LIMIT 2000")
        for ser in rows:
            cols = ser.get("columns") or []
            for v in ser.get("values") or []:
                row = dict(zip(cols, v))
                t = row.get("time")
                ip = address_of(row.get(addr["field"]))
                if not ip or not isinstance(t, (int, float)):
                    continue
                on = as_number(state, row.get(state["field"])) if len(fields) > 1 else 1.0
                self.clients.connection(ip, (on or 0.0) >= 0.5, float(t))
        self.conn_seeded = True
        self.clients.forget_old()

    async def _clients(self, c: InfluxClient, spec: dict) -> int:
        name_f = spec["field"]
        vals = {ours: s for ours, s in (self.map.get("mobius_client") or {}).items()
                if s["measurement"] == spec["measurement"]}
        fields = [name_f] + sorted({s.get("field") or "Value" for s in vals.values()} - {name_f})
        rows = await c.query(f"SELECT {', '.join(q_ident(f) for f in fields)} FROM {q_ident(spec['measurement'])} "
                             "WHERE time > now() - 5m")
        newest: dict[str, tuple[float, dict]] = {}
        for ser in rows:
            cols = ser.get("columns") or []
            for v in ser.get("values") or []:
                row = dict(zip(cols, v))
                name, t = row.get(name_f), row.get("time")
                if name in (None, "") or not isinstance(t, (int, float)):
                    continue
                if t >= newest.get(str(name), (-1.0, {}))[0]:
                    newest[str(name)] = (float(t), row)
        self.clients.columns = list(vals)
        for name, (t, row) in newest.items():
            got = {ours: as_number(s, row.get(s.get("field") or "Value")) for ours, s in vals.items()}
            self.clients.seen(name, t, {k: x for k, x in got.items() if x is not None})
        self.clients.forget_old()
        return len(newest)


_IPV4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")


def address_of(text) -> str | None:
    """The IPv4 address in a Mobius connection text (e.g. "address: ::ffff:10.0.0.9 port: 51234"), or None."""
    for m in _IPV4.finditer(str(text or "")):
        try:
            return str(ipaddress.ip_address(m.group(1)))
        except ValueError:
            continue
    return None


def cell_kind(comp) -> str | None:
    return cellular.kind(comp.model, (comp.model_extra or {}).get("reader"))


def reader_for(comp, inv):
    if comp.type == "cell_modem" and cell_kind(comp) == "alms":     # from Sierra's cloud: no address needed
        from .alms import AlmsReader
        return AlmsReader(comp)
    if comp.type == "starlink" and (comp.target or comp.host):
        from .starlink import StarlinkReader
        return StarlinkReader(comp)
    if comp.type in ("celona_ap", "celona_edge", "celona_cloud") and inv.data.celona.customer_id:   # 1.4.0
        from .celona import CelonaCloudReader, CelonaReader, api_for
        api = api_for(inv.data.celona)
        return (CelonaCloudReader if comp.type == "celona_cloud" else CelonaReader)(comp, api)
    if not comp.host:
        return None
    if comp.type == "allstop":                         # 1.1.0: the All-Stop broker's EMQX API
        from .allstop import AllStopReader
        return AllStopReader(comp, inv)
    if comp.type == "groov_rio":                       # 1.6.0: the All-Stop's base E-stop box
        from .groov import GroovReader
        return GroovReader(comp)
    if comp.type in SNMP_TYPES:
        return SnmpReader(comp)
    if comp.type == "cell_modem":
        kind = cell_kind(comp)
        return SnmpReader(comp, kind) if kind else None
    if comp.type == "netmaker":
        from .netmaker import NetmakerReader, api_for
        api = api_for(inv.data.netmaker)
        return NetmakerReader(comp, inv, api) if api else None
    if comp.type == "victron_cerbo":
        return ModbusReader(comp)
    if comp.type == "influxdb" and mobius_map(inv):
        return InfluxAgeReader(comp, inv)
    if comp.type == "mobius_server" and (mobius_map(inv).get("mobius_server")) and inv.data.mobius.influx_url:
        return MobiusServerReader(comp, inv)
    return None
