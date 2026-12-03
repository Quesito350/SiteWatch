"""1.2.0: an admin removes any device or card from SiteWatch - devices.xlsx's too (removed.json, never the
inventory file) - and puts it back. Made-up addresses only (127.0.0.x)."""

import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

from sitewatch.found import apply_removed, load_site_inventory
from sitewatch.web.app import create_app

from .test_discovery import HDR, PW, _live

INV = {
    "site": {"id": "lab", "name": "Lab"},
    "control_room": [{"id": "srv", "name": "Mobius Server", "kind": "server", "components": [
        {"id": "srv-db", "type": "influxdb", "host": "127.0.0.21", "checks": ["tcp:9"]},
        {"id": "srv-mob", "type": "mobius_server", "host": "127.0.0.21", "checks": ["tcp:9"]},
        {"id": "srv-ntrip", "type": "mobius_ntrip", "name": "NTRIP client (RTK corrections)"}]}],
    "infrastructure": [
        {"id": "t9", "name": "Trailer 9", "kind": "trailer", "devices": [
            {"id": "t9-sw", "type": "switch", "host": "127.0.0.29"},
            {"id": "t9-bc", "type": "rajant", "host": "127.0.0.30", "depends_on": "t9-sw"}]},
        {"id": "t8", "name": "Trailer 8", "kind": "trailer", "devices": [{"id": "t8-bc", "type": "rajant", "host": "127.0.0.31"}]}],
}


def test_removed_ones_are_left_out_of_a_copy():
    raw = apply_removed(INV, [{"id": "srv-ntrip"}, {"id": "t8"}, {"id": "t9-sw"}])
    assert [c["id"] for c in raw["control_room"][0]["components"]] == ["srv-db", "srv-mob"]
    assert [g["id"] for g in raw["infrastructure"]] == ["t9"]
    assert raw["infrastructure"][0]["devices"] == [{"id": "t9-bc", "type": "rajant", "host": "127.0.0.30"}]  # no dangling depends_on
    assert len(INV["control_room"][0]["components"]) == 3 and INV["infrastructure"][0]["devices"][1]["depends_on"] == "t9-sw"
    raw = apply_removed(INV, [{"id": "t8-bc"}])                                   # its card's last device: the card goes
    assert [g["id"] for g in raw["infrastructure"]] == ["t9"]
    assert apply_removed(INV, []) is INV


def test_a_vehicle_mobius_adds_again_stays_removed(tmp_path):
    s = _live(tmp_path, INV)
    veh = {"key": "mobius:Dozer9", "tab": "vehicles", "group": {"id": "mobius-dozer9", "name": "Dozer9", "kind": "vehicle"},
           "component": {"id": "mobius-dozer9-vcu", "type": "vcu", "name": "VCU", "source": "mobius"}}
    mobius = SimpleNamespace(entries=lambda raw: ([veh], []))
    inv, _b, _c = load_site_inventory(s.inventory, s.data_dir, mobius=mobius)
    assert "mobius-dozer9" in inv.groups
    (tmp_path / "data" / "state" / "removed.json").write_text(json.dumps({"entries": [{"id": "mobius-dozer9"}]}))
    inv, _b, _c = load_site_inventory(s.inventory, s.data_dir, mobius=mobius)
    assert "mobius-dozer9" not in inv.groups and "mobius-dozer9-vcu" not in inv.comps


def test_remove_and_put_back_from_the_admin_api(tmp_path):
    s = _live(tmp_path, INV)
    with TestClient(create_app(s)) as c:
        assert c.post("/api/admin/remove/srv-ntrip", headers=HDR).status_code == 401           # admins only
        c.post("/api/admin/login", json={"password": PW, "name": "Casey"}, headers=HDR)
        assert c.post("/api/admin/remove/srv-ntrip").status_code in (401, 403)                 # no CSRF header
        assert c.post("/api/admin/remove/nope", headers=HDR).status_code == 400
        r = c.post("/api/admin/remove/srv-ntrip", headers=HDR)
        assert r.status_code == 200 and r.json() == {"ok": True, "kind": "device"}
        assert c.post("/api/admin/remove/t8", headers=HDR).json()["kind"] == "card"
        tree = c.get("/api/inventory").json()
        groups = {g["id"]: g for t in tree["tabs"] for g in t["groups"]}
        assert "t8" not in groups and [x["id"] for x in groups["srv"]["components"]] == ["srv-db", "srv-mob"]
        listed = c.get("/api/admin/discovery").json()["removed"]
        assert [(x["id"], x["kind"], x["by"]) for x in listed] == [("t8", "card", "Casey"), ("srv-ntrip", "device", "Casey")]
        assert listed[1]["name"] == "Mobius Server · NTRIP client (RTK corrections)"
        assert listed[0]["address"] == "127.0.0.31"
        # a restart (or a rebuilt inventory) keeps them out
        inv, _b, _c = load_site_inventory(s.inventory, s.data_dir)
        assert "srv-ntrip" not in inv.comps and "t8" not in inv.groups
        r = c.post("/api/admin/put-back/srv-ntrip", headers=HDR)
        assert r.json() == {"ok": True, "back": True}
        assert c.post("/api/admin/put-back/srv-ntrip", headers=HDR).status_code == 400          # not removed any more
        tree = c.get("/api/inventory").json()
        groups = {g["id"]: g for t in tree["tabs"] for g in t["groups"]}
        assert [x["id"] for x in groups["srv"]["components"]] == ["srv-db", "srv-mob", "srv-ntrip"]
        ev = [e["reason"] for e in c.get("/api/events", params={"from": 0, "system": "true", "kinds": "group"}).json()]
        assert any(e.startswith("Removed from SiteWatch: Mobius Server · NTRIP client") for e in ev)
        assert any(e == "Removed from SiteWatch: Trailer 8 (127.0.0.31)" for e in ev)
        assert any(e.startswith("Put back on SiteWatch: Mobius Server · NTRIP client") for e in ev)
    saved = json.loads((tmp_path / "data" / "state" / "removed.json").read_text())
    assert [e["id"] for e in saved["entries"]] == ["t8"]
    assert "t8" in (tmp_path / "inventory.yaml").read_text()                                   # the file itself unchanged
