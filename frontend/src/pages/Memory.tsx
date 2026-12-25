import { useState } from "react";
import { Callout } from "../components/ui";
import { PageFrame, RecordsTabs, type RecordSpec, type StoredRecord } from "../components/records";
import { useApi } from "../lib/hooks";

type MemoryAlbum = { id: string; name: string; note: string; count: number };
type MemoryItem = {
  id: string;
  title: string;
  kind: string;
  album_id: string;
  path: string;
  taken_on: string;
};
type MemoryOverview = {
  items: MemoryItem[];
  count: number;
  albums: MemoryAlbum[];
  unfiled: number;
  note: string;
};

const ITEMS: RecordSpec = {
  key: "items",
  label: "Memory",
  path: "/memory/items",
  primary: "title",
  detail: "path",
  date: "taken_on",
  fields: [
    { name: "title", label: "Title", required: true, max_length: 160, placeholder: "What this is" },
    { name: "kind", label: "Kind", kind: "choice", choices: ["photo", "document", "milestone", "note"] },
    {
      name: "album_id",
      label: "Album",
      choicesFrom: { path: "/memory/albums", valueKey: "id", labelKey: "name" },
      placeholder: "Unfiled",
    },
    { name: "path", label: "Vault path", max_length: 500, placeholder: "library/photos/2026-06-14.jpg" },
    { name: "caption", label: "Caption", max_length: 2000 },
    { name: "taken_on", label: "Taken on", kind: "date" },
  ],
  emptyHint: "Point at a file you already keep in a Vault location. Aurora stores the path and the caption, not a second copy.",
};

const ALBUMS: RecordSpec = {
  key: "albums",
  label: "Album",
  path: "/memory/albums",
  primary: "name",
  detail: "note",
  fields: [
    { name: "name", label: "Album", required: true, max_length: 120, placeholder: "Summer 2026" },
    { name: "note", label: "Note", max_length: 1000 },
  ],
  emptyHint: "An album is a label for the archive, not a folder: files never move when you name one.",
};

export function Memory() {
  const overview = useApi<MemoryOverview>("/memory");
  const [album, setAlbum] = useState("all");

  const albums = overview.data?.albums ?? [];
  const unfiled = overview.data?.unfiled ?? 0;
  const filter: RecordSpec["filter"] =
    album === "all"
      ? undefined
      : album === "unfiled"
        ? (record: StoredRecord) => !record.album_id
        : (record: StoredRecord) => record.album_id === album;

  return (
    <PageFrame
      eyebrow="Memory Archive"
      title="Kept things"
      lede="The photos, documents and milestones worth finding again — referenced where they already live, captioned here. Nothing is copied into Aurora's database."
      badge={overview.data ? `${overview.data.count} items` : "reading…"}
    >
      {overview.error ? (
        <Callout tone="danger" title="The archive is not reachable">
          {overview.error.message}
        </Callout>
      ) : null}

      <div className="cmd-stats">
        <div className="glass stat-tile">
          <span className="stat-value">{overview.data?.count ?? "—"}</span>
          <span className="stat-label">Items</span>
        </div>
        <div className="glass stat-tile">
          <span className="stat-value">{overview.data?.albums.length ?? "—"}</span>
          <span className="stat-label">Albums</span>
        </div>
        <div className="glass stat-tile">
          <span className="stat-value">{overview.data?.unfiled ?? "—"}</span>
          <span className="stat-label">Unfiled</span>
        </div>
      </div>

      {albums.length || unfiled ? (
        <div className="chip-row" role="group" aria-label="Filter by album">
          <button
            className={`chip ${album === "all" ? "active" : ""}`}
            onClick={() => setAlbum("all")}
            aria-pressed={album === "all"}
          >
            All {overview.data ? `(${overview.data.count})` : ""}
          </button>
          {albums.map((entry) => (
            <button
              key={entry.id}
              className={`chip ${album === entry.id ? "active" : ""}`}
              onClick={() => setAlbum(entry.id)}
              aria-pressed={album === entry.id}
            >
              {entry.name} ({entry.count})
            </button>
          ))}
          <button
            className={`chip ${album === "unfiled" ? "active" : ""}`}
            onClick={() => setAlbum("unfiled")}
            aria-pressed={album === "unfiled"}
          >
            Unfiled ({unfiled})
          </button>
        </div>
      ) : null}

      <RecordsTabs
        specs={[filter ? { ...ITEMS, filter } : ITEMS, ALBUMS]}
        onChanged={() => void overview.reload(true)}
      />
      {overview.data ? <p className="tiny faint">{overview.data.note}</p> : null}
    </PageFrame>
  );
}
