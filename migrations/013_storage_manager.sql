-- Storage Manager (ODYSSEY 1.0.10): event log, stable mount path per drive
-- identity, and an explicit per-drive auto-mount choice. Additive only.

CREATE TABLE IF NOT EXISTS storage_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  stable_id TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL,
  severity TEXT NOT NULL DEFAULT 'info',
  message TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_storage_events_ts ON storage_events(ts DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_storage_events_drive ON storage_events(stable_id, ts DESC);

ALTER TABLE volumes ADD COLUMN mount_path TEXT NOT NULL DEFAULT '';
ALTER TABLE volumes ADD COLUMN auto_mount_choice INTEGER;
