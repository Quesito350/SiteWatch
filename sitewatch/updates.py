"""Daily update check that ASKS THE ADMIN before anything changes.

    06:00 (site time)  GitHub releases/latest  ->  newer?  ->  banner "Review update" for everyone
    admin: Approve     download zip + .sha256 -> checks -> /data/updates/ + update-request.json
                       the host's systemd updater (deploy/sw_updater.py) rebuilds the image,
                       restarts the app, health-checks it and rolls back on failure, and
                       writes update-result.json, which becomes an event and a banner here
    admin: Remind me tomorrow / Skip this version
    offline site:      the admin uploads the zip + .sha256 on the admin page (same checks)
test install:      (compose.yaml, the published image) the check only reminds; it updates with
                   docker compose pull + docker compose up -d, so Approve and Upload are refused - unless the
                   PC's updater is installed (deploy/compose-updater.ps1, a Windows scheduled task; the app is
                   told by UPDATER_ENV=host): then Approve drops an image request (a version, no zip) in the
                   shared updates folder and the PC pulls that image tag, recreates the app, waits for its
                   health check and goes back to the old image if it isn't healthy.

1.0.0: Admin chooses how often to check (update_every: 1h, 6h, 1d at update_check_time, 1w on Mondays then,
off) and whether a newer version is installed automatically (update_install: auto) or waits for an admin's
Approve (ask, the default). An automatic install of one version is tried at most AUTO_TRIES times.

The container has no Docker socket: it only drops files into the shared updates folder.
Everything the container writes there is checked again by the host.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import re
import secrets as _rand
import shutil
import time
import zipfile
from pathlib import Path
from typing import AsyncIterator
from zoneinfo import ZoneInfo

from . import __version__
from .config import mask, secret
from .daily import DailyJob, due_ts, local_date, next_due, valid_hhmm
from .github import (ASSET_RE, UpdateError, download, expected_sha256, fetch_text, is_newer, latest_release,
                     latest_version, pick_asset, sha256_file)
from .state import StateFile, write_json_atomic

log = logging.getLogger("sitewatch")

TOKEN_ENV = "SITEWATCH_GITHUB_TOKEN"
REQUEST, STATUS, RESULT = "update-request.json", "update-status.json", "update-result.json"
MAX_ZIP = 300 * 1024 * 1024
MAX_UNPACKED = 800 * 1024 * 1024
MAX_ENTRIES = 5000
PICKUP_S = 120                       # the host updater should start within this
UPDATER_ENV = "SITEWATCH_UPDATER"   # "host": a test install whose PC runs the updater (compose-updater.ps1)
EVERY = ("1h", "6h", "1d", "1w", "off")
INSTALL = ("ask", "auto")
AUTO_TRIES = 3                       # automatic installs of one version (a failed one rolls back)
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
ACTIVE = ("downloading", "verifying", "requested", "installing")
GIT_UPDATE = "This is a test install from the published image: update it with docker compose pull, then docker compose up -d"
_TOP = re.compile(r"^SiteWatch_v(\d+\.\d+\.\d+)/")


# ---------------------------------------------------------------------------
# the release zip itself
def verify_release_zip(path: Path, expected_version: str | None = None, current: str = __version__) -> str:
    """The version inside a release zip, after checking it is a complete, newer SiteWatch release.
    Raises UpdateError. The host updater repeats these checks before it builds anything."""
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise UpdateError(f"not a zip file ({e})") from None
    with z:
        infos = z.infolist()
        if not infos or len(infos) > MAX_ENTRIES:
            raise UpdateError(f"the zip has {len(infos)} entries - not a SiteWatch release")
        if sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise UpdateError("the zip unpacks to more than 800 MB - refused")
        m = _TOP.match(infos[0].filename)
        if not m:
            raise UpdateError("the zip does not contain a SiteWatch_v<version>/ folder")
        version, top = m.group(1), m.group(0)
        for i in infos:
            name = i.filename
            parts = name.split("/")
            if (not name.startswith(top) or "\\" in name or ".." in parts or name.startswith("/")
                    or re.match(r"^[A-Za-z]:", name)):
                raise UpdateError(f"unsafe path in the zip: {name[:80]}")
            if (i.external_attr >> 16) & 0o170000 == 0o120000:
                raise UpdateError(f"the zip contains a symbolic link: {name[:80]}")
        names = {i.filename for i in infos}
        for need in ("sitewatch/__init__.py", "VERSION.txt", "deploy/Dockerfile", "requirements.txt"):
            if top + need not in names:
                raise UpdateError(f"the zip has no {need} - not a complete release")
        init = z.read(top + "sitewatch/__init__.py").decode("utf-8", "replace")
        vm = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', init, re.MULTILINE)
        vt = re.search(r"^Version\s*:\s*(\S+)", z.read(top + "VERSION.txt").decode("utf-8", "replace"), re.MULTILINE)
        if not vm or vm.group(1) != version or not vt or vt.group(1) != version:
            raise UpdateError(f"the version inside the zip does not match {version}")
        if expected_version and version != expected_version:
            raise UpdateError(f"the zip holds version {version}, not {expected_version}")
        if not is_newer(version, current):
            raise UpdateError(f"version {version} is not newer than the running {current}")
        bad = z.testzip()
        if bad:
            raise UpdateError(f"the zip is damaged ({bad})")
    return version


def _read_json(path: Path, max_bytes: int = 65536) -> dict | None:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > max_bytes:
            return None
        data = json.loads(path.read_text(encoding="utf-8-sig"))      # a BOM is fine (Windows PowerShell writes one)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def next_check(every: str, hhmm: str, tz: ZoneInfo, last_at: float | None, now: float) -> float | None:
    """When the next check is due (None: never). 1h / 6h after the last one; 1d at HH:MM (today's, once); 1w on
    Mondays at HH:MM. A due time already past (the server was off) means now."""
    if every == "off":
        return None
    if every in ("1h", "6h"):
        return float(last_at) + (3600 if every == "1h" else 21600) if last_at else now
    hhmm = hhmm if valid_hhmm(hhmm) else "06:00"
    if every == "1w":
        day = dt.datetime.fromtimestamp(now, tz).date()
        monday = day - dt.timedelta(days=day.weekday())
        due = due_ts(monday.isoformat(), hhmm, tz)
        if last_at and float(last_at) >= due:
            due = due_ts((monday + dt.timedelta(days=7)).isoformat(), hhmm, tz)
        return due
    due = due_ts(local_date(now, tz), hhmm, tz)
    if last_at and float(last_at) >= due:
        due = next_due(hhmm, tz, due)
    return due


# ---------------------------------------------------------------------------
class UpdateManager:
    def __init__(self, data_dir: Path, deploy: str, tz: ZoneInfo, settings: StateFile, events=None,
                 clock=time.time):
        self.dir = Path(data_dir) / "updates"
        self.backups = Path(data_dir) / "backups"
        self.deploy, self.tz, self.settings, self.events, self.clock = deploy, tz, settings, events, clock
        self.state = StateFile(Path(data_dir) / "state" / "updates.json",
                               {"last_check": None, "skipped": [], "remind_after": 0, "job": {"state": "idle"},
                                "consumed": [], "result": None, "announced": [], "scheduled_date": None})
        self.task: asyncio.Task | None = None
        job = self.state.get("job") or {}
        if job.get("state") in ("downloading", "verifying"):        # a restart killed it
            self._set_job("failed", job.get("version"), "Interrupted by a restart - approve again.",
                          by=job.get("by"))

    # -- helpers --------------------------------------------------------------
    def _event(self, text: str, level: int = 0, actor: str | None = None) -> None:
        if self.events is not None:
            self.events.add_system_event(self.clock(), "update", mask(text), level, actor)

    def _set_job(self, state: str, version: str | None = None, message: str = "", **extra) -> None:
        job = {"state": state, "version": version, "message": mask(message), "at": self.clock(), **extra}
        self.state.update(job=job)

    @property
    def job(self) -> dict:
        return self.state.get("job") or {"state": "idle"}

    def latest(self) -> dict | None:
        lc = self.state.get("last_check") or {}
        return lc.get("latest")

    def can_install(self) -> bool:
        return self.deploy == "docker" or (self.deploy == "compose" and self.host_updater())

    @staticmethod
    def host_updater() -> bool:
        """A test install whose PC runs the updater (compose-updater.ps1)."""
        return os.environ.get(UPDATER_ENV, "").strip().lower() == "host"

    def every(self) -> str:
        v = self.settings.get("update_every", "1d")
        return v if v in EVERY else "1d"

    def install_mode(self) -> str:
        v = self.settings.get("update_install", "ask")
        return v if v in INSTALL else "ask"

    def due(self, now: float | None = None) -> float | None:
        lc = self.state.get("last_check") or {}
        return next_check(self.every(), self.settings.get("update_check_time", "06:00"), self.tz, lc.get("at"),
                          self.clock() if now is None else now)

    def busy(self) -> bool:
        return self.job.get("state") in ACTIVE

    # -- the check --------------------------------------------------------------
    async def check(self, by: str | None = None) -> dict:
        now = self.clock()
        token = secret(TOKEN_ENV) or None              # optional: the repository is public
        lc = {"at": now, "ok": False, "by": by, "latest": self.latest()}
        try:
            rel = await asyncio.to_thread(latest_release, token)
            zip_asset, sha_asset = pick_asset(rel)
        except UpdateError as e:
            lc["message"] = f"Can't check for updates: {mask(str(e))}"
            self.state.update(last_check=lc)
            return lc
        version = latest_version(rel)
        lc.update(ok=True, latest={
            "version": version, "published_at": rel.get("published_at"), "notes": mask(str(rel.get("body") or ""))[:6000],
            "zip": {k: zip_asset.get(k) for k in ("name", "url", "size")},
            "sha": {k: sha_asset.get(k) for k in ("name", "url", "size")}})
        if is_newer(version):
            lc["message"] = f"Version {version} is available (running {__version__})."
            announced = list(self.state.get("announced") or [])
            if version not in announced:
                self._event(f"SiteWatch {version} is available - an admin can review it on the dashboard.")
                self.state.update(announced=(announced + [version])[-20:])
        else:
            lc["message"] = f"Up to date (newest release {version})."
        self.state.update(last_check=lc)
        if is_newer(version):
            self._auto(version)
        return lc

    def _auto(self, version: str) -> None:
        """Install a newer version by itself when the admin chose automatic updates."""
        if self.install_mode() != "auto" or not self.can_install() or self.busy():
            return
        if version in (self.state.get("skipped") or []):
            return
        tries = dict(self.state.get("auto_tries") or {})
        if tries.get(version, 0) >= AUTO_TRIES:
            return
        self.state.update(auto_tries={version: tries.get(version, 0) + 1})
        try:
            self.approve("automatic update")
        except UpdateError as e:
            self._event(f"Automatic update to {version} not started: {e}", 3)

    def daily_job(self) -> DailyJob:
        async def run(date: str, late: bool) -> None:
            self.state.update(scheduled_date=date)
            await self.check()
        return DailyJob("update-check", self.tz, lambda: self.settings.get("update_check_time", "06:00"),
                        lambda date: self.state.get("scheduled_date") == date, run, catchup_s=20 * 3600,
                        clock=self.clock)

    async def tick(self, now: float | None = None) -> bool:
        """Check when the schedule says so; True when it checked."""
        now = self.clock() if now is None else now
        due = self.due(now)
        if due is None or now < due:
            return False
        await self.check()
        return True

    async def loop(self, every_s: float = 30.0) -> None:
        poll = asyncio.create_task(self.watch())
        try:
            while True:
                try:
                    await self.tick()
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 - a broken check must not stop the next one
                    log.exception("update check failed")
                await asyncio.sleep(every_s)
        finally:
            poll.cancel()

    # -- banner decisions ---------------------------------------------------------
    def offered(self) -> str | None:
        """The version the banner offers, or None."""
        latest = self.latest()
        if not latest or not is_newer(latest["version"]) or self.busy():
            return None
        if self.job.get("state") == "staged" and self.job.get("version") == latest["version"]:
            return None                                  # already downloaded (a PC run)
        if latest["version"] in (self.state.get("skipped") or []):
            return None
        if self.clock() < float(self.state.get("remind_after") or 0):
            return None
        return latest["version"]

    def remind_tomorrow(self, by: str) -> float:
        until = next_due(self.settings.get("update_check_time", "06:00"), self.tz, self.clock())
        self.state.update(remind_after=until)
        v = (self.latest() or {}).get("version")
        self._event(f"Update {v} postponed until tomorrow's check", 0, by)
        return until

    def skip(self, by: str) -> str | None:
        v = (self.latest() or {}).get("version")
        if v:
            skipped = list(self.state.get("skipped") or [])
            if v not in skipped:
                self.state.update(skipped=(skipped + [v])[-20:])
            self._event(f"Update {v} skipped - the next newer version will be offered again", 0, by)
        return v

    def dismiss_result(self) -> None:
        res = self.state.get("result")
        if res:
            self.state.update(result={**res, "dismissed": True})
        if self.job.get("state") in ("failed", "staged"):
            self._set_job("idle")

    # -- approve: download, verify, stage ----------------------------------------------
    def _free_ok(self, need: int) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(self.dir).free
        if free < need * 3 + 100 * 1024 * 1024:
            raise UpdateError(f"not enough free disk space for the update ({free / 1048576:.0f} MB free)")

    def approve(self, by: str) -> str:
        latest = self.latest()
        if self.deploy == "compose" and not self.host_updater():
            raise UpdateError(GIT_UPDATE)
        if self.busy():
            raise UpdateError("an update is already in progress")
        if not latest or not is_newer(latest["version"]):
            raise UpdateError("no newer version to install - check for updates first")
        version = latest["version"]
        if self.deploy == "compose":                  # the PC's updater pulls the published image
            if not _VERSION.match(str(version)):
                raise UpdateError(f"unexpected version '{version}'")
            self._event(f"Update to {version} approved", 0, by)
            self._backup_db(version)
            request_id = _rand.token_hex(8)
            write_json_atomic(self.dir / REQUEST, {
                "request_id": request_id, "version": version, "kind": "image", "current": __version__,
                "requested_by": by, "requested_at": self.clock()})
            self._set_job("requested", version, "Waiting for the PC's updater…", by=by, request_id=request_id,
                          requested_at=self.clock())
            self._event(f"Update to {version} handed to the PC's updater", 0, by)
            return version
        self._set_job("downloading", version, "Downloading…", by=by)
        self._event(f"Update to {version} approved", 0, by)
        self.task = asyncio.create_task(self._stage_from_github(latest, by))
        return version

    async def _stage_from_github(self, latest: dict, by: str) -> None:
        version = latest["version"]
        zip_path = self.dir / latest["zip"]["name"]
        try:
            if not ASSET_RE.match(latest["zip"]["name"]):
                raise UpdateError("unexpected asset name")
            token = secret(TOKEN_ENV) or None
            await asyncio.to_thread(self._free_ok, int(latest["zip"].get("size") or 0))
            sha_text = await asyncio.to_thread(fetch_text, latest["sha"], token)
            await asyncio.to_thread(download, latest["zip"], zip_path, token, None, 60.0, MAX_ZIP)
            self._set_job("verifying", version, "Checking the download…", by=by)
            await self._verify_and_request(zip_path, sha_text, version, by)
        except UpdateError as e:
            self._fail(zip_path, version, str(e), by)
        except Exception as e:  # noqa: BLE001
            log.exception("update staging failed")
            self._fail(zip_path, version, f"unexpected error ({e})", by)

    async def _verify_and_request(self, zip_path: Path, sha_text: str, version: str | None, by: str) -> str:
        want = expected_sha256(sha_text)
        actual = await asyncio.to_thread(sha256_file, zip_path)
        if actual != want:
            raise UpdateError("checksum mismatch - the file is not the published one")
        found = await asyncio.to_thread(verify_release_zip, zip_path, version)
        (zip_path.with_name(zip_path.name + ".sha256")).write_text(f"{actual}  {zip_path.name}\n", encoding="utf-8",
                                                                   newline="\n")
        self._backup_db(found)
        if not self.can_install():
            self._set_job("staged", found, f"Version {found} is downloaded and checked. Installing needs the "
                          "Docker server (install.sh) - this copy runs on a PC.", by=by, zip=zip_path.name)
            return found
        request_id = _rand.token_hex(8)
        write_json_atomic(self.dir / REQUEST, {
            "request_id": request_id, "version": found, "zip": zip_path.name, "sha256": actual,
            "current": __version__, "requested_by": by, "requested_at": self.clock()})
        self._set_job("requested", found, "Waiting for the server's updater…", by=by, request_id=request_id,
                      requested_at=self.clock())
        self._event(f"Update to {found} handed to the server's updater", 0, by)
        return found

    def _backup_db(self, version: str) -> None:
        if self.events is None:
            return
        try:
            for old in self.backups.glob("sitewatch-before-*.db"):
                old.unlink(missing_ok=True)
            self.events.backup_to(self.backups / f"sitewatch-before-{version}.db")
        except OSError as e:
            log.warning("database backup before the update failed: %s", e)

    def _fail(self, zip_path: Path | None, version: str | None, message: str, by: str | None) -> None:
        for p in ([zip_path, zip_path.with_name(zip_path.name + ".sha256"),
                   zip_path.with_suffix(zip_path.suffix + ".part")] if zip_path else []):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
        self._set_job("failed", version, f"Update not installed: {message}", by=by)
        self._event(f"Update {version or ''} not installed: {message}", 3, by)

    async def upload(self, filename: str, sha_text: str, chunks: AsyncIterator[bytes], by: str) -> str:
        """An update zip uploaded on the admin page (offline sites). Same checks as a download."""
        if self.deploy == "compose":
            raise UpdateError(GIT_UPDATE)
        m = ASSET_RE.match(filename or "")
        if not m:
            raise UpdateError("the file must be a SiteWatch_v<version>.zip release")
        if self.busy():
            raise UpdateError("an update is already in progress")
        expected_sha256(sha_text)                                  # fail fast on a wrong .sha256 file
        await asyncio.to_thread(self._free_ok, MAX_ZIP // 3)
        part = self.dir / f".upload-{_rand.token_hex(4)}.part"
        dest = self.dir / filename
        size = 0
        try:
            with open(part, "wb") as f:
                async for chunk in chunks:
                    size += len(chunk)
                    if size > MAX_ZIP:
                        raise UpdateError("the upload is larger than 300 MB")
                    f.write(chunk)
            os.replace(part, dest)
            self._set_job("verifying", m.group(1), "Checking the uploaded file…", by=by)
            self._event(f"Update zip {filename} uploaded", 0, by)
            return await self._verify_and_request(dest, sha_text, m.group(1), by)
        except UpdateError as e:
            part.unlink(missing_ok=True)
            self._fail(dest, m.group(1), str(e), by)
            raise
        finally:
            part.unlink(missing_ok=True)

    # -- progress and results from the host -------------------------------------------
    async def watch(self, every: float = 10.0) -> None:
        while True:
            try:
                self.poll_host()
            except Exception:  # noqa: BLE001
                log.exception("reading the updater's files failed")
            await asyncio.sleep(every)

    def poll_host(self) -> None:
        job = self.job
        rid = job.get("request_id")
        consumed = list(self.state.get("consumed") or [])
        res = _read_json(self.dir / RESULT)
        if res and res.get("request_id") and res["request_id"] not in consumed:
            if not rid or res["request_id"] == rid:
                self._take_result(res, consumed)
                return
        if job.get("state") not in ("requested", "installing") or not rid:
            return
        st = _read_json(self.dir / STATUS)
        if st and st.get("request_id") == rid and job.get("state") == "requested":
            self.state.update(job={**job, "state": "installing", "message": mask(str(st.get("message") or
                                   "Installing - the dashboard restarts and reconnects by itself."))})
        elif job.get("state") == "requested" and self.clock() - float(job.get("requested_at") or 0) > PICKUP_S \
                and not job.get("stalled"):
            how = ("On the PC, in PowerShell: Get-ScheduledTask -TaskName '*updater*' (its State should be Running)"
                   if self.deploy == "compose" else "On the server run: systemctl status sitewatch-updater.path")
            self.state.update(job={**job, "stalled": True, "message": (
                f"The updater has not picked up the update after 2 minutes. {how}")})
            self._event("The server's updater did not pick up the update request", 3, job.get("by"))

    def _take_result(self, res: dict, consumed: list[str]) -> None:
        outcome = str(res.get("outcome") or "failed")
        version, previous = res.get("version"), res.get("previous")
        msg = mask(str(res.get("message") or ""))[:800]
        text = {
            "installed": f"Updated to {version}" + (f" (was {previous})" if previous else ""),
            "rolled_back": f"Update to {version} failed - rolled back to {previous}: {msg}",
            "needs_install": f"Update to {version} needs install.sh on the server: {msg}",
        }.get(outcome, f"Update to {version} not installed ({outcome}): {msg}")
        level = 0 if outcome == "installed" else 4 if outcome == "rolled_back" else 3
        self.state.update(result={"request_id": res["request_id"], "version": version, "previous": previous,
                                  "outcome": outcome, "message": msg, "text": text, "warnings": res.get("warnings") or [],
                                  "at": res.get("finished_at") or self.clock(), "dismissed": False},
                          consumed=(consumed + [res["request_id"]])[-30:])
        job = self.job
        if job.get("request_id") == res["request_id"]:
            self._set_job("idle")
        self._event(text, level, job.get("by"))

    # -- what the pages show -----------------------------------------------------------
    def public_status(self) -> dict:
        lc = self.state.get("last_check") or {}
        latest = self.latest()
        job = dict(self.job)
        res = self.state.get("result")
        banners = []
        state = job.get("state")
        if state in ("requested", "installing"):
            banners.append({"level": 3 if job.get("stalled") else 0, "kind": "installing",
                            "text": job.get("message") or f"Installing {job.get('version')}…"})
        elif state in ("downloading", "verifying"):
            banners.append({"level": 0, "kind": "working", "text": f"Update {job.get('version')}: {job.get('message')}"})
        elif state in ("failed", "staged"):
            banners.append({"level": 3 if state == "failed" else 0, "kind": state, "text": job.get("message")})
        if res and not res.get("dismissed"):
            fresh = self.clock() - float(res.get("at") or 0) < 86400
            if res.get("outcome") != "installed" or fresh:
                banners.append({"level": 0 if res.get("outcome") == "installed" else 4, "kind": "result",
                                "text": res.get("text")})
        offer = self.offered()
        if offer:
            banners.append({"level": 0, "kind": "available", "version": offer,
                            "text": f"SiteWatch {offer} is available."})
        return {
            "current": __version__, "can_install": self.can_install(), "deploy": self.deploy,
            "token_set": bool(secret(TOKEN_ENV)),
            "check": {"at": lc.get("at"), "ok": lc.get("ok"), "message": lc.get("message")},
            "latest": ({k: latest.get(k) for k in ("version", "published_at", "notes")} | {
                "size": (latest.get("zip") or {}).get("size"), "newer": is_newer(latest["version"])} if latest else None),
            "offered": offer, "skipped": self.state.get("skipped") or [],
            "remind_after": self.state.get("remind_after") or 0,
            "next_check": self.due(), "every": self.every(), "install": self.install_mode(),
            "host_updater": self.host_updater(),
            "job": job, "result": res, "banners": banners,
        }

