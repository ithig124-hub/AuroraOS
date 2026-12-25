-- Chronicle uploads are stored on a connected drive chosen by the phone (or
-- the preferred drive named in Settings). Additive only: existing rows keep
-- their old location in the Aurora data folder and remain readable.

ALTER TABLE chronicle_items ADD COLUMN drive_id TEXT NOT NULL DEFAULT '';
ALTER TABLE chronicle_items ADD COLUMN drive_label TEXT NOT NULL DEFAULT '';
ALTER TABLE chronicle_items ADD COLUMN drive_path TEXT NOT NULL DEFAULT '';

ALTER TABLE chronicle_uploads ADD COLUMN drive_id TEXT NOT NULL DEFAULT '';
ALTER TABLE chronicle_uploads ADD COLUMN drive_label TEXT NOT NULL DEFAULT '';
ALTER TABLE chronicle_uploads ADD COLUMN drive_path TEXT NOT NULL DEFAULT '';
