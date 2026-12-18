"""1.6.0: every device's firmware in one list - the Infrastructure tab's Firmware panel (`GET /api/firmware`).

Each reader puts its device's firmware in the one info key `firmware` (a Rajant's from its SNMP description, RouterOS /
WeOS on a router, the Starlink dish's software, ALEOS / RouterOS / OpenWrt on a cell modem, the Tachyon's, the groov
RIO's). This groups them per device type and version, newest version first, so an odd one out stands out. A device
SiteWatch hasn't read says why (no login yet, not answering); one that is offline now keeps the version it last had.
A changed version is already an Events line (pipeline.WATCH_INFO).
"""

from __future__ import annotations

import re

from .catalog import type_spec
from .model import Status

TYPES = ("rajant", "vehicle_router", "mikrotik", "westermo", "starlink", "cell_modem", "tachyon", "groov_rio")


def version_key(text: str) -> tuple:
    """Sort key: the numbers in a version text, so 11.31.1 > 11.30.10 > 11.4.0 (newest first when reversed)."""
    return tuple(int(x) for x in re.findall(r"\d+", str(text or ""))[:6])


def _why_not(st, unchecked: str | None) -> str:
    if unchecked:
        return unchecked
    i = st.info if st is not None else {}
    for key in ("reader", "read_error", "vendor_error"):
        if i.get(key):
            return str(i[key])[:160]
    if st is None or st.last_poll is None:
        return "Not read yet"
    if st.error:
        return str(st.error)[:160]
    if st.down or st.status == Status.OFFLINE:
        return "Not answering - never read"
    return "Read, but it gave no firmware version"


def table(inv, state: dict, unchecked: dict) -> dict:
    """{"types": [{type, label, versions: [{version, devices: [...]}], unread: [...]}]} - types with no device left out."""
    out = []
    for t in TYPES:
        comps = [c for c in inv.comps.values() if c.type == t]
        if not comps:
            continue
        versions: dict[str, list] = {}
        unread = []
        for c in comps:
            st = state.get(c.id)
            gid = inv.comp_group.get(c.id, "")
            g = inv.groups.get(gid)
            row = {"id": c.id, "name": c.label, "group": gid, "group_name": g.name if g else "",
                   "tab": inv.group_tab.get(gid, "")}
            fw = (st.info.get("firmware") if st is not None else None) or ""
            if fw:
                row["offline"] = bool(st.down or st.status == Status.OFFLINE)
                versions.setdefault(str(fw), []).append(row)
            else:
                row["why"] = _why_not(st, unchecked.get(c.id))
                unread.append(row)
        rows = [{"version": v, "devices": sorted(d, key=lambda r: (r["group_name"], r["name"]))}
                for v, d in sorted(versions.items(), key=lambda kv: version_key(kv[0]), reverse=True)]
        out.append({"type": t, "label": type_spec(t).label, "versions": rows,
                    "unread": sorted(unread, key=lambda r: (r["group_name"], r["name"]))})
    return {"types": out}
