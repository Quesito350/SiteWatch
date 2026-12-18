"""What SiteWatch read (1.7.0): data/logs/reads.log, the log an admin downloads or attaches to a ticket.

sitewatch.log has the server's own messages (updates, sign-ins, warnings); this one has what each device and
each shared source answered - the SNMP / HTTP / Modbus / Mobius / MQTT side - so a problem can be followed
from the logs alone.

Device checks (Scheduler, after each round):
    2026-12-18 14:02:11  CHECK  Rajant node 12 (rajant-12) rajant 192.0.2.12 SNMP v2c  OK 41 ms  OK
                         | ping_rtt_ms=4.1 rajant_peers=3 | firmware=11.31.1
  normal:      a full line for each device every FULL_EVERY_S, and a line whenever its status, its error (a
               failed check's reason) or a watched fact (address, firmware, link in use, a reader's note) changes
               - so a failure is logged when it starts and every FULL_EVERY_S while it lasts;
  every check: Admin → "Log every check" for up to DETAIL_MAX_MIN minutes - every check of every device, every
               All-Stop message and every Mobius query.
Shared sources (`source()`): the Mobius InfluxDB (a summary a minute; an error as a device's - when it starts or
changes, then every FULL_EVERY_S while it lasts, `source_error()`; each query in "every check"),
the All-Stop broker (connected / refused / lost, each RUN / STOP / FAIL change, messages a minute by sender),
VictoriaMetrics (a summary a minute).

Never in it (as the problem report): secrets (every line through config.mask()), GNSS positions (lat / lon),
people's names (info keys like user / operator / login), the All-Stop fingerprint, raw Mobius rows - only
SiteWatch's own values made from them, and query counts and ages.

10 MB x 10 files, rotating (about 10 days at Mendon at the normal level).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from zoneinfo import ZoneInfo

LOG_FILE = "reads.log"
FILE_MAX = 10_000_000
FILE_KEEP = 9                  # + the current file = 10
FULL_EVERY_S = 600.0
SUMMARY_EVERY_S = 60.0
DETAIL_MAX_MIN = 30
VALUE_MAX = 120

NEVER_KEYS = re.compile(r"(^|_)(lat|lon|lng|long|latitude|longitude|pos|position|coords?|gps)$|user|login|account|mail|"
                        r"person|operator|^allstop_ids$",
                        re.IGNORECASE)
HOW_BY_CLASS = {"ModbusReader": "Modbus", "StarlinkReader": "Starlink gRPC", "GroovReader": "groov HTTPS",
                "AllStopReader": "EMQX API + MQTT", "AlmsReader": "ALMS API", "CelonaReader": "Celona API",
                "CelonaCloudReader": "Celona API", "NetmakerReader": "Netmaker API",
                "InfluxAgeReader": "Mobius InfluxDB", "MobiusServerReader": "Mobius InfluxDB",
                "MobiusPoller": "Mobius InfluxDB", "NetmakerPoller": "Netmaker API", "SimPoller": "simulator"}
_FROM = re.compile(r'\bFROM\s+("(?:[^"\\]|\\.)+"|[^\s,;()]+)', re.IGNORECASE)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def _shape(text) -> str:
    """An error or a note without its numbers - "silent for 27 min" and "... 28 min" are the same error."""
    return _NUMBER.sub("#", str(text or ""))


def _fmt(v) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:.4g}"
    if isinstance(v, (dict, list, tuple)):
        try:
            text = json.dumps(v, separators=(",", ":"), ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(v)
    else:
        text = str(v)
    text = text.replace("\n", " ").replace("\r", " ")
    return text if len(text) <= VALUE_MAX else text[: VALUE_MAX - 1] + "…"


def how_read(poller) -> str:
    """SNMP v2c / Modbus / Mobius InfluxDB … for a poller; "ping" when it only pings / checks ports."""
    reader = getattr(poller, "reader", None)
    if reader is not None:
        label = getattr(reader, "label", None)            # a property / class text ("SNMP v3", "Modbus TCP") or a method
        if callable(label):
            label = label()
        how = label if isinstance(label, str) and label else HOW_BY_CLASS.get(type(reader).__name__,
                                                                             type(reader).__name__)
        return f"ping + {how}" if getattr(poller, "ping_host", None) else how
    name = type(poller).__name__
    if name in HOW_BY_CLASS:
        return HOW_BY_CLASS[name]
    return "ping" if getattr(poller, "ping_host", None) else "ports" if getattr(poller, "ports", None) else name


class ReadLog:
    def __init__(self, clock=time.time):
        self.clock = clock
        self.log = logging.getLogger("sitewatch.reads")
        self.log.propagate = False             # not into sitewatch.log or the problem report's last lines
        self.log.setLevel(logging.INFO)
        self.handler: RotatingFileHandler | None = None
        self.path: Path | None = None
        self.tz = ZoneInfo("UTC")
        self.inv = None
        self.state = None
        self.detail_until = 0.0
        self.detail_by: str | None = None
        self._last: dict[str, tuple[float, tuple]] = {}        # comp -> (last full line, what it said)
        self._facts: dict[str, dict] = {}                       # comp -> its watched facts so far (_check)
        self._sources: dict[str, dict] = {}                     # source -> counts since the last summary
        self._errors: dict[str, tuple[float, str]] = {}         # source -> (last written, the error) - source_error()
        self._summary_at = 0.0
        self.tsdb = None                                        # the history store, for its minute line

    # -- setup ---------------------------------------------------------------------------------------------------
    def configure(self, log_dir: Path | str | None, inv=None, state=None, timezone: str | None = None) -> None:
        """Write to <log_dir>/reads.log (None: nowhere - tests, or a folder that can't be written)."""
        if self.handler is not None:
            self.log.removeHandler(self.handler)
            self.handler.close()
            self.handler = None
        self.inv, self.state = inv, state
        if timezone:
            self.tz = ZoneInfo(timezone)
        self._last.clear()
        self._facts.clear()
        self._sources.clear()
        self._errors.clear()
        if log_dir is None:
            self.path = None
            return
        try:
            Path(log_dir).mkdir(parents=True, exist_ok=True)
            self.path = Path(log_dir) / LOG_FILE
            h = RotatingFileHandler(self.path, maxBytes=FILE_MAX, backupCount=FILE_KEEP, encoding="utf-8", delay=True)
            h.setFormatter(logging.Formatter("%(message)s"))
            self.handler = h
            self.log.addHandler(h)
        except OSError:
            self.path = self.handler = None

    def set_inventory(self, inv, state=None) -> None:
        self.inv = inv
        if state is not None:
            self.state = state

    # -- every check for a while ---------------------------------------------------------------------------------
    def detail(self, minutes: float, by: str | None = None) -> float:
        """Log every check for `minutes` (at most DETAIL_MAX_MIN; 0 stops it). Returns the end time (0: off)."""
        minutes = max(0.0, min(float(minutes), DETAIL_MAX_MIN))
        now = self.clock()
        self.detail_until = now + minutes * 60 if minutes else 0.0
        self.detail_by = by if minutes else None
        self._write(now, "LOG", f"every check logged for {minutes:g} min" + (f" (by {by})" if by else "")
                    if minutes else "back to the normal level (a full line per device every 10 min, changes, errors)")
        return self.detail_until

    @property
    def detailed(self) -> bool:
        return self.clock() < self.detail_until

    def status(self) -> dict:
        now = self.clock()
        return {"detail_until": self.detail_until if now < self.detail_until else None, "detail_by": self.detail_by
                if now < self.detail_until else None, "file": bool(self.handler)}

    # -- writing -------------------------------------------------------------------------------------------------
    def _write(self, ts: float, kind: str, text: str) -> None:
        if self.handler is None:
            return
        from .config import mask
        when = dt.datetime.fromtimestamp(ts, self.tz)
        try:
            text = (mask(text) or "").replace("\r", " ").replace("\n", " ")     # one line per entry, always
            self.log.info("%s  %-6s %s", f"{when:%Y-%m-%d %H:%M:%S}", kind, text)
        except Exception:  # noqa: BLE001 - the log must never break a check
            pass

    def checks(self, results, pollers_of: dict | None = None) -> None:
        """One round of device checks (Scheduler.run, after Pipeline.ingest)."""
        if self.handler is None or not results:
            return
        detailed = self.detailed
        for r in results:
            try:
                self._check(r, detailed, (pollers_of or {}).get(r.comp_id))
            except Exception:  # noqa: BLE001
                pass
        self.tick()

    def _check(self, r, detailed: bool, poller) -> None:
        st = self.state.get(r.comp_id) if self.state is not None else None
        status = st.status.name if st is not None else "?"
        reason = st.reasons[0] if st is not None and st.reasons else ""
        info = {k: v for k, v in (r.info or {}).items() if not NEVER_KEYS.search(str(k))}
        from .pipeline import READ_NOTES, WATCH_INFO
        # what counts as a change: the watched facts so far - a check that doesn't carry one (the ping-only checks
        # between a reader's reads) leaves it as it was, a good read clears the reader's notes (as the pipeline
        # does) - and the error, with numbers left out of errors and notes
        facts = self._facts.setdefault(r.comp_id, {})
        if any(m.name == "read_ok" and m.value == 1.0 for m in (r.metrics or [])):
            for k in READ_NOTES:
                facts.pop(k, None)
        facts.update({k: _fmt(info[k]) if k in WATCH_INFO else _shape(info[k]) for k in WATCH_INFO + READ_NOTES
                      if k in info})
        watched = tuple(sorted(facts.items()))
        said = (bool(r.reachable), _shape(r.error), status, watched)
        last = self._last.get(r.comp_id)
        changed = last is None or last[1] != said
        full_due = last is None or r.ts - last[0] >= FULL_EVERY_S
        if not (detailed or changed or full_due):     # a failure: when it starts or its reason changes, then
            return                                    # with the full line every FULL_EVERY_S while it lasts
        self._last[r.comp_id] = (r.ts if (full_due or last is None) else last[0], said)
        c = self.inv.comps.get(r.comp_id) if self.inv is not None else None
        name = self.inv.node_name(r.comp_id) if c is not None else r.comp_id
        head = f"{name} ({r.comp_id})"
        if c is not None:
            head += f" {c.type} {c.host or '-'}"
        if poller is not None:
            head += f" {how_read(poller)}"
        result = f"ERROR {r.error}" if r.error else ("OK" if r.reachable else "no answer")
        line = f"{head}  {result}  {r.duration_ms:.0f} ms  {status}" + (f" ({reason})" if reason and status != "OK" else "")
        metrics = " ".join(f"{m.name}={_fmt(m.value)}" for m in (r.metrics or []) if not NEVER_KEYS.search(m.name))
        if metrics:
            line += f" | {metrics}"
        if info and (detailed or changed or full_due):
            line += " | " + " ".join(f"{k}={_fmt(v)}" for k, v in info.items())
        self._write(r.ts, "CHECK", line)

    def source(self, name: str, text: str, ts: float | None = None, every: bool = False) -> None:
        """A line from a shared source. every=True: only while every check is logged."""
        if self.handler is None or (every and not self.detailed):
            return
        self._write(ts or self.clock(), "SOURCE", f"{name}: {text}")

    def source_error(self, name: str, error: str, text: str, ts: float | None = None) -> None:
        """A shared source's error - as a device's: when it starts or changes, then every FULL_EVERY_S while it
        lasts (the minute summaries count every one); each one while every check is logged."""
        if self.handler is None:
            return
        ts = ts or self.clock()
        last = self._errors.get(name)
        if self.detailed or last is None or last[1] != _shape(error) or ts - last[0] >= FULL_EVERY_S:
            self._errors[name] = (ts, _shape(error))
            self.source(name, text, ts)

    def source_ok(self, name: str, ts: float | None = None) -> None:
        """The source answers again after an error: said once."""
        if self.handler is not None and self._errors.pop(name, None) is not None:
            self.source(name, "answering again", ts)

    def count(self, name: str, key: str, n: int = 1, ms: float | None = None, newest_age: float | None = None) -> None:
        """Add to a shared source's summary for this minute (queries, messages by sender ...)."""
        if self.handler is None:
            return
        s = self._sources.setdefault(name, {"counts": {}, "slowest": 0.0, "age": None})
        s["counts"][key] = s["counts"].get(key, 0) + n
        if ms is not None:
            s["slowest"] = max(s["slowest"], ms)
        if newest_age is not None:
            s["age"] = newest_age if s["age"] is None else min(s["age"], newest_age)

    def influx_query(self, url: str, sql: str, rows: int, ms: float, newest_age: float | None,
                     error: str | None = None) -> None:
        """drivers/influx.py: one Mobius InfluxDB query - never its values, only what and how many."""
        if self.handler is None:
            return
        name = f"Mobius InfluxDB {_host(url)}"
        tables = ",".join(sorted({m.strip('"') for m in _FROM.findall(sql)})[:6]) or " ".join(sql.split()[:2]).upper()
        self.count(name, "errors" if error else "queries", ms=ms, newest_age=None if error else newest_age)
        if not error:
            self.count(name, "rows", rows)
        age = f", newest {_span(newest_age)} old" if newest_age is not None else ""
        if error:
            self.source_error(name, error, f"{tables}: ERROR {error} ({ms:.0f} ms)")
        else:
            self.source_ok(name)
            self.source(name, f"{tables}: {rows} rows{age} ({ms:.0f} ms)", every=True)

    def tick(self, now: float | None = None, tsdb=None) -> None:
        """The shared sources' summaries, once a minute (called after each round and by the runtime, which hands
        over the history store - kept for the rounds' calls)."""
        if tsdb is not None:
            self.tsdb = tsdb
        tsdb = self.tsdb
        now = now or self.clock()
        if now - self._summary_at < SUMMARY_EVERY_S or self.handler is None:
            return
        self._summary_at = now
        for name, s in sorted(self._sources.items()):
            counts = ", ".join(f"{k} {v}" for k, v in sorted(s["counts"].items()))
            extra = f", slowest {s['slowest']:.0f} ms" if s["slowest"] else ""
            if s["age"] is not None:
                extra += f", newest data {_span(s['age'])} old"
            self._write(now, "SOURCE", f"{name}: last minute: {counts}{extra}")
        self._sources.clear()
        if tsdb is not None and getattr(tsdb, "kind", "") == "victoriametrics":
            self._write(now, "SOURCE", (
                f"VictoriaMetrics: {'saving OK' if not tsdb.last_error else tsdb.last_error}, waiting to be saved "
                f"{len(tsdb.buffer)}, queries {tsdb.queries}, slowest {tsdb.slowest_query_ms:.0f} ms, "
                f"connections rebuilt {tsdb.rebuilt}"))
            tsdb.queries, tsdb.slowest_query_ms = 0, 0.0

    # -- reading it back -----------------------------------------------------------------------------------------
    def files(self) -> list[Path]:
        """The log files, oldest first."""
        if self.path is None:
            return []
        if self.handler is not None:
            self.handler.flush()
        olds = [self.path.with_name(f"{LOG_FILE}.{i}") for i in range(FILE_KEEP, 0, -1)]
        return [p for p in olds + [self.path] if p.exists()]

    def text(self, since: float | None = None, limit: int = 60_000_000) -> str:
        """The lines from `since` on (None: everything kept), at most `limit` bytes (the newest)."""
        stamp = (f"{dt.datetime.fromtimestamp(since, self.tz):%Y-%m-%d %H:%M:%S}" if since else None)
        parts: list[str] = []
        size = 0
        for p in reversed(self.files()):
            try:
                lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            keep = [ln for ln in lines if stamp is None or ln[:19] >= stamp]
            for ln in reversed(keep):
                size += len(ln) + 1
                if size > limit:
                    break
                parts.append(ln)
            if size > limit or (stamp is not None and len(keep) < len(lines)):
                break                            # older files are before `since`
        return "\n".join(reversed(parts)) + ("\n" if parts else "")


def devices_csv(inv, state, tz, now: float | None = None) -> str:
    """devices-now.csv (Download the logs, the problem report): each device's status now - its values and info,
    never a position, a person's name or a secret."""
    import csv
    import io
    from .config import mask
    tzinfo = ZoneInfo(tz) if isinstance(tz, str) else tz

    def when(ts):
        return f"{dt.datetime.fromtimestamp(ts, tzinfo):%Y-%m-%d %H:%M:%S}" if ts else ""

    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["name", "id", "type", "group", "address", "status", "reason", "last_answered", "last_checked",
                "error", "values", "info"])
    for cid, c in list(inv.comps.items()):
        st = (state or {}).get(cid)
        gid = inv.comp_group.get(cid, "")
        g = inv.groups.get(gid)
        metrics = dict(st.metrics) if st is not None else {}
        info = dict(st.info) if st is not None else {}
        w.writerow([
            c.name or cid, cid, c.type, getattr(g, "name", "") or gid, c.host or "",
            st.status.name if st is not None else "?",
            "; ".join(st.reasons[:4]) if st is not None else "",
            when(st.last_seen) if st is not None else "", when(st.last_poll) if st is not None else "",
            (st.error or "") if st is not None else "",
            " ".join(f"{k}={_fmt(v)}" for k, v in sorted(metrics.items()) if not NEVER_KEYS.search(str(k))),
            " ".join(f"{k}={_fmt(v)}" for k, v in sorted(info.items()) if not NEVER_KEYS.search(str(k))),
        ])
    return mask(out.getvalue()) or ""


def _host(url: str) -> str:
    return re.sub(r"^[a-z]+://", "", str(url)).split("/")[0]


def _span(s: float | None) -> str:
    if s is None:
        return "?"
    s = max(0.0, s)
    if s < 120:
        return f"{s:.0f} s"
    if s < 7200:
        return f"{s / 60:.0f} min"
    return f"{s / 3600:.1f} h"


READS = ReadLog()
