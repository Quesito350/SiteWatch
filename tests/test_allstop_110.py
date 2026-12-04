"""1.1.0 All-Stop status: the broker's EMQX API (a stand-in here) - which vehicles and base e-stops are connected,
how busy it is, the API refusing or not answering, and a vehicle connecting or dropping off as an Events line.
Made-up names and addresses only."""

import asyncio

import httpx
import pytest

from sitewatch import httpclient
from sitewatch.drivers import allstop as A
from sitewatch.drivers.readers import reader_for
from sitewatch.events import EventStore
from sitewatch.inventory import parse_inventory
from sitewatch.model import CompResult, Metric, Status
from sitewatch.pipeline import Pipeline
from sitewatch.rules import RuleSet, load_rules
from sitewatch.tsdb import MemoryTSDB

INV = {
    "site": {"id": "lab", "name": "Lab"},
    "control_room": [{"id": "allstop", "name": "All-Stop", "kind": "server", "components": [
        {"id": "allstop-broker", "type": "allstop", "host": "10.200.0.11", "checks": ["tcp:1883"]}]}],
    "vehicles": [
        {"id": "grader-3", "name": "Grader 3", "mobius_asset": "Grader3", "components": [
            {"id": "grader-3-radio", "type": "rajant", "host": "10.200.254.21"}]},
        {"id": "tractor-7", "name": "Tractor 7", "components": [{"id": "tractor-7-radio", "type": "rajant", "host": "10.200.254.27"}]},
        {"id": "loader-5", "name": "Loader 5", "components": [{"id": "loader-5-radio", "type": "rajant", "host": "10.200.254.30"}]},
    ],
}
KEY, SECRET = "lab-emqx-key", "lab-emqx-secret-value"
CLIENTS = [
    {"clientid": "vcu-a1b2", "username": "", "ip_address": "10.200.254.21", "connected": True,
     "connected_at": "2026-12-02T13:42:00.000+00:00", "recv_msg": 100, "send_msg": 5},                 # by address
    {"clientid": "TRACTOR7-VCU", "username": "", "ip_address": "10.200.9.9", "connected": True,
     "connected_at": "2026-12-02T13:50:00Z", "recv_msg": 7, "send_msg": 1},                          # by name
    {"clientid": "groov-rio-north", "username": "", "ip_address": "10.200.0.40", "connected": True,
     "connected_at": "2026-12-02T12:00:00Z", "recv_msg": 0, "send_msg": 900},                        # base e-stop
    {"clientid": "ignition-gw", "username": "", "ip_address": "10.200.0.11", "connected": True,
     "connected_at": "2026-12-02T12:00:00Z", "recv_msg": 50, "send_msg": 50},
    {"clientid": "laptop-test", "username": "casey", "ip_address": "10.200.0.99", "connected": False},  # gone
]


def _fake(monkeypatch, handler):
    monkeypatch.setattr(httpclient, "client", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                                                              auth=kw.get("auth")))


def _reader(monkeypatch):
    monkeypatch.setenv(A.DEFAULT_KEY_REF, KEY)
    monkeypatch.setenv(A.DEFAULT_SECRET_REF, SECRET)
    inv = parse_inventory(INV)
    return inv, reader_for(inv.comps["allstop-broker"], inv)


def test_who_is_connected(monkeypatch):
    inv, r = _reader(monkeypatch)
    seen, msgs = [], iter([1000.0, 1600.0])

    def handler(req):
        seen.append((req.url.path, dict(req.url.params), req.headers.get("authorization", "")))
        if req.url.path == "/api/v5/clients":
            page = int(req.url.params["page"])
            rows = CLIENTS[:3] if page == 1 else CLIENTS[3:]
            return httpx.Response(200, json={"data": rows, "meta": {"page": page, "limit": 500, "hasnext": page == 1}})
        if req.url.path == "/api/v5/metrics":
            return httpx.Response(200, json=[{"messages.received": next(msgs), "messages.sent": 0}])
        return httpx.Response(404)
    _fake(monkeypatch, handler)
    assert isinstance(r, A.AllStopReader) and r.base == "http://10.200.0.11:18083"
    metrics, info = asyncio.run(r.read(0))
    m = {x.name: x.value for x in metrics}
    assert m == {"allstop_api_ok": 1, "allstop_clients": 4, "allstop_vehicles": 2, "allstop_estops": 1}
    assert set(info["allstop_vehicles"]) == {"grader-3", "tractor-7"} and info["allstop_vehicles"]["grader-3"]["name"] == "Grader 3"
    kinds = [(c["kind"], c["vehicle"]) for c in info["allstop_clients"]]
    assert kinds == [("vehicle", "grader-3"), ("vehicle", "tractor-7"), ("estop", None), ("ignition", None)]
    import datetime as dt
    assert info["allstop_vehicles"]["grader-3"]["since"] == dt.datetime(2026, 12, 2, 13, 42, tzinfo=dt.timezone.utc).timestamp()
    assert [p for p, _q, _a in seen] == ["/data/status/trial", "/api/v5/clients", "/api/v5/clients", "/api/v5/metrics",
                                         "/api/v5/license"]                          # 1.3.0: the licenses too
    assert all(a.startswith("Basic ") for p, _q, a in seen if p.startswith("/api/"))  # the API key, as EMQX wants it
    assert seen[0][2] == ""                                                         # Ignition: no login at all
    assert info["license_emqx"].startswith("None - open-source") and info["license_ignition"].startswith("Not read")
    r.prev_msgs = (r.prev_msgs[0] - 60, r.prev_msgs[1])                          # a minute later
    metrics, _info = asyncio.run(r.read(60))
    assert {x.name: x.value for x in metrics}["allstop_msgs_per_min"] == pytest.approx(600, rel=0.05)
    assert SECRET not in str(info) and KEY not in str(info)


def test_a_refused_key_and_no_answer_are_said(monkeypatch):
    inv, r = _reader(monkeypatch)
    _fake(monkeypatch, lambda req: httpx.Response(401))
    metrics, info = asyncio.run(r.read(0))
    assert metrics == [Metric("allstop_api_ok", 0.0)] and "refused the key (401)" in info["allstop_error"]

    def down(req):
        raise httpx.ConnectError("connection refused")
    _fake(monkeypatch, down)
    metrics, info = asyncio.run(r.read(0))
    assert metrics[0].value == 0 and "refused" in info["allstop_error"] and SECRET not in info["allstop_error"]
    monkeypatch.delenv(A.DEFAULT_SECRET_REF)        # 1.3.0: no key - the license is still read, the clients are a note
    metrics, info = asyncio.run(r.read(0))
    assert metrics == [] and "ALLSTOP_EMQX_SECRET" in info["allstop_note"] and info["allstop_clients"] == []
    assert r.missing() == [] and r.key_missing() == ["ALLSTOP_EMQX_SECRET"]


def test_the_card_goes_critical_and_vehicles_on_and_off_are_events():
    inv = parse_inventory(INV)
    ev = EventStore()
    ev.start_run(0, "t", "test")
    p = Pipeline(inv, RuleSet(load_rules()), MemoryTSDB(), ev, clock=lambda: 0)

    def res(t, ok=1, vehicles=None):
        info = {"allstop_vehicles": vehicles} if vehicles is not None else {}
        return [CompResult("allstop-broker", t, True, [Metric("allstop_api_ok", ok)], info)]
    p.ingest(res(10, vehicles={"grader-3": {"name": "Grader 3"}}), now=10)
    p.ingest(res(25, vehicles={"grader-3": {"name": "Grader 3"}, "loader-5": {"name": "Loader 5"}}), now=25)
    p.ingest(res(40, vehicles={"loader-5": {"name": "Loader 5"}}), now=40)
    texts = [e["reason"] for e in sorted(ev.system_events(0, 100), key=lambda e: e["ts"])]
    assert texts == ["All-Stop: Loader 5 connected", "All-Stop: Grader 3 dropped off"]       # none on the first read
    p.ingest(res(50, ok=0), now=50)
    assert p.state["allstop-broker"].status == Status.OK                                 # held a minute
    p.ingest(res(120, ok=0), now=120)
    assert p.state["allstop-broker"].status == Status.CRITICAL and "EMQX API: Not answering" in p.state["allstop-broker"].reasons[0]
