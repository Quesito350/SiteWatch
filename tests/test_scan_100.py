"""1.0.0 the scan and a server that blocks ping: an address silent to ping and the Mobius ports is tried on the
usual server ports, its open ports are kept, an unrecognised host can be added and is then checked by TCP, and
one address can be scanned on its own. Made-up addresses only (TEST-NET and 127.0.0.x)."""

import asyncio
import ipaddress
import time

import pytest
from fastapi.testclient import TestClient

from sitewatch import discovery as D
from sitewatch.discovery import Found, Ports, Scanner
from sitewatch.runtime import Runtime
from sitewatch.web.app import create_app

from .test_discovery import HDR, PW, _live


def test_a_host_that_blocks_ping_is_found_by_its_server_ports(monkeypatch):
    async def fake_tcp(a, port, timeout=1.0):
        return ("open", 3.0) if port == 3389 else ("timeout", None)

    async def fake_ping(a, count=1):
        return []                                                   # the firewall drops it

    async def nothing(*a, **k):
        return None
    monkeypatch.setattr(D, "tcp_check", fake_tcp)
    monkeypatch.setattr(D, "ping", fake_ping)
    monkeypatch.setattr(D, "udp_ask", nothing)
    monkeypatch.setattr(Scanner, "_snmp", lambda self, a, f: nothing())
    sc = Scanner([], can_ping=True, ports=Ports(), rate=1000)
    found, tried = asyncio.run(sc.run([ipaddress.ip_network("192.0.2.18/32")]))
    assert tried == 1 and len(found) == 1
    f = found[0]
    assert f.ports == [3389] and f.ping is False and any("no ping reply; port 3389 open" in h for h in f.how)

    async def silent(a, port, timeout=1.0):
        return ("timeout", None)
    monkeypatch.setattr(D, "tcp_check", silent)
    assert asyncio.run(Scanner([], can_ping=True, rate=1000).run([ipaddress.ip_network("192.0.2.19/32")]))[0] == []


def test_an_unrecognised_host_is_added_and_checked_by_tcp(tmp_path):
    async def go():
        rt = Runtime(_live(tmp_path))
        await rt.start()
        try:
            d = rt.discovery
            d.apply([Found("127.0.0.77", [], ["no ping reply; port 3389, 445 open"], name="FILESRV", ports=[445, 3389],
                           ping=False)], time.time())
            other = d.public()["others"][0]
            assert other["key"] == "other:127.0.0.77" and other["ports"] == [445, 3389] and other["ping"] is False
            cid = d.add(other["key"], name="File server", ctype="host", group_name="Server room", kind="server", who="Sam")
            comp = rt.inv.comps[cid]
            again = d.public()
            return comp, rt.scheduler.poller_of(cid), again
        finally:
            await rt.stop()
    comp, poller, again = asyncio.run(go())
    assert comp.host == "127.0.0.77" and comp.checks == ["tcp:3389", "tcp:445"]         # Remote Desktop first
    assert poller is not None
    assert not any(o["address"] == "127.0.0.77" for o in again["others"])               # in the inventory now


def test_scan_one_address(tmp_path, monkeypatch):
    async def silent(a, port, timeout=1.0):
        return ("timeout", None)

    async def no_ping(a, count=1):
        return []
    monkeypatch.setattr(D, "tcp_check", silent)
    monkeypatch.setattr(D, "ping", no_ping)
    with TestClient(create_app(_live(tmp_path))) as c:
        c.post("/api/admin/login", json={"password": PW, "name": "Sam"}, headers=HDR)
        r = c.post("/api/admin/discovery/scan", json={"address": "8.8.8.8"}, headers=HDR)
        assert r.status_code == 400 and "private" in r.json()["detail"]
        assert c.post("/api/admin/discovery/scan", json={"address": "nope"}, headers=HDR).status_code == 400
        assert c.post("/api/admin/discovery/scan", json={"address": "10.200.9.18"}, headers=HDR).status_code == 200
        d = c.app.state.rt.discovery
        for _ in range(100):
            if not d.running:
                break
            time.sleep(0.05)
        last = d.public()["last"]
        assert last["ranges"] == ["10.200.9.18/32"] and last["addresses"] == 1
        assert "did not answer from this server" in last["error"] and "3389: no answer" in last["error"]   # 1.1.0: each port
        assert {"port": 18080, "state": "no answer"} in last["ports"]
        ev = c.get("/api/events", params={"from": time.time() - 60, "system": "true", "kinds": "group"}).json()
        assert any("Network scan of 10.200.9.18" in e["reason"] for e in ev)
