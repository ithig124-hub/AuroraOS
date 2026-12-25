"""The V2 personal modules: real rows, real validation, honest empty states."""

from __future__ import annotations

API = "/api/v1"


def test_knowledge_decisions_roundtrip_and_graph(client):
    empty = client.get(f"{API}/knowledge/graph")
    assert empty.status_code == 200
    assert empty.json()["nodes"] == []
    assert empty.json()["edges"] == []

    created = client.post(
        f"{API}/knowledge/decisions",
        json={"title": "Run Aurora on SQLite WAL", "choice": "WAL, sync normal"},
    )
    assert created.status_code == 200
    decision = created.json()["item"]
    assert decision["decided_on"], "the decision date defaults to today"
    assert decision["outcome"] == ""

    rejected = client.post(f"{API}/knowledge/decisions", json={"title": ""})
    assert rejected.status_code == 400
    assert rejected.json()["error"]["code"] == "invalid_value"
    assert rejected.json()["error"]["message"] == "Decision is required."

    bad_date = client.post(
        f"{API}/knowledge/decisions", json={"title": "x", "decided_on": "09/11/2026"}
    )
    assert bad_date.status_code == 400

    graph = client.get(f"{API}/knowledge/graph").json()
    assert [node["kind"] for node in graph["nodes"]] == ["decision"]
    assert graph["edges"] == [], "no project or idea named, so no invented edge"


def test_knowledge_links_to_real_records_only(client):
    project = client.post(
        f"{API}/projects",
        json={"name": "Loft desk", "summary": "Build a desk", "area": "engineering"},
    )
    assert project.status_code == 200, project.text
    project_id = project.json()["project"]["id"]

    client.post(
        f"{API}/knowledge/decisions",
        json={"title": "Use birch plywood", "project_id": project_id},
    )
    graph = client.get(f"{API}/knowledge/graph").json()
    kinds = {node["kind"] for node in graph["nodes"]}
    assert kinds == {"decision", "project"}
    assert graph["edges"][0]["label"] == "affects"


def test_memory_items_validate_and_persist(client):
    created = client.post(
        f"{API}/memory/items",
        json={"title": "First drive", "kind": "photo", "path": "library/photos/drive.jpg"},
    )
    assert created.status_code == 200
    item = created.json()["item"]
    assert item["kind"] == "photo"

    bad_kind = client.post(f"{API}/memory/items", json={"title": "x", "kind": "video"})
    assert bad_kind.status_code == 400
    assert "must be one of" in bad_kind.json()["error"]["message"]

    patched = client.patch(f"{API}/memory/items/{item['id']}", json={"caption": "The first one"})
    assert patched.status_code == 200
    assert patched.json()["item"]["caption"] == "The first one"

    overview = client.get(f"{API}/memory").json()
    assert overview["count"] == 1
    assert overview["items"][0]["caption"] == "The first one"

    album = client.post(f"{API}/memory/albums", json={"name": "2026"})
    assert album.status_code == 200
    assert client.get(f"{API}/memory").json()["albums"][0]["name"] == "2026"


def test_workshop_records_are_typed(client):
    component = client.post(
        f"{API}/workshop/components",
        json={"name": "M3 bolt", "quantity": 40, "location": "Drawer 2"},
    )
    assert component.status_code == 200
    assert component.json()["item"]["quantity"] == 40

    wrong_type = client.post(
        f"{API}/workshop/components", json={"name": "Nut", "quantity": "many"}
    )
    assert wrong_type.status_code == 400
    assert wrong_type.json()["error"]["message"] == "Quantity must be a whole number."

    too_many = client.post(
        f"{API}/workshop/components", json={"name": "Nut", "quantity": 100000}
    )
    assert too_many.status_code == 400

    build = client.post(
        f"{API}/workshop/builds",
        json={"title": "Desk frame", "blueprint_path": "library/blueprints/desk.pdf"},
    )
    assert build.status_code == 200
    assert build.json()["item"]["built_on"]

    overview = client.get(f"{API}/workshop").json()
    assert overview["counts"] == {"components": 1, "journal": 0, "builds": 1}


def test_hub_starts_without_achievements_then_earns_them(client):
    overview = client.get(f"{API}/hub").json()
    assert overview["achievements"] == [], "a new install has nothing to be proud of yet"
    assert overview["totals"]["sport_minutes"] == 0

    session = client.post(
        f"{API}/hub/sport", json={"activity": "Basketball", "minutes": 45}
    )
    assert session.status_code == 200

    bad_intensity = client.post(
        f"{API}/hub/sport", json={"activity": "Run", "minutes": 10, "intensity": "brutal"}
    )
    assert bad_intensity.status_code == 400

    reading = client.post(
        f"{API}/hub/reading", json={"title": "The Left Hand of Darkness", "author": "Le Guin"}
    )
    assert reading.status_code == 200
    book_id = reading.json()["item"]["id"]
    client.patch(f"{API}/hub/reading/{book_id}", json={"status": "finished", "progress": 100})

    after = client.get(f"{API}/hub").json()
    labels = {badge["id"] for badge in after["achievements"]}
    assert labels == {"sport-first", "reading-first"}
    assert after["totals"]["sport_minutes"] == 45
    assert after["totals"]["books_finished"] == 1


def test_record_delete_is_confirmed_by_the_server(client):
    created = client.post(f"{API}/hub/music", json={"piece": "Clair de Lune", "minutes": 30})
    record_id = created.json()["item"]["id"]

    removed = client.delete(f"{API}/hub/music/{record_id}")
    assert removed.status_code == 200
    assert removed.json()["removed"] == 1

    again = client.delete(f"{API}/hub/music/{record_id}")
    assert again.status_code == 404
    assert again.json()["error"]["code"] == "not_found"

    missing = client.patch(f"{API}/hub/music/{record_id}", json={"minutes": 5})
    assert missing.status_code == 404


def test_unknown_fields_are_ignored(client):
    created = client.post(
        f"{API}/hub/music",
        json={"piece": "Nocturne", "minutes": 12, "injected": "drop table"},
    )
    assert created.status_code == 200
    assert "injected" not in created.json()["item"]


def test_network_reports_what_it_cannot_see(client):
    payload = client.get(f"{API}/network").json()
    assert isinstance(payload["available"], bool)
    assert payload["checked_at"]
    if not payload["available"]:
        assert payload["devices"] == []
        assert payload["reason"], "an unavailable device list must explain itself"
    else:
        for device in payload["devices"]:
            assert device["ip"]
            assert device["state"] in {"reachable", "stale", "unknown"}
            if device["state"] == "unknown":
                assert device["label"] == "Unknown device"
