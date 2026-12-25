-- Album membership for the Memory Archive, and the registry of home services.
-- Additive only: no existing table is rewritten and no column is dropped.

ALTER TABLE memory_items ADD COLUMN album_id TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS home_services (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    host       TEXT NOT NULL,
    port       INTEGER NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_home_services_name ON home_services(name);
