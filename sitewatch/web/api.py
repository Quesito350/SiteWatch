"""REST endpoints. Read-only apart from the simulator's fault injection, sending feedback and reporting a
problem (0.10.0); admin changes are in admin.py."""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from .. import TOOL_NAME, __version__
from .. import feedback as fb, link_quality, logbuffer, problem_report, problem_ticket as pt
from ..auth import COOKIE
from .admin import client_ip, same_origin, secret_list
from ..catalog import catalog_json
from ..changelog import as_json as changelog_json
from ..drivers.readers import site_mobius_server
from ..maptiles import choice as maptile_choice, tiles_for
from ..model import STATUS_NAMES, Info
from ..report import as_html, as_text, report_from_runtime
from ..runtime import TRACK_S
from .shared import round_range

router = APIRouter(prefix="/api")
MAX_SPAN = 32 * 86400
SHARE_S = 10.0              # 1.7.0: how long a shared answer is kept, and the rounding of its times (web/shared.py)


def rt(request: Request):
    return request.app.state.rt


def _share_window(start: float, end: float) -> tuple[float, float, float]:
    """The times of a shared answer: start down and end up to whole SHARE_S, plus the end to build with
    (never after now). Rounding the end up keeps the newest events in the answer."""
    s = float(int(start // SHARE_S) * SHARE_S)
    e = float(-int(-end // SHARE_S) * SHARE_S)
    return s, e, min(e, time.time())


def _range(frm: float | None, to: float | None, default_span: float = 3600) -> tuple[float, float]:
    now = time.time()
    end = min(to, now) if to else now
    start = frm if frm else end - default_span
    if start >= end:
        raise HTTPException(400, "'from' must be before 'to'")
    if end - start > MAX_SPAN:
        raise HTTPException(400, "range longer than 32 days")
    return start, end


def _ids(r, ids: str) -> list[str]:
    out = [i for i in ids.split(",") if i]
    bad = [i for i in out if i not in r.pipeline.state]
    if bad:
        raise HTTPException(404, f"unknown id(s): {', '.join(bad[:5])}")
    return out


def _nav(r, node_id: str | None) -> dict:
    inv = r.inv
    if node_id is None:                        # system events (updates, reports, admin)
        return {"name": "SiteWatch", "group": None, "tab": None}
    if node_id in inv.comps:
        gid = inv.comp_group[node_id]
        return {"name": inv.node_name(node_id), "group": gid, "tab": inv.group_tab[gid]}
    if node_id in inv.groups:
        return {"name": inv.groups[node_id].name, "group": node_id, "tab": inv.group_tab[node_id]}
    return {"name": inv.node_name(node_id), "group": None, "tab": node_id}


@router.get("/health")
async def health(request: Request):
    return rt(request).health()


@router.get("/map")
async def map_settings(request: Request):
    """The Map page's background (Admin → Map) - the tile URL the browser loads, or none."""
    choice = rt(request).settings_state.get("map_background")
    return {"background": maptile_choice(choice), "tiles": tiles_for(choice)}


@router.get("/map/vehicles")
async def map_vehicles(request: Request):
    """Every Mobius vehicle's last position (0.9.3): its inventory vehicle (group) or none, whether it is
    live, which way it last drove and (live) its trail of the last 2 minutes (0.9.5). Live mode with a
    Mobius map only - the simulator's vehicles come with their GNSS info."""
    fleet = rt(request).fleet
    if fleet is None:
        return {"enabled": False, "vehicles": []}
    fleet.watch()                              # the Map is open: positions every few seconds (0.9.5)
    out = fleet.positions.public(fleet.vehicle_of)
    for v in out:                              # what Mobius says it is (0.9.7)
        info = fleet.identity.get(v["name"]) or {}
        v.update({"type": info.get("type"), "model": info.get("model"), "ip": info.get("ip"),
                  "simulated": fleet.simulated(v["name"])})
    return {"enabled": True, "every_s": TRACK_S, "vehicles": out}


@router.get("/mobius/vehicles")
async def mobius_vehicles(request: Request):
    """What Mobius says each vehicle is (0.9.7): per vehicle of the dashboard {name (in Mobius), ip, mac, make,
    model, type, comms, last, simulated, auto (added from Mobius)}, and the ones with no vehicle (the
    simulator's). Live mode with the map's `vehicle` values."""
    mv = rt(request).mobius_vehicles
    return {"enabled": True, **mv.public()} if mv is not None else {"enabled": False, "groups": {}, "others": []}


@router.get("/vcu-settings")
async def vcu_settings(request: Request):
    """1.3.0: each VCU's settings as Mobius has them (subsystem ID, DKS, All-Stop broker, base E-stop) and the
    clashes - the Vehicles page's VCU settings check. Live mode with the map's `vcu_setting` values."""
    r = rt(request)
    fleet = r.fleet
    if fleet is None or not fleet.settings.enabled:
        return {"enabled": False, "vcus": [], "clashes": []}

    async def build():
        out = fleet.settings.public()
        for v in out["vcus"]:
            v["group"] = fleet.vehicle_of(v["vehicle"])
        return out
    return await r.shared.get(("vcu-settings",), SHARE_S, build)


@router.get("/firmware")
async def firmware_list(request: Request):
    """1.6.0: each device's firmware, per type and version (firmware.py) - the Infrastructure tab's Firmware panel."""
    from ..firmware import table
    r = rt(request)

    async def build():
        return table(r.inv, r.pipeline.state, r.pipeline.unchecked)
    return await r.shared.get(("firmware", r.pipeline.version), SHARE_S, build)


@router.get("/meta")
async def meta(request: Request):
    r = rt(request)
    return {"tool": TOOL_NAME, "version": __version__, "mode": r.mode,
            "site": {"id": r.inv.site.id, "name": r.inv.site.name, "timezone": r.inv.site.timezone},
            "tsdb": r.tsdb.kind, "server_time": time.time(),
            # to-dos are banners; information goes under the footer's "What's checked" (0.9.4)
            "notes": [n for n in r.notes if not isinstance(n, Info)],
            "info": [str(n) for n in r.notes if isinstance(n, Info)],
            "backfill": {"pct": round(r.progress.pct, 1), "done": r.progress.done},
            "history_days": r.settings.history_days,
            "statuses": STATUS_NAMES, "catalog": catalog_json(), "thresholds": r.rules.thresholds_json(),
            "enum_rules": r.rules.enum_rules_json(), "link_quality": link_quality.public(), "started": r.started,
            "hide_quiet": {"min": r.settings_state.get("hide_quiet_min", 60),
                           "tabs": r.settings_state.get("hide_quiet_tabs", [])},
            "mobius_explore": r.mobius is not None,
            "mobius_main": site_mobius_server(r.inv),      # 1.2.0: the site's own Mobius server (its numbers are the site's)
            "ncr": bool(r.settings_state.get("ncr_url"))}      # 0.10.0: Report a problem makes a ticket for that page


@router.get("/mobius/summary")
async def mobius_summary(request: Request):
    """Per group: when Mobius last had data for it (Live's "gone quiet" check, the cards), map positions."""
    m = rt(request).mobius
    return m.summary() if m else {"enabled": False}


@router.get("/mobius/clients")
async def mobius_clients(request: Request):
    """Every Mobius client PC Mobius reports (0.9.6): connected or when last seen, its values (the map's
    mobius_client values) and its desk in the inventory, if any. Live mode with a mobius_clients map."""
    r = rt(request)
    mc = r.mobius_clients
    if mc is None:
        return {"enabled": False, "clients": [], "columns": [], "connections": []}
    return {"enabled": True, "columns": mc.columns, "clients": mc.public(r.inv), "connections": mc.public_connections()}


@router.get("/mobius")
async def mobius_all(request: Request):
    """Everything Mobius reports: matched groups, what is not in the inventory, site-wide values."""
    m = rt(request).mobius
    return m.everything() if m else {"enabled": False}


@router.get("/mobius/{group_id}")
async def mobius_group(request: Request, group_id: str):
    r = rt(request)
    if group_id not in r.inv.groups:
        raise HTTPException(404, "unknown group")
    return r.mobius.group(group_id) if r.mobius else {"enabled": False}


@router.get("/snmp/{comp_id}/all")
async def snmp_all(request: Request, comp_id: str):
    """A device's All SNMP values (0.11.0, drivers/snmp_walk.py): the latest read - none, running, done or error."""
    r = rt(request)
    if comp_id not in r.inv.comps:
        raise HTTPException(404, "unknown device")
    return r.snmp_walks.get(comp_id)


@router.post("/snmp/{comp_id}/all")
async def snmp_all_read(request: Request, comp_id: str):
    """Read every value of a Rajant, Tachyon or switch (live mode). Anyone viewing, same origin; one read at a
    time on the server, an address at most every 30 s; a read is shown for 5 minutes before it is repeated."""
    same_origin(request)
    r = rt(request)
    comp = r.inv.comps.get(comp_id)
    if comp is None:
        raise HTTPException(404, "unknown device")
    from ..drivers.snmp_walk import TYPES
    if comp.type not in TYPES:
        raise HTTPException(400, "Only Rajants, Tachyons and switches are read in full (a cell modem's SIM numbers never are).")
    if r.mode != "live" or not comp.host:
        raise HTTPException(409, "Devices are only read in live mode, and this one needs an address.")
    try:
        return r.snmp_walks.start(comp, client_ip(request))
    except ValueError as e:
        raise HTTPException(429, str(e)) from None


@router.get("/mobius/{group_id}/history")
async def mobius_history(request: Request, group_id: str, m: str = Query(..., max_length=300),
                         f: str = Query(..., max_length=500), span: str = "6h"):
    """One Mobius value's history for its chart (0.11.0): only a value the explorer has seen for this group."""
    r = rt(request)
    if group_id not in r.inv.groups or r.mobius is None:
        raise HTTPException(404, "unknown group, or no Mobius explorer here")
    from ..drivers.influx import InfluxError
    try:
        return await r.mobius.history(group_id, m, f, span)
    except KeyError:
        raise HTTPException(404, "Mobius has no such value for this") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except InfluxError as e:
        raise HTTPException(502, f"Mobius InfluxDB: {e}") from None


@router.get("/changelog")
async def changelog():
    return changelog_json()


@router.get("/inventory")
async def inventory(request: Request):
    r = rt(request)
    tree = r.inv.public_tree()
    cov = (r.settings_state.get("coverage") or {}) if r.settings_state is not None else {}
    for tab in tree["tabs"]:                  # 1.1.0: a range set on the map wins over devices.xlsx
        for g in tab["groups"]:
            c = cov.get(g["id"])
            if c:
                g.update(coverage_m=c["range_m"], bearing=c.get("bearing"), beamwidth=c.get("beam"), coverage_from="map")
    return tree


@router.get("/live")
async def live(request: Request):
    return rt(request).pipeline.snapshot()


@router.get("/live/{node_id}")
async def live_node(request: Request, node_id: str):
    r = rt(request)
    st = r.pipeline.state.get(node_id)
    if st is None:
        raise HTTPException(404, "unknown id")
    return {"id": node_id, **_nav(r, node_id), **st.public()}


@router.get("/history/charts/{comp_id}")
async def charts(request: Request, comp_id: str, frm: float | None = Query(None, alias="from"),
                 to: float | None = None, primary: bool = False, keys: str = ""):
    r = rt(request)
    if comp_id not in r.inv.comps:
        raise HTTPException(404, "unknown component")
    from ..catalog import type_spec
    from ..history import pick_step
    start, end = _range(frm, to)
    step = pick_step(end - start, type_spec(r.inv.comps[comp_id].type).interval)
    start, end = round_range(start, end, step)          # 1.7.0: shared by every viewer of this chart
    want = tuple(k for k in keys.split(",") if k)
    return await r.shared.get(("charts", comp_id, start, end, primary, want), max(SHARE_S, step),
                              lambda: r.history.charts(comp_id, start, end, primary, list(want) or None))


@router.get("/history/sparklines")
async def sparklines(request: Request, ids: str, frm: float | None = Query(None, alias="from"),
                     to: float | None = None):
    r = rt(request)
    from ..history import SPARK_POINTS, pick_step
    groups = [g for g in _ids(r, ids) if g in r.inv.groups]
    start, end = _range(frm, to)
    step = pick_step(end - start, 10, max_points=SPARK_POINTS)
    start, end = round_range(start, end, step)          # 1.7.0: every Overview asks this - one answer per step
    return await r.shared.get(("sparklines", tuple(groups), start, end), step,
                              lambda: r.history.sparklines(groups, start, end))


@router.get("/history/status")
async def status_strips(request: Request, ids: str, frm: float | None = Query(None, alias="from"),
                        to: float | None = None):
    r = rt(request)
    want = tuple(_ids(r, ids))
    start, end, upto = _share_window(*_range(frm, to))

    async def build():
        return r.events.intervals(list(want), start, upto, time.time())
    return await r.shared.get(("status", want, start, end, r.events.changed), SHARE_S, build)


@router.get("/availability")
async def availability(request: Request, ids: str, frm: float | None = Query(None, alias="from"),
                       to: float | None = None):
    r = rt(request)
    want = tuple(_ids(r, ids))
    start, end, upto = _share_window(*_range(frm, to))

    async def build():
        return r.events.availability(list(want), start, upto, time.time())
    return await r.shared.get(("availability", want, start, end, r.events.changed), SHARE_S, build)


@router.get("/path/{vehicle_id}")
async def path(request: Request, vehicle_id: str, frm: float | None = Query(None, alias="from"),
               to: float | None = None):
    r = rt(request)
    if vehicle_id not in r.inv.groups or r.inv.group_tab[vehicle_id] != "vehicles":
        raise HTTPException(404, "unknown vehicle")
    if frm is None:
        return r.history.path(vehicle_id)
    start, end, upto = _share_window(*_range(frm, to))
    return await r.shared.get(("path", vehicle_id, start, end, r.events.changed), SHARE_S,
                              lambda: r.history.path_history(vehicle_id, start, upto, time.time()))


@router.get("/events")
async def events(request: Request, frm: float | None = Query(None, alias="from"), to: float | None = None,
                 node: str = "", min_status: int = 0, suppressed: bool = False, limit: int = 300,
                 kinds: str = "", info: bool = False, system: bool = False):
    r = rt(request)
    start, end, upto = _share_window(*_range(frm, to, default_span=86400))
    ids = None
    if node:
        if node not in r.pipeline.state:
            raise HTTPException(404, "unknown id")
        ids = [node] + ([c.id for c in r.inv.groups[node].components] if node in r.inv.groups else [])
    limit = max(1, min(limit, 2000))

    async def build():
        rows = [] if kinds == "system" else r.events.events(start, upto, ids, min_status, suppressed,
                                                            tuple(k for k in kinds.split(",") if k) or None, limit)
        if info:                                   # address / firmware changes, merged in time order
            rows = sorted(rows + r.events.info_events(start, upto, ids, limit), key=lambda x: -x["ts"])[:limit]
        if system and not ids:                     # updates, morning reports, admin sign-ins
            rows = sorted(rows + r.events.system_events(start, upto, limit), key=lambda x: -x["ts"])[:limit]
        for row in rows:
            row.update(_nav(r, row["node"]))
        return rows
    key = ("events", start, end, node, min_status, suppressed, limit, kinds, info, system, r.events.changed)
    return await r.shared.get(key, SHARE_S, build)


class FaultIn(BaseModel):
    target: str
    kind: str = "outage"
    minutes: float = 5


@router.get("/update/status")
async def update_status(request: Request):
    """What the update banner shows (everyone sees it; only an admin can act on it)."""
    return rt(request).updates.public_status()


@router.get("/report/preview")
async def report_preview(request: Request):
    r = rt(request)
    rep = report_from_runtime(r)
    return {"subject": rep.subject, "text": as_text(rep), "html": as_html(rep), "verdict": rep.verdict,
            "settings": {k: r.settings_state.get(k) for k in ("report_time", "report_teams", "report_email")},
            "sent": r.reports.public_status()["channels"], "sent_date": r.reports.state.get("date"),
            "sent_note": r.reports.state.get("note")}


class FeedbackIn(BaseModel):
    kind: str = "request"
    text: str = ""
    name: str = ""
    page: str = ""


@router.post("/feedback")
async def send_feedback(request: Request, body: FeedbackIn):
    """Anyone viewing (0.9.5, feedback.py): a request, problem or idea for the admins. Same-origin only,
    rate limited per address."""
    same_origin(request)
    r = rt(request)
    if r.events is None:
        raise HTTPException(503, "Feedback can't be saved on this server right now.")
    try:
        kind, text, name, page = fb.clean(body.kind, body.text, body.name, body.page)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    if not r.feedback_limit.allow(client_ip(request)):
        raise HTTPException(429, "That's a lot of feedback in one hour - please try again later.")
    return {"id": r.events.add_feedback(time.time(), kind, text, name, page)}


class ProblemIn(BaseModel):
    text: str = ""
    priority: str = "Standard"
    page: str = ""
    browser: dict = {}


@router.post("/problem")
async def report_problem(request: Request, body: ProblemIn):
    """Anyone viewing (0.10.0, problem_ticket.py): the full problem report is kept on this server and a
    ticket comes back for the site's Support and Test Tickets page (Admin → Report a problem), with an error-log
    excerpt. Same-origin only, rate limited per address."""
    same_origin(request)
    r = rt(request)
    try:
        text = pt.clean_text(body.text)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    priority = body.priority if body.priority in pt.PRIORITIES else "Standard"
    page = str(body.page or "")[:200]
    if not r.problem_limit.allow(client_ip(request)):
        raise HTTPException(429, "That's a lot of problem reports in one hour - please try again later.")
    now = time.time()
    session = r.auth.session(request.cookies.get(COOKIE))
    who = session.name if session else f"a viewer at {client_ip(request)}"
    from zoneinfo import ZoneInfo
    rid = pt.new_id(now, ZoneInfo(r.inv.site.timezone))
    ring = logbuffer.install()
    browser = body.browser if isinstance(body.browser, dict) else {}
    from ..readlog import READS
    reads = await asyncio.to_thread(READS.text, now - problem_report.READS_HOURS * 3600)
    name, data = problem_report.build(r, who, f"[{priority}] {text}", browser, secret_list(r), ring.text(), now=now,
                                      reads=reads)
    first = text.splitlines()[0][:120]
    r.problem_reports.save(rid, data, {"t": now, "by": who, "first": first, "priority": priority, "file": name})
    if r.events is not None:
        r.events.add_system_event(now, "problem", f"Problem reported ({rid}): {first}", 3, session.name if session else None)
    url = str(r.settings_state.get("ncr_url") or "")
    location = pt.location_for(str(r.settings_state.get("ncr_location") or ""), r.inv.site.name, r.inv.site.id)
    log = pt.excerpt(r, rid, page, browser, ring.entries(), now)
    sw = pt.encode(pt.ticket(r, rid, text, priority, page, location, log))
    # the page's own link: claude.ai doesn't pass a # part on to the page, so the ticket goes by clipboard
    return {"id": rid, "sw": sw, "url": url or None, "location": location,
            "log_chars": len(log), "admin": bool(session)}


@router.post("/sim/fault")
async def sim_fault(request: Request, body: FaultIn):
    r = rt(request)
    if r.mode != "sim" or r.world is None:
        raise HTTPException(403, "only available in simulator mode")
    if r.docker:                               # on a server, only an admin may inject faults
        from .admin import require_admin
        require_admin(request)
    if not 0 < body.minutes <= 240:
        raise HTTPException(400, "minutes must be 1-240")
    try:
        f = r.world.add_fault(body.target, body.kind, body.minutes)
    except KeyError:
        raise HTTPException(404, "unknown id") from None
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return {"target": f.target, "kind": f.kind, "start": f.start, "end": f.end}
