"""The admin's settings (admin page): times of the daily jobs and where the morning report goes.

Nothing secret lives here. The webhook URL, mail passwords and the GitHub token are only in
the server's secrets.env (typed during install.sh).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .daily import valid_hhmm
from .state import StateFile

DEFAULTS: dict[str, Any] = {
    "update_check_time": "06:00",
    "update_every": "1d",            # 1.0.0: 1h | 6h | 1d (at update_check_time) | 1w (Mondays then) | off
    "update_install": "ask",         # ask (an admin approves) | auto (installed when found)
    "report_time": "06:30",
    "report_teams": True,
    "report_email": True,
    "email_to": [],
    "email_from": "",
    "email_via": "graph",            # graph (Microsoft 365) | smtp
    "graph_tenant": "",
    "graph_client_id": "",
    "graph_sender": "",
    "smtp_host": "",
    "smtp_port": 587,
    "smtp_security": "starttls",     # starttls | ssl | none (none = relay, no sign-in)
    "dashboard_url": "",
    "map_background": "satellite",   # satellite | street | none (maptiles.py)
    "hide_quiet_min": 60,            # Live leaves out a group with no answer for this long (0 = never)
    "hide_quiet_tabs": ["vehicles", "control", "infrastructure"],
    "discovery_time": "02:00",       # the nightly network scan, site time ("" = no nightly scan)
    "discovery_ranges": [],          # networks the scan covers on top of the inventory's own (Admin page)
    "ncr_url": "",                   # 0.10.0: the Support and Test Tickets page Report a problem opens (problem_ticket.py)
    "ncr_location": "",              # its Location for this site ("" = guessed from the site's name)
    "coverage": {},                  # 1.1.0: group id -> {range_m, bearing, beam} set on the map (wins over devices.xlsx)
    "vehicle_network": {},           # 1.3.0: vehicle group id -> rajant | celona | starlink | cell (wins over devices.xlsx)
}
HIDE_TABS = ("vehicles", "control", "infrastructure")
_EMAIL = re.compile(r"^[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[^@\s,;<>\"]+$")
_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
_GUID = re.compile(r"^[0-9a-fA-F-]{36}$|^[A-Za-z0-9.-]{3,253}$")


def open_settings(data_dir: Path, public_url: str = "") -> StateFile:
    defaults = dict(DEFAULTS, dashboard_url=public_url or "")
    return StateFile(Path(data_dir) / "state" / "settings.json", defaults)


def validate(patch: dict[str, Any]) -> dict[str, Any]:
    """Checked, normalised values from the admin page. Raises ValueError with a readable message."""
    out: dict[str, Any] = {}
    for key, value in patch.items():
        if key not in DEFAULTS:
            raise ValueError(f"unknown setting '{key}'")
        if key == "discovery_time" and str(value or "").strip() == "":
            out[key] = ""
        elif key in ("update_check_time", "report_time", "discovery_time"):
            if not valid_hhmm(str(value)):
                raise ValueError(f"{key}: use HH:MM, 24-hour (for example 06:30)")
            out[key] = str(value)
        elif key == "update_every":
            if value not in ("1h", "6h", "1d", "1w", "off"):
                raise ValueError("update_every: 1h, 6h, 1d, 1w or off")
            out[key] = value
        elif key == "update_install":
            if value not in ("ask", "auto"):
                raise ValueError("update_install: ask or auto")
            out[key] = value
        elif key in ("report_teams", "report_email"):
            out[key] = bool(value)
        elif key == "email_to":
            items = value if isinstance(value, list) else re.split(r"[,;\s]+", str(value or ""))
            items = [i.strip() for i in items if i and i.strip()]
            bad = [i for i in items if not _EMAIL.match(i)]
            if bad or len(items) > 50:
                raise ValueError(f"email_to: not an e-mail address: {', '.join(bad[:3])}" if bad else
                                 "email_to: at most 50 addresses")
            out[key] = items
        elif key in ("email_from", "graph_sender"):
            v = str(value or "").strip()
            if v and not _EMAIL.match(v):
                raise ValueError(f"{key}: not an e-mail address")
            out[key] = v
        elif key == "email_via":
            if value not in ("graph", "smtp"):
                raise ValueError("email_via: graph or smtp")
            out[key] = value
        elif key == "smtp_security":
            if value not in ("starttls", "ssl", "none"):
                raise ValueError("smtp_security: starttls, ssl or none")
            out[key] = value
        elif key == "smtp_port":
            try:
                port = int(value)
            except (TypeError, ValueError):
                raise ValueError("smtp_port: a number") from None
            if not 1 <= port <= 65535:
                raise ValueError("smtp_port: 1-65535")
            out[key] = port
        elif key == "smtp_host":
            v = str(value or "").strip()
            if v and not _HOST.match(v):
                raise ValueError("smtp_host: a host name or IP address")
            out[key] = v
        elif key in ("graph_tenant", "graph_client_id"):
            v = str(value or "").strip()
            if v and not _GUID.match(v):
                raise ValueError(f"{key}: an ID like 00000000-0000-0000-0000-000000000000")
            out[key] = v
        elif key == "map_background":
            if value not in ("satellite", "street", "none"):
                raise ValueError("map_background: satellite, street or none")
            out[key] = value
        elif key == "hide_quiet_min":
            try:
                minutes = int(value)
            except (TypeError, ValueError):
                raise ValueError("hide_quiet_min: a number of minutes (0 = never hide)") from None
            if not 0 <= minutes <= 7 * 24 * 60:
                raise ValueError("hide_quiet_min: 0 (never) to 10080 minutes (a week)")
            out[key] = minutes
        elif key == "hide_quiet_tabs":
            items = value if isinstance(value, list) else []
            if not isinstance(value, list) or any(t not in HIDE_TABS for t in items):
                raise ValueError("hide_quiet_tabs: a list of vehicles, control, infrastructure")
            out[key] = [t for t in HIDE_TABS if t in items]
        elif key == "discovery_ranges":
            out[key] = _scan_ranges(value)
        elif key == "coverage":
            if not isinstance(value, dict) or len(value) > 200:
                raise ValueError("coverage: {group id: {range_m, bearing, beam}}")
            out[key] = {str(k)[:80]: coverage_spec(v) for k, v in value.items()}
        elif key == "vehicle_network":
            from .catalog import NETWORKS, norm_network
            if not isinstance(value, dict) or len(value) > 500 or any(not norm_network(v) for v in value.values()):
                raise ValueError(f"vehicle_network: {{vehicle id: {' | '.join(NETWORKS)}}}")
            out[key] = {str(k)[:80]: norm_network(v) for k, v in value.items()}
        elif key == "ncr_url":
            v = str(value or "").strip()
            if v and (not re.match(r"^https://[^\s<>\"#]+$", v) or len(v) > 300):
                raise ValueError("ncr_url: the ticket page's https:// link (without a # part)")
            out[key] = v
        elif key == "ncr_location":
            from .problem_ticket import NCR_LOCATIONS
            if value not in ("", *NCR_LOCATIONS):
                raise ValueError("ncr_location: " + ", ".join(NCR_LOCATIONS) + " (or empty = guess)")
            out[key] = value
        elif key == "dashboard_url":
            v = str(value or "").strip()
            if v and not re.match(r"^https?://[^\s<>\"]+$", v):
                raise ValueError("dashboard_url: starts with http:// or https://")
            out[key] = v
    return out


def coverage_spec(v) -> dict:
    """One place's planned coverage (1.1.0): range 10-20,000 m; for a sector, a bearing 0-359 and a beam 1-360."""
    if not isinstance(v, dict):
        raise ValueError("coverage: a range in metres, and a bearing and beam width for a sector")
    try:
        rng = float(v.get("range_m"))
    except (TypeError, ValueError):
        raise ValueError("coverage: the range is a number of metres") from None
    if not 10 <= rng <= 20000:
        raise ValueError("coverage: the range is 10 to 20,000 m")
    bearing, beam = v.get("bearing"), v.get("beam")
    if (bearing in (None, "")) != (beam in (None, "")):
        raise ValueError("coverage: a sector needs both a bearing and a beam width (or neither, for all round)")
    out = {"range_m": round(rng)}
    if bearing not in (None, ""):
        try:
            b, w = float(bearing), float(beam)
        except (TypeError, ValueError):
            raise ValueError("coverage: the bearing and beam width are degrees") from None
        if not 0 <= b < 360 or not 1 <= w <= 360:
            raise ValueError("coverage: the bearing is 0-359 degrees, the beam width 1-360")
        out.update(bearing=round(b), beam=round(w))
    return out


def _scan_ranges(value) -> list[str]:
    """'Also scan these networks': private IPv4 networks, normalised (10.200.1.7 -> 10.200.1.7/32)."""
    import ipaddress

    from .discovery import MAX_ADDRESSES, is_private
    items = value if isinstance(value, list) else re.split(r"[,;\s]+", str(value or ""))
    items = [str(i).strip() for i in items if str(i).strip()]
    if len(items) > 32:
        raise ValueError("Networks to scan: at most 32")
    out: list[str] = []
    total = 0
    for i in items:
        try:
            n = ipaddress.ip_network(i, strict=False)
        except ValueError:
            raise ValueError(f"'{i}' is not a network - use e.g. 10.200.1.0/24") from None
        if n.version != 4:
            raise ValueError(f"{n}: IPv6 networks are not scanned")
        if not is_private(n):
            raise ValueError(f"{n} is not a private network - only 10.x, 172.16-31.x and 192.168.x are scanned")
        if str(n) not in out:
            out.append(str(n))
            total += n.num_addresses
    if total > MAX_ADDRESSES:
        raise ValueError(f"{total} addresses is more than one scan does ({MAX_ADDRESSES}) - use smaller networks")
    return out
