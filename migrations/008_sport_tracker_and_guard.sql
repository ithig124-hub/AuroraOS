-- Sports tracker (Personal Hub, phase 6) and the memory guard action log.
-- Additive only: no existing table is rewritten and no column is dropped.

CREATE TABLE IF NOT EXISTS hub_sport_sessions (
    id                TEXT PRIMARY KEY,
    activity          TEXT NOT NULL
                      CHECK (activity IN ('run', 'walk', 'cycle', 'gym')),
    date              TEXT NOT NULL,              -- local calendar date, YYYY-MM-DD
    started_at        TEXT NOT NULL,              -- local time, YYYY-MM-DDTHH:MM:SS
    distance_m        REAL NOT NULL DEFAULT 0,
    duration_s        INTEGER NOT NULL DEFAULT 0,
    moving_s          INTEGER NOT NULL DEFAULT 0,
    elevation_gain_m  REAL NOT NULL DEFAULT 0,
    calories          REAL NOT NULL DEFAULT 0,
    notes             TEXT NOT NULL DEFAULT '',
    source            TEXT NOT NULL DEFAULT 'manual'
                      CHECK (source IN ('gps', 'manual', 'gpx')),
    route             TEXT NOT NULL DEFAULT '[]', -- JSON points: lat, lng, t (epoch ms), acc, alt
    created_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sport_sessions_date ON hub_sport_sessions(date DESC, started_at DESC);

CREATE TABLE IF NOT EXISTS memory_guard_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    level       TEXT NOT NULL,
    action      TEXT NOT NULL,
    mem_pct     REAL,
    avail_mb    REAL,
    detail      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_memory_guard_ts ON memory_guard_log(ts DESC);
