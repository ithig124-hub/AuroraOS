-- V2 personal modules: knowledge decisions, memory archive, workshop and hub.
-- Each module owns its tables; nothing here rewrites an existing one.

CREATE TABLE IF NOT EXISTS knowledge_decisions (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    context    TEXT NOT NULL DEFAULT '',
    options    TEXT NOT NULL DEFAULT '',
    choice     TEXT NOT NULL DEFAULT '',
    outcome    TEXT NOT NULL DEFAULT '',
    project_id TEXT,
    idea_id    TEXT,
    decided_on TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_knowledge_decided ON knowledge_decisions(decided_on DESC);

CREATE TABLE IF NOT EXISTS memory_items (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'photo'
               CHECK (kind IN ('photo', 'document', 'milestone', 'note')),
    path       TEXT NOT NULL DEFAULT '',
    caption    TEXT NOT NULL DEFAULT '',
    taken_on   TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_taken ON memory_items(taken_on DESC);

CREATE TABLE IF NOT EXISTS memory_albums (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workshop_components (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    part_no    TEXT NOT NULL DEFAULT '',
    quantity   INTEGER NOT NULL DEFAULT 0,
    location   TEXT NOT NULL DEFAULT '',
    supplier   TEXT NOT NULL DEFAULT '',
    notes      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_components_name ON workshop_components(name);

CREATE TABLE IF NOT EXISTS workshop_journal (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL DEFAULT '',
    entry_on   TEXT NOT NULL,
    project_id TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_journal_entry ON workshop_journal(entry_on DESC);

CREATE TABLE IF NOT EXISTS workshop_builds (
    id             TEXT PRIMARY KEY,
    title          TEXT NOT NULL,
    blueprint_path TEXT NOT NULL DEFAULT '',
    built_on       TEXT NOT NULL,
    project_id     TEXT,
    notes          TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_builds_built ON workshop_builds(built_on DESC);

CREATE TABLE IF NOT EXISTS hub_school (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    subject    TEXT NOT NULL DEFAULT '',
    kind       TEXT NOT NULL DEFAULT 'assignment'
               CHECK (kind IN ('assignment', 'exam', 'study')),
    due_on     TEXT NOT NULL DEFAULT '',
    status     TEXT NOT NULL DEFAULT 'planned'
               CHECK (status IN ('planned', 'doing', 'done')),
    notes      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_school_due ON hub_school(status, due_on);

CREATE TABLE IF NOT EXISTS hub_sport (
    id         TEXT PRIMARY KEY,
    activity   TEXT NOT NULL,
    minutes    INTEGER NOT NULL DEFAULT 0,
    played_on  TEXT NOT NULL,
    intensity  TEXT NOT NULL DEFAULT 'moderate'
               CHECK (intensity IN ('light', 'moderate', 'hard')),
    notes      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sport_played ON hub_sport(played_on DESC);

CREATE TABLE IF NOT EXISTS hub_music (
    id           TEXT PRIMARY KEY,
    piece        TEXT NOT NULL,
    minutes      INTEGER NOT NULL DEFAULT 0,
    practised_on TEXT NOT NULL,
    tempo        INTEGER NOT NULL DEFAULT 0,
    notes        TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_music_practised ON hub_music(practised_on DESC);

CREATE TABLE IF NOT EXISTS hub_reading (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    author     TEXT NOT NULL DEFAULT '',
    status     TEXT NOT NULL DEFAULT 'reading'
               CHECK (status IN ('want', 'reading', 'finished')),
    progress   INTEGER NOT NULL DEFAULT 0,
    notes      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reading_status ON hub_reading(status);
