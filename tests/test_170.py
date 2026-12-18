"""1.7.0: 300+ people watching at once, and a log of what SiteWatch read.

Part A - one answer shared by every viewer (web/shared.py), one VictoriaMetrics query per metric for the cards'
sparklines, saving on its own connections with at most QUERIES_AT_ONCE queries and a stuck pool built again
(tsdb.py), the "History not saved" note and events, live texts built once (web/ws.py), versioned static files
(web/app.py), one Mobius chart query for many viewers (drivers/mobius_explore.py).
Part B - the read log (readlog.py), Admin → Download the logs, "Log every check", and the problem report /
ticket naming it. Made-up names and addresses only."""

import asyncio
import csv
import io
import json
import re
import time
import zipfile
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from sitewatch import __version__, readlog, problem_ticket as pt
from sitewatch.config import Settings, register_secret
from sitewatch.drivers import allstop as A
from sitewatch.drivers.mobius_explore import HISTORY_AT_ONCE, MobiusExplorer
from sitewatch.events import EventStore
from sitewatch.history import SPARK_POINTS, History, pick_step
from sitewatch.inventory import parse_inventory
from sitewatch.model import CompResult, Info, Metric, Status
from sitewatch.pipeline import NodeState
from sitewatch.readlog import FULL_EVERY_S, READS, ReadLog, devices_csv, how_read
from sitewatch.rules import RuleSet, load_rules
from sitewatch.runtime import HISTORY_FAIL_S, HISTORY_NOTE, Runtime
from sitewatch.tsdb import QUERIES_AT_ONCE, MemoryTSDB, VictoriaTSDB
from sitewatch.web.app import FOREVER, STATIC, asset_tag
from sitewatch.web.shared import Shared, round_range
from sitewatch.web.ws import LiveTexts

from .conftest import EXAMPLE

PW = "correct-horse-battery"
HDR = {"X-Requested-With": "sitewatch"}


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    app = create_app_for(tmp_path_factory.mktemp("w170"))
    with TestClient(app) as c:
        yield c


def create_app_for(data_dir):
    from sitewatch.web.app import create_app
    return create_app(Settings(inventory=EXAMPLE, mode="sim", history_days=1, vm_url=None, deploy="docker",
                               data_dir=data_dir, dev_admin_password=PW))


def _admin(client):
    client.cookies.clear()
    assert client.post("/api/admin/login", json={"password": PW, "name": "Sam"}, headers=HDR).status_code == 200


# -- Part A ------------------------------------------------------------------------------------------------
def test_shared_one_build_for_many_kept_then_rebuilt_and_errors_not_kept():
    t = [0.0]
    sh = Shared(clock=lambda: t[0])
    calls = []

    async def build():
        calls.append(1)
        await asyncio.sleep(0.01)
        return len(calls)

    async def bad():
        raise RuntimeError("history store not answering")

    async def main():
        got = await asyncio.gather(*(sh.get(("a",), 10, build) for _ in range(20)))
        assert got == [1] * 20 and sh.builds == 1 and sh.hits == 19
        assert await sh.get(("b",), 10, build) == 2                     # other arguments: their own answer
        t[0] = 9.5
        assert await sh.get(("a",), 10, build) == 1                     # still fresh
        t[0] = 10.5
        assert await sh.get(("a",), 10, build) == 3                     # built again after its time
        for _ in range(2):
            with pytest.raises(RuntimeError):
                await sh.get(("c",), 10, bad)
        assert sh.builds == 5                                           # the error wasn't kept
        # a viewer who leaves mid-way cancels only their own wait, never the others' answer
        ev = asyncio.Event()

        async def slow():
            await ev.wait()
            return "ok"
        w1 = asyncio.ensure_future(sh.get(("d",), 10, slow))
        w2 = asyncio.ensure_future(sh.get(("d",), 10, slow))
        await asyncio.sleep(0)
        w1.cancel()
        ev.set()
        assert await w2 == "ok" and sh.builds == 6
        assert await sh.get(("d",), 10, slow) == "ok" and sh.builds == 6
    asyncio.run(main())
    assert round_range(125, 3725, 60) == (120.0, 3720.0)
    assert round_range(100, 101, 60) == (60.0, 120.0)                   # end at least a step after start


def test_sparklines_shared_by_viewers_seconds_apart(client):
    rt = client.app.state.rt
    groups = list(rt.inv.groups)[:5]
    step = pick_step(3600, 10, max_points=SPARK_POINTS)
    to = (time.time() // step) * step - 1
    before = rt.shared.builds
    a = client.get("/api/history/sparklines", params={"ids": ",".join(groups), "from": to - 3600, "to": to})
    b = client.get("/api/history/sparklines", params={"ids": ",".join(groups), "from": to - 3603, "to": to - 3})
    assert a.status_code == b.status_code == 200 and a.json() == b.json()
    assert rt.shared.builds == before + 1


def test_sparklines_one_query_per_metric_same_answer_as_per_group(example_inv):
    class Counting(MemoryTSDB):
        def __init__(self):
            super().__init__()
            self.many: list[tuple[str, list[str]]] = []

        async def query_range_many(self, name, comps, *a, **k):
            self.many.append((name, list(comps)))
            return await super().query_range_many(name, comps, *a, **k)

    tsdb = Counting()
    hist = History(example_inv, RuleSet(load_rules()), tsdb, EventStore())
    gids = list(example_inv.groups)
    heads = {g: hist.headline_of(g) for g in gids}
    now = 1_700_000_000.0
    for i, (cid, m) in enumerate(h for h in heads.values() if h):
        tsdb.write([(m, {"comp": cid}, float(i + k), now - 3000 + 60 * k) for k in range(40)])

    async def main():
        got = await hist.sparklines(gids, now - 3600, now)
        step = pick_step(3600, 10, max_points=SPARK_POINTS)
        for gid, h in heads.items():                    # what the per-group code gave
            res = await tsdb.query_range(h[1], {"comp": h[0]}, now - 3600, now, step, "avg")
            old = [[t, round(v, 3)] for t, v in res[0]["points"]] if res else []
            assert got[gid] == {"comp": h[0], "metric": h[1], "points": old}
        return got
    asyncio.run(main())
    metrics = {h[1] for h in heads.values() if h}
    assert len(tsdb.many) == len(metrics) < len(gids)


def test_vm_query_many_one_regex_escaped_query():
    seen = []

    def handler(request):
        seen.append(request.url.params["query"])
        series = [{"metric": {"comp": "a.b"}, "values": [[60, "1"], [120, "2"]]},
                  {"metric": {"comp": "c"}, "values": [[60, "3"]]},
                  {"metric": {"comp": "c"}, "values": [[60, "9"]]},              # a second series: the first wins
                  {"metric": {"comp": "a-b"}, "values": [[60, "5"]]}]            # not asked for
        return httpx.Response(200, json={"status": "success", "data": {"result": series}})

    async def main():
        vm = VictoriaTSDB("http://vm.test")
        await vm.client.aclose()
        vm.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        got = await vm.query_range_many("ping_rtt_ms", ["a.b", "c"], 0, 120, 60)
        await vm.close()
        return got
    got = asyncio.run(main())
    assert got == {"a.b": [[60.0, 1.0], [120.0, 2.0]], "c": [[60.0, 3.0]]}
    assert len(seen) == 1 and 'comp=~"a\\\\.b|c"' in seen[0] and seen[0].startswith("avg_over_time(sw_ping_rtt_ms{")


def test_vm_saving_has_its_own_connections_and_queries_wait_their_turn():
    seen = {"now": 0, "max": 0, "writes": 0}

    async def query(request):
        seen["now"] += 1
        seen["max"] = max(seen["max"], seen["now"])
        await asyncio.sleep(0.02)
        seen["now"] -= 1
        return httpx.Response(200, json={"status": "success", "data": {"result": []}})

    def write(request):
        seen["writes"] += 1
        return httpx.Response(204)

    async def main():
        vm = VictoriaTSDB("http://vm.test")
        assert vm.writer is not vm.client
        await vm.client.aclose()
        await vm.writer.aclose()
        vm.client = httpx.AsyncClient(transport=httpx.MockTransport(query))
        vm.writer = httpx.AsyncClient(transport=httpx.MockTransport(write))
        await asyncio.gather(*(vm.query_range("ping_rtt_ms", {"comp": f"c{i}"}, 0, 600, 60) for i in range(30)))
        assert seen["max"] == QUERIES_AT_ONCE and vm.queries == 30
        vm.write([("ping_rtt_ms", {"comp": "c1"}, 4.0, 100.0)])
        await vm.flush()
        assert seen["writes"] == 1 and not vm.buffer and vm.failing_since is None
        await vm.close()
    asyncio.run(main())


def test_vm_stuck_pool_built_again_and_saving_resumes():
    def stuck(request):
        raise httpx.PoolTimeout("no connection free")

    async def main():
        vm = VictoriaTSDB("http://vm.test")
        await vm.client.aclose()
        await vm.writer.aclose()
        vm.writer = httpx.AsyncClient(transport=httpx.MockTransport(stuck))
        fresh = []

        def new_client(n):
            fresh.append(n)
            return httpx.AsyncClient(transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json={"status": "success", "data": {"result": []}})))
        vm._new_client = new_client
        vm.write([("ping_rtt_ms", {"comp": "c1"}, 4.0, 100.0)])
        await vm.flush()
        assert vm.rebuilt == 0 and vm.failing_since and vm.buffer and vm.last_error
        await vm.flush()
        assert vm.rebuilt == 1 and fresh == [2]                 # the saving connections, built again
        await vm.flush()
        assert not vm.buffer and vm.failing_since is None and vm.last_error is None
        vm.client = httpx.AsyncClient(transport=httpx.MockTransport(stuck))
        for _ in range(2):
            with pytest.raises(httpx.PoolTimeout):
                await vm.query_range("ping_rtt_ms", {"comp": "c1"}, 0, 60, 60)
        assert vm.rebuilt == 2 and fresh[-1] == QUERIES_AT_ONCE + 2
        assert await vm.query_range("ping_rtt_ms", {"comp": "c1"}, 0, 60, 60) == []
        await asyncio.sleep(0.01)                               # the old clients close in the background
        await vm.close()
    asyncio.run(main())


def test_history_not_saved_note_events_and_health(client):
    ev = EventStore()
    tsdb = SimpleNamespace(failing_since=None, last_error=None)
    me = SimpleNamespace(tsdb=tsdb, notes=[], events=ev, _history_failing=False,
                         inv=SimpleNamespace(site=SimpleNamespace(timezone="America/Denver")))
    Runtime._history_note(me, 1000.0)
    assert me.notes == []
    tsdb.failing_since, tsdb.last_error = 1000.0, "write failed: no connection free"
    Runtime._history_note(me, 1000.0 + HISTORY_FAIL_S - 1)
    assert me.notes == []                                      # a short VictoriaMetrics restart says nothing
    Runtime._history_note(me, 1000.0 + HISTORY_FAIL_S)
    Runtime._history_note(me, 1000.0 + HISTORY_FAIL_S + 60)
    assert len(me.notes) == 1 and isinstance(me.notes[0], Info) and me.notes[0].startswith(HISTORY_NOTE)
    tsdb.failing_since = None
    Runtime._history_note(me, 2000.0)
    assert me.notes == []
    got = [(e["sys_kind"], e["reason"]) for e in sorted(ev.system_events(0, 3000), key=lambda e: e["ts"])]
    assert got == [("server", "History not saved since 17:16 - write failed: no connection free"),
                   ("server", "History is being saved again")]
    rt = client.app.state.rt
    assert client.get("/api/health").json()["tsdb_failing_s"] == 0
    rt.tsdb.failing_since = time.time() - 400
    try:
        assert client.get("/api/health").json()["tsdb_failing_s"] >= 400
    finally:
        del rt.tsdb.failing_since


def test_live_texts_built_once_for_every_viewer():
    class Pipe:
        version = 5

        def snapshot(self):
            return {"version": self.version, "ts": 1.0, "nodes": {"a": {"s": 1}}}

        def delta_since(self, v):
            return {"version": self.version, "ts": 1.0, "nodes": {"a": {"s": 2}} if v < 5 else {}}

    r = SimpleNamespace(pipeline=Pipe(), progress=SimpleNamespace(pct=100.0))
    t = LiveTexts()
    first = t.snapshot(r)
    assert all(t.snapshot(r) == first for _ in range(300)) and t.built == 1
    assert json.loads(first[1])["type"] == "snapshot" and first[0] == 5
    r.pipeline.version = 6
    d = [t.delta(r, 5) for _ in range(300)]
    assert all(x == d[0] for x in d) and t.built == 2 and d[0][0] == 6
    assert t.delta(r, 4) != d[0] and t.built == 3                 # a viewer further behind: its own text
    t.snapshot(r)
    assert t.built == 4                                           # a new version: a new snapshot


def test_static_versioned_forever_page_and_old_paths(client):
    page = client.get("/")
    assert page.headers["cache-control"] == "no-store"
    assert f'"/static/{__version__}/js/app.js"' in page.text and f'"/static/{__version__}/css/app.css"' in page.text
    assert '"/static/img/favicon.ico"' in page.text
    v = client.get(f"/static/{__version__}/js/app.js")
    assert v.status_code == 200 and v.headers["cache-control"] == FOREVER
    old = client.get("/static/js/app.js")
    assert old.status_code == 200 and old.headers["cache-control"] == "no-cache" and old.content == v.content
    assert client.get("/static/0.0.1/js/app.js").status_code == 404         # another version's address
    meta = client.get("/api/meta")
    assert meta.headers["cache-control"] == "no-store"
    for resp in (page, v, old, meta):
        assert resp.headers["x-content-type-options"] == "nosniff" and resp.headers["referrer-policy"] == "no-referrer"
        assert "default-src" in resp.headers["content-security-policy"]
    assert asset_tag("docker") == __version__ and re.fullmatch(re.escape(__version__) + r"-\d+", asset_tag("dev"))
    for p in (STATIC / "js").rglob("*.js"):                     # the modules follow the versioned address
        text = p.read_text(encoding="utf-8")
        assert not re.search(r"""from\s+["']/static""", text) and "import(" not in text, p.name


def test_mobius_chart_one_query_for_many_viewers_two_at_a_time():
    running = {"now": 0, "max": 0, "n": 0}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def query(self, sql, db):
            running["now"] += 1
            running["n"] += 1
            running["max"] = max(running["max"], running["now"])
            await asyncio.sleep(0.02)
            running["now"] -= 1
            return [{"values": [[100, 1.5], [160, 2.5]]}]

    inv = parse_inventory({"site": {"id": "lab", "name": "Lab", "timezone": "America/Denver"},
                           "mobius": {"influx_url": "http://127.0.0.1:9", "database": "mobius", "asset_tag": "Vehicle"},
                           "vehicles": [], "control_room": [], "infrastructure": []})

    async def main():
        ex = MobiusExplorer(inv, pause=0)
        ex._client = lambda: FakeClient()
        row = {"v": 1.0, "_q": {"who": "Vehicle", "value": "Made-up Truck", "tags": {}, "db": "mobius"}, "_field": "Value"}
        ex.kept = {"g1": {(f"Table {i}", "Value"): dict(row) for i in range(6)}}
        got = await asyncio.gather(*(ex.history("g1", "Table 0", "Value", "1h") for _ in range(10)))
        assert running["n"] == 1 and all(g == got[0] for g in got) and got[0]["points"] == [[100, 1.5], [160, 2.5]]
        await asyncio.gather(*(ex.history("g1", f"Table {i}", "Value", "1h") for i in range(1, 6)))
        assert running["n"] == 6 and running["max"] == HISTORY_AT_ONCE
    asyncio.run(main())


# -- Part B: the read log ----------------------------------------------------------------------------------
def _readlog(tmp_path, inv=None):
    t = [1_800_000_000.0]
    rl = ReadLog(clock=lambda: t[0])
    state = {cid: NodeState(cid, "component") for cid in (inv.comps if inv else {})}
    rl.configure(tmp_path / "logs", inv, state, "America/Denver")
    return rl, t, state


def _lines(rl, kind="CHECK"):
    return [ln for ln in rl.text().splitlines() if ln[21:].startswith(kind)]


def test_read_log_normal_level_changes_errors_and_full_lines(tmp_path, mini_inv):
    rl, t, state = _readlog(tmp_path, mini_inv)
    T = t[0]

    def res(cid, ts, **k):
        return CompResult(cid, ts, k.pop("reachable", True), metrics=k.pop("metrics", [Metric("ping_rtt_ms", 4.1)]),
                          info=k.pop("info", {"firmware": "11.31.1"}), duration_ms=12.0, **k)
    radio = SimpleNamespace(reader=SimpleNamespace(label=lambda: "SNMP v2c"), ping_host="10.0.2.61")
    rl.checks([res("tr1-radio", T), res("t1-bc", T)], {"tr1-radio": radio})
    lines = _lines(rl)
    assert len(lines) == 2 and "Truck 1" in lines[0] and "(tr1-radio) rajant 10.0.2.61 ping + SNMP v2c  OK  12 ms" in lines[0]
    assert "| ping_rtt_ms=4.1 | firmware=11.31.1" in lines[0]
    rl.checks([res("tr1-radio", T + 10), res("t1-bc", T + 10)])
    assert len(_lines(rl)) == 2                                  # nothing changed: nothing written
    rl.checks([res("tr1-radio", T + 20, reachable=False, error="no answer in 2 s", metrics=[], info={})])
    rl.checks([res("tr1-radio", T + 30, reachable=False, error="no answer in 2 s", metrics=[], info={})])
    lines = _lines(rl)
    assert len(lines) == 3 and "ERROR no answer in 2 s" in lines[2]          # when it starts, not every check
    state["t1-bc"].status, state["t1-bc"].reasons = Status.CRITICAL, ["Not responding"]
    rl.checks([res("t1-bc", T + 40)])
    assert len(_lines(rl)) == 4 and "CRITICAL (Not responding)" in _lines(rl)[3]   # its status changed
    rl.checks([res("t1-bc", T + 50, info={"firmware": "11.32.0"})])
    assert "firmware=11.32.0" in _lines(rl)[4]                   # a watched fact changed
    rl.checks([res("tr1-radio", T + 60, reachable=False, error="no answer in 3 s", metrics=[], info={})])
    assert len(_lines(rl)) == 5                                  # only a number changed: the same error
    rl.checks([res("t1-bc", T + 70, info={"read_error": "no SNMP answer (timeout)", "firmware": "11.32.0"})])
    n = len(_lines(rl))
    for k in range(4):        # the reader's read (with its note) and ping-only checks (without) take turns
        rl.checks([res("t1-bc", T + 80 + 10 * k, info={"read_error": "no SNMP answer (timeout)"} if k % 2 else {})])
    assert len(_lines(rl)) == n
    rl.checks([res("t1-bc", T + 130, metrics=[Metric("read_ok", 1.0)], info={})])
    assert len(_lines(rl)) == n + 1                              # a good read: the note is gone - a change
    rl.checks([res("tr1-radio", T + FULL_EVERY_S + 20, reachable=False, error="no answer in 2 s", metrics=[], info={}),
               res("t1-bc", T + FULL_EVERY_S + 20, info={"firmware": "11.32.0"})])
    assert len(_lines(rl)) == n + 3                              # the full line every 10 minutes, failing or not
    rl.configure(None)


def test_read_log_every_check_ends_by_itself(tmp_path, mini_inv):
    rl, t, _ = _readlog(tmp_path, mini_inv)
    until = rl.detail(45, "Sam")
    assert until == t[0] + 30 * 60 and rl.status()["detail_by"] == "Sam" and rl.detailed
    for i in range(5):
        rl.checks([CompResult("t1-bc", t[0] + i, True, metrics=[Metric("ping_rtt_ms", 4.0)])])
    assert len(_lines(rl)) == 5
    assert "every check logged for 30 min (by Sam)" in rl.text()
    t[0] += 30 * 60 + 1
    assert not rl.detailed and rl.status() == {"detail_until": None, "detail_by": None, "file": True}
    for i in range(5):
        rl.checks([CompResult("t1-bc", t[0] + i, True, metrics=[Metric("ping_rtt_ms", 4.0)])])
    assert len(_lines(rl)) == 6                                  # back to a full line every 10 minutes
    rl.configure(None)


def test_read_log_never_secrets_positions_or_names(tmp_path, mini_inv):
    register_secret("pw-READ-secret-77")
    rl, t, state = _readlog(tmp_path, mini_inv)
    info = {"lat": 41.1234567, "lon": -111.9876543, "operator": "Pat Example", "login_user": "Pat Example",
            "allstop_ids": "fp-zz-91", "firmware": "1.2", "note": "x pw-READ-secret-77 y",
            "map_position": "40.7581234, -111.8961234 (Celona Orchestrator)", "pos": [40.7581234, -111.8961234]}
    rl.checks([CompResult("tr1-gnss", t[0], False, metrics=[Metric("gnss_lat", 41.1234567), Metric("gnss_sats", 14)],
                          info=info, error="login pw-READ-secret-77 refused\nsecond line")])
    state["tr1-gnss"].info = dict(info)
    state["tr1-gnss"].metrics = {"gnss_lat": 41.1234567, "gnss_sats": 14}
    text = rl.text() + devices_csv(mini_inv, state, "America/Denver")
    for never in ("pw-READ-secret-77", "41.123456", "111.987654", "Pat Example", "fp-zz-91", "40.758123", "111.896123"):
        assert never not in text, never
    assert "login ***** refused second line" in rl.text() and "gnss_sats=14" in text and "firmware=1.2" in text
    assert all(ln[:4].isdigit() for ln in rl.text().splitlines())          # one line per entry
    rl.configure(None)


def test_read_log_rotates_and_reads_back_by_time(tmp_path, monkeypatch):
    monkeypatch.setattr(readlog, "FILE_MAX", 5000)
    rl, t, _ = _readlog(tmp_path)
    for i in range(600):
        t[0] += 60
        rl.source("Made-up source", f"line {i:03d} " + "x" * 60)
    names = sorted(p.name for p in (tmp_path / "logs").iterdir())
    assert "reads.log.1" in names and len(names) <= readlog.FILE_KEEP + 1
    text = rl.text()
    assert text.rstrip().endswith("x" * 60) and "line 599" in text and "line 000" not in text   # the oldest went
    recent = rl.text(since=t[0] - 10 * 60 + 1)
    assert [ln.split("line ")[1][:3] for ln in recent.splitlines()] == [f"{i:03d}" for i in range(590, 600)]
    rl.configure(None)


def test_read_log_victoriametrics_minute_line(tmp_path):
    rl, t, _ = _readlog(tmp_path)
    vm = SimpleNamespace(kind="victoriametrics", last_error=None, buffer=[1, 2], queries=7, slowest_query_ms=12.0, rebuilt=1)
    rl.tick(t[0], tsdb=vm)
    t[0] += 61
    rl.tick()                                                      # a round's call: the store is remembered
    lines = [ln for ln in rl.text().splitlines() if "VictoriaMetrics:" in ln]
    assert len(lines) == 2 and "saving OK, waiting to be saved 2, queries 7, slowest 12 ms, connections rebuilt 1" in lines[0]
    assert "queries 0, slowest 0 ms" in lines[1] and vm.queries == 0
    rl.configure(None)


def test_how_read():
    snmp = SimpleNamespace(reader=SimpleNamespace(label=lambda: "SNMP v3"), ping_host="192.0.2.5")
    assert how_read(snmp) == "ping + SNMP v3"
    prop = SimpleNamespace(reader=SimpleNamespace(label="Modbus TCP"), ping_host=None)          # a property / class text
    assert how_read(prop) == "Modbus TCP"
    assert how_read(SimpleNamespace(reader=SimpleNamespace(), ping_host=None)) == "SimpleNamespace"
    assert how_read(SimpleNamespace(ping_host="192.0.2.6")) == "ping"


def _payload(c, t, sender="IGNITION"):
    return json.dumps({"senderId": sender, "command": c, "timeStamp": t * 1000}).encode()


def test_read_log_all_stop_broker_lines(tmp_path, monkeypatch):
    rl, t, _ = _readlog(tmp_path)
    monkeypatch.setattr(readlog, "READS", rl)
    inv = parse_inventory({"site": {"id": "lab", "name": "Lab", "timezone": "America/Denver"}, "control_room": [
        {"id": "as", "name": "All-Stop", "kind": "server", "components": [
            {"id": "as-broker", "type": "allstop", "host": "10.200.0.11"}]}]})
    a = A.AllStopReader(inv.comps["as-broker"], inv)
    a._on_link("refused: not authorised", False)
    a._on_link("refused: not authorised", False)                # the same: said once
    a._on_link("", True)
    now = time.time()
    a._on_message(A.TOPIC, _payload("run", now), now)
    a._on_message(A.TOPIC, _payload("run", now + 1), now + 1)     # no change: counted, no line
    a._on_message(A.TOPIC, _payload("stop", now + 2), now + 2)
    a._on_message(A.TOPIC, b"not json", now + 3)
    rl.tick()
    text = rl.text()
    assert text.count("not connected - refused: not authorised") == 1 and "All-Stop MQTT 10.200.0.11:" in text
    assert "connected, subscribed to asi/stop_cmd" in text
    assert "NOTHING YET -> RUN from IGNITION" in text and "RUN -> STOP from IGNITION" in text
    assert "RUN from IGNITION, clock offset" not in text                        # only while every check is logged
    summary = [ln for ln in text.splitlines() if "last minute:" in ln][0]
    assert "RUN from IGNITION 2" in summary and "STOP from IGNITION 1" in summary
    assert "messages that weren't an All-Stop command 1" in summary
    rl.configure(None)


def test_read_log_influx_queries_never_values(tmp_path):
    rl, t, _ = _readlog(tmp_path)
    url = "http://192.0.2.50:8086"
    sql = 'SELECT last("Speed") FROM "Made-up Table" WHERE "Vehicle" = \'Made-up Truck\''
    rl.influx_query(url, sql, 12, 35.0, 4.0)
    assert "SOURCE" not in rl.text()                                    # normal level: in the summary only
    for _ in range(3):                                               # the same error: said once
        rl.influx_query(url, sql, 0, 5000.0, None, error="cannot reach the server (ConnectTimeout)")
    assert rl.text().count("Mobius InfluxDB 192.0.2.50:8086: Made-up Table: ERROR cannot reach the server") == 1
    t[0] += FULL_EVERY_S
    rl.influx_query(url, sql, 0, 5000.0, None, error="cannot reach the server (ConnectTimeout)")
    assert rl.text().count("ERROR cannot reach the server") == 2                # again after 10 minutes
    rl.influx_query(url, "SHOW MEASUREMENTS", 0, 9.0, None, error="InfluxDB wants a user and password")
    assert "SHOW MEASUREMENTS: ERROR InfluxDB wants a user" in rl.text()       # another error: said
    rl.detail(30)
    rl.influx_query(url, sql, 12, 35.0, 4.0)
    assert "Made-up Table: 12 rows, newest 4 s old (35 ms)" in rl.text() and "192.0.2.50:8086: answering again" in rl.text()
    rl.tick()
    text = rl.text()
    assert "last minute: errors 5, queries 2, rows 24, slowest 5000 ms, newest data 4 s old" in text
    assert "Made-up Truck" not in text and "Speed" not in text
    rl.configure(None)


# -- Download the logs, every check, the problem report --------------------------------------------------
def test_download_the_logs_zip(client):
    rt = client.app.state.rt
    assert client.get("/api/admin/log").status_code == 401
    _admin(client)
    register_secret("pw-ZIP-secret-55")
    READS._write(time.time() - 7200, "SOURCE", "Made-up source: two hours ago")
    READS.source("Made-up source", "now pw-ZIP-secret-55")
    for span, old in (("1h", False), ("24h", True), ("all", True)):
        r = client.get("/api/admin/log", params={"range": span})
        assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
        assert re.match(r'attachment; filename="sitewatch-logs-[a-z0-9-]+-\d{8}-\d{4}\.zip"', r.headers["content-disposition"])
        z = zipfile.ZipFile(io.BytesIO(r.content))
        assert set(z.namelist()) == {"sitewatch.log", "reads.log", "devices-now.csv", "about.txt"}
        reads = z.read("reads.log").decode("utf-8")
        assert "Made-up source: now *****" in reads and ("two hours ago" in reads) == old, span
        assert all("pw-ZIP-secret-55" not in z.read(n).decode("utf-8") for n in z.namelist())
    rows = list(csv.DictReader(io.StringIO(z.read("devices-now.csv").decode("utf-8"))))
    assert len(rows) == len(rt.inv.comps) and {"name", "type", "group", "address", "status", "values", "info"} <= set(rows[0])
    about = z.read("about.txt").decode("utf-8")
    assert f"Version: {__version__}" in about and "Read log (reads.log): normal level" in about
    assert "everything kept" in about and "Never in them: passwords" in about
    assert client.get("/api/admin/log", params={"range": "week"}).status_code == 400
    said = [(e["reason"], e.get("actor")) for e in rt.events.system_events(0, time.time() + 1)]
    assert ("Logs downloaded (the last hour)", "Sam") in said and ("Logs downloaded (everything kept)", "Sam") in said


def test_every_check_button(client):
    rt = client.app.state.rt
    client.cookies.clear()
    assert client.post("/api/admin/reads-detail", json={"minutes": 30}, headers=HDR).status_code == 401
    _admin(client)
    r = client.post("/api/admin/reads-detail", json={"minutes": 30}, headers=HDR)
    assert r.status_code == 200 and r.json()["detail_until"] > time.time() + 29 * 60 and r.json()["detail_by"] == "Sam"
    assert client.get("/api/admin/status").json()["reads"]["detail_until"] == r.json()["detail_until"]
    assert client.post("/api/admin/reads-detail", json={"minutes": 31}, headers=HDR).status_code == 400
    assert client.post("/api/admin/reads-detail", json={"minutes": 0}, headers=HDR).json()["detail_until"] is None
    said = [e["reason"] for e in rt.events.system_events(0, time.time() + 1)]
    assert "Every check logged for 30 minutes" in said and "Read log back to the normal level" in said


def test_problem_report_has_the_read_log_and_the_ticket_names_it(client):
    rt = client.app.state.rt
    client.cookies.clear()
    READS.source("Made-up source", "a line for the report")
    d = client.post("/api/problem", json={"text": "the map is blank", "page": "#/map"}, headers=HDR).json()
    z = zipfile.ZipFile(rt.problem_reports.path(d["id"]))
    assert {"reads.log", "devices-now.csv", "report.txt"} <= set(z.namelist())
    assert "a line for the report" in z.read("reads.log").decode("utf-8")
    assert len(list(csv.DictReader(io.StringIO(z.read("devices-now.csv").decode("utf-8"))))) == len(rt.inv.comps)
    assert "Read log (reads.log): normal level" in z.read("report.txt").decode("utf-8")
    log = pt.decode(d["sw"])["log"]
    assert f"Full logs: problem report {d['id']} (Admin → Report a problem → Kept reports)" in log
