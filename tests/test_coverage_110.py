"""1.1.0: coverage set on the map by an admin - checked, kept in the site settings, and it wins over devices.xlsx."""

import pytest
from fastapi.testclient import TestClient

from sitewatch.config import Settings
from sitewatch.site_settings import coverage_spec, validate
from sitewatch.web.app import create_app

from .test_discovery import EXAMPLE, HDR, PW


def test_a_range_is_checked():
    assert coverage_spec({"range_m": 1200}) == {"range_m": 1200}
    assert coverage_spec({"range_m": "850.4", "bearing": 90, "beam": 60}) == {"range_m": 850, "bearing": 90, "beam": 60}
    for bad in ({"range_m": 5}, {"range_m": 30000}, {"range_m": "far"}, {"range_m": 500, "bearing": 90},
                {"range_m": 500, "bearing": 360, "beam": 60}, {"range_m": 500, "bearing": 10, "beam": 0}, "500"):
        with pytest.raises(ValueError):
            coverage_spec(bad)
    assert validate({"coverage": {"dirt-track": {"range_m": 900}}}) == {"coverage": {"dirt-track": {"range_m": 900}}}


def _tower(c):
    tree = c.get("/api/inventory").json()
    return next(g for t in tree["tabs"] for g in t["groups"] if g["id"] == "dirt-track")


def test_set_on_the_map_and_cleared(tmp_path):
    with TestClient(create_app(Settings(inventory=EXAMPLE, mode="sim", history_days=1, vm_url=None,
                                        data_dir=tmp_path / "sim", dev_admin_password=PW))) as c:
        body = {"group": "dirt-track", "range_m": 1500, "bearing": 120, "beam": 90}
        assert c.put("/api/admin/coverage", json=body, headers=HDR).status_code == 401          # admins only
        c.post("/api/admin/login", json={"password": PW, "name": "Casey"}, headers=HDR)
        before = _tower(c)["coverage_m"]
        r = c.put("/api/admin/coverage", json=body, headers=HDR)
        assert r.status_code == 200 and r.json()["coverage"] == {"range_m": 1500, "bearing": 120, "beam": 90}
        g = _tower(c)
        assert (g["coverage_m"], g["bearing"], g["beamwidth"], g["coverage_from"]) == (1500, 120, 90, "map")
        assert c.put("/api/admin/coverage", json={"group": "nope", "range_m": 100}, headers=HDR).status_code == 400
        assert c.put("/api/admin/coverage", json={"group": "dirt-track", "range_m": 2}, headers=HDR).status_code == 400
        c.put("/api/admin/coverage", json={"group": "dirt-track", "range_m": None}, headers=HDR)
        g = _tower(c)
        assert g["coverage_m"] == before and "coverage_from" not in g                          # devices.xlsx's again
        ev = c.get("/api/events", params={"from": 0, "system": "true", "kinds": "group"}).json()
        assert any("Coverage of" in e["reason"] and "set on the map: 1500 m, sector 120° ± 45°" in e["reason"] for e in ev)
