"""1.4.0: Celona APs and the Edge from the Celona Orchestrator - cards, Map pins, statuses, and never a device endpoint.
A fake Orchestrator shaped like Celona's documented answers; made-up ids, serials, addresses and positions only."""

import asyncio
import copy

import pytest

from .fake_devices import FakeHttp, json_reply
from sitewatch.celona_cells import CelonaCells
from sitewatch.drivers import celona as C
from sitewatch.drivers.device import DevicePoller
from sitewatch.events import EventStore
from sitewatch.found import merge_added
from sitewatch.importers.build import build_inventory
from sitewatch.importers.sheet import Sheet
from sitewatch.inventory import parse_inventory
from sitewatch.model import CompResult
from sitewatch.pipeline import Pipeline
from sitewatch.rules import RuleSet, load_rules
from sitewatch.tsdb import MemoryTSDB
from sitewatch.model import Status

CUSTOMER = "900001"
CLUSTER = "900001-0-1-1"
KEY = "lab-key-not-real-123"


def radio(name, op=4, rf=True, sas="Authorized"):
    return {"name": name, "op_status": op, "rf_state": rf, "sas_grant_status": sas, "admin_state": True, "pci": 1}


def ap(serial, name, status=4, radios=None, lat=10.0001, lon=20.0002, ip="192.0.2.31", **kw):
    a = {"serial_number": serial, "name": name, "model": "AP 11", "status": status, "op_status": status,
         "connected": status == 4, "ip_address": ip, "sw_version": "9.1.0", "active_devices_count": 7,
         "ptp_sync_state": "LOCKED", "time_source_label": "PTP", "using_sas": True, "uptime_epoch": 1_000_000,
         "pse_cluster_id": CLUSTER, "site_name": "Lab", "map_lat": lat, "map_long": lon,
         "geolocation": {"is_indoor": False, "location": None, "map_lat": lat, "map_long": lon},
         "radios": radios if radios is not None else [radio("Sector1"), radio("Sector2")],
         "imsi": "SHOULD-NEVER-BE-KEPT"}
    a.update(kw)
    return a


APS = [ap("LABAP0001", "Pit cell 1"),
       ap("LABAP0002", "Pit cell 2", radios=[radio("Sector1"), radio("Sector2", op=5, rf=False, sas="Suspended")],
          ip="192.0.2.32", lat=10.0003, lon=20.0004),
       ap("LABAP0003", "Shop cell", status=5, ip="192.0.2.33", lat=0, lon=0, map_lat=0, map_long=0,
          geolocation=None, down_context_text="Pending Edge contact", ptp_sync_state="TOD_WAIT")]
NODES = [{"serial_number": "LABEDGE01", "name": "Edge 1", "node_model": "Edge Express", "status": 4, "connected": True,
          "ip_address": "192.0.2.40", "sw_version": "9.1.0", "uptime_epoch": 1_000_000, "is_master": True,
          "stats": {"cpuutil": 34, "memutil": 91.67}}]


def orchestrator(aps=APS, nodes=NODES):
    ok = lambda data: json_reply({"code": 200, "data": data, "error": "", "success": True})    # noqa: E731
    return FakeHttp({("GET", "/v1/api/cfgm/enodebs"): ok(aps),
                     ("GET", f"/v1/api/cfgm/pses/{CLUSTER}/nodes"): ok(nodes)})


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("CELONA_API_KEY", KEY)


def _fetch(srv):
    api = C.CelonaApi(CUSTOMER, url=srv.url)
    return api, asyncio.run(api.get(1000.0))


# -- the API: two paths, the key as a header, nothing about devices -----------------------------------------------
def test_only_the_two_paths_are_ever_asked():
    assert C.allowed("/v1/api/cfgm/enodebs") and C.allowed(f"/v1/api/cfgm/pses/{CLUSTER}/nodes")
    for path in ("/v1/api/cfgm/restricted/devices", "/v1/api/cfgm/devices", "/v1/api/stats/nodeStats",
                 "/v1/api/cfgm/pses/../restricted/devices/nodes", "/v1/api/cfgm/pses/x/y/nodes",
                 "/v1/api/cfgm/enodebs/LABAP0001", "/v1/api/events/ue"):
        assert not C.allowed(path), path

    srv = orchestrator()
    try:
        api = C.CelonaApi(CUSTOMER, url=srv.url)

        async def ask():
            async with C.httpclient.client() as c:
                await api._data(c, "/v1/api/cfgm/restricted/devices")
        with pytest.raises(C.CelonaError):
            asyncio.run(ask())
        assert srv.requests == []                                  # refused before anything was sent
    finally:
        srv.close()


def test_the_fetch_sends_the_key_and_keeps_no_device_ids(key):
    srv = orchestrator()
    try:
        api, (aps, nodes) = _fetch(srv)
    finally:
        srv.close()
    paths = [r["path"].split("?")[0] for r in srv.requests]
    assert paths == ["/v1/api/cfgm/enodebs", f"/v1/api/cfgm/pses/{CLUSTER}/nodes"]
    assert all(f"customer_id={CUSTOMER}" in r["path"] and r["headers"].get("X-API-Key") == KEY for r in srv.requests)
    assert [a["serial"] for a in aps] == ["LABAP0001", "LABAP0002", "LABAP0003"] and nodes[0]["serial"] == "LABEDGE01"
    assert "SHOULD-NEVER-BE-KEPT" not in repr(aps)
    assert aps[0]["pos"] == [10.0001, 20.0002] and aps[2]["pos"] is None          # 0, 0 is no position


def test_a_refused_key_and_no_answer_say_why(key):
    srv = FakeHttp({("GET", "/v1/api/cfgm/enodebs"): json_reply({"error": "no"}, 401)})
    try:
        with pytest.raises(C.CelonaError, match="refused the key .401. - check CELONA_API_KEY"):
            _fetch(srv)
    finally:
        srv.close()
    with pytest.raises(C.CelonaError, match="cannot reach the Celona Orchestrator"):
        _fetch(type("S", (), {"url": "http://127.0.0.1:9"})())


# -- the values ----------------------------------------------------------------------------------------------------
def _vals(a, wall=1_003_600.0):
    m, info = C.ap_values(C._ap(a), wall)
    return {x.key: x for x in m}, info


def test_an_up_ap_a_radio_down_and_a_down_ap():
    m, info = _vals(APS[0])
    assert {k: v.value for k, v in m.items()} == {"celona_ap_state": 4.0, "celona_ues": 7.0, "celona_radios_down": 0.0,
                                                  "celona_sas_ok": 1.0, "celona_ptp_ok": 1.0, "uptime_s": 3600.0}
    assert info["radios"] == "Sector1: Up, SAS Authorized; Sector2: Up, SAS Authorized"
    assert info["map_position"] == "10.0001, 20.0002 (Celona Orchestrator)" and info["celona_ip"] == "192.0.2.31"
    m, info = _vals(APS[1])
    assert m["celona_radios_down"].value == 1.0 and m["celona_sas_ok"].value == 0.0
    assert m["celona_sas_ok"].note == "Sector2: Suspended"
    m, info = _vals(APS[2])
    assert m["celona_ap_state"].value == 5.0 and m["celona_ap_state"].note == "Pending Edge contact"
    assert "celona_radios_down" not in m and "celona_ptp_ok" not in m and "uptime_s" not in m    # said once, by Down
    assert info["map_position"] == "not set in the Celona Orchestrator"


def test_the_edge_counts_its_clusters_aps():
    m, info = C.edge_values(C._node(NODES[0], CLUSTER), [C._ap(a) for a in APS], 1_003_600.0)
    vals = {x.key: x.value for x in m}
    assert vals == {"celona_edge_state": 4.0, "celona_aps": 3.0, "celona_aps_up": 2.0, "celona_cpu_pct": 34.0,
                    "celona_mem_pct": 91.7, "uptime_s": 3600.0}
    assert info["edge_role"] == "master"
    gone = C._node({**NODES[0], "connected": False}, CLUSTER)
    assert C.node_state(gone) == C.DOWN


def test_statuses_from_the_rules():
    rules = RuleSet(load_rules())

    def status(a, ts=0.0, mem=None):
        from sitewatch.rules import RuleMemory
        mem = mem or RuleMemory()
        metrics, _ = C.ap_values(C._ap(a), 1_003_600.0)
        return rules.evaluate(metrics, ts, mem), mem

    ev, _ = status(APS[0])
    assert ev.status == Status.OK
    ev, _ = status(APS[2])
    assert ev.status == Status.CRITICAL and ev.reasons == ["Celona status: Down - Pending Edge contact"]
    ev, mem = status(APS[1], 0.0)
    assert ev.status == Status.OK                                    # held a while first (one poll is no warning)
    ev, _ = status(APS[1], 400.0, mem)
    assert ev.status == Status.WARNING
    assert "SAS grant: Not authorized - Sector2: Suspended" in ev.reasons and "Radios down 1 ≥ 1" in ev.reasons


# -- cards and pins ------------------------------------------------------------------------------------------------
SITE = {"site": {"id": "lab", "name": "Lab"}, "celona": {"customer_id": CUSTOMER},
        "control_room": [{"id": "celona", "name": "Celona", "kind": "server", "components": [
            {"id": "celona-orchestrator", "type": "celona_cloud", "name": "Celona Orchestrator", "host": "cso.celona.io",
             "checks": ["tcp:443"]}]}],
        "infrastructure": [{"id": "pit-tower", "name": "Pit tower", "kind": "tower", "components": [
            {"id": "pit-tower-cel", "type": "celona_ap", "name": "Celona AP", "serial": "labap0002",
             "host": "192.0.2.50"}]}],
        "vehicles": []}


def _cells(aps=APS, nodes=NODES, cells=None, raw=SITE):
    cells = cells or CelonaCells()
    cells.update([C._ap(a) for a in aps], [C._node(n, CLUSTER) for n in nodes])
    more, lines = cells.entries(copy.deepcopy(raw))
    merged, _kept, _gone = merge_added(copy.deepcopy(raw), more)
    return parse_inventory(merged), lines, cells


def test_each_ap_is_a_card_and_a_pin_and_the_edge_joins_the_celona_card():
    inv, lines, cells = _cells()
    g1 = inv.groups["celona-labap0001"]
    assert (g1.kind, g1.name, g1.lat, g1.lon) == ("cell", "Pit cell 1", 10.0001, 20.0002)
    assert [(c.type, c.serial, c.host) for c in g1.components] == [("celona_ap", "LABAP0001", None)]
    assert inv.groups["celona-labap0003"].lat is None                    # no position on the Orchestrator's map: no pin
    assert "celona-labap0002" not in inv.groups                          # devices.xlsx has it (serial, any case) ...
    assert (inv.groups["pit-tower"].lat, inv.groups["pit-tower"].lon) == (10.0003, 20.0004)    # ... and gets its place
    assert [c.id for c in inv.groups["celona"].components] == ["celona-orchestrator", "celona-edge-labedge01"]
    assert lines == ["Added from Celona: Pit cell 1 (AP 11)",
                     "Pit tower: its Celona AP is Pit cell 2 in the Celona Orchestrator - its map position is used",
                     "Added from Celona: Shop cell (AP 11) - no map position in the Celona Orchestrator yet, so no pin",
                     "Added from Celona: the Celona Edge Edge 1 (Edge Express)"]
    assert cells.counts() == {"aps": 3, "edge_nodes": 1, "added": 3, "linked": 1, "aps_without_position": 1}

    inv, lines, _ = _cells(aps=APS[:2], cells=cells)                    # one gone from the Orchestrator
    assert "celona-labap0003" not in inv.groups
    assert lines == ["Celona AP Shop cell is no longer in the Celona Orchestrator - its card is removed"]


def test_no_customer_id_no_cards():
    raw = {k: v for k, v in SITE.items() if k != "celona"}
    inv, lines, _ = _cells(raw=raw)
    assert not [g for g in inv.groups if g.startswith("celona-")] and lines == []


def test_an_unchanged_list_does_not_rebuild_and_a_restart_keeps_it(tmp_path):
    cells = CelonaCells(tmp_path)
    assert cells.update([C._ap(a) for a in APS], [])
    assert not cells.update([C._ap(a) for a in APS], [])
    again = CelonaCells(tmp_path)
    assert sorted(again.aps) == ["LABAP0001", "LABAP0002", "LABAP0003"]
    assert not again.update([C._ap(a) for a in APS], [])                 # positions as lists after the JSON round trip


# -- the Orchestrator not reached: grey, never Offline or a Warning on the APs -----------------------------------
def test_not_reached_is_unknown_on_a_cloud_only_ap_and_a_note_on_a_pinged_one(key):
    inv, _lines, _cells_ = _cells()
    rt = RuleSet(load_rules())
    p = Pipeline(inv, rt, MemoryTSDB(), EventStore(), clock=lambda: 100.0)
    api = C.CelonaApi(CUSTOMER, url="http://127.0.0.1:9")
    cloud_only = DevicePoller(inv.comps["celona-labap0001-ap"], False, C.CelonaReader(inv.comps["celona-labap0001-ap"], api))

    async def read(poller):
        return await poller._read(100.0)
    e = asyncio.run(read(cloud_only))
    assert e.quiet and "Celona Orchestrator not read - cannot reach" in str(e)
    out = cloud_only.merge(CompResult("celona-labap0001-ap", 100.0, False, error="no answer"), e)
    assert out.reachable and [(m.name, m.value) for m in out.metrics] == [("cloud_ok", 0.0)]
    for ts in (100.0, 130.0, 160.0, 190.0):
        p.ingest([CompResult(out.comp_id, ts, True, out.metrics, out.info)], now=ts)
    st = p.state["celona-labap0001-ap"]
    assert st.status == Status.UNKNOWN and st.reasons == ["Cloud API (celona): Not reached"]

    pinged = DevicePoller(inv.comps["pit-tower-cel"], True, C.CelonaReader(inv.comps["pit-tower-cel"], api))
    base = CompResult("pit-tower-cel", 100.0, True, [], {})
    out = pinged.merge(base, e)
    assert out.metrics == [] and out.info["reader"].startswith("Celona Orchestrator not read")


def test_a_device_xlsx_ap_is_matched_by_its_address_too(key):
    srv = orchestrator()
    try:
        inv = parse_inventory({"site": {"id": "lab", "name": "Lab"}, "celona": {"customer_id": CUSTOMER, "url": srv.url},
                               "infrastructure": [{"id": "shop", "name": "Shop", "components": [
                                   {"id": "shop-cel", "type": "celona_ap", "host": "192.0.2.33"}]}]})
        from sitewatch.drivers.readers import reader_for
        r = reader_for(inv.comps["shop-cel"], inv)
        metrics, info = asyncio.run(r.read(1000.0))
    finally:
        srv.close()
    assert {m.name: m.value for m in metrics}["celona_ap_state"] == 5.0 and info["celona_serial"] == "LABAP0003"


def test_the_sheet_gives_the_celona_card():
    sheet = Sheet()
    sheet.sites.append({"Site": "lab", "Name": "Lab", "Time zone": "America/Denver", "Lat": "", "Lon": "",
                        "Mobius InfluxDB URL": "", "Netmaker URL": "", "Celona customer ID": CUSTOMER, "Subnets": "",
                        "Infrastructure subnet": "", "Notes": ""})
    sheet.upsert_group("lab", "Shop", "building")
    sheet.upsert_device({"Site": "lab", "Group": "Shop", "Type": "unifi", "Name": "Switch", "IP": "10.200.9.2"})
    data, _report = build_inventory(sheet, "lab")
    assert data["celona"] == {"customer_id": CUSTOMER, "key_ref": "CELONA_API_KEY"}
    card = next(g for g in data["control_room"] if g["name"] == "Celona")
    assert card["components"][0]["type"] == "celona_cloud" and card["components"][0]["checks"] == ["tcp:443"]
    sheet.sites[0]["Celona customer ID"] = "../devices"
    data, report = build_inventory(sheet, "lab")
    assert "celona" not in data and any("is not an ID - left out" in r for r in report)
