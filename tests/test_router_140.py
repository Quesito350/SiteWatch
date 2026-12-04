"""1.4.0: the vehicle router over SNMPv3 - a Mobius vehicle's IP is its router. Made-up names, logins and
addresses only."""

import asyncio
from sitewatch.drivers import readers as R
from sitewatch.drivers import snmp as S
from sitewatch.drivers import snmp_profiles as P
from sitewatch.drivers.device import DevicePoller
from sitewatch.events import EventStore
from sitewatch.history import History
from sitewatch.importers.build import TYPE_DEFAULTS
from sitewatch.inventory import parse_inventory
from sitewatch.rules import RuleSet, load_rules
from sitewatch.tsdb import MemoryTSDB

from .fake_devices import FakeSnmpAgent

USERS = {"swlab": ("auth-pass-123", "priv-pass-456")}
HR = P.HR_STORAGE


def _common(oid, descr, names, rx, tx):
    v = {P.SYS_DESCR: (S.OCTETS, descr.encode()), P.SYS_UPTIME: (S.TIMETICKS, 360000), P.SYS_NAME: (S.OCTETS, b"rt"),
         P.SYS_OBJECT: (S.OID, oid),
         f"{P.HR_CPU}.1": (S.INTEGER, 10), f"{P.HR_CPU}.2": (S.INTEGER, 20),
         f"{HR}.2.65536": (S.OID, P.HR_RAM), f"{HR}.4.65536": (S.INTEGER, 1024),
         f"{HR}.5.65536": (S.INTEGER, 1000), f"{HR}.6.65536": (S.INTEGER, 360),
         f"{HR}.2.131072": (S.OID, "1.3.6.1.2.1.25.2.1.4"), f"{HR}.5.131072": (S.INTEGER, 500),
         f"{HR}.6.131072": (S.INTEGER, 499)}
    for i, name in names.items():
        v[f"{P.IF_NAME}.{i}"] = (S.OCTETS, name.encode())
        v[f"{P.IF_HC_IN}.{i}"] = (S.COUNTER64, rx if name in ("WANbridge", "vlan1000", "vlan1001") else 7)
        v[f"{P.IF_HC_OUT}.{i}"] = (S.COUNTER64, tx if name in ("WANbridge", "vlan1000", "vlan1001") else 7)
    return v


def mikrotik(rx, tx):
    v = _common(P.MIKROTIK + ".1", "RouterOS RB941-2nD", {1: "ether1", 2: "WANbridge", 3: "bridge"}, rx, tx)
    v.update({P.MT_VOLT: (S.INTEGER, 139), P.MT_TEMP: (S.INTEGER, 0), P.MT_CPU_TEMP: (S.INTEGER, 455),
              P.MT_VERSION: (S.OCTETS, b"7.23.5")})
    return v


def westermo(rx, tx):
    return _common(P.WESTERMO + ".2.1", "Westermo Viper-212A-T4G, WeOS v5.30.0", {5: "vlan1", 6: "vlan1000", 7: "vlan1001"},
                   rx, tx)


def _two_reads(values_at):
    async def flow():
        agent = await FakeSnmpAgent(values_at(1000, 2000), users=USERS).start()
        try:
            state = {}
            async with S.SnmpClient("127.0.0.1", agent.port, version="3", user="swlab", auth_password="auth-pass-123",
                                    priv_password="priv-pass-456", timeout=0.5) as c:
                await P.read(c, "vehicle_router", state, 100.0)
                agent.values.update(values_at(1000 + 125_000, 2000 + 250_000))     # 10 s later
                return await P.read(c, "vehicle_router", state, 110.0)
        finally:
            agent.close()
    metrics, info = asyncio.run(flow())
    return {m.key: m.value for m in metrics}, info


def test_a_mikrotik_router():
    m, info = _two_reads(mikrotik)
    assert m["router_cpu_pct"] == 15.0 and m["router_mem_used_pct"] == 36.0
    assert m["wan_rx_bps"] == 100_000.0 and m["wan_tx_bps"] == 200_000.0          # WANbridge only
    assert m["router_supply_v"] == 13.9 and m["router_temp_c"] == 45.5             # no board sensor: the CPU's
    assert info["router"] == "MikroTik RB941-2nD" and info["software"] == "RouterOS 7.23.5"
    assert info["wan_interface"] == "WANbridge" and m["uptime_s"] == 3600.0


def test_a_westermo_router():
    m, info = _two_reads(westermo)
    assert m["wan_rx_bps"] == 200_000.0 and m["wan_tx_bps"] == 400_000.0          # both WAN VLANs
    assert "router_temp_c" not in m and "router_supply_v" not in m
    assert info["router"] == "Westermo Viper-212A-T4G" and info["software"] == "WeOS 5.30.0"
    assert info["wan_interface"] == "vlan1000, vlan1001"


def test_routers_use_the_router_snmpv3_user():
    for t in ("vehicle_router", "mikrotik", "westermo"):
        assert TYPE_DEFAULTS[t] == {"snmp_version": "3", "snmp_user_ref": "VEHICLE_ROUTER_SNMP_USER",
                                    "snmp_auth_ref": "VEHICLE_ROUTER_SNMP_AUTH", "snmp_priv_ref": "VEHICLE_ROUTER_SNMP_PRIV"}


def test_a_router_without_snmp_yet_is_a_note_not_a_warning(monkeypatch):
    for k, v in (("VEHICLE_ROUTER_SNMP_USER", "swlab"), ("VEHICLE_ROUTER_SNMP_AUTH", "auth-pass-123"),
                 ("VEHICLE_ROUTER_SNMP_PRIV", "priv-pass-456")):
        monkeypatch.setenv(k, v)
    comp = parse_inventory({"site": {"id": "lab", "name": "Lab"}, "vehicles": [{"id": "v", "name": "V", "components": [
        {"id": "v-ip", "type": "vehicle_router", "host": "127.0.0.1", "optional": True}]}]}).comps["v-ip"]
    r = R.SnmpReader(comp)
    assert not r.missing() and r.version == "3"
    r.port = 9                                                  # nothing answers there

    async def flow():
        r._client_for().timeout, r._client_for().retries = 0.2, 0
        try:
            await r.read(0.0)
        except R.ReadError as e:
            return e
    e = asyncio.run(flow())
    assert e.quiet and str(e) == R.NO_SNMP_YET
    poller = DevicePoller(comp, False, r)
    from sitewatch.model import CompResult
    out = poller.merge(CompResult("v-ip", 1.0, True, [], {}), e)
    assert out.info["reader"] == R.NO_SNMP_YET and not any(m.key == "read_ok" for m in out.metrics)


def test_the_router_is_in_the_vehicles_path():
    inv = parse_inventory({
        "site": {"id": "lab", "name": "Lab"},
        "vehicles": [{"id": "dozer", "name": "Dozer 7", "access": "rajant", "components": [
            {"id": "dozer-vcu", "type": "vcu"}, {"id": "dozer-ip", "type": "vehicle_router", "name": "Router",
                                                 "host": "10.200.4.60", "optional": True}]}]})
    hist = History(inv, RuleSet(load_rules()), MemoryTSDB(), EventStore())
    hops = [(h["key"], h.get("comp")) for h in hist.path("dozer")]
    assert ("router", "dozer-ip") in hops and hops.index(("router", "dozer-ip")) < hops.index(("vcu", "dozer-vcu"))
