-- Chronicle v1 (Android companion): items, upload sessions, devices, albums.
-- Additive only: no existing table is rewritten and no column is dropped.

CREATE TABLE IF NOT EXISTS chronicle_items (
    id          TEXT PRIMARY KEY,
    parent_id   TEXT,
    name        TEXT NOT NULL,
    mime_type   TEXT NOT NULL DEFAULT 'application/octet-stream',
    type        TEXT NOT NULL DEFAULT 'file' CHECK (type IN ('file', 'folder')),
    size_bytes  INTEGER NOT NULL DEFAULT 0,
    timestamp   INTEGER NOT NULL,
    hash        TEXT,
    verified    INTEGER NOT NULL DEFAULT 0,
    revision    INTEGER NOT NULL DEFAULT 1,
    trashed_at  INTEGER,
    tags        TEXT NOT NULL DEFAULT '[]',
    actor       TEXT NOT NULL DEFAULT 'local',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chronicle_items_parent ON chronicle_items(parent_id, trashed_at);
CREATE INDEX IF NOT EXISTS idx_chronicle_items_trash ON chronicle_items(trashed_at);
CREATE INDEX IF NOT EXISTS idx_chronicle_items_time ON chronicle_items(timestamp DESC);

CREATE TABLE IF NOT EXISTS chronicle_uploads (
    id                  TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    parent_id           TEXT,
    size_bytes          INTEGER NOT NULL,
    mime_type           TEXT NOT NULL DEFAULT 'application/octet-stream',
    sha256              TEXT NOT NULL,
    idempotency_key     TEXT NOT NULL UNIQUE,
    acknowledged_offset INTEGER NOT NULL DEFAULT 0,
    state               TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'committed', 'failed')),
    item_id             TEXT,
    actor               TEXT NOT NULL DEFAULT 'local',
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    expires_at          INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chronicle_uploads_state ON chronicle_uploads(state);

CREATE TABLE IF NOT EXISTS chronicle_devices (
    id           TEXT PRIMARY KEY,
    label        TEXT NOT NULL DEFAULT '',
    platform     TEXT NOT NULL DEFAULT '',
    app_version  TEXT NOT NULL DEFAULT '',
    token        TEXT NOT NULL UNIQUE,
    created_at   TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    last_ip      TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS chronicle_albums (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    position    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chronicle_album_items (
    album_id    TEXT NOT NULL REFERENCES chronicle_albums(id) ON DELETE CASCADE,
    item_id     TEXT NOT NULL REFERENCES chronicle_items(id) ON DELETE CASCADE,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    added_at    TEXT NOT NULL,
    PRIMARY KEY (album_id, item_id)
);
CREATE INDEX IF NOT EXISTS idx_chronicle_album_items_item ON chronicle_album_items(item_id);
