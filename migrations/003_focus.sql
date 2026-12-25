-- Aurora schema 003: Focus Mode.
--
-- A row is one finished stretch of time: a focus session or a break. Planned
-- minutes are kept next to the minutes actually recorded, because a session
-- stopped early is still worth knowing about ("12 of 25") and a session that
-- ran to the end is the only kind that counts towards the streak.
--
-- Times are UTC like the rest of Aurora; the service groups them into local
-- calendar days so the history matches the clock on the wall.

CREATE TABLE focus_sessions (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL DEFAULT 'focus',   -- focus | short-break | long-break
    planned_min INTEGER NOT NULL DEFAULT 0,
    minutes     INTEGER NOT NULL DEFAULT 0,
    started_at  TEXT NOT NULL,
    ended_at    TEXT NOT NULL,
    completed   INTEGER NOT NULL DEFAULT 0,
    task        TEXT NOT NULL DEFAULT '',
    actor       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_focus_ended ON focus_sessions(ended_at DESC);
CREATE INDEX idx_focus_kind ON focus_sessions(kind, ended_at DESC);
