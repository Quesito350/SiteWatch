"""Admin → Report a problem: one zip with what is needed to see what went wrong.

    report.txt            version, install type, mode, uptime, health, notes, settings (no secrets),
                          which secrets are set (names only), inventory summary, the admin's note,
                          the browser details, the Mobius explorer's counts (never Mobius values) and
                          the vehicle positions' counts (never a position), the feedback counts
                          (never the texts), the Mobius clients' counts (never their names), the event
                          loop's stalls
    status.json           every node's current status, reasons and last error
    events.json           7 days of status changes, system and info events (capped)
    log.txt               the last log lines (logbuffer.py)
    reads.log             1.7.0: what SiteWatch read in the last READS_HOURS hours (readlog.py)
    devices-now.csv       1.7.0: each device's status, values and info now (no positions)
    browser-errors.json   errors the dashboard page caught
    updates.json, morning-report.json   their public status
    inventory.yaml        the loaded inventory (addresses, but never logins - those are *_ref names)

Never: secrets.env, the admin password hash, session tokens. Every text goes through config.mask().

Admin → Download the logs (1.7.0, `logs_zip`): sitewatch.log, reads.log for a range, devices-now.csv and
about.txt (the summary lines of report.txt).
"""

from __future__ import annotations

import datetime as dt
import io
import json
import time
import zipfile
from pathlib import Path
from zoneinfo import ZoneInfo

from . import TOOL_NAME, __version__
from .config import mask
from .feedback import OPEN
from .model import Info
from .readlog import READS, devices_csv

DAY = 86400.0
MAX_TEXT = 200_000           # per free-text field from the browser
READS_HOURS = 2              # the read log in a problem report


def _j(obj) -> str:
    return mask(json.dumps(obj, indent=1, default=str, ensure_ascii=False))


def _clip(v, n: int = 2000) -> str:
    return str(v if v is not None else "")[:n]


def summary_lines(rt, now: float, secrets: list[dict]) -> list[str]:
    """The server's state now - version, health, notes, counts, settings, which secrets are set (never their
    values): report.txt and Download the logs' about.txt."""
    tz = ZoneInfo(rt.inv.site.timezone)
    h = rt.health()
    s = rt.settings
    inv = rt.inv
    by_type: dict[str, int] = {}
    for c in inv.comps.values():
        by_type[c.type] = by_type.get(c.type, 0) + 1
    reads = READS.status()
    return [
        f"Version: {__version__}   install: {s.deploy}   mode: {rt.mode}   uptime: {h.get('uptime_s', 0) / 3600:.1f} h",
        f"Site: {inv.site.id} ({inv.site.name}), time zone {inv.site.timezone}",
        f"Inventory: {s.inventory} - {len(inv.groups)} groups, {len(inv.comps)} components",
        "  " + ", ".join(f"{k} x{v}" for k, v in sorted(by_type.items())),
        f"History store: {h.get('tsdb')}" + (f" (error: {h.get('tsdb_error')})" if h.get("tsdb_error") else "")
        + (f" - not saved for {h['tsdb_failing_s'] / 60:.0f} min" if h.get("tsdb_failing_s") else ""),
        f"Collector running: {h.get('collector_running')}   last tick: {h.get('last_tick')}   "
        f"last batch of polls took: {h.get('loop_ms')} ms",
        f"Event loop stalls (last 10 min): {h.get('stalls_250ms')} over 250 ms, longest {h.get('stall_max_ms')} ms"
        + ("" if h.get("running") else " (meter not running)")
        + ("   - finding slow steps until " + dt.datetime.fromtimestamp(h["slow_steps_until"], tz).strftime("%H:%M")
           if h.get("slow_steps_until") else ""),
        f"Health ok: {h.get('ok')}   dead tasks: {', '.join(h.get('dead_tasks') or []) or 'none'}",
        "",
        "Notes on the dashboard:",
        *([f"  - {n}{' (info)' if isinstance(n, Info) else ''}" for n in rt.notes] or ["  (none)"]),
        "",
        "Mobius explorer (counts only, never values): "
        + (", ".join(f"{k} {v}" for k, v in rt.mobius.report().items()) if getattr(rt, "mobius", None) else "not running"),
        "Vehicle positions for the map (counts only, never positions): "
        + (", ".join(f"{k} {v}" for k, v in rt.fleet.positions.counts(rt.fleet.vehicle_of).items())
           if getattr(rt, "fleet", None) else "not read (no Mobius map)"),
        "Vehicles from Mobius (counts only, never names or addresses): "
        + (", ".join(f"{k} {v}" for k, v in rt.mobius_vehicles.counts().items())
           if getattr(rt, "mobius_vehicles", None) else "not read"),
        "Celona APs and Edge nodes (counts only, never names, serials or addresses): "
        + (", ".join(f"{k} {v}" for k, v in rt.celona_cells.counts().items())
           if getattr(rt, "celona_cells", None) and rt.inv.data.celona.customer_id else "not set up"),
        "VCU settings from Mobius (counts only, never names, ids or addresses): "
        + (", ".join(f"{k} {v}" for k, v in rt.fleet.settings.counts().items())
           if getattr(rt, "fleet", None) else "not read"),
        "Mobius clients (counts only, never names): "
        + (", ".join(f"{k} {v}" for k, v in rt.mobius_clients.counts(now).items())
           if getattr(rt, "mobius_clients", None) else "not read"),
        "Feedback (counts only, never the texts): "
        + (", ".join(f"{k} {v}" for k, v in rt.events.feedback_counts(now - DAY, OPEN).items()) if rt.events else "none"),
        "",
        "Inventory warnings:",
        *([f"  - {w}" for w in inv.warnings] or ["  (none)"]),
        "Secrets the inventory names but the server does not have: " + (", ".join(inv.missing_secrets()) or "none"),
        "",
        "Secrets (set or not - never their values):",
        *[f"  {x['label']}: {'set' if x['set'] else 'not set'} ({x['name']})" for x in secrets],
        "",
        "Settings (Admin page):",
        *[f"  {k} = {v}" for k, v in sorted(rt.settings_state.data.items())],
        "",
        "Read log (reads.log): " + ("not written (the logs folder can't be written)" if not reads["file"] else
                                    "every check logged until " + dt.datetime.fromtimestamp(
                                        reads["detail_until"], tz).strftime("%H:%M") + f" (by {reads['detail_by'] or '?'})"
                                    if reads["detail_until"] else "normal level"),
    ]


def build(rt, who: str, note: str, browser: dict, secrets: list[dict], logs: str, now: float | None = None,
          reads: str | None = None) -> tuple[str, bytes]:
    """(file name, zip bytes). `reads`: the read log's last READS_HOURS hours, read off the event loop by the
    caller (None: read here)."""
    now = time.time() if now is None else now
    tz = ZoneInfo(rt.inv.site.timezone)
    stamp = dt.datetime.fromtimestamp(now, tz)
    s = rt.settings
    inv = rt.inv
    errors = [e if isinstance(e, dict) else {"message": _clip(e)} for e in (browser.get("errors") or [])][:50]
    lines = [
        f"{TOOL_NAME} problem report",
        f"Made: {stamp:%Y-%m-%d %H:%M:%S %Z} by {_clip(who, 60)}",
        "",
        "What happened (from the admin):",
        "  " + (_clip(note, MAX_TEXT).strip().replace("\n", "\n  ") or "(nothing written)"),
        "",
        *summary_lines(rt, now, secrets),
        "",
        "Browser:",
        f"  page: {_clip(browser.get('url'), 300)}",
        f"  browser: {_clip(browser.get('agent'), 300)}",
        f"  screen: {_clip(browser.get('screen'), 40)}   errors caught: {len(errors)}",
        "",
    ]
    files = {
        "report.txt": mask("\n".join(lines)),
        "status.json": _j(_no_positions(rt.pipeline.snapshot()) if rt.pipeline else {}),
        "events.json": _j({
            "status_changes": rt.events.events(now - 7 * DAY, now, include_suppressed=True, limit=2000) if rt.events else [],
            "system": rt.events.system_events(now - 7 * DAY, now, limit=1000) if rt.events else [],
            "info": rt.events.info_events(now - 7 * DAY, now, limit=1000) if rt.events else []}),
        "log.txt": mask(logs or "(no log lines kept)"),
        "reads.log": mask((READS.text(now - READS_HOURS * 3600) if reads is None else reads)
                          or "(nothing in the read log for the last 2 hours)\n"),
        "devices-now.csv": devices_csv(inv, rt.pipeline.state if rt.pipeline else {}, tz, now),
        "browser-errors.json": _j([{k: _clip(v) for k, v in e.items()} for e in errors]),
        "updates.json": _j(rt.updates.public_status() if rt.updates else {}),
        "morning-report.json": _j(rt.reports.public_status() if rt.reports else {}),
    }
    try:
        files["inventory.yaml"] = mask(Path(s.inventory).read_text(encoding="utf-8"))
    except OSError as e:
        files["inventory.yaml"] = f"# could not read {s.inventory}: {e}\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text)
    return f"sitewatch-report-{inv.site.id}-{stamp:%Y%m%d-%H%M}.zip", buf.getvalue()


LOG_RANGES = {"1h": 3600.0, "24h": DAY, "all": None}
LOG_RANGE_TEXT = {"1h": "the last hour", "24h": "the last 24 hours", "all": "everything kept"}


def logs_head(rt, who: str, span: str, secrets: list[dict], now: float) -> tuple[str, dict[str, str]]:
    """Download the logs: the parts made from the server's state (on the event loop) - the zip's name,
    about.txt and devices-now.csv."""
    tz = ZoneInfo(rt.inv.site.timezone)
    stamp = dt.datetime.fromtimestamp(now, tz)
    about = [
        f"{TOOL_NAME} logs",
        f"Made: {stamp:%Y-%m-%d %H:%M:%S %Z} by {_clip(who, 60)} - {LOG_RANGE_TEXT.get(span, span)}",
        "",
        "  sitewatch.log    the server's own messages (warnings, errors, updates, sign-ins) - its newest 4 MB",
        "  reads.log        what SiteWatch read: each device check (a full line every 10 minutes, each change and",
        "                   failure; every check while 'Log every check' is on) and the shared sources",
        "                   (Mobius InfluxDB, the All-Stop broker, VictoriaMetrics)",
        "  devices-now.csv  each device's status, values and info now",
        "  Never in them: passwords, keys and tokens (masked), GNSS positions, people's names.",
        "",
        *summary_lines(rt, now, secrets),
        "",
        "Notes are as of the time above; the logs' times are the site's local time.",
    ]
    files = {"about.txt": mask("\n".join(about)) + "\n",
             "devices-now.csv": devices_csv(rt.inv, rt.pipeline.state if rt.pipeline else {}, tz, now)}
    return f"sitewatch-logs-{rt.inv.site.id}-{stamp:%Y%m%d-%H%M}.zip", files


def logs_zip(log_dir: Path, since: float | None, files: dict[str, str]) -> bytes:
    """Download the logs: read the log files and zip everything (in a thread - it reads up to ~60 MB)."""
    from . import logbuffer
    server = logbuffer.file_text(Path(log_dir)) or logbuffer.install().text()
    reads = READS.text(since)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("sitewatch.log", mask(server) or "(the log is empty)\n")
        z.writestr("reads.log", mask(reads) or "(nothing in the read log for this range)\n")
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def _no_positions(snapshot: dict) -> dict:
    """The live snapshot without the vehicles' GNSS positions (lat / lon info)."""
    nodes = {nid: ({**n, "i": {k: v for k, v in n["i"].items() if k not in ("lat", "lon")}}
                   if isinstance(n.get("i"), dict) else n) for nid, n in (snapshot.get("nodes") or {}).items()}
    return {**snapshot, "nodes": nodes}
