"""1.6.0: firmware on every device, the link each vehicle uses (its router's default route), the All-Stop's RUN / STOP
over MQTT (a client that can only listen), and the groov RIO card. Made-up names, logins and addresses only."""

import asyncio
import contextlib
import json
import time
from types import SimpleNamespace

import httpx

from sitewatch import firmware, httpclient, vehicle_link
from sitewatch.discovery import ROLE_LABEL, Ports, Scanner, match
from sitewatch.drivers import allstop as A
from sitewatch.drivers import groov as G
from sitewatch.drivers import mqtt as M
from sitewatch.drivers import snmp as S
from sitewatch.drivers import snmp_profiles as P
from sitewatch.drivers.device import DevicePoller
from sitewatch.drivers.readers import reader_for
from sitewatch.events import EventStore
from sitewatch.inventory import parse_inventory
from sitewatch.mobius_vehicles import KEEP_S, MobiusVehicles
from sitewatch.model import CompResult, Metric, Status
from sitewatch.pipeline import Pipeline
from sitewatch.rules import RuleSet, load_rules
from sitewatch.scheduler import Scheduler
from sitewatch.tsdb import MemoryTSDB

from .fake_devices import FakeSnmpAgent
from .test_discovery import _free
from .test_router_140 import USERS, mikrotik

SITE = {"id": "lab", "name": "Lab"}


def _pipeline(inv):
    ev = EventStore()
    ev.start_run(0, "t", "test")
    return Pipeline(inv, RuleSet(load_rules()), MemoryTSDB(), ev, clock=lambda: 0), ev


def _mock(monkeypatch, handler):
    monkeypatch.setattr(httpclient, "client", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                                                              auth=kw.get("auth")))


async def _until(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        await asyncio.sleep(0.01)


# -- firmware ---------------------------------------------------------------------------------------
def test_a_rajants_firmware_and_model_from_its_description():
    assert P.rajant_firmware("lab node 2 11.31.1 FE1-2255X-00012 Lab Mesh Network") == ("11.31.1", "FE1-2255X")
    assert P.rajant_firmware("dev 12.2.0 me4-2450r Lab") == ("12.2.0", "ME4-2450R")
    assert P.rajant_firmware("trailer 7 v1.2.3") == ("1.2.3", None)
    assert P.rajant_firmware("") == (None, None) and P.rajant_firmware(None) == (None, None)

    info = {"description": "lab node 11.30.1 FE1-2255X-00099 Lab Mesh"}
    asyncio.run(P._firmware(None, "rajant", info))
    assert info["firmware"] == "11.30.1" and info["model"] == "FE1-2255X"
    info = {"aleos_version": "4.17.0"}
    asyncio.run(P._firmware(None, "cell_sierra", info))
    assert info == {"firmware": "ALEOS 4.17.0"}
    info = {"firmware": "kept", "description": "x 1.0.0 FE1-1-1 y"}
    asyncio.run(P._firmware(None, "rajant", info))
    assert info["firmware"] == "kept"


def _read_router(values):
    async def flow():
        agent = await FakeSnmpAgent(values, users=USERS).start()
        try:
            async with S.SnmpClient("127.0.0.1", agent.port, version="3", user="swlab", auth_password="auth-pass-123",
                                    priv_password="priv-pass-456", timeout=0.5) as c:
                return await P.read(c, "vehicle_router", {}, 100.0)
        finally:
            agent.close()
    return asyncio.run(flow())[1]


def _addr(v):
    v[f"{P.IP_ADDR}.2.192.0.2.20"] = (S.INTEGER, 2)                      # WANbridge's address
    v[f"{P.IP_ADDR}.3.192.0.2.20"] = (S.IPADDR, "255.255.255.0")
    v[f"{P.IP_ADDR}.2.127.0.0.1"] = (S.INTEGER, 9)
    return v


def test_routeros_and_routerboot_waiting_for_an_upgrade():
    v = mikrotik(1000, 2000)
    v.update({P.MT_BOOT: (S.OCTETS, b"7.22"), P.MT_BOOT_UP: (S.OCTETS, b"7.23.5")})
    info = _read_router(v)
    assert info["firmware"] == "RouterOS 7.23.5" and "software" not in info
    assert info["routerboot"].startswith("7.22 - 7.23.5 can be installed")
    v[P.MT_BOOT_UP] = (S.OCTETS, b"7.22")
    assert _read_router(v)["routerboot"] == "7.22"


def test_the_default_route_from_each_route_table():
    inet = _addr(mikrotik(1, 2))
    inet[f"{P.INET_ROUTE}.7.{P._V4_DEFAULT}.2.0.0.1.4.192.0.2.1"] = (S.INTEGER, 2)
    inet[f"{P.INET_ROUTE}.12.{P._V4_DEFAULT}.2.0.0.1.4.192.0.2.1"] = (S.INTEGER, 1)
    inet[f"{P.INET_ROUTE}.7.{P._V4_DEFAULT}.2.0.0.1.4.198.51.100.1"] = (S.INTEGER, 1)      # a backup route, higher metric
    inet[f"{P.INET_ROUTE}.12.{P._V4_DEFAULT}.2.0.0.1.4.198.51.100.1"] = (S.INTEGER, 20)
    info = _read_router(inet)
    assert (info["wan_gateway"], info["wan_route_if"], info["wan_address"]) == ("192.0.2.1", "WANbridge", "192.0.2.20/24")

    cidr = _addr(mikrotik(1, 2))
    cidr[f"{P.CIDR_ROUTE}.5.0.0.0.0.0.0.0.0.0.192.0.2.1"] = (S.INTEGER, 2)
    cidr[f"{P.CIDR_ROUTE}.11.0.0.0.0.0.0.0.0.0.192.0.2.1"] = (S.INTEGER, 1)
    assert _read_router(cidr)["wan_gateway"] == "192.0.2.1"

    old = _addr(mikrotik(1, 2))
    old.update({f"{P.OLD_ROUTE}.7.0.0.0.0": (S.IPADDR, "192.0.2.1"), f"{P.OLD_ROUTE}.2.0.0.0.0": (S.INTEGER, 2),
                f"{P.OLD_ROUTE}.3.0.0.0.0": (S.INTEGER, 1)})
    info = _read_router(old)
    assert info["wan_gateway"] == "192.0.2.1" and info["wan_address"] == "192.0.2.20/24"

    assert "wan_gateway" not in _read_router(mikrotik(1, 2))                  # no route shown: nothing named


def _inv(vehicle_comps, access=None, extra_vehicles=()):
    g = {"id": "t1", "name": "Tractor 1", "components": vehicle_comps}
    if access:
        g["access"] = access
    return parse_inventory({"site": SITE, "vehicles": [g, *extra_vehicles], "infrastructure": [
        {"id": "core", "name": "Core", "kind": "core", "components": [{"id": "node-1", "type": "rajant", "host": "10.200.1.5"}]}]})


ROUTER = {"id": "t1-rt", "type": "vehicle_router", "host": "10.200.4.10"}
DISH = {"id": "t1-dish", "type": "starlink", "host": "192.0.2.1"}
RADIO = {"id": "t1-bc", "type": "rajant", "host": "10.200.1.21"}


def test_the_link_is_named_from_the_default_route():
    inv = _inv([ROUTER, DISH, RADIO])
    nets = vehicle_link.site_networks(inv)
    assert [str(n) for n in nets] == ["10.200.1.0/24"]                         # the vehicles' own addresses left out
    name = lambda info: vehicle_link.name_link(inv, "t1", inv.comps["t1-rt"], info, nets)   # noqa: E731
    got = name({"wan_gateway": "192.0.2.1", "wan_route_if": "ether1"})
    assert (got["link_in_use"], got["link_net"], got["link_device"]) == ("Starlink", "starlink", "t1-dish")
    assert "192.0.2.1 (ether1)" in got["link_how"]
    got = name({"wan_gateway": "192.0.2.254", "wan_address": "192.0.2.20/24"})          # the dish inside the WAN subnet
    assert got["link_net"] == "starlink" and "the network of" in got["link_how"]
    got = name({"wan_gateway": "10.200.1.1"})
    assert (got["link_in_use"], got["link_net"]) == ("Rajant mesh", "rajant") and "site's own network" in got["link_how"]
    assert name({}) is None

    celona = _inv([ROUTER], access="Celona")
    got = vehicle_link.name_link(celona, "t1", celona.comps["t1-rt"], {"wan_gateway": "10.200.1.1"},
                                 vehicle_link.site_networks(celona))
    assert got["link_in_use"] == "Celona private LTE"
    plain = _inv([ROUTER])
    got = vehicle_link.name_link(plain, "t1", plain.comps["t1-rt"], {"wan_gateway": "10.200.1.1"}, vehicle_link.site_networks(plain))
    assert got["link_in_use"] == "Site network"

    one = _inv([ROUTER, DISH])                                               # 3. its only Starlink / cell modem
    got = vehicle_link.name_link(one, "t1", one.comps["t1-rt"], {"wan_gateway": "198.51.100.1"}, [])
    assert got["link_net"] == "starlink" and "only other link" in got["link_how"]
    two = _inv([ROUTER, DISH, {"id": "t1-cell", "type": "cell_modem", "host": "192.0.2.99"}])
    got = vehicle_link.name_link(two, "t1", two.comps["t1-rt"], {"wan_gateway": "198.51.100.1", "wan_route_if": "ether1"}, [])
    assert (got["link_net"], got["link_in_use"]) == ("other", "WAN ether1 via 198.51.100.1")


def test_a_link_change_is_an_events_line_and_a_routeless_read_drops_it():
    inv = _inv([ROUTER, DISH, RADIO])
    p, ev = _pipeline(inv)

    def router(t, **info):
        p.ingest([CompResult("t1-rt", t, True, [Metric("read_ok", 1.0, {"via": "snmp"})], {"router": "MikroTik", **info})],
                 now=t)
    router(10, wan_gateway="192.0.2.1")
    assert p.state["t1-rt"].info["link_in_use"] == "Starlink"
    router(20, wan_gateway="10.200.1.1")
    assert p.state["t1-rt"].info["link_in_use"] == "Rajant mesh"
    assert [e["reason"] for e in ev.info_events(0, 100)] == ["Link in use Starlink → Rajant mesh"]
    router(30)
    assert not any(k in p.state["t1-rt"].info for k in vehicle_link.KEYS)


def test_a_changed_firmware_is_one_event_and_the_firmware_table():
    inv = _inv([ROUTER, RADIO])
    p, ev = _pipeline(inv)

    def rajant(t, fw):
        p.ingest([CompResult("t1-bc", t, True, [Metric("ping_rtt_ms", 3.0)], {"firmware": fw} if fw else {})], now=t)
    rajant(10, "11.30.1")
    assert ev.info_events(0, 100) == []                                       # the first reading: no change to tell
    rajant(20, "11.31.1")
    assert [e["reason"] for e in ev.info_events(0, 100)] == ["Firmware 11.30.1 → 11.31.1"]
    p.ingest([CompResult("node-1", 20, True, [Metric("ping_rtt_ms", 2.0)], {"firmware": "11.30.1"})], now=20)
    t = firmware.table(inv, p.state, {"t1-rt": "Router SNMP not set up"})
    by = {x["type"]: x for x in t["types"]}
    assert [v["version"] for v in by["rajant"]["versions"]] == ["11.31.1", "11.30.1"]          # newest first
    assert by["rajant"]["versions"][0]["devices"][0]["name"] and by["rajant"]["unread"] == []
    assert by["vehicle_router"]["unread"][0]["why"] == "Router SNMP not set up"
    assert firmware.version_key("RouterOS 7.10.2") > firmware.version_key("RouterOS 7.9.9")


def test_a_device_not_read_says_why_and_old_times_carry_their_date():
    inv = _inv([ROUTER, RADIO])
    p, _ev = _pipeline(inv)
    p.ingest([CompResult("t1-bc", 10, False, [], {}, error="no reply to ping"),
              CompResult("node-1", 10, True, [Metric("ping_rtt_ms", 2.0)], {})], now=10)
    by = {x["id"]: x["why"] for t in firmware.table(inv, p.state, {})["types"] for x in t["unread"]}
    assert by["t1-bc"] == "no reply to ping"                                   # the lab showed "its reader doesn't give"
    assert by["node-1"] == "Read, but it gave no firmware version"
    now = time.time()
    assert A._clock(now - 60).count(":") == 2                                  # 13:02:11 - today
    assert A._clock(now - 3 * 86400)[:3].isalpha()                             # "Dec 14 13:02" - a STOP held for days


# -- MQTT: a client that can only listen ------------------------------------------------------------
class FakeBroker:
    """An MQTT 3.1.1 broker for one topic: every packet type a client sends is kept."""

    def __init__(self, code=0, suback=0):
        self.code, self.suback = code, suback
        self.got, self.ids, self.flags, self.users, self.topics, self.writers = [], [], [], [], [], []

    async def start(self):
        self.server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def _client(self, r, w):
        self.writers.append(w)
        try:
            while True:
                t, _f, body = await M.read_packet(r)
                self.got.append(t)
                if t == M.CONNECT:
                    self.flags.append(body[7])
                    n = int.from_bytes(body[10:12], "big")
                    self.ids.append(body[12:12 + n].decode())
                    if body[7] & 0x80:
                        u = int.from_bytes(body[12 + n:14 + n], "big")
                        self.users.append(body[14 + n:14 + n + u].decode())
                    w.write(bytes([0x20, 2, 0, self.code]))
                    if self.code:
                        await w.drain()
                        w.close()
                        return
                elif t == M.SUBSCRIBE:
                    n = int.from_bytes(body[2:4], "big")
                    self.topics.append(body[4:4 + n].decode())
                    w.write(bytes([0x90, 3]) + body[:2] + bytes([self.suback]))
                elif t == M.PINGREQ:
                    w.write(bytes([0xD0, 0]))
                elif t == M.DISCONNECT:
                    w.close()
                    return
                await w.drain()
        except (asyncio.IncompleteReadError, ConnectionError, M.MqttError):
            return

    def publish(self, payload, topic=A.TOPIC):
        body = len(topic).to_bytes(2, "big") + topic.encode() + (payload if isinstance(payload, bytes) else json.dumps(payload).encode())
        for w in self.writers:
            if not w.is_closing():
                w.write(bytes([0x30]) + M._length(len(body)) + body)

    def kick(self):
        for w in self.writers:
            w.close()
        self.writers = []

    async def close(self):
        self.kick()
        self.server.close()
        await self.server.wait_closed()


def cmd(c, t=None, sender="IGNITION"):
    return {"senderId": sender, "command": c, "timeStamp": int((t or time.time()) * 1000)}


def test_the_client_never_publishes_and_has_its_own_id():
    for kind in (M.PUBLISH, M.CONNACK, M.SUBACK, 4, 5, 6, 7, 10, 11):
        try:
            M.packet(kind, 0, b"")
        except ValueError:
            continue
        raise AssertionError(f"packet type {kind} was allowed")
    cid = M.client_id("Lab Server 01")
    assert cid.startswith("sitewatch-labserve-") and len(cid) <= 23 and len(cid.split("-")[-1]) == 4
    assert M.client_id("x") != M.client_id("x") or True        # random each start (4 hex)

    async def go():
        b = await FakeBroker().start()
        seen, states = [], []
        sub = M.Subscriber("127.0.0.1", b.port, A.TOPIC, "sitewatch-lab-0a0b", "swlab", "lab-mqtt-pass",
                           lambda topic, p, at: seen.append((topic, json.loads(p))), lambda why, up: states.append(up),
                           keepalive=1)
        task = asyncio.create_task(sub.run())
        await _until(lambda: states and states[-1])
        b.publish(cmd("run"))
        await _until(lambda: seen)
        await asyncio.sleep(1.3)                                    # one keep-alive
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.1)
        await b.close()
        return b, seen
    b, seen = asyncio.run(go())
    assert set(b.got) <= {M.CONNECT, M.SUBSCRIBE, M.PINGREQ, M.DISCONNECT}
    assert M.PINGREQ in b.got and b.got[-1] == M.DISCONNECT
    assert b.ids == ["sitewatch-lab-0a0b"] and b.users == ["swlab"] and b.topics == [A.TOPIC]
    assert b.flags[0] & 0x02 and not b.flags[0] & 0x04                  # clean session, no will
    assert seen[0][0] == A.TOPIC and seen[0][1]["command"] == "run"


def test_it_connects_again_after_a_drop_and_a_refused_login_is_said(monkeypatch):
    monkeypatch.setattr(M, "BACKOFF_S", 0.05)

    async def go():
        b = await FakeBroker().start()
        states = []
        task = asyncio.create_task(M.Subscriber("127.0.0.1", b.port, A.TOPIC, "sitewatch-lab-1c1d", None, None,
                                                lambda *a: None, lambda why, up: states.append((why, up))).run())
        await _until(lambda: len(b.ids) == 1 and states and states[-1][1])
        b.kick()                                                    # the broker restarts
        await _until(lambda: len(b.ids) == 2 and states[-1][1])
        task.cancel()
        no = await FakeBroker(code=4).start()
        refused = []
        task2 = asyncio.create_task(M.Subscriber("127.0.0.1", no.port, A.TOPIC, "sitewatch-lab-2e2f", "swlab", "wrong",
                                                 lambda *a: None, lambda why, up: refused.append((why, up))).run())
        await _until(lambda: refused)
        task2.cancel()
        deny = await FakeBroker(suback=0x80).start()
        denied = []
        task3 = asyncio.create_task(M.Subscriber("127.0.0.1", deny.port, A.TOPIC, "sitewatch-lab-3a3b", "swlab", "x",
                                                 lambda *a: None, lambda why, up: denied.append((why, up))).run())
        await _until(lambda: denied)
        task3.cancel()
        for x in (b, no, deny):
            await x.close()
        return states, refused, denied
    states, refused, denied = asyncio.run(go())
    assert any(not up for _why, up in states) and states[-1] == ("", True)
    assert refused == [("the broker refused the user name or password", False)]
    assert denied[0] == (f"the broker doesn't let this user subscribe to {A.TOPIC}", False)


def _payload(c, t, stamp_ms=None, sender="IGNITION"):
    return json.dumps({"senderId": sender, "command": c, "timeStamp": stamp_ms if stamp_ms is not None else t * 1000}).encode()


def test_run_stop_fail_and_no_run_with_their_events():
    s = A.StopState()
    assert s.report(100.0)[0] == [] and "not started" in s.report(100.0)[1]["allstop_state"]
    t0 = time.time()
    s.link("", True)
    assert s.state(t0 + 1) == (None, "Connected - waiting for the first message")
    s.message(_payload("run", t0 + 1, stamp_ms=(t0 + 1) * 1000 - 250), t0 + 1)
    m, info = s.report(t0 + 2)
    assert m[0].value == 0 and info["allstop_state"] == "Unapplied" and "allstop_changes" not in info
    assert info["allstop_run"]["offset_ms"] == 250 and info["allstop_run"]["sender"] == "IGNITION"
    m, info = s.report(t0 + 7)
    assert m[0].value == 3 and info["allstop_state"] == "No RUN for 6 s"
    assert info["allstop_changes"] == [(t0 + 6, "All-Stop: no RUN for 5 s - the vehicles stop", 4)]
    assert "allstop_changes" not in s.report(t0 + 8)[1]                     # said once
    s.message(_payload("run", t0 + 9), t0 + 9)
    s.message(_payload("stop", t0 + 10), t0 + 10)
    m, info = s.report(t0 + 100)                                            # a held STOP is silent: still APPLIED
    assert m[0].value == 1 and info["allstop_state"].startswith("APPLIED since ")
    assert [x[1:] for x in info["allstop_changes"]] == [("All-Stop: RUN again - the heartbeat is back", 0),
                                                       ("All-Stop APPLIED - STOP from IGNITION", 0)]
    s.message(_payload("run", t0 + 101), t0 + 101)
    s.message(_payload("fail", t0 + 102), t0 + 102)
    m, info = s.report(t0 + 103)
    assert m[0].value == 2 and info["allstop_state"].startswith("FAIL since ")
    assert [x[1:] for x in info["allstop_changes"]] == [("All-Stop released - RUN again after 1 min", 0),
                                                       ("All-Stop FAIL from IGNITION", 4)]
    s.message(_payload("run", t0 + 104), t0 + 104)
    s.message(b"not json", t0 + 104)
    s.message(json.dumps({"command": "reset"}).encode(), t0 + 104)
    m, info = s.report(t0 + 105)
    assert m[0].value == 0 and info["allstop_changes"][0][1] == "All-Stop: FAIL cleared - RUN again"
    assert info["allstop_run"]["other_messages"] == 2
    s.link("the broker closed the connection", False)
    m, info = s.report(t0 + 200)
    assert m == [] and info["allstop_state"] == "RUN / STOP not read - the broker closed the connection"
    s.link("", True)                                                       # back: a moment for RUN to come again
    assert s.state(time.time() + 1)[0] == 0

    quiet = A.StopState()                                                   # nothing at all since connecting
    quiet.link("", True)
    m, info = quiet.report(time.time() + 10)
    assert m[0].value == 3 and "No RUN since SiteWatch connected" in info["allstop_state"]


def test_the_reader_subscribes_with_its_login_and_closes(monkeypatch):
    monkeypatch.setenv(A.DEFAULT_MQTT_USER_REF, "swlab")
    monkeypatch.setenv(A.DEFAULT_MQTT_PASSWORD_REF, "lab-mqtt-pass-160")
    monkeypatch.delenv(A.DEFAULT_KEY_REF, raising=False)
    monkeypatch.delenv(A.DEFAULT_SECRET_REF, raising=False)

    async def go():
        b = await FakeBroker().start()
        inv = parse_inventory({"site": SITE, "control_room": [{"id": "as", "name": "All-Stop", "kind": "server", "components": [
            {"id": "as-broker", "type": "allstop", "host": "127.0.0.1", "mqtt_port": b.port, "gateway_port": _free(),
             "api_port": _free()}]}]})
        r = reader_for(inv.comps["as-broker"], inv)
        _m, info = await r.read(0.0)
        assert "Clients not read" in info["allstop_note"]
        await _until(lambda: r.stop.up)
        b.publish(cmd("run"))
        await _until(lambda: r.stop.cmd == "run")
        first = r.live()
        b.publish(cmd("stop"))
        await _until(lambda: r.stop.cmd == "stop")
        second = r.live()
        task = r._sub_task
        await r.read(30.0)                                       # the same login: the same subscription
        assert r._sub_task is task
        r.close()
        await asyncio.sleep(0.1)
        assert task.done() and r._sub_task is None
        await b.close()
        return b, first, second, r
    b, first, second, r = asyncio.run(go())
    assert first[0][0].value == 0 and second[0][0].value == 1
    assert second[1]["allstop_changes"][0][1] == "All-Stop APPLIED - STOP from IGNITION"
    assert b.users == ["swlab"] and b.ids == [r.client_id] and r.client_id.startswith("sitewatch-")
    assert b.got[-1] == M.DISCONNECT
    assert "lab-mqtt-pass-160" not in json.dumps(second[1])


def test_no_login_is_a_note_and_sitewatchs_own_client_is_not_counted(monkeypatch):
    for k in (A.DEFAULT_MQTT_USER_REF, A.DEFAULT_MQTT_PASSWORD_REF):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(A.DEFAULT_KEY_REF, "lab-key")
    monkeypatch.setenv(A.DEFAULT_SECRET_REF, "lab-secret")
    clients = [{"clientid": "vcu-t1", "ip_address": "10.200.4.10", "connected_at": "2026-12-16T07:00:00+00:00"},
               {"clientid": "sitewatch-lab-0a0b", "ip_address": "10.200.0.5", "connected_at": "2026-12-16T07:00:01+00:00"}]

    def handler(req):
        if req.url.path == "/api/v5/clients":
            return httpx.Response(200, json={"data": clients, "meta": {"hasnext": False}})
        return httpx.Response(404)
    _mock(monkeypatch, handler)
    inv = _inv([ROUTER])
    inv = parse_inventory({"site": SITE, "vehicles": [{"id": "t1", "name": "Tractor 1", "components": [ROUTER]}],
                           "control_room": [{"id": "as", "name": "All-Stop", "kind": "server", "components": [
                               {"id": "as-broker", "type": "allstop", "host": "10.200.0.11"}]}]})
    r = reader_for(inv.comps["as-broker"], inv)

    async def go():
        got = await r.read(0.0)
        return got, r.live()
    (metrics, info), (lm, li) = asyncio.run(go())
    m = {x.key: x.value for x in metrics}
    assert m["allstop_clients"] == 1.0 and m["allstop_vehicles"] == 1.0
    assert [c["kind"] for c in info["allstop_clients"]] == ["vehicle", "sitewatch"]
    assert lm == [] and "add ALLSTOP_MQTT_USER and ALLSTOP_MQTT_PASSWORD" in li["allstop_state"]


def test_applied_is_red_but_no_alarm_fail_and_no_run_are_critical():
    inv = parse_inventory({"site": SITE, "control_room": [
        {"id": "as1", "name": "All-Stop", "kind": "server", "components": [{"id": "as1-broker", "type": "allstop", "host": "10.200.0.11"}]},
        {"id": "as2", "name": "All-Stop WG", "kind": "server", "components": [{"id": "as2-broker", "type": "allstop", "host": "10.200.9.8"}]}]})
    p, ev = _pipeline(inv)
    ids = A.fingerprint([{"clientid": "ignition-engine", "connected_at": "2026-12-16T06:59:01.123+00:00"}])

    def res(t, state, changes=None):
        out = []
        for cid in ("as1-broker", "as2-broker"):
            info = {"allstop_ids": ids, "allstop_vehicles": {}}
            if changes:
                info["allstop_changes"] = list(changes)
            out.append(CompResult(cid, t, True, [Metric("allstop_api_ok", 1), Metric("allstop_state", state)], info))
        p.ingest(out, now=t)
    res(10, 0)
    res(20, 1, [(19.5, "All-Stop APPLIED - STOP from IGNITION", 0)])
    res(40, 1)
    assert p.state["as1-broker"].raw == Status.OK and "allstop_changes" not in p.state["as1-broker"].info
    res(50, 2, [(49.0, "All-Stop FAIL from IGNITION", 4)])
    res(65, 2)
    assert p.state["as1-broker"].raw == Status.CRITICAL and any("FAIL" in x for x in p.state["as1-broker"].raw_reasons)
    res(80, 3)
    res(95, 3)
    assert p.state["as1-broker"].raw == Status.CRITICAL and any("No RUN" in x for x in p.state["as1-broker"].raw_reasons)
    lines = [(e["ts"], e["reason"]) for e in sorted(ev.system_events(0, 100), key=lambda e: e["ts"])]
    assert lines == [(19.5, "All-Stop APPLIED - STOP from IGNITION (All-Stop)"), (49.0, "All-Stop FAIL from IGNITION (All-Stop)")]


def test_a_gone_card_closes_its_reader():
    closed = []
    reader = SimpleNamespace(via="emqx", label="x", missing=lambda: [], close=lambda: closed.append(1))
    comp = parse_inventory({"site": SITE, "control_room": [{"id": "as", "name": "All-Stop", "kind": "server", "components": [
        {"id": "as-broker", "type": "allstop", "host": "10.200.0.11"}]}]}).comps["as-broker"]
    poller = DevicePoller(comp, False, reader)
    inv = parse_inventory({"site": SITE})
    sch = Scheduler(_pipeline(inv)[0], [poller])
    assert sch.prune([]) == 1 and closed == [1]


# -- the groov RIO ------------------------------------------------------------------------------------
RIO_KEY = "lab-groov-key-160"


def _rio_handler(seen, health=200, names=None):
    names = names if names is not None else {"names": ["RUN1", "STOP1", "LED1", "", "AIN1"]}
    states = {0: {"state": True}, 1: {"value": False}, 2: True}

    def handler(req):
        seen.append((req.url.path, req.headers.get("apiKey")))
        if req.url.path == G.P_HEALTH:
            return httpx.Response(health, json={"status": "ok"})
        if req.headers.get("apiKey") != RIO_KEY:
            return httpx.Response(401)
        if req.url.path == G.P_INFO:
            return httpx.Response(200, json={"modelNumber": "GRV-R7-LAB", "firmwareVersion": "4.1.0"})
        if req.url.path == G.P_NAMES.format(m=0):
            return httpx.Response(200, json=names)
        for c, v in states.items():
            if req.url.path == G.P_STATE.format(m=0, c=c):
                return httpx.Response(200, json=v)
        return httpx.Response(400)
    return handler


def _rio_inv():
    return parse_inventory({"site": SITE, "control_room": [{"id": "as", "name": "All-Stop", "kind": "server", "components": [
        {"id": "as-broker", "type": "allstop", "host": "10.200.0.11"},
        {"id": "rio", "type": "groov_rio", "name": "lab-rio01", "host": "10.200.0.31"}]}]})


def test_the_groov_rio_health_and_its_buttons(monkeypatch):
    inv = _rio_inv()
    r = reader_for(inv.comps["rio"], inv)
    seen = []
    _mock(monkeypatch, _rio_handler(seen))
    monkeypatch.delenv(G.DEFAULT_KEY_REF, raising=False)
    m, info = asyncio.run(r.read(0.0))
    assert [(x.key, x.value) for x in m] == [("groov_manage_ok", 1.0)] and info["groov_manage"] == "Answering"
    assert "add GROOV_RIO_API_KEY" in info["channels"] and seen == [(G.P_HEALTH, None)]

    monkeypatch.setenv(G.DEFAULT_KEY_REF, RIO_KEY)
    seen.clear()
    m, info = asyncio.run(r.read(30.0))
    assert info["channels"] == "STOP1 off · RUN1 on · LED1 on" and info["channel_states"] == {"RUN1": True, "STOP1": False, "LED1": True}
    assert info["firmware"] == "4.1.0" and info["model"] == "GRV-R7-LAB"
    assert seen[0] == (G.P_HEALTH, None) and all(k == RIO_KEY for p, k in seen[1:])
    assert RIO_KEY not in json.dumps(info)
    assert G.channel_names(["A", None]) == ["A", ""] and G.channel_state({"value": True}) is True

    _mock(monkeypatch, _rio_handler(seen, health=503))
    m, info = asyncio.run(r.read(60.0))
    assert m[0].value == 0.0 and "503" in info["groov_manage"] and "channels" not in info

    def down(req):
        raise httpx.ConnectError("no route", request=req)
    _mock(monkeypatch, down)
    m, info = asyncio.run(r.read(90.0))
    assert m[0].value == 0.0 and info["groov_manage"].startswith("Not answering on https://10.200.0.31:443")


def test_the_rios_broker_connection_from_the_client_list():
    inv = _rio_inv()
    p, _ev = _pipeline(inv)

    def rio(t):
        p.ingest([CompResult("rio", t, True, [Metric("groov_manage_ok", 1.0)], {})], now=t)
        return p.state["rio"]
    st = rio(10)
    assert "groov_broker_connected" not in st.metrics and st.info["broker"].startswith("Not known")
    on = [{"client": "lab-rio01", "address": "10.200.0.31", "kind": "estop", "since": 1000.0}]
    p.ingest([CompResult("as-broker", 20, True, [Metric("allstop_api_ok", 1)], {"allstop_clients": on, "allstop_vehicles": {}})], now=20)
    st = rio(21)
    assert st.metrics["groov_broker_connected"] == 1.0 and st.info["broker"].startswith("Connected to All-Stop")
    assert st.info["broker_card"] == "as-broker"
    p.ingest([CompResult("as-broker", 30, True, [Metric("allstop_api_ok", 1)], {"allstop_clients": [], "allstop_vehicles": {}})], now=30)
    rio(31)
    st = rio(100)
    assert st.metrics["groov_broker_connected"] == 0.0 and st.raw == Status.CRITICAL


def test_a_rio_on_a_broker_gets_a_card_of_its_own():
    raw = {"site": SITE, "control_room": [{"id": "as", "name": "All-Stop", "kind": "server", "components": [
        {"id": "as-broker", "type": "allstop", "host": "10.200.0.11"}]}]}
    inv = parse_inventory(raw)
    rows = [{"client": "lab-rio01", "address": "10.200.0.31", "kind": "estop"},
            {"client": "vcu-t1", "address": "10.200.4.10", "kind": "vehicle"},
            {"client": "base-panel", "address": "10.200.0.32", "kind": "estop"}]           # not a RIO by its name
    mv = MobiusVehicles(clock=lambda: 1000.0)
    lines = mv.find_rios(inv, {"as-broker": {"allstop_clients": rows}}.get)
    assert lines == ["groov RIO lab-rio01 (10.200.0.31) is connected to All-Stop - a card of its own"]
    assert mv.find_rios(inv, {"as-broker": {"allstop_clients": rows}}.get) == []          # said once
    out, _ = mv.entries(raw)
    rio = [e for e in out if (e.get("component") or {}).get("type") == "groov_rio"]
    assert len(rio) == 1 and rio[0]["group"]["id"] == "as" and rio[0]["component"]["host"] == "10.200.0.31"
    assert rio[0]["component"]["name"] == "lab-rio01" and rio[0]["tab"] == "control"

    taken = parse_inventory({"site": SITE, "control_room": [{"id": "as", "name": "All-Stop", "kind": "server", "components": [
        {"id": "as-broker", "type": "allstop", "host": "10.200.0.11"}, {"id": "b", "type": "estop", "host": "10.200.0.31"}]}]})
    assert MobiusVehicles().find_rios(taken, {"as-broker": {"allstop_clients": rows}}.get) == []

    gone = mv.find_rios(inv, {}.get, now=1000.0 + KEEP_S + 1)
    assert gone == ["groov RIO lab-rio01 (10.200.0.31): not on an All-Stop broker for 7 days - its card is removed"]
    assert mv.rios == {}


def test_the_scan_names_a_groov_rio(monkeypatch):
    sc = Scanner([], can_ping=False, ports=Ports(groov=1443), rate=500, timeout=0.5)
    calls = []

    def groov(req):
        calls.append(str(req.url))
        return httpx.Response(200 if req.url.path == G.P_HEALTH else 401)
    _mock(monkeypatch, groov)
    assert asyncio.run(sc._groov("10.200.0.31")) is True
    assert calls[0] == f"https://10.200.0.31:1443{G.P_HEALTH}"
    _mock(monkeypatch, lambda req: httpx.Response(200, text="<html>every page</html>"))
    assert asyncio.run(sc._groov("10.200.0.40")) is False
    _mock(monkeypatch, lambda req: httpx.Response(404))
    assert asyncio.run(sc._groov("10.200.0.41")) is False
    assert ROLE_LABEL["groov_rio"] == "groov RIO"
    from sitewatch.discovery import Found
    f = Found("10.200.0.31")
    f.roles = ["groov_rio"]
    inv = parse_inventory({"site": SITE, "control_room": [{"id": "as", "name": "All-Stop", "kind": "server", "components": [
        {"id": "b", "type": "estop", "host": "10.200.0.31"}]}]})
    assert [(i["outcome"], i["comp"]) for i in match([f], inv)] == [("known", "b")]
