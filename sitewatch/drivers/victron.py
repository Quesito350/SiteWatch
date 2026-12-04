"""Victron Cerbo GX over Modbus TCP -> our power_* metrics.

Register numbers, types and scales are from Victron's "Modbus-TCP register list" (rev 3.81,
victronenergy.com - Whitepapers). A value is the register divided by its scale.

    unit 100, com.victronenergy.system   (no set-up needed beyond switching Modbus TCP on)
      817-819  AC consumption L1-L3       uint16  W
      840      battery voltage            uint16  /10  V
      841      battery current            int16   /10  A
      842      battery power              int16        W
      843      battery state of charge    uint16       %
      850      PV DC-coupled power        uint16       W
      860      DC system power            int16        W
    each solar charger's own unit ID, com.victronenergy.solarcharger
      775      charge state               uint16       0 Off, 2 Fault, 3 Bulk, 4 Absorption, 5 Float, ...
      784      yield today                uint16  /10  kWh

1.4.0: the solar chargers' units are found by themselves (`find_chargers`): every unit but 100 is asked for
register 775 once; a Cerbo answers "gateway path unavailable" at once for a unit it hasn't got (a whole sweep took
7.5 s on a real Cerbo). devices.xlsx's "Modbus unit" (`mppt_unit`) still wins when it is given.

Switch it on in the Cerbo: Settings > Services > Modbus TCP > Enable.
"""

from __future__ import annotations

from ..model import Metric
from .modbus import ModbusClient, ModbusError, ModbusRefused, signed

SYSTEM_UNIT = 100
CHARGE_STATE = 775
YIELD_TODAY = 784
UNITS = tuple(u for u in range(0, 248) if u != SYSTEM_UNIT)       # Modbus unit IDs a Cerbo can map a device to


async def find_chargers(m: ModbusClient) -> list[int]:
    """The units that answer the solar charger's charge-state register - nothing else is asked. A refusal means no
    charger there; a timeout or a dropped connection raises (the sweep is tried again later)."""
    found = []
    for unit in UNITS:
        try:
            await m.read_holding(unit, CHARGE_STATE, 1)
        except ModbusRefused:
            continue
        found.append(unit)
    return found


async def read(m: ModbusClient, chargers: int | list[int] | tuple[int, ...] | None = None) -> tuple[list[Metric], dict]:
    ac = await m.read_holding(SYSTEM_UNIT, 817, 3)
    batt = await m.read_holding(SYSTEM_UNIT, 840, 4)
    pv = await m.read_holding(SYSTEM_UNIT, 850, 1)
    dc = await m.read_holding(SYSTEM_UNIT, 860, 1)
    metrics = [
        Metric("power_batt_v", batt[0] / 10.0),
        Metric("power_batt_a", signed(batt[1]) / 10.0),
        Metric("power_batt_w", float(signed(batt[2]))),
        Metric("power_soc_pct", float(batt[3])),
        Metric("power_pv_w", float(pv[0])),
        Metric("power_load_w", float(max(0, signed(dc[0])) + sum(ac))),
    ]
    info: dict = {}
    units = [int(chargers)] if isinstance(chargers, int) else list(chargers or [])
    states: list[tuple[int, int]] = []
    total = 0.0
    errors = []
    for unit in units:
        try:
            state = await m.read_holding(unit, CHARGE_STATE, 1)
            yld = await m.read_holding(unit, YIELD_TODAY, 1)
        except ModbusError as e:
            errors.append(f"unit {unit}: {e}")
            continue
        states.append((unit, state[0]))
        total += yld[0] / 10.0
    if states:                       # 1.4.0: two or more chargers: today's yield is their sum, the state the first's
        metrics += [Metric("power_mppt_state", float(states[0][1])), Metric("power_yield_today_kwh", round(total, 1))]
    if len(states) > 1:
        from ..catalog import METRICS
        names = METRICS["power_mppt_state"].enum or {}
        info["solar_chargers"] = "; ".join(f"unit {u}: {names.get(s, s)}" for u, s in states)
    if errors:
        info["mppt_error"] = "solar charger " + "; ".join(errors)
    return metrics, info
