from __future__ import annotations


def test_settings_validation_and_export_has_no_secrets(admin):
    bad_key = admin.patch("/api/v1/settings", json={"values": {"unknown.key": "x"}})
    assert bad_key.status_code == 400
    assert bad_key.json()["error"]["code"] == "unknown_setting"

    bad_value = admin.patch("/api/v1/settings", json={"values": {"backups.retention": 500}})
    assert bad_value.status_code == 400
    assert bad_value.json()["error"]["code"] == "invalid_value"

    saved = admin.patch(
        "/api/v1/settings",
        json={"values": {"general.site_name": "Home Cloud", "backups.retention": 14}},
    )
    assert saved.status_code == 200
    assert saved.json()["values"]["general.site_name"] == "Home Cloud"

    export = admin.get("/api/v1/settings/export")
    assert export.status_code == 200
    text = export.text.lower()
    assert "password_hash" not in text
    assert "csrf" not in text
    assert "aurora_session" not in text
    assert "scrypt$" not in text
    assert "Home Cloud" in export.text

    compatibility = admin.get("/api/v1/settings/compatibility").json()
    assert compatibility["checks"]
    assert "filesystems" in compatibility


def test_preferred_drive_names_are_validated_and_saved(admin):
    initial = admin.get("/api/v1/settings").json()["values"]["storage.preferred_drives"]
    assert initial == ["CHILLDRIVE"]

    saved = admin.patch(
        "/api/v1/settings",
        json={"values": {"storage.preferred_drives": ["CHILLDRIVE", " studio ssd "]}},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["values"]["storage.preferred_drives"] == ["CHILLDRIVE", "studio ssd"]

    for bad in (
        "CHILLDRIVE",
        [""],
        ["x" * 33],
        [f"DRIVE{i}" for i in range(9)],
        ["chilldrive", "CHILLDRIVE"],
    ):
        refused = admin.patch("/api/v1/settings", json={"values": {"storage.preferred_drives": bad}})
        assert refused.status_code == 400, bad
        assert refused.json()["error"]["code"] == "invalid_value"
    assert admin.get("/api/v1/settings").json()["values"]["storage.preferred_drives"] == [
        "CHILLDRIVE", "studio ssd"
    ]


def test_sidebar_layout_is_validated_and_persisted(admin):
    initial = admin.get("/api/v1/nature").json()["preferences"]["dock"]
    assert len(initial) >= 3
    assert initial[0] == "home"

    custom = ["home", "tasks", "ideas", "storage", "notebook"]
    saved = admin.post("/api/v1/nature/preferences", json={"values": {"dock": custom}})
    assert saved.status_code == 200
    assert saved.json()["preferences"]["dock"] == custom
    assert admin.get("/api/v1/nature").json()["preferences"]["dock"] == custom

    # Duplicates collapse rather than drawing the same icon twice.
    deduped = admin.post(
        "/api/v1/nature/preferences",
        json={"values": {"dock": ["home", "home", "ideas", "tasks"]}},
    )
    assert deduped.status_code == 200
    assert deduped.json()["preferences"]["dock"] == ["home", "ideas", "tasks"]

    # A page this build does not have, an empty dock and a non-list are refused
    # without disturbing what was already stored.
    for value in (["home", "ideas", "nowhere"], ["home", "ideas"], "home"):
        refused = admin.post("/api/v1/nature/preferences", json={"values": {"dock": value}})
        assert refused.status_code == 400
        assert refused.json()["error"]["code"] == "invalid_value"
    assert admin.get("/api/v1/nature").json()["preferences"]["dock"] == ["home", "ideas", "tasks"]


def test_nature_preferences_are_validated(admin):
    initial = admin.get("/api/v1/nature").json()
    assert initial["preferences"]["theme"] in {"dark", "light", "adaptive"}
    assert initial["presets"]

    bad = admin.post("/api/v1/nature/preferences", json={"values": {"accent": "neon"}})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "invalid_value"

    bad_glass = admin.post("/api/v1/nature/preferences", json={"values": {"glass": "lots"}})
    assert bad_glass.status_code == 400

    bad_look = admin.post("/api/v1/nature/preferences", json={"values": {"look": "not-a-theme"}})
    assert bad_look.status_code == 400

    # There are no accounts: the name typed in Settings is the identity the
    # dashboard and sidebar use, and an empty name stays neutral.
    renamed = admin.patch(
        "/api/v1/settings",
        json={"values": {"general.owner_name": "Ithiel", "general.site_name": "Home Cloud"}},
    )
    assert renamed.status_code == 200
    identity = admin.get("/api/v1/status").json()
    assert identity["user"]["display_name"] == "Ithiel"
    assert identity["app"]["site_name"] == "Home Cloud"

    good = admin.post(
        "/api/v1/nature/preferences",
        json={
            "values": {
                "theme": "light",
                "look": "dune",
                "wallpaper": "dune",
                "accent": "forest",
                "glass": 74,
                "motion": False,
            }
        },
    )
    assert good.status_code == 200
    prefs = good.json()["preferences"]
    assert prefs["look"] == "dune"
    assert prefs["wallpaper"] == "dune"
    assert prefs["accent"] == "forest"
    assert prefs["glass"] == 74
    assert prefs["motion"] is False


def test_automation_validation_and_run(admin):
    unknown = admin.post(
        "/api/v1/automation",
        json={"name": "Bad", "kind": "run-shell", "interval_min": 60, "enabled": True, "config": {}},
    )
    assert unknown.status_code == 400

    disabled_webhook = admin.post(
        "/api/v1/automation",
        json={
            "name": "Hook",
            "kind": "webhook",
            "interval_min": 60,
            "enabled": True,
            "config": {"url": "https://example.com/hook"},
        },
    )
    assert disabled_webhook.status_code == 400
    assert disabled_webhook.json()["error"]["code"] == "invalid_rule"

    created = admin.post(
        "/api/v1/automation",
        json={
            "name": "Space check",
            "kind": "space-check",
            "interval_min": 15,
            "enabled": True,
            "config": {},
        },
    )
    assert created.status_code == 200
    rule = created.json()["rule"]
    assert rule["kind"] == "space-check"
    assert rule["interval_min"] == 15

    ran = admin.post(f"/api/v1/automation/{rule['id']}/run")
    assert ran.status_code == 200
    assert ran.json()["outcome"] == "ok"

    deleted = admin.delete(f"/api/v1/automation/{rule['id']}")
    assert deleted.status_code == 200
    assert not any(item["id"] == rule["id"] for item in admin.get("/api/v1/automation").json()["items"])


def test_apps_reject_unknown_ids_and_actions(admin):
    catalogue = admin.get("/api/v1/apps")
    assert catalogue.status_code == 200
    items = catalogue.json()["items"]
    assert items
    assert all("actions" in item for item in items)
    assert all("checks" in item for item in items)

    unknown_app = admin.post("/api/v1/apps/not-a-real-app/install")
    assert unknown_app.status_code == 404

    known = items[0]
    unknown_action = admin.post(f"/api/v1/apps/{known['id']}/explode")
    assert unknown_action.status_code == 404
    assert unknown_action.json()["error"]["code"] == "unknown_action"


def test_notifications_are_local_and_can_be_marked_read(admin):
    data = admin.get("/api/v1/notifications").json()
    assert data["items"]
    assert data["unread"] >= 1

    marked = admin.post("/api/v1/notifications/read", json={"all": True})
    assert marked.status_code == 200
    assert marked.json()["unread"] == 0


def test_export_does_not_include_credentials(admin):
    export = admin.get("/api/v1/settings/export").text.lower()
    for forbidden in ("password_hash", "scrypt$", "aurora_session", "csrf_token", '"api_key"'):
        assert forbidden not in export
