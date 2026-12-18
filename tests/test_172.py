"""1.7.2: gentle on the Mobius InfluxDB - the explorer skips a table the server refuses and goes on, stops after three
in a row (or no server) and goes on from there next time, looks back an hour at most after a start, remembers what it
learned across restarts and looks up only new tables' layout, a query at most every PAUSE_S; the VCU settings read a
day merged after the first week's read, with a time limit on InfluxDB 3; a login's user name is not masked; RTK
correction age warns only when it stays high. Made-up names, tables and values only."""

import asyncio
import json
import time

import pytest

from sitewatch import config
from sitewatch.config import load_secrets_file, mask, register_secret
from sitewatch.drivers import mobius_explore as mx
from sitewatch.drivers.influx import InfluxClient, InfluxError
from sitewatch.drivers.mobius_explore import MobiusExplorer
from sitewatch.drivers.mobius_map import normalise
from sitewatch.drivers.vcu_settings import VcuSettings
from sitewatch.inventory import parse_inventory
from sitewatch.model import Metric, Status
from sitewatch.rules import RuleMemory, RuleSet, load_rules

from .fake_devices import FakeInflux
from .test_vcu_130 import VS, _read, _table, _vcu

TAG = "Vehicle"


def _inv(url):
    return parse_inventory({
        "site": {"id": "lab", "name": "Lab", "timezone": "America/Denver"},
        "mobius": {"influx_url": url, "database": "mobius", "asset_tag": TAG},
        "vehicles": [{"id": "truck-a", "name": "Truck A", "mobius_asset": "Truck Alpha", "components": [
            {"id": "truck-a-bc", "type": "rajant", "host": "10.200.0.5"}]}],
        "control_room": [], "infrastructure": []})


def _tables(now, n=10):
    who = {TAG: "Truck Alpha"}
    t = {f"Table {i:02d}": {"fields": {"Value": "float"}, "tags": {TAG: ["Truck Alpha"]},
                            "points": [(now - 30, who, {"Value": float(i)})]} for i in range(n)}
    t["Stranger"] = {"fields": {"Speed": "float", "token": "string"}, "tags": {TAG: ["Truck Omega"]},
                     "points": [(now - 20, {TAG: "Truck Omega"}, {"Speed": 4.5, "token": "made-up-leak"})]}
    return t


def _selects(fake):
    return [q for q in fake.queries if q.startswith("SELECT *")]


def _refuse(*names, text="Resources exhausted: made-up"):
    return lambda q: text if q.startswith("SELECT *") and any(f'FROM "{n}"' in q for n in names) else None


# -- the explorer ------------------------------------------------------------------------------------------------
def test_a_refused_table_is_skipped_and_the_pass_goes_on():
    now = time.time()
    fake = FakeInflux("mobius", _tables(now), refuse=_refuse("Table 03"))
    try:
        ex = MobiusExplorer(_inv(fake.url), pause=0)
        asyncio.run(ex.once(now))
        rows = {r["m"] for r in ex.group("truck-a")["rows"]}
        assert ex.passes == 1 and ex.last_ok == now and ex.error is None                   # the pass finished
        assert "Table 04" in rows and "Table 09" in rows and "Table 03" not in rows
        assert ex.skip["Table 03"] == {"until": now + mx.SKIP_S, "n": 1} and ex.report(now)["skipped"] == 1
        fake.queries.clear()
        asyncio.run(ex.once(now + 60))
        assert not any('"Table 03"' in q for q in _selects(fake)) and len(_selects(fake)) == 10
        asyncio.run(ex.once(now + mx.SKIP_S + 1))                                          # asked again: refused again
        assert ex.skip["Table 03"]["n"] == 2 and ex.skip["Table 03"]["until"] == now + mx.SKIP_S + 1 + 2 * mx.SKIP_S
        fake.refuse = None
        asyncio.run(ex.once(now + 4 * mx.SKIP_S))
        assert "Table 03" not in ex.skip and "Table 03" in {r["m"] for r in ex.group("truck-a")["rows"]}
        assert ex.report(now + 4 * mx.SKIP_S)["skipped"] == 0
    finally:
        fake.close()


def test_three_refusals_in_a_row_stop_and_the_next_try_goes_on_there(monkeypatch):
    now = time.time()
    fake = FakeInflux("mobius", _tables(now), refuse=_refuse("Table 02", "Table 03", "Table 04"))
    try:
        ex = MobiusExplorer(_inv(fake.url), pause=0)
        with pytest.raises(InfluxError, match="3 tables in a row refused"):
            asyncio.run(ex.once(now))
        order = [m for _db, m in ex.schema]
        nxt = order[order.index("Table 04") + 1]
        assert ex.cursor == order.index("Table 04") + 1 and ex.passes == 0 and ex.last_ok is None
        assert ex.report(now)["progress"] == f"{ex.cursor}/{len(order)}"
        fake.refuse, fake.queries[:] = None, []
        asyncio.run(ex.once(now + 300))                                                    # goes on from there
        sel = _selects(fake)
        assert sel[0].startswith(f'SELECT * FROM "{nxt}"')
        assert not any('"Table 00"' in q or '"Table 01"' in q for q in sel)               # not from the first again
        assert all("now() - 1h" in q for q in sel) and ex.passes == 1 and ex.cursor == 0  # the first pass's window kept
        # no server for one table: the pass stops there, and the next try starts with that table
        real = InfluxClient.query

        async def gone(self, q, db=None, timeout=None):
            if '"Table 06"' in q:
                raise InfluxError("cannot reach the made-up server (ConnectError)")
            return await real(self, q, db, timeout)
        monkeypatch.setattr(InfluxClient, "query", gone)
        with pytest.raises(InfluxError, match="cannot reach"):
            asyncio.run(ex.once(now + 600))
        assert order[ex.cursor] == "Table 06" and "Table 06" not in ex.skip
        monkeypatch.setattr(InfluxClient, "query", real)
        fake.queries[:] = []
        asyncio.run(ex.once(now + 900))
        assert _selects(fake)[0].startswith('SELECT * FROM "Table 06"') and ex.passes == 2
    finally:
        fake.close()


def test_the_first_look_back_is_short():
    ex = MobiusExplorer(_inv("http://127.0.0.1:1"), pause=0)
    assert ex.first_window(1000.0) == "1h"                                  # nothing saved (was 24h)
    ex.saved_at = 1000.0
    assert ex.first_window(1120.0) == "10m"                                 # at least 10 minutes
    assert ex.first_window(1000.0 + 1800) == "31m"                          # back to the save, + a minute
    assert ex.first_window(1000.0 + 86400) == "60m"                         # at most an hour


def test_what_it_learned_is_kept_across_a_restart(tmp_path):
    now = time.time()
    fake = FakeInflux("mobius", _tables(now))
    path = tmp_path / "mobius_explore.json"
    try:
        ex1 = MobiusExplorer(_inv(fake.url), pause=0, state_path=path)
        asyncio.run(ex1.once(now))
        asyncio.run(ex1.save(force=True))
        text = path.read_text(encoding="utf-8")
        assert "made-up-leak" not in text and '"token"' not in text          # secret-like fields never kept
        ex2 = MobiusExplorer(_inv(fake.url), pause=0, state_path=path)
        assert ex2.schema == ex1.schema and ex2.group("truck-a")["rows"] == ex1.group("truck-a")["rows"]
        assert ex2.everything()["unmatched"] == ex1.everything()["unmatched"] and ex2.unmatched["Vehicle=Truck Omega"]["_keys"]
        assert ex2.saved_at is not None and ex2.report(now)["from_saved"] and ex2.passes == 0
        fake.queries.clear()
        asyncio.run(ex2.once(now + 60))                                     # layout known: no SHOW at all
        assert not [q for q in fake.queries if q.startswith("SHOW")]
        assert _selects(fake) and all("now() - 10m" in q for q in _selects(fake))   # back to the save: 10 min
        other = json.loads(text)
        other["url"] = "http://192.0.2.99:8086"                              # another server's save: not used
        path.write_text(json.dumps(other), encoding="utf-8")
        assert MobiusExplorer(_inv(fake.url), pause=0, state_path=path).saved_at is None
        path.write_text("{ not json", encoding="utf-8")                      # broken: starts afresh
        ex4 = MobiusExplorer(_inv(fake.url), pause=0, state_path=path)
        assert ex4.saved_at is None and ex4.schema == {}
    finally:
        fake.close()


def test_only_new_tables_are_looked_up_and_all_once_a_day(tmp_path):
    now = time.time()
    fake = FakeInflux("mobius", _tables(now, n=4))
    path = tmp_path / "mobius_explore.json"
    try:
        ex1 = MobiusExplorer(_inv(fake.url), pause=0, state_path=path)
        asyncio.run(ex1.once(now))
        asyncio.run(ex1.save(force=True))
        fake.measurements["Brand New"] = {"fields": {"Value": "float"}, "tags": {TAG: ["Truck Alpha"]},
                                          "points": [(now - 10, {TAG: "Truck Alpha"}, {"Value": 1.0})]}
        ex2 = MobiusExplorer(_inv(fake.url), pause=0, state_path=path)
        fake.queries.clear()
        asyncio.run(ex2.once(now + mx.SCHEMA_EVERY_S + 1))
        looked = [q for q in fake.queries if q.startswith("SHOW FIELD KEYS")]
        assert looked == ['SHOW FIELD KEYS FROM "Brand New"'] and ("mobius", "Brand New") in ex2.schema
        fake.queries.clear()
        asyncio.run(ex2.once(now + mx.LAYOUT_FULL_S + 1))                    # the daily full look
        assert len([q for q in fake.queries if q.startswith("SHOW FIELD KEYS")]) == 6
    finally:
        fake.close()


def test_a_query_at_most_every_pause(monkeypatch):
    now = time.time()
    fake = FakeInflux("mobius", _tables(now, n=4))
    waits = []
    real = asyncio.sleep

    async def sleep(d, *a, **k):
        if d == mx.PAUSE_S:
            waits.append(d)
            d = 0
        return await real(d, *a, **k)
    try:
        monkeypatch.setattr(asyncio, "sleep", sleep)
        ex = MobiusExplorer(_inv(fake.url))                                  # the default pause
        asyncio.run(ex.once(now))
        assert mx.PAUSE_S == 0.25 and mx.PASS_S == 300.0
        assert len(waits) == len(fake.queries) - 1 > 10                      # the layout's queries too
    finally:
        fake.close()


# -- VCU settings ------------------------------------------------------------------------------------------------
def test_vcu_settings_a_week_first_then_a_day_merged():
    now = time.time()
    fake = FakeInflux("mobius", _table(now))
    try:
        vs = VcuSettings(normalise(VS), "Vehicle")
        assert _read(fake, vs, now)
        first = [q for q in fake.queries if q.startswith("SELECT")]
        assert "now() - 7d" in first[-1] and len(vs.vcus) == 7
        fake.queries.clear()
        fake.measurements["Unit Config"]["points"] += _vcu(now, "Tractor 7", "t7", age=5, subsys=76)
        assert _read(fake, vs, now + 601)
        sel = [q for q in fake.queries if q.startswith("SELECT")]
        assert "now() - 1d" in sel[-1]                                       # a day, merged
        by = {(v["vehicle"], v["ident"]["Hw"]): v for v in vs.vcus.values()}
        assert len(vs.vcus) == 7 and by[("Tractor 7", "t7")]["subsystem_id"] == 76
        assert by[("Grader 3", "g3")]["subsystem_id"] == 21                  # not in the last day: kept
        assert _read(fake, vs, now + 8 * 86400 - 30) is True                 # a week on: old VCUs go
        assert len(vs.vcus) < 7
        assert _read(fake, vs, now + 10 * 86400)                             # the last good read too old: a week again
        assert "now() - 7d" in [q for q in fake.queries if q.startswith("SELECT")][-1]
    finally:
        fake.close()


def test_vcu_setting_names_have_a_time_limit_on_influxdb_3():
    now = time.time()
    fake = FakeInflux("mobius", _table(now), version="3.7.0")
    try:
        vs = VcuSettings(normalise(VS), "Vehicle")
        assert _read(fake, vs, now)
        shows = [q for q in fake.queries if q.startswith("SHOW TAG VALUES")]
        assert shows and all("WHERE time > now() - 7d" in q for q in shows)
    finally:
        fake.close()


# -- masking -----------------------------------------------------------------------------------------------------
def test_a_user_name_is_not_masked(tmp_path):
    register_secret("Breadmaker", "LAB_SNMP_USER")
    register_secret("pw-lab-auth-1729", "LAB_SNMP_AUTH")
    assert mask("Breadmaker FE1 auth pw-lab-auth-1729") == "Breadmaker FE1 auth *****"
    register_secret("ops-lab@example.com", "SITEWATCH_SMTP_USER")          # an email address: can be a person's
    assert mask("from ops-lab@example.com") == "from *****"
    register_secret("Twofold-77", "OTHER_USER")
    register_secret("Twofold-77", "OTHER_PASSWORD")                        # also a password: masked
    assert mask("Twofold-77") == "*****"
    f = tmp_path / "secrets.env"
    f.write_text("SHEET_USER=Labsheetuser\nSHEET_PASSWORD=Labsheetpass9\nSHEET_LOGIN=Loginname\n", encoding="utf-8")
    load_secrets_file(f)
    assert mask("Labsheetuser Loginname Labsheetpass9") == "Labsheetuser Loginname *****"
    assert "Breadmaker" not in config._SECRETS


# -- RTK correction age ------------------------------------------------------------------------------------------
def test_correction_age_warns_only_when_it_stays_high():
    rules, mem = RuleSet(load_rules()), RuleMemory()

    def at(t, v):
        return rules.evaluate([Metric("gnss_corr_age_s", float(v))], float(t), mem).status
    seen = {at(t, 4 + (i % 2)) for i, t in enumerate(range(0, 300, 16))}  # 4, 5, 4, 5 ... for 5 minutes
    assert seen == {Status.OK}
    assert at(300, 6) == Status.OK and at(316, 6) == Status.OK and at(332, 6) == Status.WARNING
    mem2 = RuleMemory()
    assert rules.evaluate([Metric("gnss_corr_age_s", 31.0)], 0.0, mem2).status == Status.OK
    assert rules.evaluate([Metric("gnss_corr_age_s", 31.0)], 31.0, mem2).status == Status.CRITICAL
