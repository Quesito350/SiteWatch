"""1.4.2: a Cerbo's load worked out by SiteWatch when the Cerbo gives none ("Has DC system" off), and a battery
reading that doesn't add up (more charging than solar and chargers can give) - no made-up load, a Warning after
30 minutes. Made-up registers only."""

import asyncio

from .fake_devices import FakeModbus
from sitewatch.drivers.modbus import ModbusClient
from sitewatch.drivers.victron import LOAD_FROM_CERBO, LOAD_WORKED_OUT, read as read_cerbo
from sitewatch.model import Status
from sitewatch.rules import RuleMemory, RuleSet, load_rules


def _u16(v: int) -> int:
    return v & 0xFFFF


def _regs(batt_w: int, pv_w: int, dc_w: int = 0, ac=(0, 0, 0), charger_w: int | None = None,
          vebus_w: int | None = None) -> dict:
    regs = {(100, 817): ac[0], (100, 818): ac[1], (100, 819): ac[2], (100, 840): 260,
            (100, 841): _u16(round(batt_w / 26 * 10)), (100, 842): _u16(batt_w), (100, 843): 100,
            (100, 850): pv_w, (100, 860): _u16(dc_w)}
    if charger_w is not None:
        regs[(100, 855)] = charger_w
    if vebus_w is not None:
        regs[(100, 866)] = _u16(vebus_w)
    return regs


def _read(regs):
    async def flow():
        srv = await FakeModbus(regs).start()
        try:
            async with ModbusClient("127.0.0.1", srv.port) as m:
                metrics, info = await read_cerbo(m)
        finally:
            await srv.close()
        return {x.name: x for x in metrics}, info
    return asyncio.run(flow())


def test_load_worked_out_when_the_cerbo_gives_none():
    # night, no solar: the battery gives 47 W, so the load is 47 W (the Cerbo's own DC system reads 0)
    m, info = _read(_regs(batt_w=-47, pv_w=0, charger_w=0, vebus_w=0))
    assert m["power_load_w"].value == 47.0
    assert m["power_batt_check"].value == 0.0
    assert info["load_from"] == LOAD_WORKED_OUT and "batt_check" not in info
    # in the day: solar 187 W, 132 W of it into the battery
    m, _ = _read(_regs(batt_w=132, pv_w=187, charger_w=0, vebus_w=0))
    assert m["power_load_w"].value == 55.0


def test_the_cerbos_own_dc_load_wins_and_ac_is_added():
    m, info = _read(_regs(batt_w=-47, pv_w=0, dc_w=120, ac=(30, 5, 0), charger_w=0, vebus_w=0))
    assert m["power_load_w"].value == 155.0                   # 120 DC (the Cerbo's) + 35 AC
    assert info["load_from"] == LOAD_FROM_CERBO
    m, _ = _read(_regs(batt_w=-47, pv_w=0, ac=(30, 5, 0), charger_w=0, vebus_w=0))
    assert m["power_load_w"].value == 82.0                    # 47 worked out + 35 AC


def test_ve_bus_charging_and_dc_chargers_count_as_sources():
    m, _ = _read(_regs(batt_w=250, pv_w=0, vebus_w=300, charger_w=0))
    assert m["power_load_w"].value == 50.0 and m["power_batt_check"].value == 0.0
    m, _ = _read(_regs(batt_w=250, pv_w=20, charger_w=280, vebus_w=0))
    assert m["power_load_w"].value == 50.0 and m["power_batt_check"].value == 0.0
    # inverting: VE.Bus takes 200 W from the battery for the AC loads (counted in AC consumption)
    m, _ = _read(_regs(batt_w=-260, pv_w=0, ac=(200, 0, 0), vebus_w=-200, charger_w=0))
    assert m["power_load_w"].value == 260.0                   # 60 DC + 200 AC


def test_a_small_mismatch_is_no_alarm():
    m, _ = _read(_regs(batt_w=77, pv_w=57, charger_w=0, vebus_w=0))        # -20 W: measuring differences
    assert m["power_load_w"].value == 0.0 and m["power_batt_check"].value == 0.0


def test_a_battery_charging_more_than_its_sources_doesnt_add_up():
    # a stuck battery monitor: +416 W "charging" with 57 W of solar and no charger
    m, info = _read(_regs(batt_w=416, pv_w=57, charger_w=0, vebus_w=0))
    assert "power_load_w" not in m                            # no made-up load: the chart has a gap
    chk = m["power_batt_check"]
    assert chk.value == 1.0
    assert "416 W charging" in chk.note and "57 W" in chk.note and chk.note == info["batt_check"]
    # the Cerbo's own DC system power below -50 W ("Has DC system" on) says the same
    m, info = _read(_regs(batt_w=416, pv_w=57, dc_w=-359, charger_w=0, vebus_w=0))
    assert "power_load_w" not in m and m["power_batt_check"].value == 1.0
    assert info["load_from"] == LOAD_FROM_CERBO


def test_a_cerbo_without_the_charger_and_ve_bus_registers_still_reads():
    regs = _regs(batt_w=-47, pv_w=0)                          # 855 and 866 refused: counted as 0
    assert (100, 855) not in regs and (100, 866) not in regs
    m, _ = _read(regs)
    assert m["power_load_w"].value == 47.0 and m["power_batt_v"].value == 26.0


def _check(v: float, note: str = ""):
    from sitewatch.model import Metric
    return Metric("power_batt_check", v, note=note)


def test_doesnt_add_up_is_a_warning_after_30_minutes():
    rules, mem = RuleSet(load_rules()), RuleMemory()
    note = "it reads 416 W charging, solar and chargers give 57 W"
    assert rules.evaluate([_check(1, note)], 0, mem).status == Status.OK
    assert rules.evaluate([_check(1, note)], 29 * 60, mem).status == Status.OK
    ev = rules.evaluate([_check(1, note)], 30 * 60, mem)
    assert ev.status == Status.WARNING
    assert ev.reasons == [f"Battery reading: Doesn't add up - {note}"]
    assert rules.evaluate([_check(0)], 31 * 60, mem).status == Status.OK
    # a short spike never colours the card
    assert rules.evaluate([_check(1, note)], 40 * 60, mem).status == Status.OK


def test_a_site_with_a_charger_the_cerbo_cant_see_can_turn_it_off():
    rules, mem = RuleSet(load_rules()), RuleMemory()
    off = {"power_batt_check": {"enum": {"*": "ok"}}}
    for t in (0, 3600):
        assert rules.evaluate([_check(1, "x")], t, mem, off).status == Status.OK
