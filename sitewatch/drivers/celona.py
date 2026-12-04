"""Celona private LTE, from the Celona Orchestrator's cloud API (1.4.0) - GET only, two paths:

    /v1/api/cfgm/enodebs?customer_id=<id>
        every AP: name, serial, model, status, its radios (state, SAS grant), connected devices (a count only),
        PTP sync, software, when it came up, and where the Orchestrator's map puts it (map_lat / map_long)
    /v1/api/cfgm/pses/<cluster>/nodes?customer_id=<id>
        each node of an Edge cluster the APs name (pse_cluster_id): status, CPU and memory use, software

Both answer {"code", "data": [...], "error", "success"}. Celona has no local API or SNMP: the server needs
https://cso.celona.io (port 443). The key - an API key made in the Orchestrator; a "Restricted observer" user's is
best - only by name from secrets.env (CELONA_API_KEY), sent as X-API-Key.

Never asked: the device endpoints (device lists, telemetry, alerts) - they carry IMSI, ICCID and IMEI. `allowed()`
refuses every other path before a request is made, and connected devices come only from each AP's count.

Codes: Celona's API page shows them without a table. status / op_status 4 = Up and 5 = Down (the AP, each radio and
the Edge node alike - its example is a Down AP with both radios 5, "Pending Edge contact", and an Up Edge node 4);
0 Unknown, 1 New, 2 Pending, 3 Provisioned, 6 Deployed. A PTP sync state with WAIT, FREERUN, HOLDOVER, UNLOCK, LOST,
FAIL or NOT in it is "not synced". To check against a real Orchestrator once there is a key.
"""

from __future__ import annotations

import asyncio
import re
import time

import httpx

from ..config import secret
from ..model import Metric
from .. import httpclient

DEFAULT_URL = "https://cso.celona.io"
DEFAULT_KEY_REF = "CELONA_API_KEY"
FETCH_EVERY_S = 60.0
MAX_CLUSTERS = 8
UP, DOWN = 4, 5
STATES = {0: "Unknown", 1: "New", 2: "Pending", 3: "Provisioned", 4: "Up", 5: "Down", 6: "Deployed"}
NOT_SYNCED = ("WAIT", "FREERUN", "FREE_RUN", "HOLDOVER", "UNLOCK", "LOST", "FAIL", "NOT")
CLUSTER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_PATHS = (re.compile(r"/v1/api/cfgm/enodebs"), re.compile(r"/v1/api/cfgm/pses/[A-Za-z0-9][A-Za-z0-9_.-]{0,63}/nodes"))


class CelonaError(Exception):
    pass


def allowed(path: str) -> bool:
    """The only two paths SiteWatch ever asks the Orchestrator for."""
    return any(p.fullmatch(path) for p in _PATHS)


def _code(v) -> int | None:
    if isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _num(v) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _text(v, n: int = 80) -> str:
    return "" if v is None or isinstance(v, (dict, list)) else str(v).strip()[:n]


def position(a: dict) -> list[float] | None:
    """[lat, lon] from the Orchestrator's map (the AP's own, else its geolocation's); none at 0, 0."""
    geo = a.get("geolocation") if isinstance(a.get("geolocation"), dict) else {}
    for src in (a, geo):
        lat, lon = _num(src.get("map_lat")), _num(src.get("map_long"))
        if lat is not None and lon is not None and (lat, lon) != (0.0, 0.0) and -90 <= lat <= 90 and -180 <= lon <= 180:
            return [round(lat, 7), round(lon, 7)]
    return None


def _ap(a: dict) -> dict:
    """The values of one AP that SiteWatch keeps - nothing about the devices on it but their count."""
    radios = []
    for r in a.get("radios") or []:
        if isinstance(r, dict):
            radios.append({"name": _text(r.get("name"), 40) or f"Radio {len(radios) + 1}", "op": _code(r.get("op_status")),
                           "rf": r.get("rf_state") if isinstance(r.get("rf_state"), bool) else None,
                           "sas": _text(r.get("sas_grant_status"), 40)})
    geo = a.get("geolocation") if isinstance(a.get("geolocation"), dict) else {}
    return {"serial": _text(a.get("serial_number"), 64), "name": _text(a.get("name")), "model": _text(a.get("model"), 60),
            "status": _code(a.get("status")), "connected": a.get("connected") if isinstance(a.get("connected"), bool) else None,
            "why": _text(a.get("down_context_text"), 120) or _text(a.get("statusDescription"), 120),
            "ip": _text(a.get("ip_address"), 45), "software": _text(a.get("sw_version"), 40),
            "ues": _num(a.get("active_devices_count")), "ptp": _text(a.get("ptp_sync_state"), 40),
            "time_source": _text(a.get("time_source_label"), 20), "sas_used": a.get("using_sas") is True,
            "up_since": _num(a.get("uptime_epoch")), "cluster": _text(a.get("pse_cluster_id"), 64),
            "site": _text(a.get("site_name")), "indoor": geo.get("is_indoor") if isinstance(geo.get("is_indoor"), bool) else None,
            "pos": position(a), "radios": radios}


def _node(n: dict, cluster: str) -> dict:
    stats = n.get("stats") if isinstance(n.get("stats"), dict) else {}
    return {"serial": _text(n.get("serial_number"), 64), "name": _text(n.get("name")),
            "model": _text(n.get("node_model"), 60) or _text(n.get("invm_node_type"), 60), "status": _code(n.get("status")),
            "connected": n.get("connected") if isinstance(n.get("connected"), bool) else None,
            "ip": _text(n.get("ip_address"), 45), "software": _text(n.get("sw_version"), 40),
            "cpu": _num(stats.get("cpuutil")), "mem": _num(stats.get("memutil")), "up_since": _num(n.get("uptime_epoch")),
            "cluster": cluster, "master": n.get("is_master") is True}


def ap_state(a: dict) -> int:
    if a.get("status") is not None:
        return a["status"]
    return UP if a.get("connected") is True else DOWN if a.get("connected") is False else 0


def node_state(n: dict) -> int:
    if n.get("connected") is False:                   # the Orchestrator lost it, whatever its last status said
        return DOWN
    if n.get("status") is not None:
        return n["status"]
    return UP if n.get("connected") is True else 0


def radio_up(r: dict) -> bool:
    return not ((r["op"] is not None and r["op"] != UP) or r["rf"] is False)


def not_synced(ptp: str) -> bool:
    return any(w in ptp.upper() for w in NOT_SYNCED)


def radios_text(a: dict) -> str:
    return "; ".join(f"{r['name']}: {STATES.get(r['op'], 'state ' + str(r['op'])) if r['op'] is not None else '?'}"
                     + (", not transmitting" if r["rf"] is False else "") + (f", SAS {r['sas']}" if r["sas"] else "")
                     for r in a.get("radios") or [])


def _uptime(since: float | None, wall: float) -> list[Metric]:
    return [Metric("uptime_s", float(round(wall - since)))] if since and 0 < wall - since < 10 * 365 * 86400 else []


def ap_values(a: dict, wall: float) -> tuple[list[Metric], dict]:
    state = ap_state(a)
    metrics = [Metric("celona_ap_state", float(state), note=a["why"] if state != UP else "")]
    if a.get("ues") is not None:
        metrics.append(Metric("celona_ues", a["ues"]))
    if state == UP:                                    # a Down AP's radios are down with it - said once, by its status
        radios = a.get("radios") or []
        if radios:
            metrics.append(Metric("celona_radios_down", float(sum(1 for r in radios if not radio_up(r)))))
        grants = [r for r in radios if r["sas"]]
        if a.get("sas_used") and grants:
            bad = [r for r in grants if r["sas"].lower() != "authorized"]
            metrics.append(Metric("celona_sas_ok", 0.0 if bad else 1.0,
                                  note=", ".join(f"{r['name']}: {r['sas']}" for r in bad)))
        if a.get("ptp") and (not a.get("time_source") or "PTP" in a["time_source"].upper()):
            metrics.append(Metric("celona_ptp_ok", 0.0 if not_synced(a["ptp"]) else 1.0,
                                  note=a["ptp"] if not_synced(a["ptp"]) else ""))
        metrics += _uptime(a.get("up_since"), wall)
    pos = a.get("pos")
    info = {k: v for k, v in (
        ("celona_serial", a["serial"]), ("model", a["model"]), ("software", a["software"]), ("celona_ip", a["ip"]),
        ("radios", radios_text(a)), ("ptp_sync", a["ptp"]), ("time_source", a["time_source"]),
        ("edge_cluster", a["cluster"]), ("celona_site", a["site"]),
        ("map_position", f"{pos[0]}, {pos[1]} (Celona Orchestrator)" if pos else "not set in the Celona Orchestrator"),
        ("indoor", None if a.get("indoor") is None else "yes" if a["indoor"] else "no")) if v}
    return metrics, info


def edge_values(n: dict, aps: list[dict], wall: float) -> tuple[list[Metric], dict]:
    state = node_state(n)
    metrics = [Metric("celona_edge_state", float(state), note="not connected to the Orchestrator"
                      if n.get("connected") is False else "")]
    mine = [a for a in aps if a["cluster"] == n["cluster"]] if n.get("cluster") else aps
    if mine:
        metrics += [Metric("celona_aps", float(len(mine))),
                    Metric("celona_aps_up", float(sum(1 for a in mine if ap_state(a) == UP)))]
    for key, val in (("celona_cpu_pct", n.get("cpu")), ("celona_mem_pct", n.get("mem"))):
        if val is not None and 0 <= val <= 100:
            metrics.append(Metric(key, round(val, 1)))
    if state == UP:
        metrics += _uptime(n.get("up_since"), wall)
    info = {k: v for k, v in (("celona_serial", n["serial"]), ("model", n["model"]), ("software", n["software"]),
                              ("celona_ip", n["ip"]), ("edge_cluster", n["cluster"]),
                              ("edge_role", "master" if n.get("master") else "")) if v}
    return metrics, info


class CelonaApi:
    """The shared key and the last AP and Edge node lists (one fetch a minute serves every Celona card)."""

    def __init__(self, customer_id: str, key_ref: str = DEFAULT_KEY_REF, url: str = DEFAULT_URL):
        self.customer_id = str(customer_id).strip()
        self.key_ref = key_ref or DEFAULT_KEY_REF
        self.url = (url or DEFAULT_URL).rstrip("/")
        self.aps: list[dict] = []
        self.nodes: list[dict] = []
        self.node_error: str | None = None
        self.fetched = -1e18
        self.at = 0.0                                   # wall time of the last good fetch
        self.error: str | None = None
        self.lock = asyncio.Lock()

    def missing(self) -> list[str]:
        return [] if secret(self.key_ref) else [self.key_ref]

    async def get(self, now: float) -> tuple[list[dict], list[dict]]:
        async with self.lock:
            if now - self.fetched >= FETCH_EVERY_S:
                self.fetched = now
                try:
                    self.aps, self.nodes = await self._fetch()
                    self.error, self.at = None, time.time()
                except CelonaError as e:
                    self.error = str(e)
            if self.error:
                raise CelonaError(self.error)
            return self.aps, self.nodes

    async def _fetch(self) -> tuple[list[dict], list[dict]]:
        key = secret(self.key_ref)
        if not key:
            raise CelonaError(f"no {self.key_ref} in secrets.env")
        headers = {"X-API-Key": key, "Accept": "application/json"}
        async with httpclient.client(timeout=20.0, headers=headers) as c:
            aps = [_ap(a) for a in await self._data(c, "/v1/api/cfgm/enodebs") if isinstance(a, dict)]
            aps = [a for a in aps if a["serial"]]
            nodes, errors = [], []
            for cluster in sorted({a["cluster"] for a in aps if CLUSTER.fullmatch(a["cluster"] or "")})[:MAX_CLUSTERS]:
                try:
                    got = await self._data(c, f"/v1/api/cfgm/pses/{cluster}/nodes")
                except CelonaError as e:              # the APs still count: the Edge card says why
                    errors.append(f"Edge cluster {cluster}: {e}")
                    continue
                nodes += [_node(n, cluster) for n in got if isinstance(n, dict)]
        self.node_error = "; ".join(errors) or None
        return aps, [n for n in nodes if n["serial"] or n["name"]]

    async def _data(self, c: httpx.AsyncClient, path: str) -> list:
        if not allowed(path):                           # never sent
            raise CelonaError(f"{path} is not asked - SiteWatch reads only the AP list and the Edge nodes")
        try:
            r = await c.get(self.url + path, params={"customer_id": self.customer_id})
        except httpx.HTTPError as e:
            raise CelonaError(f"cannot reach the Celona Orchestrator ({type(e).__name__})") from None
        if r.status_code in (401, 403):
            raise CelonaError(f"the Celona Orchestrator refused the key ({r.status_code}) - check {self.key_ref}")
        if r.status_code != 200:
            raise CelonaError(f"the Celona Orchestrator answered {r.status_code}")
        try:
            body = r.json()
        except ValueError:
            raise CelonaError("the Celona Orchestrator did not answer with JSON") from None
        if isinstance(body, list):
            return body
        if not isinstance(body, dict) or body.get("success") is False or not isinstance(body.get("data"), list):
            err = _text(body.get("error"), 120) if isinstance(body, dict) else ""
            raise CelonaError("the Celona Orchestrator answered without a list" + (f" ({err})" if err else ""))
        return body["data"]


_APIS: dict[tuple[str, str, str], CelonaApi] = {}


def api_for(cfg) -> CelonaApi | None:
    if not cfg or not getattr(cfg, "customer_id", None):
        return None
    key = (str(cfg.customer_id).strip(), cfg.key_ref or DEFAULT_KEY_REF, (cfg.url or DEFAULT_URL).rstrip("/"))
    if key not in _APIS:
        _APIS[key] = CelonaApi(*key)
    return _APIS[key]


class CelonaReader:
    """A Celona AP or Edge node: its values from the shared lists, matched by serial, else by its address."""
    via = "celona"
    label = "Celona Orchestrator"

    def __init__(self, comp, api: CelonaApi):
        self.comp, self.api = comp, api
        ex = comp.model_extra or {}
        self.serial = str(getattr(comp, "serial", None) or ex.get("celona_serial") or "").strip().lower()
        self.host = (comp.host or "").split(":")[0]

    def missing(self) -> list[str]:
        return self.api.missing()

    def find(self, items: list[dict]) -> dict | None:
        return next((x for x in items if self.serial and x["serial"].lower() == self.serial), None) or \
            next((x for x in items if self.host and x["ip"] == self.host), None)

    async def read(self, now: float) -> tuple[list[Metric], dict]:
        from .readers import NothingToRead, ReadError
        try:
            aps, nodes = await self.api.get(now)
        except CelonaError as e:                         # never a Warning on the APs: the Celona card says why
            raise NothingToRead(f"Celona Orchestrator not read - {e}") from None
        wall = time.time()
        if self.comp.type == "celona_edge":
            n = self.find(nodes)
            if n is None:
                raise ReadError(self._absent("Edge node") + (f" ({self.api.node_error})" if self.api.node_error else ""))
            return edge_values(n, aps, wall)
        a = self.find(aps)
        if a is None:
            raise ReadError(self._absent("AP"))
        return ap_values(a, wall)

    def _absent(self, what: str) -> str:
        keys = " or ".join(x for x in (f"serial {self.serial.upper()}" if self.serial else "",
                                       f"address {self.host}" if self.host else "") if x)
        return f"the Celona Orchestrator has no {what} with {keys or 'no serial or address given'} - check the Serial column"


class CelonaCloudReader(CelonaReader):
    """The Celona card's Orchestrator: how many APs it lists and how many are Up; a refused key or no answer is a
    failed read here (Warning on this card), never on the APs."""

    async def read(self, now: float) -> tuple[list[Metric], dict]:
        from .readers import ReadError
        try:
            aps, nodes = await self.api.get(now)
        except CelonaError as e:
            raise ReadError(str(e)) from None
        up = sum(1 for a in aps if ap_state(a) == UP)
        unplaced = sorted(a["name"] or a["serial"] for a in aps if not a.get("pos"))
        info = {"edge_nodes": str(len(nodes)),
                "aps_without_map_position": (", ".join(unplaced[:10]) + (f" (+{len(unplaced) - 10} more)"
                                                                         if len(unplaced) > 10 else "")) if unplaced else "none"}
        if self.api.node_error:
            info["edge_error"] = self.api.node_error
        return [Metric("celona_aps", float(len(aps))), Metric("celona_aps_up", float(up))], info
