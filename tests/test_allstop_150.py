"""1.5.0: one All-Stop card per broker server (a second address of the same server - e.g. its WireGuard one - is shown
on the main card, found by the clients' ids and exact connect times), the bubble shows the one system the VCU uses
(All-Stop with its broker, or E-Stop with its base E-stop), the secrets.env lines left out (never a value), the scan
naming an EMQX broker, and the clash hint for one vehicle under two Mobius names. Made-up names and addresses only."""

import asyncio
import json
import socket
import time
from types import SimpleNamespace

import httpx
import yaml

from sitewatch import httpclient
from sitewatch.discovery import ROLE_LABEL, Ports, Scanner, match
from sitewatch.drivers import allstop as A
from sitewatch.drivers.mobius_map import normalise
from sitewatch.drivers.readers import reader_for
from sitewatch.drivers.vcu_settings import VcuSettings
from sitewatch.events import EventStore
from sitewatch.found import load_site_inventory
from sitewatch.history import History
from sitewatch.inventory import parse_inventory
from sitewatch.mobius_vehicles import MobiusVehicles, stop_mode
from sitewatch.model import CompResult, Metric
from sitewatch.pipeline import Pipeline
from sitewatch.positions import VehiclePositions
from sitewatch.rules import RuleSet, load_rules
from sitewatch.tsdb import MemoryTSDB

from .fake_devices import FakeHttp
from .test_discovery import _free
from .test_vcu_130 import VS

KEY, SECRET = "lab-emqx-key-150", "lab-emqx-secret-150"
CLIENTS = [
    {"clientid": "ignition-engine", "ip_address": "10.200.0.11", "connected": True,
     "connected_at": "2026-12-16T06:59:01.123+00:00", "recv_msg": 5, "send_msg": 900},
    {"clientid": "vcu-t1", "ip_address": "10.200.4.10", "connected": True,
     "connected_at": "2026-12-16T07:10:44.456+00:00", "recv_msg": 90, "send_msg": 3},
]
OTHER = [dict(c, connected_at="2026-12-16T08:00:00.000+00:00") for c in CLIENTS]      # same ids, other connect times
HAND = [{"id": "as", "name": "All-Stop", "kind": "server", "components": [
    {"id": "as-broker", "type": "allstop", "host": "10.200.0.11"}]}]


def _fleet(now, vcus):
    vs = VcuSettings(normalise(VS), "Vehicle")
    vs.vcus = {name: {"vehicle": name, "ident": {}, "t": now, **vals} for name, vals in vcus.items()}
    vs.at = now
    ident = {name: {"ip": f"10.200.4.{10 + i}", "t": now} for i, name in enumerate(vcus)}
    return SimpleNamespace(positions=VehiclePositions(), identity=ident, settings=vs)


def _site(tmp_path, control=()):
    path = tmp_path / "inventory.yaml"
    path.write_text(yaml.safe_dump({"site": {"id": "lab", "name": "Lab"}, "control_room": list(control)}), encoding="utf-8")
    return path, tmp_path / "data"


def _find(tree, cid):
    if isinstance(tree, dict):
        if tree.get("id") == cid:
            return tree
        tree = list(tree.values())
    if isinstance(tree, list):
        for x in tree:
            got = _find(x, cid)
            if got is not None:
                return got
    return None


# -- one card per server ---------------------------------------------------------------------------
def test_the_fingerprint_is_the_clients_ids_and_connect_times():
    ids = A.fingerprint(CLIENTS)
    assert len(ids) == 2 and all(len(x) == 12 for x in ids)
    assert not any("vcu-t1" in x or "2026" in x for x in ids)                     # a hash, not the ids themselves
    assert A.same_server(ids, A.fingerprint(list(reversed(CLIENTS)) + [{"clientid": "x", "connected_at": "y"}]))
    assert not A.same_server(ids, A.fingerprint(OTHER))                           # same ids, other connect times
    assert not A.same_server(ids, []) and not A.same_server([], []) and A.fingerprint([{"clientid": "x"}]) == []


def test_a_vcu_card_folds_into_the_hand_added_card(tmp_path):
    now = time.time()
    path, data = _site(tmp_path, HAND)
    mv = MobiusVehicles(data)
    assert mv.update(_fleet(now, {
        "Tractor A": {"allstop_on": 1.0, "allstop_ip": "10.200.9.8", "estop_ip": "10.200.254.41"},
        "Tractor B": {"allstop_on": 1.0, "allstop_ip": "10.200.9.8"},
        "Grader C": {"allstop_on": 1.0, "allstop_ip": "10.200.0.11"},
        "Truck D": {"allstop_on": 0.0, "allstop_ip": "", "estop_ip": "10.200.254.40"}}), now)
    inv, _b, changes = load_site_inventory(path, data, mobius=mv)
    assert "allstop-10-200-9-8-broker" in inv.comps and mv.broker_cards == {"allstop-10-200-9-8-broker": "10.200.9.8"}
    assert "Added from the VCUs' settings in Mobius: the All-Stop broker at 10.200.9.8 (2 vehicles use it)" in changes

    # the copy logs nothing twice while it is still a card of its own (before the runtime folds it)
    ev = EventStore()
    ev.start_run(0, "t", "test")
    p = Pipeline(inv, RuleSet(load_rules()), MemoryTSDB(), ev, clock=lambda: 0)
    p.auto_broker = lambda cid: cid in mv.broker_cards
    ids = A.fingerprint(CLIENTS)

    def res(t, vehicles):
        info = {"allstop_ids": ids, "allstop_vehicles": vehicles}
        return [CompResult(cid, t, True, [Metric("allstop_api_ok", 1)], dict(info))
                for cid in ("allstop-10-200-9-8-broker", "as-broker")]          # the copy's result first
    p.ingest(res(10, {"mobius-grader-c": {"name": "Grader C"}}), now=10)
    p.ingest(res(25, {"mobius-grader-c": {"name": "Grader C"}, "mobius-tractor-a": {"name": "Tractor A"}}), now=25)
    assert [e["reason"] for e in ev.system_events(0, 100)] == ["All-Stop: Tractor A connected"]
    assert p.state["allstop-10-200-9-8-broker"].info["allstop_same_as"] == "All-Stop (10.200.0.11)"
    assert p.state["as-broker"].info["allstop_same_as"] == ""
    assert "allstop_ids" not in p.state["as-broker"].public()["i"]               # compared here, never sent

    info = {cid: {"allstop_ids": ids} for cid in ("as-broker", "allstop-10-200-9-8-broker")}
    lines = mv.same_brokers(inv, info.get, now)
    assert lines == ["All-Stop: 10.200.9.8 is the same broker as 10.200.0.11 (its WireGuard address) - shown on one card"]
    assert mv.brokers["10.200.9.8"]["main"] == "10.200.0.11"
    assert MobiusVehicles(data).brokers["10.200.9.8"]["main"] == "10.200.0.11"  # kept over a restart

    inv, _b, changes = load_site_inventory(path, data, mobius=mv)
    assert "allstop-10-200-9-8" not in inv.groups and mv.broker_cards == {}
    also = [{"host": "10.200.9.8", "vehicles": ["Tractor A", "Tractor B"]}]
    assert inv.comps["as-broker"].model_extra["also_at"] == also
    assert _find(inv.public_tree(), "as-broker")["also_at"] == also
    assert mv.same_brokers(inv, {"as-broker": {"allstop_ids": ids}}.get, now) == []       # said once

    hist = History(inv, RuleSet(load_rules()), MemoryTSDB(), EventStore())
    hop = hist.path("mobius-tractor-a")[-1]                       # names the 2nd address: links to the main card
    assert hop["label"] == "All-Stop" and hop["comps"] == ["as-broker"]
    assert hop["parts"] == [{"label": "All-Stop", "host": "10.200.9.8", "comp": "as-broker", "main": "10.200.0.11"}]
    assert hist.path("mobius-grader-c")[-1]["parts"][0]["main"] is None
    hop = hist.path("mobius-truck-d")[-1]
    assert hop["label"] == "E-Stop" and hop["comps"] == ["mobius-truck-d-estop"]
    assert not any(c.type == "estop" and c.host == "10.200.254.41" for c in inv.comps.values())   # Tractor A: All-Stop


def test_no_fold_without_the_key_or_with_other_connect_times(tmp_path):
    now = time.time()
    path, data = _site(tmp_path, HAND)
    mv = MobiusVehicles(data)
    mv.update(_fleet(now, {"Tractor A": {"allstop_on": 1.0, "allstop_ip": "10.200.9.8"}}), now)
    inv, _b, _c = load_site_inventory(path, data, mobius=mv)
    ids = A.fingerprint(CLIENTS)
    no_key = {"as-broker": {"allstop_ids": ids}, "allstop-10-200-9-8-broker": {"allstop_ids": []}}
    other = {"as-broker": {"allstop_ids": ids}, "allstop-10-200-9-8-broker": {"allstop_ids": A.fingerprint(OTHER)}}
    assert mv.same_brokers(inv, no_key.get, now) == [] and mv.same_brokers(inv, other.get, now) == []
    assert mv.same_brokers(inv, lambda cid: None, now) == [] and mv.brokers == {}
    assert "allstop-10-200-9-8" in load_site_inventory(path, data, mobius=mv)[0].groups


def test_two_vcu_cards_the_address_more_vcus_use_is_main(tmp_path):
    now = time.time()
    path, data = _site(tmp_path)
    mv = MobiusVehicles(data)
    mv.update(_fleet(now, {"Grader C": {"allstop_on": 1.0, "allstop_ip": "10.200.0.11"},
                           "Grader E": {"allstop_on": 1.0, "allstop_ip": "10.200.0.11"},
                           "Tractor A": {"allstop_on": 1.0, "allstop_ip": "10.200.9.8"}}), now)
    inv, _b, _c = load_site_inventory(path, data, mobius=mv)
    assert inv.groups["allstop-10-200-0-11"].name == "All-Stop 10.200.0.11"       # two brokers: named by address
    ids = A.fingerprint(CLIENTS)
    lines = mv.same_brokers(inv, lambda cid: {"allstop_ids": ids}, now)
    assert lines == ["All-Stop: 10.200.9.8 is the same broker as 10.200.0.11 (its WireGuard address) - shown on one card"]
    inv, _b, _c = load_site_inventory(path, data, mobius=mv)
    assert "allstop-10-200-9-8" not in inv.groups and inv.groups["allstop-10-200-0-11"].name == "All-Stop"
    assert inv.comps["allstop-10-200-0-11-broker"].model_extra["also_at"] == [{"host": "10.200.9.8", "vehicles": ["Tractor A"]}]


def test_two_hand_added_cards_get_a_note_and_events_once():
    inv = parse_inventory({"site": {"id": "lab", "name": "Lab"}, "control_room": [
        {"id": "as1", "name": "All-Stop", "kind": "server", "components": [
            {"id": "as1-broker", "type": "allstop", "host": "10.200.0.11"}]},
        {"id": "as2", "name": "All-Stop WG", "kind": "server", "components": [
            {"id": "as2-broker", "type": "allstop", "host": "10.200.9.8"}]}]})
    ev = EventStore()
    ev.start_run(0, "t", "test")
    p = Pipeline(inv, RuleSet(load_rules()), MemoryTSDB(), ev, clock=lambda: 0)
    ids = A.fingerprint(CLIENTS)

    def res(t, vehicles):
        return [CompResult(cid, t, True, [Metric("allstop_api_ok", 1)], {"allstop_ids": ids, "allstop_vehicles": vehicles})
                for cid in ("as1-broker", "as2-broker")]
    p.ingest(res(10, {}), now=10)
    p.ingest(res(25, {"loader-5": {"name": "Loader 5"}}), now=25)
    p.ingest(res(40, {}), now=40)
    assert [e["reason"] for e in sorted(ev.system_events(0, 100), key=lambda e: e["ts"])] == \
        ["All-Stop: Loader 5 connected", "All-Stop: Loader 5 dropped off"]
    assert p.state["as2-broker"].info["allstop_same_as"] == "All-Stop (10.200.0.11)"
    assert p.state["as1-broker"].info["allstop_same_as"] == ""
    mv = MobiusVehicles()
    assert mv.same_brokers(inv, lambda cid: {"allstop_ids": ids}) == []          # cards added by hand: never merged


def _mock(monkeypatch, handler):
    monkeypatch.setattr(httpclient, "client", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                                                              auth=kw.get("auth")))


def test_the_second_address_is_read_again_and_split_off(monkeypatch):
    monkeypatch.setenv(A.DEFAULT_KEY_REF, KEY)
    monkeypatch.setenv(A.DEFAULT_SECRET_REF, SECRET)
    also = [{"host": "10.200.9.8", "vehicles": ["Tractor A"]}]
    inv = parse_inventory({"site": {"id": "lab", "name": "Lab"}, "control_room": [dict(HAND[0], components=[
        {"id": "as-broker", "type": "allstop", "host": "10.200.0.11", "also_at": also}])]})
    r = reader_for(inv.comps["as-broker"], inv)
    wg = {"rows": CLIENTS, "down": False, "asked": 0}

    def handler(req):
        if req.url.path == "/api/v5/clients":
            if req.url.host == "10.200.9.8":
                wg["asked"] += 1
                if wg["down"]:
                    raise httpx.ConnectError("no route", request=req)
                rows = wg["rows"]
            else:
                rows = CLIENTS
            return httpx.Response(200, json={"data": rows, "meta": {"page": 1, "limit": 100, "hasnext": False}})
        if req.url.path == "/api/v5/metrics":
            return httpx.Response(200, json=[{"messages.received": 10, "messages.sent": 0}])
        return httpx.Response(404)
    _mock(monkeypatch, handler)

    def read(t):
        return asyncio.run(r.read(t))[1]
    info = read(1000.0)
    assert info["allstop_ids"] == A.fingerprint(CLIENTS)
    row = info["allstop_also"][0]
    assert row["host"] == "10.200.9.8" and row["vehicles"] == ["Tractor A"] and row["same"] is True
    assert row["checked"] and row["different"] == 0 and row["down_since"] is None
    assert read(1300.0)["allstop_also"][0]["same"] is True and wg["asked"] == 1          # every 10 minutes only
    wg["rows"] = OTHER
    assert read(1700.0)["allstop_also"][0]["different"] == 1
    info = read(2400.0)
    assert info["allstop_also"][0]["same"] is False and info["allstop_also"][0]["different"] == 2

    mv = MobiusVehicles()
    mv.brokers = {"10.200.9.8": {"main": "10.200.0.11", "since": 0}}
    assert mv.same_brokers(inv, {"as-broker": {"allstop_ids": [], "allstop_also": [dict(row, different=1)]}}.get) == []
    assert mv.same_brokers(inv, {"as-broker": info}.get) == \
        ["All-Stop: 10.200.9.8 answers as a different broker from 10.200.0.11 - a card of its own again"]
    assert mv.brokers == {}

    wg["down"] = True                                             # not answering: kept, said on the card
    row = read(3100.0)["allstop_also"][0]
    assert row["down_since"] and row["error"] and row["different"] == 2
    r.set_also([])
    assert read(4000.0)["allstop_also"] == [] and wg["asked"] == 4

    monkeypatch.delenv(A.DEFAULT_KEY_REF)
    info = read(5000.0)
    assert info["allstop_ids"] == [] and "no restart needed" in info["allstop_note"]


# -- the bubble: the system the VCU uses -----------------------------------------------------------
def test_the_stop_mode_follows_the_vcus_all_stop_setting():
    assert stop_mode(1.0, "10.200.0.11", "10.200.254.40") == "allstop"
    assert stop_mode(1.0, "", "10.200.254.40") is None                          # on, but no broker
    assert stop_mode(0.0, "10.200.0.11", "10.200.254.40") == "estop"
    assert stop_mode(0.0, "10.200.0.11", None) is None
    assert stop_mode(None, "10.200.0.11", "10.200.254.40") == "estop"            # not in Mobius: the base E-stop
    assert stop_mode(None, "10.200.0.11", "") == "allstop" and stop_mode(None, None, None) is None


def test_vehicles_whose_setting_is_unknown(tmp_path):
    now = time.time()
    path, data = _site(tmp_path)
    mv = MobiusVehicles(data)
    mv.update(_fleet(now, {"Unit U1": {"allstop_ip": "10.200.0.11", "estop_ip": "10.200.254.40"},
                           "Unit U2": {"allstop_ip": "10.200.0.11"},
                           "Unit U3": {"allstop_on": 1.0, "allstop_ip": "", "estop_ip": ""}}), now)
    inv, _b, _c = load_site_inventory(path, data, mobius=mv)
    g = inv.groups
    assert (g["mobius-unit-u1"].allstop, g["mobius-unit-u1"].estop_base) == (None, "10.200.254.40")
    assert (g["mobius-unit-u2"].allstop, g["mobius-unit-u2"].estop_base) == ("10.200.0.11", None)
    assert (g["mobius-unit-u3"].allstop, g["mobius-unit-u3"].estop_base) == (None, None)
    hist = History(inv, RuleSet(load_rules()), MemoryTSDB(), EventStore())
    assert hist.safety_hop(g["mobius-unit-u3"]) is None


def test_the_bubble_from_the_inventorys_fields():
    inv = parse_inventory({"site": {"id": "lab", "name": "Lab"},
        "control_room": [dict(HAND[0], components=[{"id": "as-broker", "type": "allstop", "host": "10.200.0.11",
                                                    "also_at": [{"host": "10.200.9.8", "vehicles": ["V2"]}]}])],
        "vehicles": [
            {"id": "v1", "name": "V1", "allstop": "10.200.0.11", "components": [{"id": "v1-r", "type": "rajant", "host": "10.200.4.1"}]},
            {"id": "v2", "name": "V2", "allstop": "10.200.9.8", "components": [{"id": "v2-r", "type": "rajant", "host": "10.200.4.2"}]},
            {"id": "v3", "name": "V3", "estop_base": "10.200.254.40", "components": [
                {"id": "v3-r", "type": "rajant", "host": "10.200.4.3"},
                {"id": "v3-estop", "type": "estop", "host": "10.200.254.40", "optional": True}]},
            {"id": "v4", "name": "V4", "allstop": "off", "estop_base": "10.200.254.40",          # from before 1.5.0
             "components": [{"id": "v4-r", "type": "rajant", "host": "10.200.4.4"}]},
            {"id": "v5", "name": "V5", "components": [{"id": "v5-r", "type": "rajant", "host": "10.200.4.5"}]}]})
    hist = History(inv, RuleSet(load_rules()), MemoryTSDB(), EventStore())
    hop = {g: hist.safety_hop(inv.groups[g]) for g in ("v1", "v2", "v3", "v4", "v5")}
    assert hop["v1"]["label"] == "All-Stop" and hop["v1"]["parts"][0]["main"] is None and hop["v1"]["comps"] == ["as-broker"]
    assert hop["v2"]["parts"] == [{"label": "All-Stop", "host": "10.200.9.8", "comp": "as-broker", "main": "10.200.0.11"}]
    assert hop["v3"]["label"] == "E-Stop" and hop["v3"]["parts"][0]["label"] == "E-Stop base" and hop["v3"]["comps"] == ["v3-estop"]
    assert hop["v4"]["label"] == "E-Stop" and hop["v4"]["comps"] == ["v3-estop"]
    assert hop["v5"] is None and len(hop["v1"]["parts"]) == 1
    assert hist.by_address("10.200.9.8", typ="allstop").id == "as-broker"


# -- secrets.env lines left out ----------------------------------------------------------------------
def test_skipped_secrets_lines_are_said_and_never_a_value(tmp_path, monkeypatch):
    from sitewatch.config import load_secrets_file, secrets_file_report
    from sitewatch.web.admin import secrets_file
    f = tmp_path / "secrets.env"
    f.write_text("# the All-Stop key\n"
                 "Estop AUTH=made-up-value-one\n"
                 "madeUpPastedValueTwo0123456789\n"
                 "EMPTY_ONE=\n"
                 "ALLSTOP_EMQX_KEY=made-up-value-three\n"
                 "ALLSTOP_EMQX_KEY=made-up-value-four\n"
                 "allstop_emqx_secret=made-up-value-five\n"
                 "xK9fQ2mLp8vR4tZ7wB3nC6=made-up-value-six\n", encoding="utf-8")
    skipped = []
    vals = load_secrets_file(f, skipped)
    assert vals == {"ALLSTOP_EMQX_KEY": "made-up-value-four"}
    assert [(x["line"], x["kind"]) for x in skipped] == [(2, "name"), (3, "no_equals"), (4, "empty"), (6, "repeat"),
                                                          (7, "name"), (8, "name")]
    assert skipped[0]["name"] == "Estop AUTH" and skipped[4]["name"] is None and skipped[5]["name"] is None
    monkeypatch.setenv("SITEWATCH_SECRETS", str(f))
    names = [{"name": "ALLSTOP_EMQX_KEY"}, {"name": "ALLSTOP_EMQX_SECRET"}]
    got = secrets_file(None, names)
    assert got["read"] and got["names"] == 1 and got["error"] == ""
    assert got["skipped"] == [
        "Line 2: 'Estop AUTH' isn't one SiteWatch reads - names are capital letters, digits and _ (e.g. ALLSTOP_EMQX_KEY)"
        " - the line is skipped",
        "Line 3: no '=' - the line is skipped (its text isn't shown: it could be a secret)",
        "Line 4: EMPTY_ONE has nothing after '=' - skipped",
        "Line 6: ALLSTOP_EMQX_KEY is on line 5 too - the last one counts",
        "Line 7: the name isn't one SiteWatch reads - names are capital letters, digits and _ (it looks like "
        "ALLSTOP_EMQX_SECRET) - the line is skipped",
        "Line 8: the name isn't one SiteWatch reads - names are capital letters, digits and _ (e.g. ALLSTOP_EMQX_KEY)"
        " - the line is skipped"]
    text = json.dumps([skipped, secrets_file_report(), got])
    assert "made-up" not in text and "madeUp" not in text and "xK9f" not in text and "allstop_emqx_secret" not in text

    u = tmp_path / "utf16.env"
    u.write_bytes("ALLSTOP_EMQX_KEY=made-up\r\n".encode("utf-16"))
    monkeypatch.setenv("SITEWATCH_SECRETS", str(u))
    got = secrets_file(None, names)
    assert not got["read"] and "save it as UTF-8" in got["error"] and got["skipped"] == []
    monkeypatch.setenv("SITEWATCH_SECRETS", str(tmp_path / "nowhere.env"))
    assert secrets_file(None, names)["error"] == "secrets.env was not found"


# -- the scan names an EMQX broker -------------------------------------------------------------------
def test_the_scan_names_an_emqx_broker():
    P = Ports(mobius=_free(), influx=_free(), ntrip=_free(), modbus=_free(), snmp=_free(socket.SOCK_DGRAM),
              netbios=_free(socket.SOCK_DGRAM), allstop=_free(), extra=())
    status = b"Node 'emqx@127.0.0.1' 5.8.0 is started\nemqx is running"
    emqx = FakeHttp({("GET", "/status"): lambda _h, _b: (200, {"Content-Type": "text/plain"}, status)},
                    host="127.0.0.6", port=P.allstop)
    web = FakeHttp({("GET", "/status"): lambda _h, _b: (200, {}, b"OK")}, host="127.0.0.7", port=P.allstop)
    sc = Scanner([], can_ping=False, ports=P, rate=500, timeout=0.5)

    async def go():
        return await sc._identify("127.0.0.6", set()), await sc._identify("127.0.0.7", set())
    try:
        broker, plain = asyncio.run(go())
    finally:
        emqx.close()
        web.close()
    assert broker.roles == ["allstop"] and f"EMQX on port {P.allstop} (All-Stop broker)" in broker.how
    assert plain.roles == [] and P.allstop in plain.ports and ROLE_LABEL["allstop"] == "All-Stop broker (EMQX)"
    inv = parse_inventory({"site": {"id": "lab", "name": "Lab"}, "control_room": [dict(HAND[0], components=[
        {"id": "as-broker", "type": "allstop", "host": "127.0.0.6"}])]})
    assert [(i["type"], i["outcome"], i["comp"]) for i in match([broker], inv)] == [("allstop", "known", "as-broker")]
    assert match([broker], parse_inventory({"site": {"id": "lab", "name": "Lab"}}))[0]["outcome"] == "new"


# -- one vehicle under two Mobius names -----------------------------------------------------------------
def test_the_clash_hint_when_both_use_one_base_estop():
    now = time.time()
    vs = VcuSettings(normalise(VS), "Vehicle")
    vs.vcus = {k: {"vehicle": name, "ident": {}, "t": now, "subsystem_id": sub, "estop_ip": est}
               for k, name, sub, est in (("a", "Hauler 4", 123.0, "10.200.254.66"), ("b", "Hauler 4_SN1", 123.0, "10.200.254.66"),
                                         ("c", "Sweeper 1", 77.0, "10.200.254.55"), ("d", "Trailer 2", 77.0, "10.200.254.58"),
                                         ("e", "Dozer 1", 30.0, None), ("f", "Dozer 2", 30.0, "10.200.254.70"))}
    cl = {x["value"]: x for x in vs.clashes()}
    assert cl["123"]["same_base"] == "10.200.254.66" and "same_base" not in cl["77"] and "same_base" not in cl["30"]
    assert vs.text(cl["123"]) == ("Subsystem ID 123 is on 2 vehicles' VCUs: Hauler 4, Hauler 4_SN1 - both use base E-stop "
                                  "10.200.254.66: probably one vehicle under two Mobius names (the old name can be retired "
                                  "in Mobius)")
    assert vs.text(cl["77"]) == "Subsystem ID 77 is on 2 vehicles' VCUs: Sweeper 1, Trailer 2"


def test_the_admin_page_says_which_inventory_is_loaded(tmp_path):
    from sitewatch.importers.build import inventory_yaml
    from sitewatch.web.admin import inventory_file
    p = tmp_path / "inventory.yaml"
    p.write_text(inventory_yaml({"site": {"id": "lab", "name": "Lab"}}, "Lab devices.xlsx"), encoding="utf-8")
    vs = VcuSettings(normalise(VS), "Vehicle")
    vs.vcus = {"a": {"vehicle": "Hauler 4", "ident": {}, "t": 0.0}}
    got = inventory_file(SimpleNamespace(settings=SimpleNamespace(inventory=p), fleet=SimpleNamespace(settings=vs)))
    assert got["source"] == "Lab devices.xlsx" and len(got["generated"]) == 16
    assert got["vcu_settings"] == {"enabled": True, "vcus": 1}
    p.write_text("site: {id: lab, name: Lab}\n", encoding="utf-8")
    got = inventory_file(SimpleNamespace(settings=SimpleNamespace(inventory=p), fleet=None))
    assert got == {"generated": None, "source": None, "vcu_settings": None}
