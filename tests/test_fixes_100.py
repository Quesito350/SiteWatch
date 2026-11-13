"""1.0.0: the errors in the test PC's log. A vehicle added from Mobius that leaves the inventory no longer stops
every later update (the Mobius reader and the scheduler drop what is gone), and a ping removes its socket's
reader before the socket closes (a cancelled read cleaned up after the close used to hit the next socket).
Made-up names only."""

import asyncio
import struct
import time
from types import SimpleNamespace

from sitewatch.drivers import reach
from sitewatch.drivers.mobius import MobiusPoller
from sitewatch.found import merge_added
from sitewatch.inventory import parse_inventory
from sitewatch.mobius_vehicles import MobiusVehicles
from sitewatch.positions import VehiclePositions
from sitewatch.runtime import Runtime
from sitewatch.scheduler import Scheduler

from .test_mobius_vehicles_097 import _fleet, _raw


def _with_dozer(now):
    mv = MobiusVehicles()
    mv.update(_fleet(now, {"Dozer9": {"ip": "10.200.4.50", "t": now}}), now)
    raw = _raw()
    raw2, _k, _g = merge_added(raw, mv.entries(raw, now)[0])
    return parse_inventory(raw2)


def test_a_vehicle_that_left_is_dropped_and_the_next_update_works():
    now = time.time()
    inv2 = _with_dozer(now)
    comps = [inv2.comps[c] for c in ("truck-a-vcu", "truck-a-gnss", "mobius-dozer9-vcu", "mobius-dozer9-gnss")]
    mp = MobiusPoller(inv2, comps, positions=VehiclePositions())
    inv3 = parse_inventory(_raw())                                   # the Dozer is gone (devices.xlsx has it, or quiet)
    mp.extend(inv3, [])                                              # was: KeyError 'mobius-dozer9'
    assert mp.prune(inv3) == ["mobius-dozer9-gnss", "mobius-dozer9-vcu"]
    assert mp.comp_ids == ["truck-a-vcu", "truck-a-gnss"] and mp.prune(inv3) == []
    assert all(v in mp.comp_ids for v in mp.by_group.values())


def test_the_scheduler_stops_pollers_of_devices_that_left():
    a, b, both = (SimpleNamespace(comp_ids=ids, interval=10.0, timeout=5.0) for ids in (["a"], ["b"], ["a", "b"]))
    s = Scheduler(pipeline=None, pollers=[a, b, both])
    s.add([])
    assert s.prune({"a": 1}) == 1 and s.pollers == [a, both]        # "both" still has a device here
    assert s.poller_of("b") is both and s.poller_of("a") is not None


def test_swap_inventory_drops_what_left():
    now = time.time()
    old, new = _with_dozer(now), parse_inventory(_raw())
    calls = []
    rt = SimpleNamespace(inv=old, base_hosts={}, history=None, mobius=None, can_ping=False,
                         pipeline=SimpleNamespace(swap_inventory=lambda i: None, sweep=lambda: None,
                                                  unchecked={"mobius-dozer9-ip": "x", "roller-bc": "y"}),
                         fleet=SimpleNamespace(prune=lambda inv: calls.append(("fleet", sorted(inv.comps))),
                                               extend=lambda inv, comps: calls.append(("extend", len(comps)))),
                         scheduler=SimpleNamespace(prune=lambda comps: calls.append(("scheduler", sorted(comps))) or 0,
                                                   poller_of=lambda cid: None, add=lambda p: None))
    Runtime.swap_inventory(rt, new, {})
    assert ("fleet", sorted(new.comps)) in calls and ("scheduler", sorted(new.comps)) in calls
    assert rt.pipeline.unchecked == {"roller-bc": "y"}


def test_a_ping_removes_its_reader_before_the_socket_closes(monkeypatch):
    order, replies = [], []

    class FakeSocket:
        def setblocking(self, flag): pass
        def fileno(self): return 4242
        def sendto(self, data, addr):
            seq = struct.unpack("!H", data[6:8])[0]
            replies.append(struct.pack("!BBHHH", 0, 0, 0, 0, seq))
            asyncio.get_running_loop().call_soon(cb[0])
        def recv(self, n):
            if not replies:
                raise BlockingIOError
            return replies.pop(0)
        def close(self): order.append("close")

    cb = [None]
    monkeypatch.setattr(reach, "PING_GAP_S", 0)
    monkeypatch.setattr(reach, "PING_WAIT_S", 0.2)

    async def go(count):
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(loop, "add_reader", lambda fd, fn: (order.append(("add", fd)), cb.__setitem__(0, fn)))
        monkeypatch.setattr(loop, "remove_reader", lambda fd: order.append(("remove", fd)))
        real = reach.socket.socket                      # only for the ping: the loop itself made its sockets already
        reach.socket.socket = lambda *a: FakeSocket()
        try:
            return await reach._linux_ping("192.0.2.1", count)
        finally:
            reach.socket.socket = real

    rtts = asyncio.run(go(3))
    assert len(rtts) == 3 and order == [("add", 4242), ("remove", 4242), "close"]
    order.clear()
    monkeypatch.setattr(FakeSocket, "sendto", lambda self, data, addr: None)        # no replies: the wait times out
    assert asyncio.run(go(2)) == [] and order == [("add", 4242), ("remove", 4242), "close"]
