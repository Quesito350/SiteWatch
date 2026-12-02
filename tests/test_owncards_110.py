"""1.1.0: Mobius servers added from the scan get cards of their own (once, for the ones added inside the Mobius
Server card before), the same device is never added twice, and an added device can get its own card or be taken
off the dashboard again. Made-up addresses only (127.0.0.x)."""

import asyncio
import json
import time

from sitewatch.discovery import Found
from sitewatch.found import load_site_inventory, own_cards
from sitewatch.runtime import Runtime

from .test_discovery import LIVE_INV, _live


def _entry(cid, host, ctype="mobius_server", group=None, tab="control", name=None):
    return {"key": f"k-{cid}", "tab": tab, "group": group or {"id": "srv", "name": "Mobius Server", "kind": "server"},
            "component": {"id": cid, "type": ctype, "name": name or f"Mobius server {host}", "host": host}, "ts": 1, "by": "Casey"}


def test_servers_added_inside_the_mobius_card_get_their_own():
    entries = [_entry("srv-a", "127.0.0.85"), _entry("srv-b", "127.0.0.86"),
               _entry("srv-b2", "127.0.0.86"), _entry("srv-b3", "127.0.0.86"),                      # added 3 times
               _entry("t9-x", "127.0.0.31", "tachyon", {"id": "t9", "name": "Trailer 9", "kind": "trailer"}, "infrastructure"),
               _entry("own-c", "127.0.0.87", group={"id": "pc-c", "name": "PC C", "kind": "server"})]  # has its own already
    out, lines = own_cards(LIVE_INV, entries)
    by = {e["component"]["id"]: e for e in out}
    assert set(by) == {"srv-a", "srv-b", "t9-x", "own-c"}
    assert by["srv-a"]["group"] == {"id": "mobius-server-127-0-0-85", "name": "Mobius server 127.0.0.85", "kind": "server"}
    assert by["srv-a"]["tab"] == "control" and by["srv-b"]["group"]["id"] == "mobius-server-127-0-0-86"
    assert by["t9-x"]["group"]["id"] == "t9" and by["own-c"]["group"]["id"] == "pc-c"           # left as they were
    assert lines == ["2 Mobius servers added from the network scan now have a card of their own in the Control Room",
                     "2 second copies of a device added from the network scan removed (the same address and type twice)"]


def test_the_move_runs_once_at_start(tmp_path):
    s = _live(tmp_path)
    (tmp_path / "data" / "state").mkdir(parents=True)
    (tmp_path / "data" / "state" / "added.json").write_text(json.dumps({"entries": [_entry("srv-a", "127.0.0.85")]}))
    inv, _base, changes = load_site_inventory(s.inventory, s.data_dir)
    assert inv.comp_group["srv-a"] == "mobius-server-127-0-0-85" and inv.group_tab["mobius-server-127-0-0-85"] == "control"
    assert any("card of its own" in c for c in changes)
    st = json.loads((tmp_path / "data" / "state" / "added.json").read_text())
    st["entries"].append(_entry("srv-z", "127.0.0.99"))                     # chosen by hand afterwards: left there
    (tmp_path / "data" / "state" / "added.json").write_text(json.dumps(st))
    inv, _base, changes = load_site_inventory(s.inventory, s.data_dir)
    assert inv.comp_group["srv-z"] == "srv" and not any("card of its own" in c for c in changes)


def test_own_card_remove_and_no_second_copy(tmp_path):
    async def go():
        rt = Runtime(_live(tmp_path))
        await rt.start()
        try:
            d = rt.discovery
            d.apply([Found("127.0.0.85", ["mobius_server"], ["port 18080 open (Mobius)"], name="MOBIUS-PC2")], time.time())
            key = next(k for k, v in d.state.get("items").items() if v["outcome"] == "new")
            cid = d.add(key, name="Mobius PC2", ctype="mobius_server", group_id="srv", who="Casey")   # into the card
            assert rt.inv.comp_group[cid] == "srv"
            d.state.data["items"][key]["outcome"] = "new"                     # as if found again
            try:
                d.add(key, name="Mobius PC2 again", ctype="mobius_server", group_name="X", kind="server", who="Casey")
                raise AssertionError("a second copy was added")
            except ValueError as e:
                assert "already on the dashboard as" in str(e)
            listed = d.public()["added"]
            assert listed[0]["comp"] == cid and listed[0]["own"] is False
            gid = d.own_card(cid)
            own = (rt.inv.comp_group[cid], rt.inv.group_tab[gid], d.public()["added"][0]["own"], rt.scheduler.poller_of(cid))
            what = d.remove_added(cid)
            return gid, own, what, cid in rt.inv.comps, d.public()["added"], d.state.get("items")[key]["outcome"]
        finally:
            await rt.stop()
    gid, own, what, still, added, outcome = asyncio.run(go())
    assert own[0] == gid == "mobius-pc2" and own[1] == "control" and own[2] is True and own[3] is not None
    assert what == "Mobius PC2 (127.0.0.85)" and not still and added == [] and outcome == "new"
