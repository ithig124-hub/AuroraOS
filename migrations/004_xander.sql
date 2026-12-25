-- Aurora schema 004: Xander, the assistant's conversation.
--
-- One conversation, kept on this device so a refresh (or a reboot) does not
-- lose the thread. Only role and text are stored: no model, no token counts,
-- no API key, and nothing that could be mistaken for a credential. The service
-- trims old rows, so this table cannot grow without bound.

CREATE TABLE xander_messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    role       TEXT NOT NULL,                 -- user | assistant
    content    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_xander_created ON xander_messages(created_at DESC);
