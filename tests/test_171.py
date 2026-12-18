"""1.7.1: a device that answers but can't be read stays Warning - the checks between two reads carry the
last read's outcome, good or failed (before, only a good one, so the card went OK / Warning every check)."""

import asyncio

from sitewatch.drivers.device import DevicePoller
from sitewatch.drivers.reach import ReachPoller
from sitewatch.drivers.readers import READ_EVERY_S, NothingToRead, ReadError
from sitewatch.events import EventStore
from sitewatch.model import CompResult, Metric, Status
from sitewatch.pipeline import Pipeline
from sitewatch.rules import RuleSet, load_rules
from sitewatch.tsdb import MemoryTSDB

from .test_readers import FakeReader

FAIL = ReadError("no SNMP answer (timeout)")


def _m(r):
    return {x.key: x.value for x in r.metrics}


def _ping(cid, t, up=True):
    if up:
        return CompResult(cid, t, True, [Metric("ping_rtt_ms", 2.0)], {"address": "10.0.1.7"})
    return CompResult(cid, t, False, error="no reply to ping")


def test_a_failed_read_goes_out_again_between_reads(mini_inv):
    p = DevicePoller(mini_inv.comps["t1-bc"], True, FakeReader(FAIL))
    first = p.merge(_ping("t1-bc", 0), FAIL)
    assert _m(first)["read_ok{via=snmp}"] == 0.0 and first.info["read_error"] == str(FAIL)
    for t in (10, 20):                                   # ping-only checks: the same failure, not a bare ping
        r = p.merge(_ping("t1-bc", t), None)
        assert r.reachable and _m(r) == {"ping_rtt_ms": 2.0, "read_ok{via=snmp}": 0.0}
        assert r.info["read_error"] == str(FAIL)
    good = p.merge(_ping("t1-bc", 30), ([Metric("rajant_peers", 3.0)], {"firmware": "11.31.1"}))
    assert _m(good)["read_ok{via=snmp}"] == 1.0 and "read_error" not in good.info
    between = p.merge(_ping("t1-bc", 40), None)          # a good read goes out again, as before
    assert _m(between) == {"ping_rtt_ms": 2.0, "rajant_peers": 3.0, "read_ok{via=snmp}": 1.0}
    assert between.info["firmware"] == "11.31.1"


def test_ping_lost_after_a_failed_read_is_not_reachable(mini_inv):
    p = DevicePoller(mini_inv.comps["t1-bc"], True, FakeReader(FAIL))
    p.merge(_ping("t1-bc", 0), FAIL)
    r = p.merge(_ping("t1-bc", 10, up=False), None)
    assert not r.reachable and r.error == "no reply to ping"     # the Offline path, as before


def test_a_cloud_read_repeats_its_own_answer_between_reads(mini_inv):
    p = DevicePoller(mini_inv.comps["t1-bc"], True, FakeReader(FAIL))
    p.ping_host, p.ports = None, []                       # read from a cloud only (ALMS, Celona)
    nothing = CompResult("t1-bc", 10, False, error="no answer")      # what a ping-less check gives
    p.merge(CompResult("t1-bc", 0, False, error="no answer"), FAIL)
    r = p.merge(nothing, None)
    assert not r.reachable and r.error == str(FAIL)       # the reader's reason, never "no answer"
    quiet = NothingToRead("no data for this access point yet")
    q = DevicePoller(mini_inv.comps["t1-bc"], True, FakeReader(quiet))
    q.ping_host, q.ports = None, []
    q.merge(CompResult("t1-bc", 0, False, error="no answer"), quiet)
    r = q.merge(nothing, None)
    assert r.reachable and _m(r) == {"cloud_ok{via=snmp}": 0.0}    # Unknown, never a miss
    assert r.info["reader"] == str(quiet)


def test_an_early_recheck_after_a_failed_read_still_says_not_read(mini_inv):
    p = DevicePoller(mini_inv.comps["t1-gx"], True, FakeReader(FAIL))
    p.merge(_ping("t1-gx", 0), FAIL)
    r = p.merge(_ping("t1-gx", 3), None)                  # the parent re-check: 3 s later, no read due
    assert _m(r)["read_ok{via=snmp}"] == 0.0


def test_a_failing_reader_turns_warning_once_and_stays(mini_inv, monkeypatch):
    """A Rajant pinged every 10 s whose reader fails for 10 minutes, then works: one Events line each way."""
    async def fake_ping(self, now):
        return [_ping(self.comp.id, now)]

    monkeypatch.setattr(ReachPoller, "poll", fake_ping)
    reader = FakeReader(FAIL)
    p = DevicePoller(mini_inv.comps["t1-bc"], True, reader)
    ev = EventStore()
    ev.start_run(0, "t", "test")
    pipe = Pipeline(mini_inv, RuleSet(load_rules()), MemoryTSDB(), ev, clock=lambda: 0)
    statuses = []
    for t in range(0, 900, 10):
        if t == 600:
            reader.result = ([Metric("rajant_peers", 3.0)], {})
        res = asyncio.run(p.poll(float(t)))
        pipe.ingest(res, now=float(t))
        statuses.append((t, pipe.state["t1-bc"].status))
    assert reader.reads == len(range(0, 900, int(READ_EVERY_S)))        # read every 30 s, pinged every 10 s
    flips = [(t, s) for (t, s), (_, before) in zip(statuses[1:], statuses) if s != before]
    warn = [t for t, s in flips if s == Status.WARNING]
    back = [t for t, s in flips if s == Status.OK and t > 0]
    assert len(warn) == 1 and 300 <= warn[0] <= 330                     # 5 minutes after the first failed read
    assert len(back) == 1 and 600 <= back[0] <= 630                     # the first good read
    assert all(s == Status.WARNING for t, s in statuses if warn[0] <= t < back[0])
    lines = [e for e in ev.events(0, 1000, ["t1-bc"], include_suppressed=True) if e["kind"] == "component"]
    assert [e["new"] for e in sorted(lines, key=lambda e: e["ts"]) if e["new"] in (Status.WARNING, Status.OK)
            and e["ts"] > 0] == [Status.WARNING, Status.OK]
