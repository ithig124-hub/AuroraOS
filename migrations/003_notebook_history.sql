-- Aurora schema 003: Notebook page history.
--
-- A save that changes a page's text keeps the version it replaced, so a page
-- can be read in an older state or rolled back. Nothing is versioned that the
-- user cannot see: a revision row is a plain snapshot of the markdown, taken
-- from the database, and restoring one is an ordinary save (the current text
-- becomes a revision too, so an accidental restore is itself undoable).
--
-- History is bounded: the service keeps the newest revisions per page and
-- drops the rest, because the whole point of a home server is that its SQLite
-- file stays small enough to back up. Purging a page removes its history with
-- it, which is why page_id cascades.

CREATE TABLE notebook_revisions (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id  TEXT NOT NULL REFERENCES notebook_pages(id) ON DELETE CASCADE,
    rev      INTEGER NOT NULL,
    title    TEXT NOT NULL DEFAULT '',
    body     TEXT NOT NULL DEFAULT '',
    tags     TEXT NOT NULL DEFAULT '',
    saved_at TEXT NOT NULL,
    saved_by TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_notebook_revision_page ON notebook_revisions(page_id, rev DESC);
