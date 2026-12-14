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
      855      DC charger power           uint16       W     (1.4.2; a refusal counts as 0)
      860      DC system power            int16        W
      866      VE.Bus charge power        int16        W     (1.4.2; negative while inverting; a refusal counts as 0)
    each solar charger's own unit ID, com.victronenergy.solarcharger
      775      charge state               uint16       0 Off, 2 Fault, 3 Bulk, 4 Absorption, 5 Float, ...
      784      yield today                uint16  /10  kWh

1.4.0: the solar chargers' units are found by themselves (`find_chargers`): every unit but 100 is asked for
register 775 once; a Cerbo answers "gateway path unavailable" at once for a unit it hasn't got (a whole sweep took
7.5 s on a real Cerbo). devices.xlsx's "Modbus unit" (`mppt_unit`) still wins when it is given.

1.4.2: the load. The Cerbo gives its DC loads (860) only when Settings > System setup > "Has DC system" is on; with
it off 860 reads 0. SiteWatch then works them out as the Cerbo would: solar + DC chargers + VE.Bus - battery power.
The load is that plus the AC consumption. When the battery reads more than BATT_SLACK_W more charging than solar,
chargers and VE.Bus can give (the DC load comes out below -BATT_SLACK_W, worked out or the Cerbo's own), the battery
reading doesn't add up - its monitor is wrong, or a charger the Cerbo can't see is charging it: no load is recorded
and power_batt_check is 1 (a Warning once it has lasted 30 min, rules_default.yaml).

Switch it on in the Cerbo: Settings > Services > Modbus TCP > Enable (newer Venus OS: Settings > Integrations >
Modbus TCP Server).
"""

from __future__ import annotations

from ..model import Metric
from .modbus import ModbusClient, ModbusError, ModbusRefused, signed

SYSTEM_UNIT = 100
CHARGE_STATE = 775
YIELD_TODAY = 784
UNITS = tuple(u for u in range(0, 248) if u != SYSTEM_UNIT)       # Modbus unit IDs a Cerbo can map a device to
BATT_SLACK_W = 50          # 1.4.2: shunt vs charger measuring differences; a DC load down to -50 W counts as 0
LOAD_FROM_CERBO = "Cerbo"
LOAD_WORKED_OUT = "worked out by SiteWatch from battery and solar ('Has DC system' is off on the Cerbo)"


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


async def _optional(m: ModbusClient, reg: int, is_signed: bool) -> int:
    """1.4.2: a register not every Cerbo has (no DC charger, no VE.Bus): a refusal counts as 0."""
    try:
        v = (await m.read_holding(SYSTEM_UNIT, reg, 1))[0]
    except ModbusRefused:
        return 0
    return signed(v) if is_signed else v


def load_metrics(batt_w: int, pv_w: int, charger_w: int, vebus_w: int, dc_system_w: int, ac_w: int,
                 ) -> tuple[list[Metric], dict]:
    """1.4.2: the load (the Cerbo's DC system power, or worked out when it gives 0) and whether the battery reading
    adds up."""
    sources = pv_w + charger_w + vebus_w
    if dc_system_w:
        dc, info = dc_system_w, {"load_from": LOAD_FROM_CERBO}
    else:
        dc, info = sources - batt_w, {"load_from": LOAD_WORKED_OUT}
    if dc < -BATT_SLACK_W:
        note = (f"it reads {batt_w} W charging, solar and chargers give {sources} W: the battery monitor is wrong, "
                f"or a charger the Cerbo can't see is charging it")
        info["batt_check"] = note
        return [Metric("power_batt_check", 1.0, note=note)], info
    return [Metric("power_load_w", float(max(0, dc) + ac_w)), Metric("power_batt_check", 0.0)], info


async def read(m: ModbusClient, chargers: int | list[int] | tuple[int, ...] | None = None) -> tuple[list[Metric], dict]:
    ac = await m.read_holding(SYSTEM_UNIT, 817, 3)
    batt = await m.read_holding(SYSTEM_UNIT, 840, 4)
    pv = await m.read_holding(SYSTEM_UNIT, 850, 1)
    dc = await m.read_holding(SYSTEM_UNIT, 860, 1)
    charger_w = await _optional(m, 855, False)
    vebus_w = await _optional(m, 866, True)
    metrics = [
        Metric("power_batt_v", batt[0] / 10.0),
        Metric("power_batt_a", signed(batt[1]) / 10.0),
        Metric("power_batt_w", float(signed(batt[2]))),
        Metric("power_soc_pct", float(batt[3])),
        Metric("power_pv_w", float(pv[0])),
    ]
    load, info = load_metrics(signed(batt[2]), pv[0], charger_w, vebus_w, signed(dc[0]), sum(ac))
    metrics += load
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
