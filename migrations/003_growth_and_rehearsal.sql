-- Aurora schema 003: storage growth history and backup rehearsal records.

-- One row per location per day. Four integers a day is all the space this
-- needs, and it answers the question a single percentage cannot: when will
-- this be full?
CREATE TABLE storage_snapshots (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    day     TEXT NOT NULL,
    root_id TEXT NOT NULL,
    name    TEXT NOT NULL DEFAULT '',
    total   INTEGER,
    used    INTEGER,
    free    INTEGER,
    ts      TEXT NOT NULL,
    UNIQUE (day, root_id)
);
CREATE INDEX idx_storage_day ON storage_snapshots(day DESC);

-- Verification proves the bytes match the checksum written at creation time.
-- A rehearsal is the stronger claim: the archive was actually extracted.
ALTER TABLE backups ADD COLUMN rehearsed_at TEXT;
ALTER TABLE backups ADD COLUMN rehearsal_state TEXT NOT NULL DEFAULT '';
ALTER TABLE backups ADD COLUMN rehearsal_detail TEXT NOT NULL DEFAULT '';
