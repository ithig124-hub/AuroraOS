-- Aurora schema 005: the command centre.
--
-- What the machine is for: projects, their milestones and updates, tasks in
-- five areas, the Idea Vault, a personal timeline and reminders. Everything is
-- the owner's own text on this device. There is no seed row and no sample
-- project: an empty table is an empty list, and the interface says so.
--
-- Xander's actions live here too. A row in xander_actions is a *proposal* —
-- nothing has happened yet. Only /xander/actions/{id}/confirm executes it, and
-- the row keeps the summary, the state and the result so the log tells the
-- truth about what was done.

CREATE TABLE projects (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    area        TEXT NOT NULL,
    summary     TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'active'
                CHECK (status IN ('planning', 'active', 'paused', 'done', 'archived')),
    progress    INTEGER NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    start_date  TEXT,
    target_date TEXT,
    pinned      INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX idx_projects_area ON projects(area, status);
CREATE INDEX idx_projects_status ON projects(status);

CREATE TABLE project_milestones (
    id         TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title      TEXT NOT NULL,
    due_date   TEXT,
    done_at    TEXT,
    position   INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_milestones_project ON project_milestones(project_id, position);

CREATE TABLE project_updates (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    ts         TEXT NOT NULL,
    body       TEXT NOT NULL,
    actor      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_project_updates ON project_updates(project_id, ts DESC);

CREATE TABLE tasks (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    notes      TEXT NOT NULL DEFAULT '',
    area       TEXT NOT NULL,
    project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
    priority   TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('low', 'normal', 'high')),
    due_date   TEXT,
    done_at    TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_tasks_area ON tasks(area, done_at);
CREATE INDEX idx_tasks_project ON tasks(project_id);
CREATE INDEX idx_tasks_due ON tasks(done_at, due_date);

CREATE TABLE ideas (
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL DEFAULT '',
    area       TEXT NOT NULL,
    tags       TEXT NOT NULL DEFAULT '[]',
    status     TEXT NOT NULL DEFAULT 'seed'
               CHECK (status IN ('seed', 'growing', 'parked', 'shipped')),
    project_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_ideas_area ON ideas(area, status);

CREATE TABLE timeline_events (
    id         TEXT PRIMARY KEY,
    ts         TEXT NOT NULL,
    kind       TEXT NOT NULL,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL DEFAULT '',
    area       TEXT NOT NULL DEFAULT '',
    project_id TEXT,
    source     TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_timeline_ts ON timeline_events(ts DESC);

CREATE TABLE reminders (
    id          TEXT PRIMARY KEY,
    text        TEXT NOT NULL,
    due_at      TEXT NOT NULL,
    area        TEXT NOT NULL DEFAULT 'personal',
    done_at     TEXT,
    notified_at TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX idx_reminders_due ON reminders(done_at, due_at);

CREATE TABLE xander_actions (
    id         TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,
    summary    TEXT NOT NULL,
    payload    TEXT NOT NULL DEFAULT '{}',
    state      TEXT NOT NULL DEFAULT 'pending'
               CHECK (state IN ('pending', 'confirmed', 'cancelled', 'expired', 'failed')),
    result     TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    decided_at TEXT
);
CREATE INDEX idx_xander_actions_state ON xander_actions(state, expires_at);
