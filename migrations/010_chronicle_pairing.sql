-- Chronicle same-Wi-Fi pairing requests.
-- Aurora offers a short-lived request; the phone accepts it with the token,
-- so no code has to be typed. Additive only.

CREATE TABLE IF NOT EXISTS chronicle_pair_requests (
    id            TEXT PRIMARY KEY,
    token         TEXT NOT NULL UNIQUE,
    state         TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'accepted', 'declined', 'expired')),
    created_at    TEXT NOT NULL,
    expires_at    REAL NOT NULL,
    responded_at  TEXT,
    device_id     TEXT,
    device_label  TEXT NOT NULL DEFAULT '',
    source        TEXT NOT NULL DEFAULT 'auto'
);
CREATE INDEX IF NOT EXISTS idx_chronicle_pair_requests_state ON chronicle_pair_requests(state, expires_at);
