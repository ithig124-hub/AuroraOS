"""Focus Mode: sessions are recorded honestly and grouped by the local day."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from aurora_api import db
from aurora_services import focus


@pytest.fixture()
def settings(client):
    """The same data directory the running app is using."""
    return client.app.state.settings


def _insert(settings, *, kind: str, minutes: int, ended: datetime, completed: bool = True, planned: int | None = None):
    stamp = ended.astimezone(focus.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.session(settings) as conn:
        conn.execute(
            "INSERT INTO focus_sessions(id, kind, planned_min, minutes, started_at, ended_at, "
            "completed, task, actor) VALUES (?,?,?,?,?,?,?,?,?)",
            (f"row{ended.timestamp()}", kind, planned if planned is not None else minutes,
             minutes, stamp, stamp, 1 if completed else 0, "", "tester"),
        )


def test_a_recorded_session_shows_up_in_today(admin, settings):
    result = admin.post(
        "/api/v1/focus/sessions",
        json={"kind": "focus", "minutes": 25, "planned_min": 25, "completed": True, "task": "Write the report"},
    )
    assert result.status_code == 200, result.text
    session = result.json()["session"]
    assert session["minutes"] == 25 and session["completed"] is True
    assert session["task"] == "Write the report"

    overview = admin.get("/api/v1/focus").json()
    assert overview["today"]["focus_minutes"] == 25
    assert overview["today"]["completed"] == 1
    assert overview["sessions"][0]["id"] == session["id"]
    assert overview["kinds"] == ["focus", "long-break", "short-break"]


def test_a_stopped_session_is_recorded_as_shorter_than_planned(admin):
    result = admin.post(
        "/api/v1/focus/sessions",
        json={"kind": "focus", "minutes": 12, "planned_min": 25, "completed": False},
    )
    session = result.json()["session"]
    assert session["minutes"] == 12 and session["planned_min"] == 25
    assert session["completed"] is False

    # An unfinished session is not counted as a completed focus minute.
    overview = admin.get("/api/v1/focus").json()
    assert overview["today"]["focus_minutes"] == 12
    assert overview["today"]["completed"] == 0
    assert overview["streak_days"] == 0


def test_the_plan_and_the_actual_minutes_are_stored_separately(admin):
    session = admin.post(
        "/api/v1/focus/sessions",
        json={"kind": "focus", "minutes": 30, "planned_min": 25, "completed": True},
    ).json()["session"]
    assert (session["planned_min"], session["minutes"]) == (25, 30)


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "nap", "minutes": 10},
        {"kind": "focus", "minutes": 5000},
        {"kind": "focus", "minutes": -1},
        {"kind": "focus", "minutes": 10, "started_at": "yesterday"},
    ],
)
def test_malformed_sessions_are_refused(admin, payload):
    response = admin.post("/api/v1/focus/sessions", json=payload)
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] in {"invalid_kind", "invalid_minutes", "invalid_start"}


def test_breaks_are_counted_apart_from_focus(admin):
    admin.post("/api/v1/focus/sessions", json={"kind": "focus", "minutes": 25, "completed": True})
    admin.post("/api/v1/focus/sessions", json={"kind": "short-break", "minutes": 5, "completed": True})
    today = admin.get("/api/v1/focus").json()["today"]
    assert today["focus_minutes"] == 25
    assert today["breaks_minutes"] == 5
    assert today["sessions"] == 1


def test_history_is_grouped_by_the_local_calendar_day(admin, settings):
    zone = focus._zone()
    today = datetime.now(zone).replace(hour=12, minute=0, second=0, microsecond=0)
    yesterday = today - timedelta(days=1)
    _insert(settings, kind="focus", minutes=50, ended=yesterday)
    _insert(settings, kind="focus", minutes=25, ended=today)

    overview = admin.get("/api/v1/focus?days=7").json()
    by_day = {row["day"]: row for row in overview["history"]}
    assert by_day[today.strftime("%Y-%m-%d")]["focus_minutes"] == 25
    assert by_day[yesterday.strftime("%Y-%m-%d")]["focus_minutes"] == 50
    assert overview["streak_days"] == 2
    assert overview["totals"]["focus_minutes"] == 75


def test_a_streak_ends_at_the_first_gap(admin, settings):
    zone = focus._zone()
    today = datetime.now(zone).replace(hour=9, minute=0, second=0, microsecond=0)
    _insert(settings, kind="focus", minutes=25, ended=today)
    _insert(settings, kind="focus", minutes=25, ended=today - timedelta(days=1))
    _insert(settings, kind="focus", minutes=25, ended=today - timedelta(days=3))

    assert admin.get("/api/v1/focus").json()["streak_days"] == 2


def test_one_session_can_be_removed_without_clearing_history(admin):
    first = admin.post("/api/v1/focus/sessions", json={"kind": "focus", "minutes": 25}).json()["session"]
    second = admin.post("/api/v1/focus/sessions", json={"kind": "focus", "minutes": 25}).json()["session"]

    removed = admin.delete(f"/api/v1/focus/sessions/{first['id']}")
    assert removed.status_code == 200, removed.text
    remaining = {item["id"] for item in admin.get("/api/v1/focus").json()["sessions"]}
    assert remaining == {second["id"]}

    # Malformed and already-removed identifiers are refused, not silently ignored.
    assert admin.delete("/api/v1/focus/sessions/not-an-id").status_code == 400
    assert admin.delete(f"/api/v1/focus/sessions/{first['id']}").status_code == 404


def test_clearing_removes_the_history(admin):
    admin.post("/api/v1/focus/sessions", json={"kind": "focus", "minutes": 25, "completed": True})
    cleared = admin.post("/api/v1/focus/clear").json()
    assert cleared["ok"] is True and cleared["removed"] >= 1
    overview = admin.get("/api/v1/focus").json()
    assert overview["sessions"] == [] and overview["today"]["focus_minutes"] == 0


def test_the_window_is_bounded(client):
    assert client.get("/api/v1/focus?days=0").status_code == 422
    assert client.get("/api/v1/focus?days=999").status_code == 422


def test_presets_are_validated_like_every_other_setting(admin):
    ok = admin.patch(
        "/api/v1/settings",
        json={"values": {"focus.focus_min": 50, "focus.ambient": "rain"}},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["values"]["focus.focus_min"] == 50
    assert ok.json()["values"]["focus.ambient"] == "rain"

    bad = admin.patch("/api/v1/settings", json={"values": {"focus.ambient": "thunder"}})
    assert bad.status_code == 400
    too_long = admin.patch("/api/v1/settings", json={"values": {"focus.focus_min": 500}})
    assert too_long.status_code == 400
