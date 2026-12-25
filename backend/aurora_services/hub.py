"""Personal Hub: school work, sport, music practice and reading.

Every tracker writes real dated rows. Achievements are derived from those rows
and nothing else, so a new install has no badges: a streak that did not happen
is not awarded.
"""

from __future__ import annotations

from aurora_api import db
from aurora_api.config import Settings

from . import records

SCHOOL_KINDS = ("assignment", "exam", "study")
SCHOOL_STATUS = ("planned", "doing", "done")
INTENSITY = ("light", "moderate", "hard")
READING_STATUS = ("want", "reading", "finished")

SCHOOL = records.Spec(
    key="hub.school",
    table="hub_school",
    label="School item",
    order="CASE status WHEN 'done' THEN 1 ELSE 0 END, due_on ASC, created_at DESC",
    fields=(
        records.Field("title", "What", required=True, max_length=160),
        records.Field("subject", "Subject", max_length=80),
        records.Field("kind", "Kind", kind="choice", choices=SCHOOL_KINDS, default="assignment"),
        records.Field("due_on", "Due", kind="date"),
        records.Field("status", "Status", kind="choice", choices=SCHOOL_STATUS, default="planned"),
        records.Field("notes", "Notes", max_length=2000),
    ),
)

SPORT = records.Spec(
    key="hub.sport",
    table="hub_sport",
    label="Sports session",
    order="played_on DESC, created_at DESC",
    fields=(
        records.Field("activity", "Activity", required=True, max_length=80),
        records.Field("minutes", "Minutes", kind="int", minimum=0, maximum=600, default=0),
        records.Field("played_on", "Played on", kind="date", required=True, default=records.today),
        records.Field("intensity", "Intensity", kind="choice", choices=INTENSITY, default="moderate"),
        records.Field("notes", "Notes", max_length=1000),
    ),
)

MUSIC = records.Spec(
    key="hub.music",
    table="hub_music",
    label="Practice session",
    order="practised_on DESC, created_at DESC",
    fields=(
        records.Field("piece", "Piece", required=True, max_length=120),
        records.Field("minutes", "Minutes", kind="int", minimum=0, maximum=600, default=0),
        records.Field("practised_on", "Practised on", kind="date", required=True, default=records.today),
        records.Field("tempo", "Tempo (BPM)", kind="int", minimum=0, maximum=400, default=0),
        records.Field("notes", "Notes", max_length=1000),
    ),
)

READING = records.Spec(
    key="hub.reading",
    table="hub_reading",
    label="Book",
    order="CASE status WHEN 'reading' THEN 0 WHEN 'want' THEN 1 ELSE 2 END, created_at DESC",
    fields=(
        records.Field("title", "Title", required=True, max_length=160),
        records.Field("author", "Author", max_length=120),
        records.Field("status", "Status", kind="choice", choices=READING_STATUS, default="reading"),
        records.Field("progress", "Progress %", kind="int", minimum=0, maximum=100, default=0),
        records.Field("notes", "Notes", max_length=2000),
    ),
)


def achievements(settings: Settings) -> list[dict]:
    """Badges that trace to stored rows, or none at all."""
    with db.session(settings) as conn:
        sport = conn.execute(
            "SELECT COUNT(*) AS sessions, COALESCE(SUM(minutes), 0) AS minutes FROM hub_sport"
        ).fetchone()
        music = conn.execute(
            "SELECT COUNT(*) AS sessions, COALESCE(SUM(minutes), 0) AS minutes FROM hub_music"
        ).fetchone()
        books = conn.execute(
            "SELECT COUNT(*) AS n FROM hub_reading WHERE status = 'finished'"
        ).fetchone()
        school = conn.execute(
            "SELECT COUNT(*) AS n FROM hub_school WHERE status = 'done'"
        ).fetchone()

    earned: list[dict] = []
    if sport["sessions"]:
        earned.append(
            {
                "id": "sport-first",
                "label": "First session logged",
                "detail": f"{sport['sessions']} sessions · {sport['minutes']} minutes",
                "value": sport["sessions"],
            }
        )
    if music["sessions"]:
        earned.append(
            {
                "id": "music-first",
                "label": "First practice logged",
                "detail": f"{music['sessions']} sessions · {music['minutes']} minutes",
                "value": music["sessions"],
            }
        )
    if books["n"]:
        earned.append(
            {
                "id": "reading-first",
                "label": "First book finished",
                "detail": f"{books['n']} finished",
                "value": books["n"],
            }
        )
    if school["n"]:
        earned.append(
            {
                "id": "school-first",
                "label": "First school item done",
                "detail": f"{school['n']} completed",
                "value": school["n"],
            }
        )
    return earned


def overview(settings, *, limit: int = 200) -> dict:
    school = records.list_records(settings, SCHOOL, limit=limit)
    sport = records.list_records(settings, SPORT, limit=limit)
    music = records.list_records(settings, MUSIC, limit=limit)
    reading = records.list_records(settings, READING, limit=limit)

    sport_minutes = sum(int(row["minutes"]) for row in sport["items"])
    practice_minutes = sum(int(row["minutes"]) for row in music["items"])

    return {
        "school": school["items"],
        "sport": sport["items"],
        "music": music["items"],
        "reading": reading["items"],
        "totals": {
            "sport_minutes": sport_minutes,
            "practice_minutes": practice_minutes,
            "books_finished": sum(1 for row in reading["items"] if row["status"] == "finished"),
            "school_open": sum(1 for row in school["items"] if row["status"] != "done"),
        },
        "achievements": achievements(settings),
        "choices": {
            "school_kinds": list(SCHOOL_KINDS),
            "school_status": list(SCHOOL_STATUS),
            "intensity": list(INTENSITY),
            "reading_status": list(READING_STATUS),
        },
        "note": (
            "Achievements are counted from these tables. On a new install there "
            "are none, because there is nothing to count yet."
        ),
    }
