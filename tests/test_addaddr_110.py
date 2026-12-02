"""1.1.0: a server the scan can't find (its firewall drops this server) - Scan one address says what each port did,
and Add a device by address watches it on its own card. Made-up addresses only (127.0.0.x and TEST-NET)."""

import asyncio

from sitewatch import discovery as D
from sitewatch.discovery import Ports
from sitewatch.found import port_report
from sitewatch.runtime import Runtime

from .test_discovery import _live


def test_each_port_is_reported(monkeypatch):
    async def fake_tcp(a, port, timeout=1.0):
        assert timeout == 3.0                                       # one address: 3 s a port
        return {18080: ("timeout", None), 3389: ("refused", 2.0), 22: ("open", 1.0)}.get(port, ("timeout", None))

    async def no_ping(a, count=1):
        return []
    monkeypatch.setattr(D, "tcp_check", fake_tcp)
    monkeypatch.setattr(D, "ping", no_ping)
    got = asyncio.run(port_report("192.0.2.18", True, Ports()))
    by = {x["port"]: x["state"] for x in got}
    assert by["ping"] == "no answer" and by[18080] == "no answer" and by[22] == "open"
    assert by[3389] == "refused - the host is there, the port is closed"
    assert [x["port"] for x in got][:3] == ["ping", 18080, 8086]


def test_add_by_address_gets_its_own_card(tmp_path):
    async def go():
        rt = Runtime(_live(tmp_path))
        await rt.start()
        try:
            d = rt.discovery
            d.allow_loopback = True
            cid = d.add_address("127.0.0.18", name="Reach Stacker Validation", ctype="mobius_server", ports=[18080], who="Casey")
            comp, gid = rt.inv.comps[cid], rt.inv.comp_group[cid]
            errs = []
            for args in (("127.0.0.18", "Again", "mobius_server", [18080]), ("8.8.8.8", "Public", "host", []),
                         ("127.0.0.19", "", "host", []), ("127.0.0.19", "X", "nonsense", []), ("127.0.0.19", "X", "host", ["a"])):
                try:
                    d.add_address(args[0], name=args[1], ctype=args[2], ports=args[3])
                    errs.append(None)
                except ValueError as e:
                    errs.append(str(e))
            host = d.add_address("127.0.0.19", name="File server", ctype="host", ports=[3389, 445], who="Casey")
            return (comp, gid, rt.inv.group_tab[gid], rt.inv.groups[gid].name, rt.scheduler.poller_of(cid), errs,
                    rt.inv.comps[host].checks, d.public()["added"])
        finally:
            await rt.stop()
    comp, gid, tab, gname, poller, errs, host_checks, added = asyncio.run(go())
    assert comp.host == "127.0.0.18" and comp.type == "mobius_server" and comp.checks == ["tcp:18080"]
    assert gid == "reach-stacker-validation" and tab == "control" and gname == "Reach Stacker Validation"
    assert poller is not None                                     # checked from now on
    assert "already on the dashboard" in errs[0] and "private IPv4" in errs[1] and "name" in errs[2]
    assert "unknown type" in errs[3] and "numbers" in errs[4]
    assert host_checks == ["tcp:445", "tcp:3389"]
    assert {a["name"] for a in added} == {"Reach Stacker Validation", "File server"} and all(a["own"] for a in added)
