-- Chronicle incoming pairing requests (ODYSSEY 1.0.9).
-- The phone asks Aurora to pair; the Aurora page shows the request with an
-- Accept button. Additive only: existing rows keep working.

ALTER TABLE chronicle_pair_requests ADD COLUMN requester_ip TEXT NOT NULL DEFAULT '';
ALTER TABLE chronicle_pair_requests ADD COLUMN approved_at TEXT;
ALTER TABLE chronicle_pair_requests ADD COLUMN approved_by TEXT NOT NULL DEFAULT '';
ALTER TABLE chronicle_pair_requests ADD COLUMN platform TEXT NOT NULL DEFAULT '';
ALTER TABLE chronicle_pair_requests ADD COLUMN app_version TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_chronicle_pair_requests_created ON chronicle_pair_requests(created_at DESC);
