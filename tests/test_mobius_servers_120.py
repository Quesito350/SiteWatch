"""1.2.0: a device nothing can check doesn't make its card Unknown, and each Mobius server reads its own
InfluxDB (before, every Mobius server card showed the site's assets and clients). Made-up addresses only."""

import asyncio

import httpx
import pytest

from sitewatch import httpclient
from sitewatch.drivers import NOT_MAPPED
from sitewatch.drivers.device import DevicePoller
from sitewatch.drivers.readers import MobiusServerReader, NothingToRead, reader_for, reads_site_db, site_mobius_server
from sitewatch.inventory import parse_inventory
from sitewatch.model import CompResult, Metric, Status

from .test_pipeline import ALL_OK, make, results

MAP = {"mobius_server": {"mobius_assets": {"measurement": "Link", "field": "Up"},
                         "mobius_clients": {"measurement": "Client Stats", "field": "Machine"}}}


def _inv(url="http://10.200.0.10:8086"):
    return parse_inventory({
        "site": {"id": "lab", "name": "Lab", "timezone": "America/Denver"},
        "mobius": {"influx_url": url, "database": "mobius", "asset_tag": "Vehicle", "map": MAP},
        "control_room": [
            {"id": "mob", "name": "Mobius Server", "kind": "server", "devices": [
                {"id": "mob-db", "type": "influxdb", "host": "10.200.0.10", "checks": ["tcp:8086"]},
                {"id": "mob-svc", "type": "mobius_server", "host": "10.200.0.10", "checks": ["tcp:18080"]}]},
            {"id": "dev", "name": "Development server", "kind": "server", "devices": [
                {"id": "dev-svc", "type": "mobius_server", "host": "10.200.5.17", "checks": ["tcp:18080"]}]},
            {"id": "far", "name": "Far server", "kind": "server", "devices": [
                {"id": "far-svc", "type": "mobius_server", "host": "10.200.9.2", "checks": ["tcp:18080"]}]}]})


async def _where(r):
    async with r.client() as c:
        return c.url, c.database


def test_each_server_reads_its_own_influxdb():
    inv = _inv()
    site, dev = reader_for(inv.comps["mob-svc"], inv), reader_for(inv.comps["dev-svc"], inv)
    assert isinstance(site, MobiusServerReader) and site.site and not dev.site
    assert asyncio.run(_where(site)) == ("http://10.200.0.10:8086", "mobius")
    assert asyncio.run(_where(dev)) == ("http://10.200.5.17:8086", None)       # its own database, found by name
    assert reads_site_db(inv.comps["mob-db"], inv) and site_mobius_server(inv) == "mob-svc"
    other = _inv("http://mobius.example.test:8086")                             # a name: no server matches it
    assert site_mobius_server(other) == "mob-svc"                               # the inventory's first
    assert reads_site_db(other.comps["mob-svc"], other) and not reads_site_db(other.comps["dev-svc"], other)
    apart = _inv("http://10.200.0.11:8086")                                     # the InfluxDB on a host of its own
    assert reads_site_db(apart.comps["mob-svc"], apart) and reads_site_db(apart.comps["mob-db"], apart)
    assert not reads_site_db(apart.comps["far-svc"], apart)


def test_a_server_without_its_own_influxdb_is_a_note_not_a_warning(monkeypatch):
    inv = _inv()
    seen_db = []

    def handler(req):
        if req.url.host == "10.200.9.2":
            raise httpx.ConnectError("connection refused")
        rows = {"Link": [[1796000000, 1]], "Client Stats": [[1796000000, "PC-1"]]}
        q = req.url.params.get("q", "")
        if q == "SHOW DATABASES":
            seen_db.append(req.url.host)
            return httpx.Response(200, json={"results": [{"series": [{"name": "databases", "columns": ["name"],
                                                                      "values": [["devdb"]]}]}]})
        name ="Link" if '"Link"' in q else "Client Stats"
        cols = ["time", "Up"] if name == "Link" else ["time", "Machine"]
        return httpx.Response(200, json={"results": [{"series": [{"name": name, "columns": cols, "values": rows[name]}]}]})
    monkeypatch.setattr(httpclient, "client", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    far = reader_for(inv.comps["far-svc"], inv)
    with pytest.raises(NothingToRead, match="Assets and clients not read from 10.200.9.2:8086 - no InfluxDB answers there"):
        asyncio.run(far.read(0))
    p = DevicePoller(inv.comps["far-svc"], False, far)
    base = CompResult("far-svc", 10, True, [Metric("port_up", 1.0, {"port": "18080"})], {"address": "10.200.9.2"})
    got = p.merge(base, NothingToRead("Assets and clients not read from 10.200.9.2:8086 - no InfluxDB answers there"))
    assert got.reachable and "read_ok" not in {m.name for m in got.metrics}     # no read_ok 0: no Warning
    assert got.info["reader"].startswith("Assets and clients not read")
    dev = reader_for(inv.comps["dev-svc"], inv)                                  # its own InfluxDB answers
    metrics, _ = asyncio.run(dev.read(0))
    assert {m.name: m.value for m in metrics} == {"mobius_assets": 1.0, "mobius_clients": 1.0}
    assert seen_db == ["10.200.5.17"] and dev.clients.counts(0)["seen"] >= 0   # its own database, looked up


def test_a_device_nothing_can_check_does_not_colour_its_card(mini_inv):
    p, _ = make(mini_inv)
    p.unchecked = {"srv-ntrip": NOT_MAPPED}
    p.ingest([r for r in results(10) if r.comp_id != "srv-ntrip"], now=10)
    p.sweep(now=10)
    assert p.state["srv-ntrip"].status == Status.UNKNOWN and p.state["srv-ntrip"].reasons == [NOT_MAPPED]
    assert p.state["srv"].status == Status.OK and p.state["srv"].counts == {"ok": 1, "unknown": 1}
    p.ingest([r for r in results(20, {"srv-mob": {"mobius_up": 0}}) if r.comp_id == "srv-mob"], now=20)
    assert p.state["srv"].status > Status.OK and "Not mapped" not in " ".join(p.state["srv"].reasons)


def test_a_card_nothing_can_check_stays_unknown(mini_inv):
    p, _ = make(mini_inv)
    p.unchecked = {"srv-mob": "Not checked - x", "srv-ntrip": NOT_MAPPED}
    p.ingest([r for r in results(10) if r.comp_id in ALL_OK and not r.comp_id.startswith("srv")], now=10)
    p.sweep(now=10)
    assert p.state["srv"].status == Status.UNKNOWN
