"""All-Stop status (1.1.0): which vehicles and base e-stops are connected to the All-Stop broker, and how busy it is.

The All-Stop's EMQX broker is a device of type `allstop` (Admin → Found on the network → Add a device by address,
or a devices.xlsx row). This reader asks its REST API - read-only GETs, with an API key made in the EMQX
dashboard (System → API Key) and typed into secrets.env as ALLSTOP_EMQX_KEY / ALLSTOP_EMQX_SECRET:

    GET /api/v5/clients?page=N&limit=500     who is connected: client id, user name, address, since when
    GET /api/v5/metrics?aggregate=true       messages received / sent so far (-> messages a minute)

A client is a vehicle when its address is one of a vehicle's addresses in the inventory (its radio, its VCU, its
IP from Mobius) or its client id or user name holds the vehicle's name or Mobius asset; base e-stops (groov RIO)
and Ignition are told by their client id; the rest are other clients. The API not answering is Critical on the
broker's card (rules: allstop_api_ok); a vehicle that isn't connected is no alarm - it may be parked.

1.3.0 - its licenses, read even before the EMQX key is in secrets.env:
    GET http://<host>:8088/data/status/trial     Ignition's trial state, no login (the deploy kit's own monitoring
                                                  call - the gateway password never goes to a dashboard):
                                                  NoneInDemo = licensed (a traditional key has no end date), else
                                                  the trial's time left, or expired (no RUN until it is reset)
    GET /api/v5/license                          EMQX's license (with the key): its end date; none = open-source EMQX
Emergency Activation's 7-day end date can't be seen without a gateway login - the page says so.

1.5.0 - one card per broker server. Each read keeps a fingerprint of the client list (`allstop_ids`: a short hash of
each client's id + its exact connect time, never the ids themselves). Two All-Stop cards whose fingerprints share a
client read the same server (two brokers would need one client connecting to both in the same millisecond): a card
made from the VCUs' settings folds into the other one (mobius_vehicles.py `same_brokers`), whose `also_at` then lists
that second address (the WireGuard one) with the vehicles that use it. Every ALSO_EVERY_S this reader reads the
client list at each second address too: "same server", "not answering since", or a different server (twice in a row:
the runtime gives it its own card again). The pipeline skips the connect / drop Events of a card that reads the same
server as another one (pipeline.py `_allstop_main`).

1.6.0 - the RUN / STOP state. With a read-only MQTT login (ALLSTOP_MQTT_USER / ALLSTOP_MQTT_PASSWORD, or the card's
mqtt_user_ref / mqtt_password_ref; port 1883 or mqtt_port) the reader keeps one subscription to `asi/stop_cmd`
(drivers/mqtt.py - it can't publish), started with the card's first read and closed when the card goes
(Scheduler.prune -> close()). Ignition sends {"senderId", "command": run | stop | fail, "timeStamp" (ms)}: RUN once a
second while all is well, STOP ten times when a button is pressed (then nothing until it is released), FAIL on a fault.
Every message is seen as it comes (`StopState`), so a change has its exact time; each poll gives (`live`):

    allstop_state 0  Unapplied   RUN within the last RUN_GAP_S
                  1  APPLIED     STOP, no RUN since - red on the card and the bubbles, not an alarm
                  2  FAIL        Critical
                  3  No RUN      nothing for RUN_GAP_S after RUN, or since SiteWatch connected - Critical (VCUs stop)
    no metric        not read: no login, login refused, or the port not reached (the reason in info)

Changes are Events lines (`allstop_changes`, logged by the pipeline unless the card is a copy of another one). SiteWatch's
own client ("sitewatch-...") is in the client list as kind "sitewatch", left out of the counts.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import re
import time

import httpx

from .. import httpclient
from ..config import secret
from ..model import Metric

DEFAULT_KEY_REF, DEFAULT_SECRET_REF = "ALLSTOP_EMQX_KEY", "ALLSTOP_EMQX_SECRET"
API_PORT = 18083
GATEWAY_PORT = 8088                     # Ignition (1.3.0: its license)
LICENSED = "NoneInDemo"
PAGE, MAX_PAGES = 500, 10
MAX_LISTED = 200
MAX_IDS = 500                           # 1.5.0: the fingerprint's size
ALSO_EVERY_S = 600.0                    # 1.5.0: a second address (WireGuard) read again this often
ALSO_PAGE = 100
ESTOP = re.compile(r"rio|groov|e-?stop|base", re.IGNORECASE)
TOPIC = "asi/stop_cmd"                  # 1.6.0: the All-Stop's command topic (deploy kit)
MQTT_PORT = 1883
DEFAULT_MQTT_USER_REF, DEFAULT_MQTT_PASSWORD_REF = "ALLSTOP_MQTT_USER", "ALLSTOP_MQTT_PASSWORD"
RUN_GAP_S = 5.0                         # RUN comes once a second; none for this long = no heartbeat
OWN_CLIENT = "sitewatch-"               # SiteWatch's own MQTT client id (drivers/mqtt.py client_id)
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


def fingerprint(clients: list[dict]) -> list[str]:
    """1.5.0: a short hash of each client's id + exact connect time - the same on every address of one server."""
    out = set()
    for c in clients:
        cid, at = str(c.get("clientid") or ""), str(c.get("connected_at") or "")
        if cid and at:
            out.add(hashlib.sha1(f"{cid}|{at}".encode()).hexdigest()[:12])
    return sorted(out)[:MAX_IDS]


def same_server(a, b) -> bool:
    """Two fingerprints from one server: at least one client with the same id and the same connect time."""
    return bool(a) and bool(b) and not set(a).isdisjoint(b)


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
        self.scheme, self.port = ex.get("api_scheme") or "http", port
        self.base = f"{self.scheme}://{comp.host}:{port}"
        gport = int(ex.get("gateway_port") or GATEWAY_PORT)
        self.gateway = f"{ex.get('gateway_scheme') or 'http'}://{comp.host}:{gport}"
        self.prev_msgs: tuple[float, float] | None = None
        # 1.5.0: the server's other addresses (the WireGuard one), from mobius_vehicles.py - read every ALSO_EVERY_S
        self.also = [a for a in (ex.get("also_at") or []) if isinstance(a, dict) and a.get("host")]
        self.also_state: dict[str, dict] = {}
        # 1.6.0: the RUN / STOP state over MQTT
        self.mqtt_user_ref = ex.get("mqtt_user_ref") or DEFAULT_MQTT_USER_REF
        self.mqtt_password_ref = ex.get("mqtt_password_ref") or DEFAULT_MQTT_PASSWORD_REF
        self.mqtt_port = int(ex.get("mqtt_port") or MQTT_PORT)
        self.host = str(comp.host or "").split(":")[0]
        self.stop = StopState()
        self._sub_task: asyncio.Task | None = None
        self._login: tuple | None = None
        self.client_id: str | None = None

    # -- 1.6.0: the RUN / STOP subscription --------------------------------------------------------
    def mqtt_missing(self) -> list[str]:
        return [r for r in (self.mqtt_user_ref, self.mqtt_password_ref) if not secret(r)]

    def watch(self) -> None:
        """Start (or restart, after secrets.env changed) the one subscription to asi/stop_cmd. Called on every read."""
        from .mqtt import Subscriber, client_id
        login = (secret(self.mqtt_user_ref), secret(self.mqtt_password_ref), self.host, self.mqtt_port)
        running = self._sub_task is not None and not self._sub_task.done()
        if running and login == self._login:
            return
        self.close()
        missing = self.mqtt_missing()
        if missing or not self.host:
            self.stop.not_read(f"add {' and '.join(missing)} (a read-only EMQX user that may only subscribe to "
                               f"{TOPIC}) to secrets.env" if missing else "the card has no address")
            return
        self._login = login
        self.client_id = self.client_id or client_id()
        self.stop.not_read("connecting")
        sub = Subscriber(self.host, self.mqtt_port, TOPIC, self.client_id, login[0], login[1],
                         self._on_message, self._on_link)
        self._sub_task = asyncio.get_running_loop().create_task(sub.run(), name=f"allstop-mqtt-{self.comp.id}")

    @property
    def _source(self) -> str:
        return f"All-Stop MQTT {self.host}:{self.mqtt_port}"

    def _on_link(self, why: str, up: bool) -> None:
        """The subscriber connected / was refused / lost the broker - and 1.7.0: the read log, when it changes."""
        from ..readlog import READS
        self.stop.link(why, up)
        said = (up, why)
        if said != getattr(self, "_link_said", None) or READS.detailed:
            self._link_said = said
            READS.source(self._source, f"connected, subscribed to {TOPIC}" if up else f"not connected - {why}")

    def _on_message(self, topic: str, payload: bytes, t: float) -> None:
        if topic == TOPIC:
            from ..readlog import READS
            before, bad = self.stop.cmd, self.stop.bad
            self.stop.message(payload, t)
            st = self.stop
            if st.bad != bad:
                READS.count(self._source, "messages that weren't an All-Stop command")
                return
            sender = st.sender or "?"
            READS.count(self._source, f"{st.cmd.upper()} from {sender}")
            if st.cmd != before:
                READS.source(self._source, f"{(before or 'nothing yet').upper()} -> {st.cmd.upper()} from {sender}", t)
            else:
                READS.source(self._source, f"{st.cmd.upper()} from {sender}, clock offset {st.offset_ms} ms", t,
                             every=True)

    def set_host(self, host: str) -> None:
        """The card's address changed (runtime.swap_inventory): the next read connects there."""
        self.host = str(host or "").split(":")[0]

    def close(self) -> None:
        """Stop the subscription (the card left the inventory, or the server stops)."""
        if self._sub_task is not None and not self._sub_task.done():
            self._sub_task.cancel()
        self._sub_task, self._login = None, None

    def live(self) -> tuple[list[Metric], dict]:
        """Each poll (drivers/device.py): the state now, and the changes since the last poll."""
        return self.stop.report(time.time())

    def missing(self) -> list[str]:
        """Nothing blocks the read: the Ignition license needs no login (1.3.0). The key is for the clients list."""
        return []

    def key_missing(self) -> list[str]:
        return [r for r in (self.key_ref, self.secret_ref) if not secret(r)]

    # -- which vehicle is a client ---------------------------------------------------------------
    def _vehicles(self) -> tuple[dict[str, str], list[tuple[str, str, str]]]:
        by_ip, names = {}, []
        for gid, g in self.inv.groups.items():
            if self.inv.group_tab.get(gid) != "vehicles":
                continue
            for c in g.components:
                if c.host and c.type != "estop":     # 1.3.0: its base E-stop's address is the base's, not the vehicle's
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
            kind = "sitewatch" if cid.startswith(OWN_CLIENT) else "vehicle" if gid else \
                "estop" if ESTOP.search(cid + " " + user) else "ignition" if IGNITION.search(cid + " " + user) else "other"
            out.append({"client": cid[:80], "user": user[:40], "address": ip, "kind": kind, "vehicle": gid,
                        "vehicle_name": self.inv.groups[gid].name if gid else None,
                        "since": _epoch(c.get("connected_at")),
                        "messages": int(c.get("recv_msg") or 0) + int(c.get("send_msg") or 0)})
        return out

    # -- the API ---------------------------------------------------------------------------------
    async def _get(self, c: httpx.AsyncClient, path: str, base: str | None = None, **params):
        r = await c.get((base or self.base) + path, params=params)
        if r.status_code == 401:
            raise AllStopError("the EMQX API refused the key (401) - check ALLSTOP_EMQX_KEY / ALLSTOP_EMQX_SECRET")
        if r.status_code >= 400:
            raise AllStopError(f"the EMQX API answered {r.status_code} on {path}")
        return r.json()

    async def _clients(self, c: httpx.AsyncClient, base: str | None = None, pages: int = MAX_PAGES,
                       limit: int = PAGE) -> list[dict]:
        clients: list[dict] = []
        for page in range(1, pages + 1):
            body = await self._get(c, "/api/v5/clients", base, page=page, limit=limit)
            rows = body.get("data") if isinstance(body, dict) else None
            if not isinstance(rows, list):
                raise AllStopError("the EMQX API's client list was not what EMQX 5 sends")
            clients.extend(x for x in rows if isinstance(x, dict) and x.get("connected", True))
            meta = body.get("meta") or {}
            more = meta.get("hasnext")
            if more is None:
                more = len(rows) >= limit and page * limit < int(meta.get("count") or 0)
            if not more:
                break
        return clients

    async def fetch(self) -> tuple[list[dict], float | None]:
        auth = (secret(self.key_ref) or "", secret(self.secret_ref) or "")
        async with httpclient.client(timeout=10.0, auth=auth) as c:
            clients = await self._clients(c)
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

    # -- the licenses (1.3.0) ---------------------------------------------------------------------
    async def ignition_license(self) -> tuple[list[Metric], dict]:
        """Ignition's trial state, no login: (the metric, its text) - or only a note when the gateway doesn't answer."""
        try:
            async with httpclient.client(timeout=8.0) as c:
                r = await c.get(self.gateway + "/data/status/trial")
            if r.status_code >= 400:
                raise AllStopError(f"it answered {r.status_code}")
            st = r.json()
            if not isinstance(st, dict) or "trialState" not in st:
                raise AllStopError("the answer has no trial state - is it the Ignition gateway?")
        except (httpx.HTTPError, AllStopError, ValueError) as e:
            return [], {"license_ignition": f"Not read from {self.gateway} - {str(e) or type(e).__name__}"[:200]}
        try:
            left = float(st.get("remainingSeconds") or 0)
        except (TypeError, ValueError):
            left = 0.0
        if st.get("trialState") == LICENSED:
            return [Metric("allstop_ignition_license", 2.0)], {
                "license_ignition": "Licensed - no trial running (a traditional key has no end date)"}
        if st.get("expired") or left <= 0:
            note = "All-Stop isn't sending RUN until the trial is reset or a license is activated"
            return [Metric("allstop_ignition_license", 0.0, note=note)], {"license_ignition": f"Trial expired - {note}"}
        note = f"{_span(left)} left (the trial-keeper resets it; not licensed)"
        return [Metric("allstop_ignition_license", 1.0, note=note)], {"license_ignition": f"Trial - {note}"}

    async def emqx_license(self, c: httpx.AsyncClient) -> tuple[list[Metric], dict]:
        """EMQX's license, with the API key: days to its end date. None (404) = open-source EMQX, no license."""
        try:
            r = await c.get(self.base + "/api/v5/license")
            if r.status_code == 404:
                return [], {"license_emqx": "None - open-source EMQX has no license"}
            if r.status_code >= 400:
                raise AllStopError(f"it answered {r.status_code}")
            body = r.json()
        except (httpx.HTTPError, AllStopError, ValueError) as e:
            return [], {"license_emqx": f"Not read - {str(e) or type(e).__name__}"[:200]}
        end = _epoch(body.get("expiry_at")) if isinstance(body, dict) and body.get("expiry_at") else None
        if end is None:
            return [], {"license_emqx": "No end date in EMQX's answer"}
        days = (end - time.time()) / 86400.0
        kind = str(body.get("type") or "").strip()[:30]
        when = dt.datetime.fromtimestamp(end).strftime("%Y-%m-%d")
        text = (f"Ended {when}" if days < 0 else f"Until {when} ({days:.0f} days)") + (f" - {kind}" if kind else "")
        return [Metric("allstop_emqx_license_days", round(max(days, -9999.0), 1))], {"license_emqx": text}

    # -- 1.5.0: the server's second addresses ------------------------------------------------------
    def set_also(self, also_at) -> None:
        """The inventory built again with other second addresses (runtime.swap_inventory): read from now on."""
        self.also = [a for a in (also_at or []) if isinstance(a, dict) and a.get("host")]
        keep = {str(a["host"]) for a in self.also}
        self.also_state = {h: st for h, st in self.also_state.items() if h in keep}

    def _also_rows(self) -> list[dict]:
        out = []
        for a in self.also:
            st = self.also_state.get(str(a["host"])) or {}
            out.append({"host": str(a["host"]), "vehicles": [str(v) for v in (a.get("vehicles") or [])][:20],
                        **{k: st.get(k) for k in ("same", "checked", "down_since", "different", "error")}})
        return out

    async def check_also(self, own: list[str], now: float) -> list[dict]:
        """Each second address read again every ALSO_EVERY_S: the same server as this one (a client with the same
        id and connect time), a different one (counted - twice in a row and the runtime splits it off), or not
        answering. Nobody connected on one side: can't tell (None)."""
        auth = (secret(self.key_ref) or "", secret(self.secret_ref) or "")
        for a in self.also:
            host = str(a["host"])
            st = self.also_state.setdefault(host, {"same": None, "checked": None, "down_since": None,
                                                   "different": 0, "error": "", "tried": -1e18})
            if now - st["tried"] < ALSO_EVERY_S:
                continue
            st["tried"] = now
            try:
                async with httpclient.client(timeout=8.0, auth=auth) as c:
                    rows = await self._clients(c, f"{self.scheme}://{host}:{self.port}", pages=1, limit=ALSO_PAGE)
            except (httpx.HTTPError, AllStopError, ValueError) as e:
                st["down_since"] = st["down_since"] or time.time()
                st["error"] = (str(e) or type(e).__name__)[:120]
                continue
            theirs = fingerprint(rows)
            if own and theirs:
                st["same"] = same_server(own, theirs)
                st["different"] = 0 if st["same"] else st["different"] + 1
            else:
                st["same"] = None
            st["checked"], st["down_since"], st["error"] = time.time(), None, ""
        return self._also_rows()

    async def read(self, now: float) -> tuple[list[Metric], dict]:
        self.watch()                                         # 1.6.0: RUN / STOP over MQTT
        lic, lic_info = await self.ignition_license()
        if self.key_missing():
            return lic, {**lic_info, "allstop_error": "", "allstop_clients": [], "allstop_vehicles": {},
                         "allstop_ids": [], "allstop_also": self._also_rows(),
                         "license_emqx": "Not read - needs the EMQX API key",
                         "allstop_note": f"Clients not read - add {' and '.join(self.key_missing())} (an EMQX API "
                                         "key: EMQX dashboard → System → API Key) to secrets.env - SiteWatch reads "
                                         "the file again within a minute, no restart needed"}
        try:
            raw, total = await self.fetch()
            auth = (secret(self.key_ref) or "", secret(self.secret_ref) or "")
            async with httpclient.client(timeout=10.0, auth=auth) as c:
                elic, elic_info = await self.emqx_license(c)
        except (httpx.HTTPError, AllStopError, ValueError) as e:
            text = str(e) or type(e).__name__
            return [Metric("allstop_api_ok", 0.0), *lic], {**lic_info, "allstop_error": text[:200], "allstop_note": "",
                                                           "allstop_ids": [], "allstop_also": self._also_rows()}
        ids = fingerprint(raw)
        also = await self.check_also(ids, now) if self.also else []
        lic, lic_info = lic + elic, {**lic_info, **elic_info}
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
        others = [c for c in clients if c["kind"] != "sitewatch"]             # 1.6.0: not SiteWatch's own client
        metrics = [Metric("allstop_api_ok", 1.0), Metric("allstop_clients", float(len(others))),
                   Metric("allstop_vehicles", float(len(vehicles))),
                   Metric("allstop_estops", float(sum(1 for c in clients if c["kind"] == "estop")))]
        if rate is not None:
            metrics.append(Metric("allstop_msgs_per_min", round(rate, 1)))
        order = {"vehicle": 0, "estop": 1, "ignition": 2, "other": 3, "sitewatch": 4}
        listed = sorted(clients, key=lambda c: (order[c["kind"]], c["vehicle_name"] or "", c["client"]))[:MAX_LISTED]
        return metrics + lic, {"allstop_vehicles": vehicles, "allstop_clients": listed, "allstop_error": "",
                               "allstop_note": "", "allstop_ids": ids, "allstop_also": also, **lic_info}


class StopState:
    """1.6.0: what Ignition sends on asi/stop_cmd, every message as it comes (exact times between the polls)."""

    def __init__(self):
        self.cmd: str | None = None             # run | stop | fail - the last command this session
        self.since: float | None = None         # when it became that
        self.last_at: float | None = None       # the last message
        self.last_run: float | None = None
        self.sender = ""
        self.offset_ms: float | None = None     # this server's clock minus Ignition's time stamp
        self.count = 0
        self.bad = 0                            # messages on the topic that weren't an All-Stop command
        self.up = False
        self.up_since: float | None = None
        self.why = "not started"
        self.lost = False                       # "no RUN" logged, waiting for RUN again
        self.changes: list[tuple[float, str, int]] = []

    # -- from the subscriber -------------------------------------------------------------------------
    def not_read(self, why: str) -> None:
        self.up, self.why = False, why

    def link(self, why: str, up: bool) -> None:
        if up and not self.up:
            self.up_since = time.time()
            if self.cmd == "run":                   # back after a drop: a second for RUN to come again (a held STOP
                self.last_run = self.up_since        # is silent, so it stays APPLIED)
        self.up, self.why = up, why or ("connected" if up else "not connected")

    def message(self, payload: bytes, t: float) -> None:
        try:
            m = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self.bad += 1
            return
        cmd = str(m.get("command") or "").strip().lower() if isinstance(m, dict) else ""
        if cmd not in ("run", "stop", "fail"):
            self.bad += 1
            return
        self.count += 1
        self.last_at = t
        self.sender = str(m.get("senderId") or "")[:40]
        try:
            self.offset_ms = round(t * 1000.0 - float(m.get("timeStamp")))
        except (TypeError, ValueError):
            self.offset_ms = None
        prev, prev_since, was_lost = self.cmd, self.since, self.lost
        if cmd == "run":
            self.last_run, self.lost = t, False
        if cmd != prev:
            self.cmd, self.since = cmd, t
            self._log_change(prev, prev_since, cmd, t)
        if cmd == "run" and was_lost and prev in ("run", None):
            self.changes.append((t, "All-Stop: RUN again - the heartbeat is back", 0))

    def _log_change(self, prev, prev_since, cmd, t) -> None:
        who = f" from {self.sender}" if self.sender else ""
        if prev is None:                        # the first message of a session: its state, nothing changed
            if cmd != "run":
                self.changes.append((t, f"All-Stop {'APPLIED - STOP' if cmd == 'stop' else 'FAIL'}{who} "
                                        "(the first message since SiteWatch connected)", 4 if cmd == "fail" else 0))
        elif cmd == "stop":
            self.changes.append((t, f"All-Stop APPLIED - STOP{who}", 0))
        elif cmd == "fail":
            self.changes.append((t, f"All-Stop FAIL{who}", 4))
        elif prev == "stop":
            self.changes.append((t, f"All-Stop released - RUN again after {_span(t - (prev_since or t))}", 0))
        elif prev == "fail":
            self.changes.append((t, "All-Stop: FAIL cleared - RUN again", 0))

    # -- each poll -----------------------------------------------------------------------------------
    def state(self, now: float) -> tuple[int | None, str]:
        if not self.up:
            return None, f"RUN / STOP not read - {self.why}"
        if self.cmd == "stop":
            return 1, f"APPLIED since {_clock(self.since)}"
        if self.cmd == "fail":
            return 2, f"FAIL since {_clock(self.since)}"
        if self.cmd == "run":
            gap = now - (self.last_run or now)
            return (0, "Unapplied") if gap <= RUN_GAP_S else (3, f"No RUN for {_span(gap)}")
        quiet = now - (self.up_since or now)
        if quiet <= RUN_GAP_S:
            return None, "Connected - waiting for the first message"
        return 3, f"No RUN since SiteWatch connected {_span(quiet)} ago (a STOP held from before, or nothing sent)"

    def report(self, now: float) -> tuple[list[Metric], dict]:
        value, text = self.state(now)
        if value == 3 and not self.lost:
            self.lost = True
            at = (self.last_run or self.up_since or now) + RUN_GAP_S
            self.changes.append((min(at, now), f"All-Stop: no RUN for {RUN_GAP_S:.0f} s - the vehicles stop", 4))
        info = {"allstop_state": text,
                "allstop_run": {"state": value, "since": self.since, "last_at": self.last_at, "sender": self.sender,
                                "offset_ms": self.offset_ms, "messages": self.count, "other_messages": self.bad,
                                "connected": self.up, "connected_since": self.up_since if self.up else None,
                                "why": "" if self.up else self.why}}
        if self.changes:
            info["allstop_changes"], self.changes = self.changes[-20:], []
        return ([Metric("allstop_state", float(value))] if value is not None else []), info


def _clock(t: float | None) -> str:
    """13:02:11 - with the date once it is more than 20 hours ago ("Dec 2 13:02"): a STOP held over a weekend."""
    if not t:
        return "?"
    d = dt.datetime.fromtimestamp(t)
    return d.strftime("%H:%M:%S") if time.time() - t < 72_000 else f"{d:%b} {d.day} {d:%H:%M}"


def _span(seconds: float) -> str:
    s = max(0, int(seconds))
    if s >= 86400:
        return f"{s // 86400} d {s % 86400 // 3600} h"
    return f"{s // 3600} h {s % 3600 // 60} min" if s >= 3600 else f"{s // 60} min" if s >= 60 else f"{s} s"
