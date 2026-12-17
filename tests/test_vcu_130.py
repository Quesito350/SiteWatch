"""1.3.0: each VCU's settings from Mobius (the map's vcu_setting values) - one subsystem ID or DKS on two vehicles'
VCUs, two VCUs under one vehicle name, the simulator's left out, a login setting never asked for; the E-Stop /
All-Stop bubble's devices and the All-Stop card; the All-Stop's licenses; a vehicle's network set by an admin.
Made-up names, tables, settings and addresses only."""

import asyncio
import datetime as dt
import json
import time
from types import SimpleNamespace

import httpx
import yaml
from fastapi.testclient import TestClient

from sitewatch import httpclient
from sitewatch.drivers import allstop as A
from sitewatch.drivers.influx import InfluxClient
from sitewatch.drivers.mobius import MobiusPoller
from sitewatch.drivers.mobius_map import normalise
from sitewatch.drivers.readers import reader_for
from sitewatch.drivers.vcu_settings import VcuSettings, address, matches, safe
from sitewatch.events import EventStore
from sitewatch.found import load_site_inventory, merge_added
from sitewatch.history import History
from sitewatch.importers.build import build_inventory
from sitewatch.importers.sheet import Sheet
from sitewatch.inventory import parse_inventory
from sitewatch.mobius_vehicles import MobiusVehicles
from sitewatch.model import CompResult, Metric, Status
from sitewatch.pipeline import Pipeline
from sitewatch.positions import VehiclePositions
from sitewatch.rules import RuleMemory, RuleSet, load_rules
from sitewatch.tsdb import MemoryTSDB
from sitewatch.web.app import create_app

from .fake_devices import FakeInflux
from .test_discovery import HDR, PW, _live

T, K = "Unit Config", "SettingKey"
VS = {"subsystem_id": {"measurement": T, "field": "Num", "key_tag": K, "keys": ["Unit/core.subsys"]},
      "dks": {"measurement": T, "field": "Num", "key_tag": K, "keys": "Unit/core.dks"},            # comma text works too
      "allstop_on": {"measurement": T, "field": "Num", "key_tag": K, "keys": ["Unit/Safety.on", "Unit/safety.enable"]},
      "allstop_ip": {"measurement": T, "field": "Text", "key_tag": K, "keys": ["Unit/Safety.broker"]},
      "estop_ip": {"measurement": T, "field": "Text", "key_tag": K,
                   "keys": ["Unit/Safety.baseStop", "Unit/Safety.password"]}}       # a login name: never asked for
PRE = "Group.Config."


def _vcu(now, vehicle, hw, age=60, **vals):
    keys = {"subsys": "core.subsys", "dks": "core.dks", "on": "Safety.on", "broker": "Safety.broker", "estop": "Safety.baseStop"}
    out = []
    for k, v in vals.items():
        field = "Text" if k in ("broker", "estop") else "Num"
        out.append((now - age, {"Vehicle": vehicle, "Hw": hw, K: PRE + "Unit/" + keys[k]}, {field: v}))
    return out


def _table(now):
    pts = (_vcu(now, "Grader 3", "g3", subsys=21, dks=501, on=1, broker="10.200.0.11", estop="10.200.254.40")
           + _vcu(now, "Grader 3", "g3", age=3 * 86400, subsys=20)                          # older: the newest wins
           + _vcu(now, "Tractor 7", "t7", subsys=61, dks=502, on=1, broker="10.200.0.11", estop="10.200.254.41")
           + _vcu(now, "Loader 5", "l5a", subsys=61, dks=0, on=0, broker="localhost", estop="10.200.254.40")
           + _vcu(now, "Loader 5", "l5b", age=7200, subsys=161, dks=0, on=1)
           + _vcu(now, "Dozer 9", "d9", subsys=30, dks=501)
           + _vcu(now, "Excavator_5", "e5", subsys=1, dks=4242) + _vcu(now, "Excavator_6", "e6", subsys=1, dks=4242)
           + [(now - 60, {"Vehicle": "Grader 3", "Hw": "g3", K: PRE + "Other/core.subsys"}, {"Num": 99}),   # another node
              (now - 60, {"Vehicle": "Grader 3", "Hw": "g3", K: PRE + "Unit/Safety.user"}, {"Text": "op"}),
              (now - 60, {"Vehicle": "Grader 3", "Hw": "g3", K: PRE + "Unit/Safety.password"}, {"Text": "made-up"})])
    keys = sorted({p[1][K] for p in pts})
    return {T: {"fields": {"Num": "float", "Text": "string"}, "tags": {K: keys, "Vehicle": [], "Hw": []}, "points": pts}}


def _read(fake, vs, now):
    async def go():
        c = InfluxClient(fake.url, "mobius", timeout=5.0)
        try:
            return await vs.read(c, lambda name: name.startswith("Excavator_"), now)
        finally:
            await c.http.aclose()
    return asyncio.run(go())


def test_the_names_and_the_login_guard():
    assert matches(PRE + "Unit/core.subsys", "Unit/core.subsys") and matches("Unit/core.subsys", "Unit/core.subsys")
    assert not matches(PRE + "Other/core.subsys", "Unit/core.subsys") and not matches("XUnit/core.subsys", "Unit/core.subsys")
    assert not safe("Unit/Safety.password") and not safe("allStop.userName") and not safe("api_key") and safe("Unit/core.dks")
    assert address("localhost") is None and address("127.0.0.1") is None and address("10.200.0.11") == "10.200.0.11"
    vs = VcuSettings(normalise(VS), "Vehicle")
    assert vs.specs["estop_ip"]["keys"] == ["Unit/Safety.baseStop"] and vs.specs["dks"]["keys"] == ["Unit/core.dks"]


def test_duplicates_are_found_and_said_once():
    now = time.time()
    fake = FakeInflux("mobius", _table(now))
    try:
        vs = VcuSettings(normalise(VS), "Vehicle")
        assert vs.due(now) and _read(fake, vs, now)
        selects = [q for q in fake.queries if q.startswith("SELECT")]
        assert len(selects) == 1 and "now() - 7d" in selects[0] and "GROUP BY *" in selects[0]
        assert not any("user" in q.lower() or "password" in q.lower() or "Other/" in q for q in fake.queries)
        assert not vs.due(now + 60) and vs.due(now + 601)
        by = {(v["vehicle"], v["ident"]["Hw"]): v for v in vs.vcus.values()}
        assert by[("Grader 3", "g3")]["subsystem_id"] == 21 and by[("Grader 3", "g3")]["allstop_ip"] == "10.200.0.11"
        assert by[("Loader 5", "l5a")]["allstop_ip"] == "" and by[("Loader 5", "l5a")]["allstop_on"] == 0
        cl = {(x["kind"], x["value"]): x for x in vs.clashes()}
        assert set(cl) == {("subsystem_id", "61"), ("dks", "501"), ("vehicle", "Loader 5")}     # not DKS 0, not the simulator's
        assert cl[("subsystem_id", "61")]["vehicles"] == ["Loader 5", "Tractor 7"]
        assert set(cl[("vehicle", "Loader 5")]["subsystems"].split(", ")) == {"61", "161"}
        nt = vs.notes(["Tractor 7"])
        assert nt["subsystem_id"] == 61 and nt["subsystem_id_dup"] == (True, "61 is also Loader 5")
        assert nt["dks_dup"] == (False, "") and nt["name_dup"] == (False, "")
        assert vs.notes(["Loader 5"])["name_dup"][0] and vs.notes(["Nobody"]) == {}
        lines = vs.take_lines()
        assert "Subsystem ID 61 is on 2 vehicles' VCUs: Loader 5, Tractor 7" in lines and len(lines) == 3
        assert vs.take_lines() == []
        fake.measurements[T]["points"] += _vcu(now, "Tractor 7", "t7", age=5, subsys=76)      # fixed on the vehicle
        assert _read(fake, vs, now + 601)
        assert vs.take_lines() == ["Subsystem ID 61 is no longer shared between VCUs"]
        pub = vs.public()
        assert pub["enabled"] and len(pub["vcus"]) == 7 and any(v["simulated"] for v in pub["vcus"])
        assert vs.counts() == {"enabled": True, "vcus": 7, "error": False, "clash_subsystem_id": 0, "clash_dks": 1,
                               "clash_vehicle": 1}
    finally:
        fake.close()


def test_the_vcu_card_gets_its_ids_and_the_warning():
    raw = {"site": {"id": "lab", "name": "Lab"},
           "mobius": {"influx_url": "http://127.0.0.1:9", "asset_tag": "Vehicle", "map": {"vcu_setting": VS}},
           "vehicles": [{"id": "tractor-7", "name": "Tractor 7", "components": [{"id": "tractor-7-vcu", "type": "vcu"}]}]}
    inv = parse_inventory(raw)
    mp = MobiusPoller(inv, [inv.comps["tractor-7-vcu"]], positions=VehiclePositions())
    assert mp.settings.enabled
    now = time.time()
    mp.settings.vcus = {"a": {"vehicle": "Tractor 7", "ident": {}, "t": now, "subsystem_id": 61.0, "dks": 502.0},
                        "b": {"vehicle": "Loader 5", "ident": {}, "t": now, "subsystem_id": 61.0, "dks": 0.0}}
    info = {}
    metrics = {m.name: m for m in mp._settings_metrics("tractor-7", info)}
    assert info == {"Subsystem_ID": "61", "DKS": "502"}
    assert metrics["vcu_subsystem_dup"].value == 1 and metrics["vcu_dks_dup"].value == 0
    ev = RuleSet(load_rules()).evaluate(list(metrics.values()), 0, RuleMemory())
    assert ev.status == Status.WARNING and ev.reasons == ["Subsystem ID: Shared - 61 is also Loader 5"]


# -- the E-Stop / All-Stop bubble ----------------------------------------------------------------
def _raw(control=None):
    return {"site": {"id": "lab", "name": "Lab"},
            "control_room": control or [],
            "vehicles": [
                {"id": "roller", "name": "Roller", "components": [{"id": "roller-bc", "type": "rajant", "host": "10.200.4.94"}]},
                {"id": "truck-a", "name": "Truck A", "mobius_asset": "Truck A", "components": [
                    {"id": "truck-a-vcu", "type": "vcu"}, {"id": "truck-a-gnss", "type": "gnss"},
                    {"id": "truck-a-bc", "type": "rajant", "host": "10.200.4.10"}]}]}


def _fleet(now):
    vs = VcuSettings(normalise(VS), "Vehicle")
    vs.vcus = {"r": {"vehicle": "Roller7", "ident": {}, "t": now, "allstop_on": 1.0, "allstop_ip": "10.200.0.11",
                     "estop_ip": "10.200.254.40"},
               "t": {"vehicle": "Truck A", "ident": {}, "t": now, "allstop_on": 0.0, "allstop_ip": "",
                     "estop_ip": "10.200.254.40"},
               "d": {"vehicle": "Dozer9", "ident": {}, "t": now, "allstop_on": 1.0, "allstop_ip": "10.200.0.11",
                     "estop_ip": "10.200.254.41"}}
    vs.at = now
    ident = {"Roller7": {"ip": "10.200.4.94", "t": now}, "Truck A": {"ip": "10.200.4.11", "t": now},
             "Dozer9": {"ip": "10.200.4.50", "t": now}}
    return SimpleNamespace(positions=VehiclePositions(), identity=ident, settings=vs)


def test_estop_and_allstop_devices_from_the_vcu_settings(tmp_path):
    now = time.time()
    mv = MobiusVehicles(tmp_path)
    fleet = _fleet(now)
    assert mv.update(fleet, now)
    raw = _raw()
    entries, lines = mv.entries(raw, now)
    inv = parse_inventory(merge_added(raw, entries)[0])
    # 1.5.0: only the system the VCU uses - All-Stop on: the broker; off: the base E-stop
    assert inv.groups["roller"].allstop == "10.200.0.11" and inv.groups["roller"].estop_base is None
    assert inv.groups["truck-a"].allstop is None and inv.groups["truck-a"].estop_base == "10.200.254.40"
    assert inv.groups["mobius-dozer9"].allstop == "10.200.0.11" and inv.groups["mobius-dozer9"].estop_base is None
    es = {c.id: (c.type, c.host, c.optional) for c in inv.comps.values() if c.type == "estop"}
    assert es == {"truck-a-estop": ("estop", "10.200.254.40", True)}         # no E-Stop base for All-Stop vehicles
    broker = inv.comps["allstop-10-200-0-11-broker"]                          # one card for the broker nobody added
    assert broker.type == "allstop" and broker.host == "10.200.0.11" and inv.group_tab["allstop-10-200-0-11"] == "control"
    assert inv.groups["allstop-10-200-0-11"].name == "All-Stop"
    assert "Added from the VCUs' settings in Mobius: the All-Stop broker at 10.200.0.11 (2 vehicles use it)" in lines
    assert not any("All-Stop" in x for x in mv.entries(raw, now)[1])           # said once
    pub = mv.public(now)["groups"]["truck-a"]
    assert pub["allstop_on"] == 0 and pub["estop_ip"] == "10.200.254.40"
    assert not mv.update(fleet, now)                                          # nothing new
    fleet.settings.vcus["d"]["estop_ip"] = "10.200.254.42"
    assert mv.update(fleet, now)                                              # a changed E-stop: build again

    hist = History(inv, RuleSet(load_rules()), MemoryTSDB(), EventStore())
    hop = hist.path("roller")[-1]
    assert hop["key"] == "estop" and hop["branch"] and hop["comps"] == ["allstop-10-200-0-11-broker"]
    assert hop["label"] == "All-Stop" and [(p["label"], p["host"]) for p in hop["parts"]] == [("All-Stop", "10.200.0.11")]
    hop = hist.path("truck-a")[-1]                                            # All-Stop off: the base E-stop only
    assert hop["label"] == "E-Stop" and [(p["label"], p["host"]) for p in hop["parts"]] == [("E-Stop base", "10.200.254.40")]
    assert hop["comps"] == ["truck-a-estop"]


def test_a_base_estop_client_is_not_its_vehicle():
    raw = {"site": {"id": "lab", "name": "Lab"},
           "control_room": [{"id": "as", "name": "All-Stop", "kind": "server", "components": [
               {"id": "as-broker", "type": "allstop", "host": "10.200.0.11"}]}],
           "vehicles": [{"id": "roller", "name": "Roller", "allstop": "10.200.0.11", "estop_base": "10.200.254.40",
                         "components": [{"id": "roller-bc", "type": "rajant", "host": "10.200.4.94"},
                                        {"id": "roller-estop", "type": "estop", "host": "10.200.254.40", "optional": True}]}]}
    inv = parse_inventory(raw)
    got = reader_for(inv.comps["as-broker"], inv).classify([
        {"clientid": "rio-7", "ip_address": "10.200.254.40"}, {"clientid": "x1", "ip_address": "10.200.4.94"}])
    assert [(c["kind"], c["vehicle"]) for c in got] == [("estop", None), ("vehicle", "roller")]


def test_the_base_estop_never_colours_its_vehicle():
    inv = parse_inventory({"site": {"id": "lab", "name": "Lab"}, "vehicles": [{"id": "v", "name": "V", "components": [
        {"id": "v-bc", "type": "rajant", "host": "10.200.4.9"},
        {"id": "v-estop", "type": "estop", "host": "10.200.254.40", "optional": True}]}]})
    ev = EventStore()
    ev.start_run(0, "t", "test")
    p = Pipeline(inv, RuleSet(load_rules()), MemoryTSDB(), ev, clock=lambda: 0)
    for t in (10, 20, 30, 40, 50):
        p.ingest([CompResult("v-bc", t, False, [], {}, "no answer"),
                  CompResult("v-estop", t, True, [Metric("ping_rtt_ms", 900.0)], {})], now=t)
    assert p.state["v-estop"].status == Status.CRITICAL                     # its own row and the bubble say so
    assert p.state["v"].status == Status.OFFLINE and p.state["v"].reasons == ["Never seen"]   # parked, not "seen now"


def test_the_sites_own_allstop_wins_and_remove_keeps_it_out(tmp_path):
    now = time.time()
    own = [{"id": "allstop", "name": "All-Stop", "kind": "server", "components": [
        {"id": "allstop-emqx", "type": "allstop", "host": "10.200.0.11"}]}]
    mv = MobiusVehicles(tmp_path)
    mv.update(_fleet(now), now)
    entries, lines = mv.entries(_raw(own), now)
    assert not any(e["group"]["id"].startswith("allstop-") for e in entries) and not any("All-Stop broker" in x for x in lines)
    inv = parse_inventory(merge_added(_raw(own), entries)[0])
    assert History(inv, RuleSet(load_rules()), MemoryTSDB(), EventStore()).path("roller")[-1]["comps"][0] == "allstop-emqx"

    path = tmp_path / "inventory.yaml"
    path.write_text(yaml.safe_dump(_raw()), encoding="utf-8")
    data = tmp_path / "data"
    mv2 = MobiusVehicles(data)
    mv2.update(_fleet(now), now)
    inv, _b, _c = load_site_inventory(path, data, mobius=mv2)
    assert "allstop-10-200-0-11" in inv.groups
    (data / "state" / "removed.json").write_text(json.dumps({"entries": [{"id": "allstop-10-200-0-11"}]}))
    inv, _b, _c = load_site_inventory(path, data, mobius=mv2)
    assert "allstop-10-200-0-11" not in inv.groups and "truck-a-estop" in inv.comps


# -- the All-Stop's licenses ---------------------------------------------------------------------
ALLSTOP = {"site": {"id": "lab", "name": "Lab"},
           "control_room": [{"id": "allstop", "name": "All-Stop", "kind": "server", "components": [
               {"id": "allstop-broker", "type": "allstop", "host": "10.200.0.11"}]}]}


def _license_reader(monkeypatch, trial=None, emqx=None, key=True):
    if key:
        monkeypatch.setenv(A.DEFAULT_KEY_REF, "lab-key")
        monkeypatch.setenv(A.DEFAULT_SECRET_REF, "lab-secret-value")
    else:
        monkeypatch.delenv(A.DEFAULT_KEY_REF, raising=False)
        monkeypatch.delenv(A.DEFAULT_SECRET_REF, raising=False)
    seen = []

    def handler(req):
        seen.append((req.url.port, req.url.path, req.headers.get("authorization", "")))
        if req.url.path == "/data/status/trial":
            if trial == "down":
                raise httpx.ConnectError("connection refused")
            return httpx.Response(200, json=trial) if trial is not None else httpx.Response(404)
        if req.url.path == "/api/v5/clients":
            return httpx.Response(200, json={"data": [], "meta": {"hasnext": False}})
        if req.url.path == "/api/v5/license":
            return httpx.Response(200, json=emqx) if emqx is not None else httpx.Response(404)
        return httpx.Response(404)
    monkeypatch.setattr(httpclient, "client", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                                                              auth=kw.get("auth")))
    inv = parse_inventory(ALLSTOP)
    return reader_for(inv.comps["allstop-broker"], inv), seen


def _lic(metrics):
    return {m.name: m for m in metrics if "license" in m.name}


def test_ignition_license_states(monkeypatch):
    r, seen = _license_reader(monkeypatch, {"trialState": "NoneInDemo", "remainingSeconds": 0, "expired": False})
    metrics, info = asyncio.run(r.read(0))
    assert _lic(metrics)["allstop_ignition_license"].value == 2 and info["license_ignition"].startswith("Licensed")
    assert seen[0][:2] == (8088, "/data/status/trial") and seen[0][2] == ""            # no login, ever
    assert info["license_emqx"] == "None - open-source EMQX has no license"
    rules = RuleSet(load_rules())

    r, _ = _license_reader(monkeypatch, {"trialState": "Running", "remainingSeconds": 4320, "expired": False})
    metrics, info = asyncio.run(r.read(0))
    m = _lic(metrics)["allstop_ignition_license"]
    assert m.value == 1 and info["license_ignition"].startswith("Trial - 1 h 12 min left")
    ev = rules.evaluate([m], 0, RuleMemory())
    assert ev.status == Status.WARNING and ev.reasons[0].startswith("Ignition license: Trial - 1 h 12 min left")

    r, _ = _license_reader(monkeypatch, {"trialState": "Expired", "remainingSeconds": 0, "expired": True})
    metrics, info = asyncio.run(r.read(0))
    ev = rules.evaluate(list(_lic(metrics).values()), 0, RuleMemory())
    assert ev.status == Status.CRITICAL and "isn't sending RUN" in ev.reasons[0]

    r, _ = _license_reader(monkeypatch, "down")
    metrics, info = asyncio.run(r.read(0))
    assert "allstop_ignition_license" not in _lic(metrics) and info["license_ignition"].startswith("Not read from")
    assert {m.name: m.value for m in metrics}["allstop_api_ok"] == 1                    # the broker's API still read


def test_emqx_license_and_no_key(monkeypatch):
    rules = RuleSet(load_rules())
    soon = (dt.datetime.now() + dt.timedelta(days=10, hours=12)).isoformat()
    r, _ = _license_reader(monkeypatch, None, {"expiry_at": soon, "type": "trial"})
    metrics, info = asyncio.run(r.read(0))
    m = _lic(metrics)["allstop_emqx_license_days"]
    assert 10 <= m.value <= 11 and info["license_emqx"].endswith("(10 days) - trial")
    assert rules.evaluate([m], 0, RuleMemory()).status == Status.WARNING
    past = (dt.datetime.now() - dt.timedelta(days=2)).isoformat()
    r, _ = _license_reader(monkeypatch, None, {"expiry_at": past})
    metrics, info = asyncio.run(r.read(0))
    assert info["license_emqx"].startswith("Ended") and \
        rules.evaluate(list(_lic(metrics).values()), 0, RuleMemory()).status == Status.CRITICAL
    r, seen = _license_reader(monkeypatch, {"trialState": "NoneInDemo"}, key=False)       # no EMQX key yet
    metrics, info = asyncio.run(r.read(0))
    assert [p for _port, p, _a in seen] == ["/data/status/trial"]                         # the license only
    assert _lic(metrics)["allstop_ignition_license"].value == 2 and "ALLSTOP_EMQX_KEY" in info["allstop_note"]
    assert r.missing() == [] and info["license_emqx"].startswith("Not read")


# -- a vehicle's network ---------------------------------------------------------------------------
NETINV = {"site": {"id": "lab", "name": "Lab"},
          "infrastructure": [{"id": "t9", "name": "Trailer 9", "kind": "trailer", "devices": [
              {"id": "t9-bc", "type": "rajant", "host": "127.0.0.30"}]}],
          "vehicles": [{"id": "v8", "name": "V8", "components": [
              {"id": "v8-ip", "type": "host", "name": "Vehicle IP", "host": "127.0.0.48"}, {"id": "v8-vcu", "type": "vcu"}]},
              {"id": "v9", "name": "V9", "components": [{"id": "v9-bc", "type": "rajant", "host": "127.0.0.49"}]}]}


def test_the_network_hop_follows_the_vehicles_network():
    inv = parse_inventory(NETINV)
    hist = History(inv, RuleSet(load_rules()), MemoryTSDB(), EventStore())
    acc = lambda gid: next(h for h in hist.path(gid) if h["key"] == "access")             # noqa: E731
    assert acc("v8") == {"key": "access", "label": "Network not set", "comps": []}        # no Rajant: not "Rajant mesh"
    assert acc("v9") == {"key": "access", "label": "Rajant mesh", "comps": ["t9-bc"]}
    raw = json.loads(json.dumps(NETINV))
    raw["vehicles"][0]["access"] = "Starlink"
    inv = parse_inventory(raw)
    hop = next(h for h in History(inv, RuleSet(load_rules()), MemoryTSDB(), EventStore()).path("v8") if h["key"] == "access")
    assert hop == {"key": "access", "label": "Starlink", "comp": "v8-ip", "edge": "ping_rtt_ms"}


def test_an_admin_sets_a_vehicles_network(tmp_path):
    s = _live(tmp_path, NETINV)
    with TestClient(create_app(s)) as c:
        body = {"group": "v8", "network": "Starlink"}
        assert c.put("/api/admin/vehicle-network", json=body, headers=HDR).status_code == 401        # admins only
        c.post("/api/admin/login", json={"password": PW, "name": "Casey"}, headers=HDR)
        assert c.put("/api/admin/vehicle-network", json={"group": "t9", "network": "starlink"}, headers=HDR).status_code == 400
        assert c.put("/api/admin/vehicle-network", json={"group": "v8", "network": "pigeons"}, headers=HDR).status_code == 400
        r = c.put("/api/admin/vehicle-network", json=body, headers=HDR)
        assert r.status_code == 200 and r.json() == {"ok": True, "network": "starlink"}
        groups = {g["id"]: g for t in c.get("/api/inventory").json()["tabs"] for g in t["groups"]}
        assert groups["v8"]["access"] == "starlink"
        assert c.put("/api/admin/vehicle-network", json={"group": "v8", "network": None}, headers=HDR).json()["network"] is None
        groups = {g["id"]: g for t in c.get("/api/inventory").json()["tabs"] for g in t["groups"]}
        assert groups["v8"]["access"] is None
        ev = [e["reason"] for e in c.get("/api/events", params={"from": 0, "system": "true", "kinds": "group"}).json()]
        assert "Network of V8 set to Starlink" in ev and "Network of V8 set back to devices.xlsx's" in ev
    saved = json.loads((tmp_path / "data" / "state" / "settings.json").read_text())
    assert saved.get("vehicle_network") == {}


# -- devices.xlsx -------------------------------------------------------------------------------------
def test_the_sheet_gives_vcu_settings_and_networks():
    sheet = Sheet()
    sheet.sites.append({"Site": "lab", "Name": "Lab", "Time zone": "America/Denver", "Lat": "", "Lon": "",
                        "Mobius InfluxDB URL": "http://10.200.1.10:8086", "Mobius vehicle tag": "Vehicle",
                        "Netmaker URL": "", "Subnets": "", "Infrastructure subnet": "", "Notes": ""})
    sheet.upsert_group("lab", "Truck S", "vehicle", **{"Mobius asset": "Truck S", "Access": "Starlink"})
    sheet.upsert_device({"Site": "lab", "Group": "Truck S", "Type": "host", "Name": "Vehicle IP", "IP": "10.200.4.31"})
    row = lambda typ, value, field, setting: {"Site": "", "Type": typ, "Value": value, "Mobius table": T,   # noqa: E731
                                              "Field": field, "Text values": "", "Setting": setting, "Notes": ""}
    sheet.mobius_map += [row("vcu_setting", "subsystem_id", "Num", f"{K} = Unit/core.subsys"),
                         row("vcu_setting", "allstop_on", "Num", f"{K} = Unit/Safety.on, Unit/safety.enable"),
                         row("vcu_setting", "dks", "Num", "no tag given")]
    data, report = build_inventory(sheet, "lab")
    vs = data["mobius"]["map"]["vcu_setting"]
    assert vs["subsystem_id"] == {"measurement": T, "field": "Num", "key_tag": K, "keys": ["Unit/core.subsys"]}
    assert vs["allstop_on"]["keys"] == ["Unit/Safety.on", "Unit/safety.enable"] and "dks" not in vs
    assert any("row 'vcu_setting / dks' left out" in r for r in report)
    g = next(g for g in data["vehicles"] if g["name"] == "Truck S")
    assert g["access"] == "starlink"
    assert VcuSettings(normalise(vs), "Vehicle").enabled


def test_a_good_license_and_unique_ids_raise_nothing():
    rules = RuleSet(load_rules())
    ok = [Metric("allstop_ignition_license", 2), Metric("allstop_emqx_license_days", 200),
          Metric("vcu_subsystem_dup", 0), Metric("vcu_dks_dup", 0), Metric("vcu_name_dup", 0)]
    assert rules.evaluate(ok, 0, RuleMemory()).status == Status.OK
    ev = rules.evaluate([Metric("vcu_name_dup", 1, note="2 VCUs report as Loader 5 in Mobius")], 0, RuleMemory())
    assert ev.reasons == ["VCUs with this name: More than one - 2 VCUs report as Loader 5 in Mobius"]
