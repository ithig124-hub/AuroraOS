"""The App Garden catalogue and the helper's allowlists must agree.

The API accepts only catalogue ids and the helper accepts only allowlisted
package names and units, so two hand-maintained lists have to stay in step. A
catalogue entry whose package the helper refuses would look installable in the
dashboard and fail at the last step; an allowlisted package with no catalogue
entry is reachable surface nobody reviews. These tests make that drift a test
failure rather than a runtime surprise.
"""

from __future__ import annotations

import re

from aurora_helper import policy
from aurora_services import apps

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,30}$")
REQUIRED = {
    "id", "name", "tagline", "category", "package", "unit", "kind",
    "min_ram_mb", "min_disk_mb", "weight", "security", "notes", "docs",
}


def test_every_catalogue_entry_is_well_formed():
    ids = [item["id"] for item in apps.CATALOGUE]
    assert len(ids) == len(set(ids)), f"duplicate catalogue ids: {sorted(ids)}"
    for item in apps.CATALOGUE:
        assert REQUIRED <= set(item), f"{item.get('id')} is missing {sorted(REQUIRED - set(item))}"
        assert ID_RE.match(item["id"]), item["id"]
        assert item["kind"] in {"service", "tool"}, item["id"]
        assert item["weight"] in {"light", "moderate", "heavy"}, item["id"]
        assert item["docs"].startswith("https://"), item["id"]
        assert item["min_ram_mb"] > 0 and item["min_disk_mb"] > 0, item["id"]
        # A service names its unit; a tool must not claim one, because the API
        # would then offer start/stop for something with no service.
        assert bool(item["unit"]) == (item["kind"] == "service"), item["id"]
        if item["kind"] == "tool":
            assert item["min_ram_mb"] < 1024, item["id"]


def test_web_ui_metadata_is_usable():
    for item in apps.CATALOGUE:
        web = item.get("web_ui")
        if web is None:
            continue
        assert 1 <= int(web["port"]) <= 65535, item["id"]
        assert web["path"].startswith("/"), item["id"]
        assert web["label"].strip(), item["id"]
        # Only a running service can serve a page.
        assert item["kind"] == "service", f"{item['id']} is a tool with a web UI"


def test_every_catalogue_package_is_allowlisted():
    missing = sorted({item["package"] for item in apps.CATALOGUE} - policy.PACKAGE_ALLOWLIST)
    assert not missing, f"catalogue packages the helper would refuse: {missing}"


def test_every_catalogue_unit_is_allowlisted():
    units = {item["unit"] for item in apps.CATALOGUE if item["unit"]}
    missing = sorted(units - policy.SERVICE_ALLOWLIST)
    assert not missing, f"catalogue units the helper would refuse: {missing}"
    for unit in units:
        assert policy.UNIT_RE.match(unit), unit


def test_allowlisted_packages_are_all_reachable_from_the_catalogue():
    """No package may be installable through a path nobody can see.

    The catalogue is the only way to reach package installation, so an
    allowlisted name with no entry is dead surface that never gets reviewed.
    """
    packages = {item["package"] for item in apps.CATALOGUE}
    unreachable = sorted(policy.PACKAGE_ALLOWLIST - packages)
    assert not unreachable, f"allowlisted but not in the catalogue: {unreachable}"


def test_the_api_lists_the_whole_catalogue_with_its_metadata(admin):
    data = admin.get("/api/v1/apps").json()
    assert len(data["items"]) == len(apps.CATALOGUE)
    by_id = {item["id"]: item for item in data["items"]}
    assert set(by_id) == {item["id"] for item in apps.CATALOGUE}
    assert set(data["categories"]) == {item["category"] for item in apps.CATALOGUE}

    # A web UI is passed through so the dashboard can offer an Open button.
    assert by_id["jellyfin"]["web_ui"]["port"] == 8096
    assert by_id["cockpit"]["web_ui"]["port"] == 9090
    # Tools never grow service actions.
    assert by_id["git"]["actions"]["start"] is False
    assert by_id["git"]["actions"]["stop"] is False
    assert by_id["git"]["unit"] == ""
    # Every entry still explains itself.
    for item in data["items"]:
        assert item["checks"]
        assert item["security"]
