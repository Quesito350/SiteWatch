"""1.4.0: a Cerbo's solar chargers found by themselves - charge state and daily yield without devices.xlsx's
Modbus unit. Made-up registers only."""

import asyncio
from types import SimpleNamespace

from .fake_devices import FakeModbus
from sitewatch.drivers import readers as R
from sitewatch.drivers.modbus import ModbusClient
from sitewatch.drivers.victron import find_chargers, read as read_cerbo
from sitewatch.events import EventStore
from sitewatch.model import CompResult, Metric
from sitewatch.pipeline import Pipeline
from sitewatch.rules import RuleSet, load_rules
from sitewatch.tsdb import MemoryTSDB

SYSTEM = {(100, 817): 40, (100, 818): 0, (100, 819): 0, (100, 840): 266, (100, 841): 65536 - 8, (100, 842): 65536 - 21,
          (100, 843): 80, (100, 850): 27, (100, 860): 32}
TWO = {**SYSTEM, (211, 775): 252, (211, 784): 4, (212, 775): 5, (212, 784): 11}


def _run(regs, fn):
    async def flow():
        srv = await FakeModbus(regs).start()
        try:
            return await fn(srv), srv
        finally:
            await srv.close()
    return asyncio.run(flow())


def test_the_sweep_asks_only_the_charge_state_register():
    async def go(srv):
        async with ModbusClient("127.0.0.1", srv.port) as m:
            return await find_chargers(m)
    found, srv = _run(TWO, go)
    assert found == [211, 212]
    assert {a for _u, a in srv.asked} == {775}                  # nothing else is read while looking
    assert 100 not in {u for u, _a in srv.asked} and len(srv.asked) == 247


def test_two_chargers_sum_their_yield():
    async def go(srv):
        async with ModbusClient("127.0.0.1", srv.port) as m:
            return await read_cerbo(m, [211, 212])
    (metrics, info), _srv = _run(TWO, go)
    m = {x.key: x.value for x in metrics}
    assert m["power_mppt_state"] == 252.0 and m["power_yield_today_kwh"] == 1.5
    assert info["solar_chargers"] == "unit 211: External control; unit 212: Float"


def _reader(port, unit=None):
    comp = SimpleNamespace(id="t1-gx", host="127.0.0.1", type="victron_cerbo",
                           model_extra={"modbus_port": port, **({"mppt_unit": unit} if unit else {})})
    return R.ModbusReader(comp)


def test_the_reader_finds_it_by_itself_and_a_typed_unit_wins():
    async def go(srv):
        r = _reader(srv.port)
        first = await r.read(1000.0)                  # the sweep starts beside the read
        await r._sweep
        second = await r.read(1030.0)
        typed = _reader(srv.port, 212)
        third = await typed.read(1060.0)
        return first, second, third, typed
    (first, second, third, typed), _srv = _run(TWO, go)
    assert first[1]["solar_charger"] == "Looking for it on Modbus..."
    assert "power_mppt_state" not in {x.key for x in first[0]}
    assert second[1]["solar_charger"] == "Modbus units 211, 212 (found by itself)"
    assert {x.key: x.value for x in second[0]}["power_yield_today_kwh"] == 1.5
    assert third[1]["solar_charger"] == "Modbus unit 212 (devices.xlsx)" and typed._sweep is None
    assert {x.key: x.value for x in third[0]}["power_mppt_state"] == 5.0


def test_none_found_says_so_and_looks_again_after_an_hour():
    async def go(srv):
        r = _reader(srv.port)
        await r.read(1000.0)
        await r._sweep
        quiet = await r.read(1030.0)
        n = len(srv.asked)
        await r.read(1000.0 + R.SWEEP_AGAIN_S - 1)
        before_hour = srv.asked[n:]
        await r.read(1000.0 + R.SWEEP_AGAIN_S)
        await r._sweep
        return quiet, before_hour
    (quiet, before_hour), _srv = _run(SYSTEM, go)
    assert quiet[1]["solar_charger"] == "None answered on Modbus - asked again every hour"
    # only the system registers until the hour is up (1.4.2: 6 reads - 855 and 866 too)
    assert len(before_hour) == 6 and {u for u, _a in before_hour} == {100}


def test_found_is_one_events_line(mini_inv):
    ev = EventStore()
    p = Pipeline(mini_inv, RuleSet(load_rules()), MemoryTSDB(), ev, clock=lambda: 0)
    for ts, text in ((10.0, "Looking for it on Modbus..."), (40.0, "Modbus unit 211 (found by itself)"),
                     (70.0, "Modbus unit 211 (found by itself)")):
        p.ingest([CompResult("t1-gx", ts, True, [Metric("ping_rtt_ms", 9.0)], {"solar_charger": text})], now=ts)
    lines = [e["reason"] for e in ev.system_events(0, 100)]
    assert lines == ["Trailer 1 · Victron Cerbo GX: solar charger found on Modbus unit 211 - its charge state and daily yield "
                     "are read from now on"]
