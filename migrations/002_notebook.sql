-- Aurora schema 002: Notebook.
--
-- Pages are stored as markdown text with a title and an optional parent, which
-- is what makes the page tree. Content lives in the database so it is indexed,
-- searchable and covered by Aurora's backups; export writes a page out as a
-- .md file in the library and records where it went in `source`.
--
-- deleted_at is a soft delete (the Notebook has a trash). Purging a page
-- deletes its whole subtree, which is why parent_id cascades.

CREATE TABLE notebook_pages (
    id         TEXT PRIMARY KEY,
    parent_id  TEXT REFERENCES notebook_pages(id) ON DELETE CASCADE,
    title      TEXT NOT NULL DEFAULT '',
    body       TEXT NOT NULL DEFAULT '',
    icon       TEXT NOT NULL DEFAULT '',
    pinned     INTEGER NOT NULL DEFAULT 0,
    position   INTEGER NOT NULL DEFAULT 0,
    rev        INTEGER NOT NULL DEFAULT 1,
    source     TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL DEFAULT '',
    deleted_at TEXT
);
CREATE INDEX idx_notebook_parent ON notebook_pages(parent_id, position);
CREATE INDEX idx_notebook_updated ON notebook_pages(updated_at DESC);
CREATE INDEX idx_notebook_deleted ON notebook_pages(deleted_at);

CREATE TABLE notebook_tags (
    page_id TEXT NOT NULL REFERENCES notebook_pages(id) ON DELETE CASCADE,
    tag     TEXT NOT NULL,
    PRIMARY KEY (page_id, tag)
);
CREATE INDEX idx_notebook_tag ON notebook_tags(tag);
