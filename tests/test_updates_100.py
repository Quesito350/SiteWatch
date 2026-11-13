"""1.0.0 automatic updates: the check schedule (hourly / 6 h / daily / weekly / never), a newer version installed
by itself when Admin says so (at most AUTO_TRIES times), the test PC's updater request (an image, no zip), and the
PC's updater script itself against a fake docker: pull, start, health check, and back to the old tag."""

import json
import shutil
import subprocess
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from sitewatch import updates as U
from sitewatch.github import UpdateError
from sitewatch.updates import REQUEST, next_check

from .test_updates import NEWER, gh, manager, run  # noqa: F401 - the fixture

TZ = ZoneInfo("America/Denver")
ROOT = Path(__file__).resolve().parent.parent


def _ts(text):            # site time "2026-11-16 05:00" (a Monday)
    import datetime as dt
    return dt.datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp()


def test_the_schedule():
    mon5 = _ts("2026-11-16 05:00")
    assert next_check("off", "06:00", TZ, None, mon5) is None
    assert next_check("1h", "06:00", TZ, None, mon5) == mon5                                  # never checked: now
    assert next_check("1h", "06:00", TZ, mon5, mon5 + 10) == mon5 + 3600
    assert next_check("6h", "06:00", TZ, mon5, mon5 + 10) == mon5 + 6 * 3600
    assert next_check("1d", "06:00", TZ, mon5 - 86400, mon5) == _ts("2026-11-16 06:00")       # today, at six
    assert next_check("1d", "06:00", TZ, _ts("2026-11-16 06:01"), mon5 + 7200) == _ts("2026-11-17 06:00")
    assert next_check("1d", "06:00", TZ, mon5 - 3 * 86400, _ts("2026-11-16 09:00")) == _ts("2026-11-16 06:00")  # was off: now
    assert next_check("1w", "06:00", TZ, None, _ts("2026-11-18 12:00")) == _ts("2026-11-16 06:00")   # Monday's: now
    assert next_check("1w", "06:00", TZ, _ts("2026-11-16 06:00"), _ts("2026-11-18 12:00")) == _ts("2026-11-23 06:00")


def test_tick_follows_the_schedule(tmp_path, monkeypatch):
    um, _ev = manager(tmp_path)
    um.settings.update(update_every="1h")
    checks = []

    async def fake_check(by=None):
        checks.append(time.time())
        um.state.update(last_check={"at": now})
    monkeypatch.setattr(um, "check", fake_check)
    now = time.time()
    um.state.update(last_check={"at": now})
    assert not run(um.tick(now + 60)) and run(um.tick(now + 3601)) and len(checks) == 1
    um.settings.update(update_every="off")
    assert not run(um.tick(now + 10 ** 6))


def test_a_pc_without_its_updater_only_reminds(tmp_path, gh, monkeypatch):  # noqa: F811
    monkeypatch.delenv(U.UPDATER_ENV, raising=False)
    um, _ev = manager(tmp_path, deploy="compose")
    um.settings.update(update_install="auto")
    lc = run(um.check())
    assert lc["latest"]["version"] == NEWER and not (tmp_path / "updates" / REQUEST).exists()
    with pytest.raises(UpdateError, match="docker compose pull"):
        um.approve("Sam")
    assert not um.can_install() and um.public_status()["host_updater"] is False


def test_automatic_on_a_pc_with_its_updater_requests_the_image(tmp_path, gh, monkeypatch):  # noqa: F811
    monkeypatch.setenv(U.UPDATER_ENV, "host")
    um, ev = manager(tmp_path, deploy="compose")
    run(um.check())                                              # "ask": nothing happens by itself
    assert not (tmp_path / "updates" / REQUEST).exists() and um.offered() == NEWER
    um.settings.update(update_install="auto")
    run(um.check())
    req = json.loads((tmp_path / "updates" / REQUEST).read_text(encoding="utf-8"))
    assert req["kind"] == "image" and req["version"] == NEWER and req["requested_by"] == "automatic update"
    assert um.job["state"] == "requested" and "PC's updater" in um.job["message"]
    run(um.check())                                              # busy: no second request
    assert um.state.get("auto_tries") == {NEWER: 1}
    um._set_job("idle")
    for _ in range(5):                                           # failed installs: at most AUTO_TRIES
        (tmp_path / "updates" / REQUEST).unlink(missing_ok=True)
        run(um.check())
        um._set_job("idle")
    assert um.state.get("auto_tries") == {NEWER: U.AUTO_TRIES}
    st = um.public_status()
    assert st["every"] == "1d" and st["install"] == "auto" and st["host_updater"] and st["next_check"]
    texts = [e["reason"] for e in ev.system_events(0, time.time() + 10)]
    assert any("handed to the PC's updater" in t for t in texts)


FAKE_DOCKER = r"""@echo off
echo %* >> "%~dp0calls.txt"
if "%1"=="inspect" ( type "%~dp0health.txt" & exit /b 0 )
if "%1 %2"=="compose ps" ( echo c0ffee & exit /b 0 )
exit /b 0
"""


@pytest.mark.skipif(not shutil.which("powershell"), reason="the PC updater is a Windows PowerShell script")
@pytest.mark.parametrize("health,outcome,tag", [("healthy", "installed", "1.2.3"), ("unhealthy", "rolled_back", "1.2.2")])
def test_the_pc_updater_script(tmp_path, health, outcome, tag):
    (tmp_path / "updates").mkdir()
    (tmp_path / ".env").write_text("SW_TAG=1.2.2\nSW_PORT=8080\n", encoding="utf-8")
    (tmp_path / "health.txt").write_text(health, encoding="utf-8")
    docker = tmp_path / "docker.cmd"
    docker.write_text(FAKE_DOCKER, encoding="utf-8")
    (tmp_path / "updates" / "update-request.json").write_text(json.dumps(
        {"request_id": "0123456789abcdef", "version": "1.2.3", "kind": "image", "current": "1.2.2"}), encoding="utf-8")
    script = ROOT / "deploy" / "compose-updater.ps1"
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Once",
                           "-Folder", str(tmp_path), "-Docker", str(docker), "-HealthSeconds", "6"],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    res = json.loads((tmp_path / "updates" / "update-result.json").read_text(encoding="utf-8-sig"))
    assert res["outcome"] == outcome and res["request_id"] == "0123456789abcdef" and res["version"] == "1.2.3"
    assert f"SW_TAG={tag}" in (tmp_path / ".env").read_text(encoding="utf-8") and "SW_PORT=8080" in (tmp_path / ".env").read_text()
    assert not (tmp_path / "updates" / "update-request.json").exists()
    calls = (tmp_path / "calls.txt").read_text()
    assert "compose pull app" in calls and "compose up -d app" in calls
    # a request that is not an image version is refused, and nothing runs
    (tmp_path / "calls.txt").unlink()
    (tmp_path / "updates" / "update-request.json").write_text(json.dumps(
        {"request_id": "0123456789abcdef", "version": "1.2.3; rm -rf /", "kind": "image"}), encoding="utf-8")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Once",
                    "-Folder", str(tmp_path), "-Docker", str(docker)], capture_output=True, text=True, timeout=60)
    res = json.loads((tmp_path / "updates" / "update-result.json").read_text(encoding="utf-8-sig"))
    assert res["outcome"] == "rejected" and not (tmp_path / "calls.txt").exists()
