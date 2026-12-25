"""Memory Archive: the photos and documents worth keeping, and albums.

Items point at files the owner already has in a Vault location. Aurora stores
the reference and the caption, never a copy of the bytes, so the archive cannot
duplicate a drive's worth of photos into SQLite.
"""

from __future__ import annotations

from . import records

ITEM_KINDS = ("photo", "document", "milestone", "note")


def _check_album(settings, values: dict) -> None:
    """An item may join an album that exists, and no other."""
    album_id = str(values.get("album_id") or "")
    if not album_id:
        return
    if records.count(settings, "memory_albums", "id = ?", (album_id,)) == 0:
        raise records.RecordError(
            "invalid_value",
            "That album is not here, so the item was not linked to it.",
        )


ITEMS = records.Spec(
    key="memory.item",
    table="memory_items",
    label="Memory",
    order="CASE WHEN taken_on = '' THEN created_at ELSE taken_on END DESC, created_at DESC",
    fields=(
        records.Field("title", "Title", required=True, max_length=160),
        records.Field("kind", "Kind", kind="choice", choices=ITEM_KINDS, default="photo"),
        records.Field("album_id", "Album", max_length=32),
        records.Field("path", "File or Vault path", max_length=500),
        records.Field("caption", "Caption", max_length=2000),
        records.Field("taken_on", "Taken on", kind="date"),
    ),
    validate=_check_album,
)

ALBUMS = records.Spec(
    key="memory.album",
    table="memory_albums",
    label="Album",
    fields=(
        records.Field("name", "Album name", required=True, max_length=120),
        records.Field("note", "Note", max_length=1000),
    ),
)


def overview(settings, *, limit: int = 200) -> dict:
    items = records.list_records(settings, ITEMS, limit=limit)
    albums = records.list_records(settings, ALBUMS, limit=100)
    album_rows = albums["items"]
    for album in album_rows:
        album["count"] = records.count(
            settings, "memory_items", "album_id = ?", (album["id"],)
        )
    unfiled = records.count(settings, "memory_items", "album_id = ''")
    return {
        "items": items["items"],
        "count": items["count"],
        "albums": album_rows,
        "unfiled": unfiled,
        "kinds": list(ITEM_KINDS),
        "note": (
            "Items reference files that stay where they are; the archive stores "
            "the path and the caption, so nothing is copied into the database."
        ),
    }
