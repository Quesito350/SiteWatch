"""Admin endpoints: sign-in, update approval / upload, report settings and test sends, the
problem report (Report a problem) and the feedback list (0.9.5); the kept problem reports and the log
download (0.10.0).

Every change needs a signed-in admin (session cookie: HttpOnly, SameSite=Strict) AND the header
X-Requested-With: sitewatch, which a page on another site cannot send - with a same-origin
check on top. The dashboard pages themselves stay open to everyone.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..auth import COOKIE, HASH_ENV, MAX_AGE_S, Session
from .. import feedback as fb, logbuffer, problem_report
from ..config import mask, secret
from ..github import UpdateError
from ..readlog import DETAIL_MAX_MIN, READS
from ..notify import GRAPH_ENV, SMTP_PASS_ENV, SMTP_USER_ENV, TEAMS_ENV
from ..site_settings import validate
from ..stalls import METER
from ..updates import TOKEN_ENV

router = APIRouter(prefix="/api/admin")
SECRET_NAMES = [(TOKEN_ENV, "GitHub token (optional)"), (HASH_ENV, "Admin password"),
                (TEAMS_ENV, "Teams webhook URL"), (GRAPH_ENV, "Microsoft Graph client secret"),
                (SMTP_USER_ENV, "SMTP user"), (SMTP_PASS_ENV, "SMTP password")]


def rt(request: Request):
    return request.app.state.rt


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def same_origin(request: Request) -> None:
    if request.headers.get("x-requested-with") != "sitewatch":
        raise HTTPException(403, "missing X-Requested-With header")
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host", ""):
        raise HTTPException(403, "cross-site request refused")


def require_admin(request: Request) -> Session:
    s = rt(request).auth.session(request.cookies.get(COOKIE))
    if s is None:
        raise HTTPException(401, "Sign in as admin first")
    if request.method != "GET":
        same_origin(request)
    return s


def _event(request: Request, text: str, level: int = 0, actor: str | None = None) -> None:
    r = rt(request)
    if r.events is not None:
        r.events.add_system_event(time.time(), "admin", text, level, actor)


class LoginIn(BaseModel):
    password: str
    name: str = ""


@router.get("/session")
async def session(request: Request):
    r = rt(request)
    s = r.auth.session(request.cookies.get(COOKIE))
    return {"configured": r.auth.configured, "signed_in": s is not None, "name": s.name if s else None,
            "dev_password": r.settings.deploy in ("dev", "compose") and bool(r.settings.dev_admin_password),
            "deploy": r.settings.deploy}


@router.post("/login")
async def login(request: Request, body: LoginIn, response: Response):
    same_origin(request)
    r = rt(request)
    if not r.auth.configured:
        raise HTTPException(503, "No admin password is set on this server - run install.sh --secrets on the server.")
    ip = client_ip(request)
    wait = r.auth.wait_for(ip)
    if wait > 0:
        raise HTTPException(429, f"Too many wrong passwords - try again in {int(wait) + 1} s.")
    token = await r.auth.login(ip, body.password, body.name)
    if token is None:
        _event(request, f"Admin sign-in failed from {ip}", 3, body.name.strip()[:40] or None)
        raise HTTPException(401, "Wrong password.")
    response.set_cookie(COOKIE, token, max_age=MAX_AGE_S, httponly=True, samesite="strict", path="/",
                        secure=request.url.scheme == "https")
    name = r.auth.sessions[token].name
    _event(request, f"Admin signed in from {ip}", 0, name)
    return {"signed_in": True, "name": name}


@router.post("/logout")
async def logout(request: Request, response: Response):
    same_origin(request)
    rt(request).auth.logout(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"signed_in": False}


def secret_list(r) -> list[dict]:
    """Which secrets are set - names only, never values."""
    out = [{"name": n, "label": label, "set": bool(secret(n)) or (n == HASH_ENV and r.auth.configured)}
           for n, label in SECRET_NAMES]
    known = {n for n, _l in SECRET_NAMES}
    refs = {ref for c in r.inv.comps.values() for ref in c.secret_refs().values()}
    if r.inv.data.netmaker.url and r.inv.data.netmaker.token_ref:
        refs.add(r.inv.data.netmaker.token_ref)
    if any(c.type == "allstop" for c in r.inv.comps.values()):    # 1.5.0: a card made from the VCUs' settings too
        from ..drivers.allstop import DEFAULT_KEY_REF, DEFAULT_SECRET_REF
        refs |= {DEFAULT_KEY_REF, DEFAULT_SECRET_REF}
    out += [{"name": n, "label": "Device login (named in the inventory)", "set": bool(secret(n))}
            for n in sorted(refs - known)]
    return out


def secrets_file(r, names: list[dict]) -> dict:
    """1.5.0: the lines of secrets.env that were left out, as sentences - line numbers and names only, never a value.
    A wrong name is shown only when a person clearly typed it; "it looks like X" only for a name this server uses."""
    from ..config import secrets_file_report
    rep = secrets_file_report()
    wanted = {x["name"] for x in names}
    lines = []
    for x in rep["skipped"]:
        n, kind, name = x["line"], x["kind"], x.get("name")
        if kind == "name":
            like = x.get("guess") if x.get("guess") in wanted else None
            lines.append(f"Line {n}: " + (f"'{name}' " if name else "the name ")
                         + "isn't one SiteWatch reads - names are capital letters, digits and _ "
                         + (f"(it looks like {like})" if like else "(e.g. ALLSTOP_EMQX_KEY)") + " - the line is skipped")
        elif kind == "no_equals":
            lines.append(f"Line {n}: no '=' - the line is skipped (its text isn't shown: it could be a secret)")
        elif kind == "empty":
            lines.append(f"Line {n}: {name} has nothing after '=' - skipped")
        elif kind == "repeat":
            lines.append(f"Line {n}: {name} is on line {x.get('first')} too - the last one counts")
    error = {"missing": "secrets.env was not found", "unreadable": "secrets.env could not be read - save it as UTF-8 "
             "(Notepad: Save as → Encoding UTF-8)"}.get(rep["error"], "")
    return {"read": rep["path"] and not rep["error"], "names": rep["names"], "skipped": lines, "error": error}


def inventory_file(r) -> dict:
    """1.5.0: which inventory this server loaded - the "generated <date> from <sheet>" of its first lines, and whether
    it has the VCU settings (devices.xlsx's Mobius map rows of Type vcu_setting)."""
    import re
    from pathlib import Path
    generated = source = None
    try:
        with open(Path(r.settings.inventory), encoding="utf-8-sig") as f:
            head = [next(f, "") for _ in range(5)]
        for line in head:
            m = re.search(r"generated (\d{4}-\d{2}-\d{2} \d{1,2}:\d{2})(?: from (.+?))?\s*$", line)
            if m:
                generated, source = m.group(1), (m.group(2) or "")[:120] or None
                break
    except OSError:
        pass
    fleet = r.fleet
    vcu = None if fleet is None else {"enabled": fleet.settings.enabled, "vcus": len(fleet.settings.vcus)}
    return {"generated": generated, "source": source, "vcu_settings": vcu}


@router.get("/status")
async def status(request: Request, who: Session = Depends(require_admin)):
    r = rt(request)
    names = secret_list(r)
    return {"name": who.name, "updates": r.updates.public_status(), "report": r.reports.public_status(),
            "settings": r.settings_state.data, "secrets": names, "speed": METER.summary(),
            "secrets_file": secrets_file(r, names), "inventory_file": inventory_file(r), "reads": READS.status()}


# -- Server speed (stalls.py) ------------------------------------------------------
class SlowIn(BaseModel):
    minutes: float = 5


@router.post("/slow-steps")
async def slow_steps(request: Request, body: SlowIn, who: Session = Depends(require_admin)):
    """Log every step that blocks the server over 0.25 s, for a few minutes - the next problem report has them."""
    if not 1 <= body.minutes <= 30:
        raise HTTPException(400, "minutes must be 1-30")
    METER.slow_steps(body.minutes)
    _event(request, f"Finding slow steps for {body.minutes:.0f} minutes", 0, who.name)
    return METER.summary()


# -- Report a problem ------------------------------------------------------------
class ProblemIn(BaseModel):
    note: str = ""
    browser: dict = {}


@router.post("/problem-report")
async def problem_report_zip(request: Request, body: ProblemIn, who: Session = Depends(require_admin)):
    r = rt(request)
    now = time.time()
    reads = await asyncio.to_thread(READS.text, now - problem_report.READS_HOURS * 3600)
    name, data = problem_report.build(r, who.name, body.note, body.browser, secret_list(r), logbuffer.install().text(),
                                      now=now, reads=reads)
    _event(request, "Problem report downloaded", 0, who.name)
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/problem-reports")
async def problem_reports(request: Request, who: Session = Depends(require_admin)):
    """The reports Report a problem kept (0.10.0, problem_ticket.ReportStore), newest first."""
    return {"reports": rt(request).problem_reports.list()}


@router.get("/problem-reports/{rid}")
async def problem_report_file(request: Request, rid: str, who: Session = Depends(require_admin)):
    r = rt(request)
    p = r.problem_reports.path(rid)
    if p is None:
        raise HTTPException(404, "No such report (they are kept for 30 days)")
    _event(request, f"Problem report {rid} downloaded", 0, who.name)
    return FileResponse(p, media_type="application/zip", filename=f"sitewatch-report-{rid}.zip")


@router.get("/log")
async def download_log(request: Request, span: str = Query("24h", alias="range"), who: Session = Depends(require_admin)):
    """Download the logs (1.7.0): one zip with sitewatch.log (the server's own messages, its newest 4 MB),
    reads.log (what SiteWatch read, for the range: 1h / 24h / all), devices-now.csv and about.txt - every text
    masked, no positions (problem_report.logs_zip)."""
    if span not in problem_report.LOG_RANGES:
        raise HTTPException(400, "range must be 1h, 24h or all")
    r = rt(request)
    now = time.time()
    hours = problem_report.LOG_RANGES[span]
    name, files = problem_report.logs_head(r, who.name, span, secret_list(r), now)
    data = await asyncio.to_thread(problem_report.logs_zip, Path(r.settings.data_dir) / "logs",
                                   None if hours is None else now - hours, files)
    _event(request, f"Logs downloaded ({problem_report.LOG_RANGE_TEXT[span]})", 0, who.name)
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


class ReadsDetailIn(BaseModel):
    minutes: float = 30


@router.post("/reads-detail")
async def reads_detail(request: Request, body: ReadsDetailIn, who: Session = Depends(require_admin)):
    """Log every check for a while (1.7.0, readlog.py) - 0 goes back to the normal level."""
    if not 0 <= body.minutes <= DETAIL_MAX_MIN:
        raise HTTPException(400, f"minutes must be 0-{DETAIL_MAX_MIN}")
    READS.detail(body.minutes, who.name)
    _event(request, f"Every check logged for {body.minutes:.0f} minutes" if body.minutes
           else "Read log back to the normal level", 0, who.name)
    return READS.status()


# -- updates -------------------------------------------------------------------
@router.post("/update/check")
async def update_check(request: Request, who: Session = Depends(require_admin)):
    r = rt(request)
    await r.updates.check(by=who.name)
    return r.updates.public_status()


@router.post("/update/approve")
async def update_approve(request: Request, who: Session = Depends(require_admin)):
    r = rt(request)
    try:
        r.updates.approve(who.name)
    except UpdateError as e:
        raise HTTPException(409, str(e)) from None
    return r.updates.public_status()


@router.post("/update/remind")
async def update_remind(request: Request, who: Session = Depends(require_admin)):
    r = rt(request)
    r.updates.remind_tomorrow(who.name)
    return r.updates.public_status()


@router.post("/update/skip")
async def update_skip(request: Request, who: Session = Depends(require_admin)):
    r = rt(request)
    r.updates.skip(who.name)
    return r.updates.public_status()


@router.post("/update/dismiss")
async def update_dismiss(request: Request, who: Session = Depends(require_admin)):
    r = rt(request)
    r.updates.dismiss_result()
    return r.updates.public_status()


@router.post("/update/upload")
async def update_upload(request: Request, name: str = Query(...), who: Session = Depends(require_admin)):
    """Raw zip in the body; the .sha256 file's text in the X-Update-Sha256 header."""
    r = rt(request)
    sha_text = request.headers.get("x-update-sha256", "")
    try:
        version = await r.updates.upload(name, sha_text, request.stream(), who.name)
    except UpdateError as e:
        raise HTTPException(400, str(e)) from None
    return {"version": version, **r.updates.public_status()}


# -- settings and the report ---------------------------------------------------------
@router.put("/settings")
async def put_settings(request: Request, who: Session = Depends(require_admin)):
    r = rt(request)
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError("send a JSON object")
        clean = validate(body)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    r.settings_state.update(**clean)
    _event(request, "Settings changed: " + ", ".join(sorted(clean)), 0, who.name)
    return r.settings_state.data


class CoverageIn(BaseModel):
    group: str
    range_m: float | None = None             # None: the map's range goes (devices.xlsx's, if any, shows again)
    bearing: float | None = None
    beam: float | None = None


@router.put("/coverage")
async def put_coverage(request: Request, body: CoverageIn, who: Session = Depends(require_admin)):
    """1.1.0: one place's planned coverage, set on the map."""
    from ..site_settings import coverage_spec
    r = rt(request)
    if body.group not in r.inv.groups:
        raise HTTPException(400, "that place is not in the inventory")
    cov = dict(r.settings_state.get("coverage") or {})
    name = r.inv.groups[body.group].name
    if body.range_m is None:
        cov.pop(body.group, None)
        text = f"Coverage of {name} cleared on the map"
    else:
        try:
            cov[body.group] = coverage_spec({"range_m": body.range_m, "bearing": body.bearing, "beam": body.beam})
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        c = cov[body.group]
        text = (f"Coverage of {name} set on the map: {c['range_m']} m"
                + (f", sector {c['bearing']}° ± {c['beam'] / 2:g}°" if "bearing" in c else ", all round"))
    r.settings_state.update(coverage=cov)
    _event(request, text, 0, who.name)
    return {"coverage": cov.get(body.group)}


class NetworkIn(BaseModel):
    group: str
    network: str | None = None               # rajant | celona | starlink | cell; None: back to devices.xlsx's


@router.put("/vehicle-network")
async def put_vehicle_network(request: Request, body: NetworkIn, who: Session = Depends(require_admin)):
    """1.3.0: a vehicle's network (Starlink, cell ...), set on its page - Mobius can't say it. Wins over
    devices.xlsx's Access column; the inventory is built again so the path and the cards follow it."""
    from ..catalog import NETWORKS, norm_network
    r = rt(request)
    d = _discovery(request)
    if body.group not in r.inv.groups or r.inv.group_tab.get(body.group) != "vehicles":
        raise HTTPException(400, "that vehicle is not in the inventory")
    net = norm_network(body.network) if body.network else None
    if body.network and not net:
        raise HTTPException(400, f"the network is one of: {', '.join(NETWORKS)}")
    nets = dict(r.settings_state.get("vehicle_network") or {})
    name = r.inv.groups[body.group].name
    if net:
        nets[body.group] = net
        text = f"Network of {name} set to {NETWORKS[net]}"
    else:
        nets.pop(body.group, None)
        text = f"Network of {name} set back to devices.xlsx's"
    r.settings_state.update(vehicle_network=nets)
    d.reload()
    _event(request, text, 0, who.name)
    return {"ok": True, "network": net}


# -- the discovery scan (found.py) ---------------------------------------------------------------
def _discovery(request: Request):
    d = rt(request).discovery
    if d is None:
        raise HTTPException(409, "the network scan runs in live mode only")
    return d


@router.get("/discovery")
async def discovery_status(request: Request, who: Session = Depends(require_admin)):
    r = rt(request)
    return r.discovery.public() if r.discovery else {"enabled": False, "why": "The network scan runs in live mode only."}


class ScanIn(BaseModel):
    address: str = ""                  # 1.0.0: one address only


@router.post("/discovery/scan")
async def discovery_scan(request: Request, body: ScanIn | None = None, who: Session = Depends(require_admin)):
    d = _discovery(request)
    address = (body.address if body else "").strip()
    try:
        started = d.start(who.name, address)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    if not started:
        raise HTTPException(409, "a scan is already running")
    _event(request, f"Network scan of {address} started" if address else "Network scan started", 0, who.name)
    return {"started": True}


class AddIn(BaseModel):
    key: str
    name: str
    type: str
    group_id: str | None = None
    group_name: str = ""
    kind: str = ""


@router.post("/discovery/add")
async def discovery_add(request: Request, body: AddIn, who: Session = Depends(require_admin)):
    d = _discovery(request)
    try:
        cid = d.add(body.key, name=body.name, ctype=body.type, group_id=body.group_id or None,
                    group_name=body.group_name, kind=body.kind, who=who.name)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    r = rt(request)
    _event(request, f"Added from the network scan: {r.inv.node_name(cid)} ({r.inv.comps[cid].host})", 0, who.name)
    return {"id": cid, "group": r.inv.comp_group[cid], "tab": r.inv.group_tab[r.inv.comp_group[cid]]}


class AddressIn(BaseModel):
    address: str
    name: str
    type: str
    ports: list[int] = []


@router.post("/discovery/add-address")
async def discovery_add_address(request: Request, body: AddressIn, who: Session = Depends(require_admin)):
    """1.1.0: a device the scan cannot find (it drops this server's ping and ports) - by its address."""
    d = _discovery(request)
    try:
        cid = d.add_address(body.address, name=body.name, ctype=body.type, ports=body.ports, who=who.name)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    r = rt(request)
    _event(request, f"Added by its address: {r.inv.node_name(cid)} ({r.inv.comps[cid].host})", 0, who.name)
    return {"id": cid, "group": r.inv.comp_group[cid], "tab": r.inv.group_tab[r.inv.comp_group[cid]]}


@router.post("/discovery/added/{cid}/own")
async def discovery_own_card(request: Request, cid: str, who: Session = Depends(require_admin)):
    """1.1.0: an added device gets a card of its own (a Mobius server in the Control Room)."""
    d = _discovery(request)
    try:
        gid = d.own_card(cid)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    r = rt(request)
    _event(request, f"{r.inv.node_name(cid)} has a card of its own now", 0, who.name)
    return {"group": gid, "tab": r.inv.group_tab[gid]}


@router.delete("/discovery/added/{cid}")
async def discovery_remove_added(request: Request, cid: str, who: Session = Depends(require_admin)):
    """1.1.0: a device added from the scan off the dashboard again (its history stays in the history store)."""
    d = _discovery(request)
    try:
        what = d.remove_added(cid)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    _event(request, f"Removed from the dashboard: {what} (it was added from the network scan)", 0, who.name)
    return {"ok": True}


@router.post("/remove/{node_id}")
async def remove_node(request: Request, node_id: str, who: Session = Depends(require_admin)):
    """1.2.0: leave any device or card out of SiteWatch - devices.xlsx's too (removed.json; Put back undoes it)."""
    d = _discovery(request)
    kind = "card" if node_id in rt(request).inv.groups else "device"
    try:
        what = d.remove_node(node_id, who.name)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    _event(request, f"Removed from SiteWatch: {what}", 0, who.name)
    return {"ok": True, "kind": kind}


@router.post("/put-back/{node_id}")
async def put_back_node(request: Request, node_id: str, who: Session = Depends(require_admin)):
    d = _discovery(request)
    try:
        name, back = d.put_back(node_id)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    _event(request, f"Put back on SiteWatch: {name}" + ("" if back else " - devices.xlsx no longer has it"), 0, who.name)
    return {"ok": True, "back": back}


class IgnoreIn(BaseModel):
    key: str
    ignore: bool = True


@router.post("/discovery/ignore")
async def discovery_ignore(request: Request, body: IgnoreIn, who: Session = Depends(require_admin)):
    _discovery(request).ignore(body.key, body.ignore)
    return {"ok": True}


@router.get("/discovery/export.csv")
async def discovery_export(request: Request, who: Session = Depends(require_admin)):
    r = rt(request)
    return Response(_discovery(request).export_csv(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="sitewatch-found-{r.inv.site.id}.csv"'})


@router.post("/report/test")
async def report_test(request: Request, who: Session = Depends(require_admin)):
    return await rt(request).reports.send_test(who.name)


# -- feedback (feedback.py; anyone sends it - POST /api/feedback) --------------------------------------
@router.get("/feedback")
async def feedback_list(request: Request, show: str = "open", who: Session = Depends(require_admin)):
    """show: open | closed | all."""
    r = rt(request)
    if r.events is None:
        return {"items": [], "counts": None, "kinds": fb.KINDS, "statuses": fb.STATUSES}
    statuses = {"open": fb.OPEN, "closed": fb.CLOSED}.get(show)
    return {"items": r.events.feedback(statuses), "counts": r.events.feedback_counts(time.time() - 86400, fb.OPEN),
            "kinds": fb.KINDS, "statuses": fb.STATUSES}


class FeedbackPatch(BaseModel):
    status: str | None = None
    note: str | None = None


@router.put("/feedback/{fid}")
async def feedback_update(request: Request, fid: int, body: FeedbackPatch, who: Session = Depends(require_admin)):
    r = rt(request)
    if r.events is None:
        raise HTTPException(503, "no event database on this server")
    if body.status is not None and body.status not in fb.STATUSES:
        raise HTTPException(400, f"status must be one of: {', '.join(fb.STATUSES)}")
    try:
        note = None if body.note is None else fb.clean_note(body.note)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    old = r.events.get_feedback(fid)
    if old is None:
        raise HTTPException(404, "no such feedback")
    new = r.events.update_feedback(fid, time.time(), who.name, body.status, note)
    if new["status"] != old["status"]:
        _event(request, f"Feedback #{fid}: {fb.STATUSES[old['status']]} → {fb.STATUSES[new['status']]}", 0, who.name)
    elif new["note"] != old["note"]:
        _event(request, f"Feedback #{fid}: note changed", 0, who.name)
    return new
