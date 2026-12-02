"""All-Stop status (1.1.0): which vehicles and base e-stops are connected to the All-Stop broker, and how busy it is.

The All-Stop's EMQX broker is a device of type `allstop` (Admin → Found on the network → Add a device by address,
or a devices.xlsx row). This reader asks its REST API - read-only GETs, with an API key made in the EMQX
dashboard (System → API Key) and typed into secrets.env as ALLSTOP_EMQX_KEY / ALLSTOP_EMQX_SECRET:

    GET /api/v5/clients?page=N&limit=500     who is connected: client id, user name, address, since when
    GET /api/v5/metrics?aggregate=true       messages received / sent so far (-> messages a minute)

A client is a vehicle when its address is one of a vehicle's addresses in the inventory (its radio, its VCU, its
IP from Mobius) or its client id or user name holds the vehicle's name or Mobius asset; base e-stops (groov RIO)
and Ignition are told by their client id; the rest are other clients. The RUN / STOP state is not read (that
needs an MQTT login). The API not answering is Critical on the broker's card (rules: allstop_api_ok); a
vehicle that isn't connected is no alarm - it may be parked.
"""

from __future__ import annotations

import datetime as dt
import re
import time

import httpx

from .. import httpclient
from ..config import secret
from ..model import Metric

DEFAULT_KEY_REF, DEFAULT_SECRET_REF = "ALLSTOP_EMQX_KEY", "ALLSTOP_EMQX_SECRET"
API_PORT = 18083
PAGE, MAX_PAGES = 500, 10
MAX_LISTED = 200
ESTOP = re.compile(r"rio|groov|e-?stop|base", re.IGNORECASE)
IGNITION = re.compile(r"ignition|gateway|scada|allstop|all-stop", re.IGNORECASE)


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _epoch(text) -> float | None:
    if isinstance(text, (int, float)):
        return float(text) / (1000.0 if text > 1e11 else 1.0)
    try:
        return dt.datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class AllStopError(Exception):
    pass


class AllStopReader:
    via = "emqx"
    label = "EMQX API"

    def __init__(self, comp, inv):
        ex = comp.model_extra or {}
        self.comp, self.inv = comp, inv
        self.key_ref = ex.get("api_key_ref") or DEFAULT_KEY_REF
        self.secret_ref = ex.get("api_secret_ref") or DEFAULT_SECRET_REF
        port = int(ex.get("api_port") or API_PORT)
        self.base = f"{ex.get('api_scheme') or 'http'}://{comp.host}:{port}"
        self.prev_msgs: tuple[float, float] | None = None

    def missing(self) -> list[str]:
        return [r for r in (self.key_ref, self.secret_ref) if not secret(r)]

    # -- which vehicle is a client ---------------------------------------------------------------
    def _vehicles(self) -> tuple[dict[str, str], list[tuple[str, str, str]]]:
        by_ip, names = {}, []
        for gid, g in self.inv.groups.items():
            if self.inv.group_tab.get(gid) != "vehicles":
                continue
            for c in g.components:
                if c.host:
                    by_ip.setdefault(str(c.host), gid)
            for n in (g.name, g.mobius_asset, gid):
                if len(_norm(n)) >= 3:
                    names.append((_norm(n), gid, g.name))
        names.sort(key=lambda x: -len(x[0]))                 # the longest name first: "dozer 2" before "dozer"
        return by_ip, names

    def classify(self, clients: list[dict]) -> list[dict]:
        by_ip, names = self._vehicles()
        out = []
        for c in clients:
            cid, user, ip = str(c.get("clientid") or ""), str(c.get("username") or ""), str(c.get("ip_address") or "")
            gid = by_ip.get(ip)
            if gid is None:
                text = _norm(cid) + " " + _norm(user)
                gid = next((g for n, g, _ in names if n in text), None)
            kind = "vehicle" if gid else "estop" if ESTOP.search(cid + " " + user) else \
                "ignition" if IGNITION.search(cid + " " + user) else "other"
            out.append({"client": cid[:80], "user": user[:40], "address": ip, "kind": kind, "vehicle": gid,
                        "vehicle_name": self.inv.groups[gid].name if gid else None,
                        "since": _epoch(c.get("connected_at")),
                        "messages": int(c.get("recv_msg") or 0) + int(c.get("send_msg") or 0)})
        return out

    # -- the API ---------------------------------------------------------------------------------
    async def _get(self, c: httpx.AsyncClient, path: str, **params):
        r = await c.get(self.base + path, params=params)
        if r.status_code == 401:
            raise AllStopError("the EMQX API refused the key (401) - check ALLSTOP_EMQX_KEY / ALLSTOP_EMQX_SECRET")
        if r.status_code >= 400:
            raise AllStopError(f"the EMQX API answered {r.status_code} on {path}")
        return r.json()

    async def fetch(self) -> tuple[list[dict], float | None]:
        auth = (secret(self.key_ref) or "", secret(self.secret_ref) or "")
        clients: list[dict] = []
        async with httpclient.client(timeout=10.0, auth=auth) as c:
            for page in range(1, MAX_PAGES + 1):
                body = await self._get(c, "/api/v5/clients", page=page, limit=PAGE)
                rows = body.get("data") if isinstance(body, dict) else None
                if not isinstance(rows, list):
                    raise AllStopError("the EMQX API's client list was not what EMQX 5 sends")
                clients.extend(x for x in rows if isinstance(x, dict) and x.get("connected", True))
                meta = body.get("meta") or {}
                more = meta.get("hasnext")
                if more is None:
                    more = len(rows) >= PAGE and page * PAGE < int(meta.get("count") or 0)
                if not more:
                    break
            total = None
            try:
                m = await self._get(c, "/api/v5/metrics", aggregate="true")
                m = m[0] if isinstance(m, list) and m else m
                if isinstance(m, dict):
                    total = float(m.get("messages.received", 0)) + float(m.get("messages.sent", 0))
            except (AllStopError, ValueError, TypeError):
                total = None                                 # an older EMQX: the clients' own counts
        if total is None:
            total = float(sum(int(x.get("recv_msg") or 0) + int(x.get("send_msg") or 0) for x in clients))
        return clients, total

    async def read(self, now: float) -> tuple[list[Metric], dict]:
        from .readers import ReadError
        if self.missing():
            raise ReadError(f"not set up - add {' and '.join(self.missing())} (an EMQX API key) to secrets.env")
        try:
            raw, total = await self.fetch()
        except (httpx.HTTPError, AllStopError, ValueError) as e:
            text = str(e) or type(e).__name__
            return [Metric("allstop_api_ok", 0.0)], {"allstop_error": text[:200]}
        clients = self.classify(raw)
        wall = time.time()
        rate = None
        if self.prev_msgs and total >= self.prev_msgs[1] and wall > self.prev_msgs[0]:
            rate = (total - self.prev_msgs[1]) / (wall - self.prev_msgs[0]) * 60.0
        self.prev_msgs = (wall, total)
        vehicles: dict[str, dict] = {}
        for c in clients:
            if c["kind"] == "vehicle" and c["vehicle"] not in vehicles:
                vehicles[c["vehicle"]] = {"name": c["vehicle_name"], "since": c["since"], "client": c["client"]}
        metrics = [Metric("allstop_api_ok", 1.0), Metric("allstop_clients", float(len(clients))),
                   Metric("allstop_vehicles", float(len(vehicles))),
                   Metric("allstop_estops", float(sum(1 for c in clients if c["kind"] == "estop")))]
        if rate is not None:
            metrics.append(Metric("allstop_msgs_per_min", round(rate, 1)))
        order = {"vehicle": 0, "estop": 1, "ignition": 2, "other": 3}
        listed = sorted(clients, key=lambda c: (order[c["kind"]], c["vehicle_name"] or "", c["client"]))[:MAX_LISTED]
        return metrics, {"allstop_vehicles": vehicles, "allstop_clients": listed, "allstop_error": ""}
