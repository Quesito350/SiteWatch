"""1.4.1: a Cerbo whose Modbus TCP is switched on finds its solar charger at once (1.4.0 waited an hour after the
sweep failed on the refusal); a sweep Modbus breaks off is tried again after 2 minutes, doubling. Made-up registers."""

import asyncio
import socket
from types import SimpleNamespace

from .fake_devices import FakeModbus
from sitewatch.drivers import readers as R
from sitewatch.drivers.modbus import ModbusError

REGS = {(100, 817): 40, (100, 818): 0, (100, 819): 0, (100, 840): 266, (100, 841): 65536 - 8,
        (100, 842): 65536 - 21, (100, 843): 80, (100, 850): 27, (100, 860): 32, (239, 775): 3, (239, 784): 9}


def _reader(port):
    comp = SimpleNamespace(id="t9-gx", host="127.0.0.1", type="victron_cerbo", model_extra={"modbus_port": port})
    return R.ModbusReader(comp)


def _free_port():
    with socket.socket() as so:
        so.bind(("127.0.0.1", 0))
        return so.getsockname()[1]


def test_modbus_switched_on_finds_the_charger_at_once():
    async def flow():
        port = _free_port()
        r = _reader(port)
        try:
            await r.read(1000.0)                      # Modbus TCP off: nothing listens
            refused = None
        except R.ReadError as e:
            refused = str(e)
        swept_while_off = r._sweep
        srv = await FakeModbus(REGS).start("127.0.0.1", port)      # switched on
        try:
            first = await r.read(1030.0)
            await r._sweep
            second = await r.read(1060.0)
        finally:
            await srv.close()
        return refused, swept_while_off, first, second
    refused, swept_while_off, first, second = asyncio.run(flow())
    assert refused and "refused" in refused
    assert swept_while_off is None                     # no sweep while the reads fail
    assert first[1]["solar_charger"] == "Looking for it on Modbus..."
    assert second[1]["solar_charger"] == "Modbus unit 239 (found by itself)"
    assert {x.key: x.value for x in second[0]}["power_yield_today_kwh"] == 0.9


def test_a_broken_off_sweep_is_tried_again_after_2_then_4_minutes(monkeypatch):
    calls = []
    real = R.victron.find_chargers

    async def flaky(m):
        calls.append(len(calls))
        if len(calls) <= 2:
            raise ModbusError("no answer from 127.0.0.1:502 (lab)")
        return await real(m)
    monkeypatch.setattr(R.victron, "find_chargers", flaky)

    async def flow():
        srv = await FakeModbus(REGS).start()
        r = _reader(srv.port)
        out = []
        try:
            for t in (1000.0, 1000.0 + 119, 1000.0 + 120, 1120.0 + 239, 1120.0 + 240, 1400.0):
                res = await r.read(t)
                if r._sweep:
                    await r._sweep
                out.append((t, len(calls), r.charger_text(), res))
        finally:
            await srv.close()
        return out, (r.wait_s, r.retry_s)
    out, after = asyncio.run(flow())
    assert [n for _t, n, _txt, _r in out] == [1, 1, 2, 2, 3, 3]
    assert out[0][2] == "Not looked for yet (no answer from 127.0.0.1:502 (lab)) - tried again in 2 minutes"
    assert out[2][2].endswith("tried again in 4 minutes")
    assert out[4][2] == "Modbus unit 239 (found by itself)"
    assert {x.key: x.value for x in out[5][3][0]}["power_mppt_state"] == 3.0
    assert after == (R.SWEEP_AGAIN_S, R.SWEEP_RETRY_S)          # found: back to the normal waits


def test_the_retry_doubles_up_to_the_hour(monkeypatch):
    async def never(m):
        raise ModbusError("no answer (lab)")
    monkeypatch.setattr(R.victron, "find_chargers", never)

    async def flow():
        srv = await FakeModbus(REGS).start()
        r = _reader(srv.port)
        waits, t = [], 0.0
        try:
            for _ in range(7):
                await r.read(t)
                await r._sweep
                waits.append(r.wait_s)
                t += r.wait_s                        # the next sweep is due exactly then
        finally:
            await srv.close()
        return waits, r.charger_text()
    waits, text = asyncio.run(flow())
    assert waits == [120, 240, 480, 960, 1920, 3600, 3600]
    assert text.endswith("tried again in an hour")
