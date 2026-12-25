"""The command centre: real rows, honest empties and confirmed writes.

Nothing here needs the internet. The model is never configured, which is the
point: proposals, navigation and diagnostics must work on a board with no key,
and a proposal must not write anything until it is confirmed.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _no_model(client):
    """No key, no local endpoint: the local paths are what is under test."""
    settings = client.app.state.settings
    object.__setattr__(settings, "xander_key", "")
    object.__setattr__(settings, "xander_base_url", "https://api.example.invalid/v1")
    yield


def _project(client, name="Bearing press", area="engineering"):
    response = client.post("/api/v1/projects", json={"name": name, "area": area})
    assert response.status_code == 200, response.text
    return response.json()["project"]


def test_a_fresh_install_has_no_invented_data(client):
    overview = client.get("/api/v1/command/overview").json()
    assert overview["counts"]["projects"] == 0
    assert overview["counts"]["open_tasks"] == 0
    assert overview["counts"]["ideas"] == 0
    assert overview["focus"] == []
    assert overview["timeline"] == []
    assert overview["attention"] == []
    assert client.get("/api/v1/projects").json()["projects"] == []
    assert client.get("/api/v1/tasks").json()["tasks"] == []
    assert client.get("/api/v1/ideas").json()["ideas"] == []
    assert client.get("/api/v1/timeline").json()["events"] == []


def test_the_five_areas_are_fixed(client):
    body = client.get("/api/v1/command/areas").json()
    assert [area["id"] for area in body["areas"]] == [
        "school",
        "engineering",
        "personal",
        "basketball",
        "music",
    ]
    assert "note" in body["capture_kinds"]


def test_progress_is_derived_from_milestones(client):
    project = _project(client)
    assert project["progress"] == 0
    assert project["progress_source"] == "manual"

    first = client.post(
        f"/api/v1/projects/{project['id']}/milestones", json={"title": "Frame"}
    ).json()
    assert first["project"]["progress_source"] == "milestones"
    assert first["project"]["progress"] == 0

    client.post(f"/api/v1/projects/{project['id']}/milestones", json={"title": "Paint"})
    done = client.patch(
        f"/api/v1/projects/{project['id']}/milestones/{first['milestone']['id']}",
        json={"done": True},
    ).json()
    assert done["project"]["progress"] == 50
    assert done["project"]["milestones_done"] == 1
    assert done["project"]["next_milestone"]["title"] == "Paint"


def test_a_finished_project_reads_one_hundred_percent(client):
    project = _project(client)
    updated = client.patch(
        f"/api/v1/projects/{project['id']}", json={"status": "done"}
    ).json()["project"]
    assert updated["progress"] == 100
    assert updated["progress_source"] == "status"
    assert updated["status_label"] == "Done"


def test_deleting_a_project_needs_confirmation(client):
    project = _project(client)
    refused = client.post(f"/api/v1/projects/{project['id']}/delete", json={"confirm": False})
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "confirmation_required"
    assert client.get("/api/v1/projects").json()["count"] == 1

    done = client.post(f"/api/v1/projects/{project['id']}/delete", json={"confirm": True})
    assert done.status_code == 200
    assert client.get("/api/v1/projects").json()["count"] == 0


def test_an_unknown_area_is_refused(client):
    response = client.post("/api/v1/tasks", json={"title": "Revision", "area": "astronomy"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unknown_area"


def test_a_task_can_be_finished_and_reopened(client):
    created = client.post(
        "/api/v1/tasks",
        json={"title": "Order bearings", "area": "engineering", "priority": "high"},
    ).json()["task"]
    assert created["open"] is True

    done = client.patch(f"/api/v1/tasks/{created['id']}", json={"done": True}).json()["task"]
    assert done["open"] is False
    assert client.get("/api/v1/tasks?status=open").json()["count"] == 0
    assert client.get("/api/v1/tasks?status=done").json()["count"] == 1

    reopened = client.patch(f"/api/v1/tasks/{created['id']}", json={"done": False}).json()["task"]
    assert reopened["open"] is True


def test_a_project_update_lands_on_the_timeline(client):
    project = _project(client)
    updated = client.post(
        f"/api/v1/projects/{project['id']}/updates", json={"body": "Welded the frame."}
    ).json()["project"]
    assert updated["updates"][0]["body"] == "Welded the frame."

    events = client.get("/api/v1/timeline").json()["events"]
    assert any(event["body"] == "Welded the frame." for event in events)
    assert any(event["kind"] == "project" for event in events)


def test_promoting_an_idea_creates_a_project_only_when_confirmed(client):
    idea = client.post(
        "/api/v1/ideas",
        json={"title": "Practice log app", "body": "Basketball drills", "area": "basketball", "tags": ["app"]},
    ).json()["idea"]
    refused = client.post(f"/api/v1/ideas/{idea['id']}/promote", json={"confirm": False})
    assert refused.status_code == 400
    assert client.get("/api/v1/projects").json()["count"] == 0

    promoted = client.post(f"/api/v1/ideas/{idea['id']}/promote", json={"confirm": True})
    assert promoted.status_code == 200, promoted.text
    body = promoted.json()
    assert body["project"]["name"] == "Practice log app"
    assert body["project"]["status"] == "planning"
    assert body["idea"]["project_id"] == body["project"]["id"]
    # The idea is kept and linked; it is not deleted by being promoted.
    assert client.get("/api/v1/ideas").json()["count"] == 1


def test_generated_timeline_entries_cannot_be_deleted(client):
    task = client.post("/api/v1/tasks", json={"title": "Stretch", "area": "basketball"}).json()["task"]
    client.patch(f"/api/v1/tasks/{task['id']}", json={"done": True})
    generated = next(
        event for event in client.get("/api/v1/timeline").json()["events"] if event["kind"] == "task"
    )
    refused = client.post(f"/api/v1/timeline/{generated['id']}/delete", json={"confirm": True})
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "generated_event"

    manual = client.post("/api/v1/timeline", json={"title": "First training run"}).json()["event"]
    removed = client.post(f"/api/v1/timeline/{manual['id']}/delete", json={"confirm": True})
    assert removed.status_code == 200


def test_a_due_reminder_raises_one_real_notification(client):
    created = client.post(
        "/api/v1/reminders",
        json={"text": "Ice the knee", "due_at": "2020-01-01T09:00:00Z", "area": "basketball"},
    )
    assert created.status_code == 200, created.text

    first = client.get("/api/v1/reminders").json()
    assert first["raised"] == 1
    assert first["reminders"][0]["overdue"] is True

    # Reading again must not raise the same reminder twice.
    assert client.get("/api/v1/reminders").json()["raised"] == 0
    notifications = client.get("/api/v1/notifications").json()["items"]
    assert any(item["source"] == "reminders" and item["body"] == "Ice the knee" for item in notifications)


def test_quick_capture_reaches_every_destination(client):
    note = client.post(
        "/api/v1/command/capture",
        json={"kind": "note", "text": "Bearing sizes\n6205 for the spindle", "area": "engineering"},
    ).json()
    page = client.get(f"/api/v1/notebook/pages/{note['created']['id']}").json()["page"]
    assert "6205" in page["body"]

    task = client.post(
        "/api/v1/command/capture", json={"kind": "task", "text": "Bring the torque wrench", "area": "engineering"}
    ).json()
    assert task["created"]["area"] == "engineering"

    idea = client.post(
        "/api/v1/command/capture", json={"kind": "idea", "text": "Metronome that follows drills", "area": "music"}
    ).json()
    assert idea["created"]["area"] == "music"

    event = client.post(
        "/api/v1/command/capture", json={"kind": "timeline", "text": "Played the new riff", "area": "music"}
    ).json()
    assert event["created"]["source"] == "manual"

    reminder = client.post(
        "/api/v1/command/capture", json={"kind": "reminder", "text": "Pack the kit", "area": "basketball"}
    ).json()
    assert reminder["created"]["done"] is False

    assert client.get("/api/v1/notebook/search?q=6205").json()["count"] >= 1
    assert client.get("/api/v1/tasks?status=open").json()["count"] == 1
    assert client.get("/api/v1/ideas").json()["count"] == 1
    assert client.get("/api/v1/reminders").json()["count"] == 1


def test_universal_search_covers_the_work_and_the_notes(client):
    _project(client, name="Bearing press")
    client.post("/api/v1/tasks", json={"title": "Order bearings", "area": "engineering"})
    client.post("/api/v1/ideas", json={"title": "Bearing storage", "area": "engineering"})
    client.post("/api/v1/command/capture", json={"kind": "note", "text": "Bearing sizes"})

    hits = client.get("/api/v1/command/search?q=bearing").json()["hits"]
    kinds = {hit["kind"] for hit in hits}
    assert {"project", "task", "idea", "note"} <= kinds
    assert all(hit["href"].startswith("#/") for hit in hits)
    assert client.get("/api/v1/command/search?q=b").json()["hits"] == []


def test_a_room_only_shows_its_own_area(client):
    _project(client, name="Free throw routine", area="basketball")
    client.post("/api/v1/tasks", json={"title": "Dribble drill", "area": "basketball"})
    client.post("/api/v1/tasks", json={"title": "Practice scales", "area": "music"})

    room = client.get("/api/v1/command/room/basketball").json()
    assert room["area"]["label"] == "Basketball"
    assert [project["name"] for project in room["projects"]] == ["Free throw routine"]
    assert [task["title"] for task in room["tasks"]] == ["Dribble drill"]
    assert room["counts"]["projects"] == 1

    music = client.get("/api/v1/command/room/music").json()
    assert [task["title"] for task in music["tasks"]] == ["Practice scales"]
    assert client.get("/api/v1/command/room/netball").status_code == 400


def test_xander_proposes_and_writes_nothing_until_confirmed(client):
    proposed = client.post(
        "/api/v1/xander/actions",
        json={"kind": "note", "title": "Bearing sizes", "body": "6205 for the spindle"},
    )
    assert proposed.status_code == 200, proposed.text
    action = proposed.json()["action"]
    assert action["state"] == "pending"
    assert action["needs_confirmation"] is True
    assert "Bearing sizes" in action["summary"]
    # The proposal is a proposal: no page exists yet.
    assert client.get("/api/v1/notebook/search?q=6205").json()["count"] == 0
    assert client.get("/api/v1/xander").json()["actions"][0]["id"] == action["id"]

    confirmed = client.post(f"/api/v1/xander/actions/{action['id']}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["action"]["state"] == "confirmed"
    assert confirmed.json()["result"]["kind"] == "note"
    assert client.get("/api/v1/notebook/search?q=6205").json()["count"] == 1

    # A second confirm cannot quietly write a second page.
    again = client.post(f"/api/v1/xander/actions/{action['id']}/confirm")
    assert again.status_code == 409
    assert client.get("/api/v1/notebook/search?q=6205").json()["count"] == 1


def test_a_cancelled_proposal_leaves_no_trace(client):
    action = client.post(
        "/api/v1/xander/actions", json={"kind": "idea", "title": "Silent disco headset"}
    ).json()["action"]
    cancelled = client.post(f"/api/v1/xander/actions/{action['id']}/cancel")
    assert cancelled.json()["action"]["state"] == "cancelled"
    assert client.get("/api/v1/ideas").json()["count"] == 0
    assert client.post(f"/api/v1/xander/actions/{action['id']}/confirm").status_code == 409


def test_xander_understands_everyday_words_without_a_model(client):
    reply = client.post(
        "/api/v1/xander/messages", json={"message": "Remind me to stretch in 2 hours"}
    )
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["action"]["kind"] == "reminder"
    assert body["action"]["state"] == "pending"
    assert body["messages"][-1]["role"] == "assistant"

    navigation = client.post("/api/v1/xander/messages", json={"message": "take me to storage"}).json()
    assert navigation["navigation"] == {"id": "storage", "label": "Storage"}

    note = client.post("/api/v1/xander/messages", json={"message": "note: buy new bearings"}).json()
    assert note["action"]["kind"] == "note"
    assert client.get("/api/v1/notebook/search?q=bearings").json()["count"] == 0

    diagnostics = client.post("/api/v1/xander/messages", json={"message": "What's wrong with it?"})
    assert diagnostics.status_code == 200
    assert diagnostics.json()["diagnostics"]["items"]


def test_xander_still_refuses_a_chat_it_cannot_answer(client):
    response = client.post("/api/v1/xander/messages", json={"message": "How is the server?"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "not_configured"


def test_diagnostics_are_plain_language_and_come_from_real_readings(client):
    body = client.get("/api/v1/xander/diagnostics").json()
    assert body["items"]
    assert body["summary"]
    assert body["checked_at"]
    assert all({"level", "title", "detail"} <= set(item) for item in body["items"])
    assert "backups" in body["sources"]
    # A fresh install has no backup, and says so rather than inventing one.
    assert any("backup" in item["title"].lower() for item in body["items"])


def test_capture_and_overview_agree_about_counts(client):
    _project(client)
    client.post("/api/v1/tasks", json={"title": "Order bearings", "area": "engineering"})
    client.post("/api/v1/ideas", json={"title": "Bearing storage", "area": "engineering"})
    overview = client.get("/api/v1/command/overview").json()
    assert overview["counts"]["projects"] == 1
    assert overview["counts"]["open_tasks"] == 1
    assert overview["counts"]["ideas"] == 1
    engineering = next(area for area in overview["areas"] if area["id"] == "engineering")
    assert engineering["open_tasks"] == 1
    assert engineering["projects"] == 1
