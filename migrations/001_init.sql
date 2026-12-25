-- Aurora schema 001: identity, sessions, audit, settings, storage policy.
-- Every timestamp is ISO-8601 UTC text so the database stays portable.

CREATE TABLE users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    display_name  TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'admin' CHECK (role IN ('admin', 'viewer')),
    disabled      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE sessions (
    id           TEXT PRIMARY KEY,
    user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash   TEXT NOT NULL UNIQUE,
    csrf_token   TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    ip           TEXT NOT NULL DEFAULT '',
    user_agent   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_sessions_user ON sessions(user_id);

CREATE TABLE settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL DEFAULT ''
);

CREATE TABLE audit_log (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT NOT NULL,
    actor   TEXT NOT NULL,
    action  TEXT NOT NULL,
    target  TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL CHECK (outcome IN ('ok', 'denied', 'error')),
    detail  TEXT NOT NULL DEFAULT '',
    ip      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_audit_ts ON audit_log(ts DESC);

-- Approval is keyed by a *stable* identity (filesystem UUID / PARTUUID / serial
-- based key), never by a kernel device path such as /dev/sda1.
CREATE TABLE volumes (
    stable_id   TEXT PRIMARY KEY,
    label       TEXT NOT NULL DEFAULT '',
    role        TEXT NOT NULL DEFAULT 'general',
    approved    INTEGER NOT NULL DEFAULT 0,
    auto_mount  INTEGER NOT NULL DEFAULT 0,
    read_only   INTEGER NOT NULL DEFAULT 1,
    notes       TEXT NOT NULL DEFAULT '',
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL,
    last_mount  TEXT
);

CREATE TABLE jobs (
    id               TEXT PRIMARY KEY,
    kind             TEXT NOT NULL,
    title            TEXT NOT NULL,
    state            TEXT NOT NULL CHECK (state IN ('queued','running','succeeded','failed','cancelled','interrupted')),
    progress         REAL NOT NULL DEFAULT 0,
    message          TEXT NOT NULL DEFAULT '',
    payload          TEXT NOT NULL DEFAULT '{}',
    result           TEXT NOT NULL DEFAULT '{}',
    error            TEXT NOT NULL DEFAULT '',
    actor            TEXT NOT NULL DEFAULT '',
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    started_at       TEXT,
    finished_at      TEXT
);
CREATE INDEX idx_jobs_created ON jobs(created_at DESC);
CREATE INDEX idx_jobs_state ON jobs(state);

CREATE TABLE metrics_samples (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT NOT NULL,
    cpu_pct    REAL,
    mem_used   INTEGER,
    mem_total  INTEGER,
    swap_used  INTEGER,
    net_rx     REAL,
    net_tx     REAL,
    load1      REAL,
    temp_c     REAL,
    disk_used  INTEGER,
    disk_total INTEGER
);
CREATE INDEX idx_metrics_ts ON metrics_samples(ts);

CREATE TABLE notifications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT NOT NULL,
    level      TEXT NOT NULL CHECK (level IN ('info','success','warning','critical')),
    title      TEXT NOT NULL,
    body       TEXT NOT NULL DEFAULT '',
    source     TEXT NOT NULL DEFAULT 'system',
    dedupe_key TEXT NOT NULL DEFAULT '',
    read_at    TEXT
);
CREATE INDEX idx_notifications_ts ON notifications(ts DESC);

CREATE TABLE backups (
    id             TEXT PRIMARY KEY,
    job_id         TEXT NOT NULL,
    label          TEXT NOT NULL,
    roots          TEXT NOT NULL DEFAULT '[]',
    destination    TEXT NOT NULL,
    archive_path   TEXT NOT NULL,
    archive_sha256 TEXT NOT NULL DEFAULT '',
    size_bytes     INTEGER NOT NULL DEFAULT 0,
    file_count     INTEGER NOT NULL DEFAULT 0,
    state          TEXT NOT NULL CHECK (state IN ('creating','ready','failed','verified','deleted')),
    created_at     TEXT NOT NULL,
    verified_at    TEXT,
    error          TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_backups_created ON backups(created_at DESC);

CREATE TABLE automation_rules (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    kind          TEXT NOT NULL,
    interval_min  INTEGER NOT NULL DEFAULT 60,
    enabled       INTEGER NOT NULL DEFAULT 1,
    config        TEXT NOT NULL DEFAULT '{}',
    last_run_at   TEXT,
    last_outcome  TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL
);

CREATE TABLE login_attempts (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       TEXT NOT NULL,
    ip       TEXT NOT NULL,
    username TEXT NOT NULL DEFAULT '',
    ok       INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_attempts_ip ON login_attempts(ip, ts);
