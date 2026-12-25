import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import { Icon, type IconName } from "../components/Icon";
import { Badge, Bar, Callout, Empty, Modal, Spinner, useToast } from "../components/ui";
import { api, ApiError, qs } from "../lib/api";
import { bytes, dateTime, fileKind } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { FileContentSearch, FileEntry, FileListing, FileSearch, Root, TrashEntry } from "../lib/types";

const KIND_ICON: Record<string, IconName> = {
  folder: "folder",
  image: "image",
  audio: "music",
  video: "video",
  document: "doc",
  archive: "archive",
  text: "doc",
  file: "file",
  symlink: "copy",
};

const PREVIEWABLE = new Set(["image", "audio", "video", "document", "text", "pdf"]);

export function Vault() {
  const toast = useToast();
  const [rootId, setRootId] = useState("library");
  const [rootPicked, setRootPicked] = useState(false);
  const [path, setPath] = useState("");
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState("name");
  const [order, setOrder] = useState("asc");
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [scope, setScope] = useState<"folder" | "everywhere" | "content">("folder");
  const [view, setView] = useState<"grid" | "list">(() => {
    try { return (localStorage.getItem("aurora.vault.view") as "grid" | "list") || "grid"; } catch { return "grid"; }
  });
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [showTrash, setShowTrash] = useState(false);
  const [preview, setPreview] = useState<FileEntry | null>(null);
  const [renaming, setRenaming] = useState<FileEntry | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [deleting, setDeleting] = useState<FileEntry[]>([]);
  const [permanent, setPermanent] = useState(false);
  const [creating, setCreating] = useState(false);
  const [folderName, setFolderName] = useState("");
  const [transferring, setTransferring] = useState<{ entry: FileEntry; op: "copy" | "move" } | null>(null);
  const [destRoot, setDestRoot] = useState("library");
  const [destination, setDestination] = useState("");
  const [uploading, setUploading] = useState<{ done: number; total: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const roots = useApi<{ items: Root[]; library: string; preferred?: string }>("/files/roots", { poll: 10000 });
  const listing = useApi<FileListing>(
    showTrash ? null : `/files/list${qs({ root_id: rootId, path, page, per_page: 120, sort, order, q: search })}`,
  );
  const trash = useApi<{ items: TrashEntry[] }>(showTrash ? `/files/trash${qs({ root_id: rootId })}` : null, { poll: 15000 });
  // "Everywhere" asks the server to walk the location; a two-character guard
  // keeps a stray keystroke from starting a walk over a whole volume.
  const deepMode = scope === "everywhere" && search.trim().length >= 2;
  const contentMode = scope === "content" && search.trim().length >= 2;
  const deep = useApi<FileSearch>(
    deepMode && !showTrash ? `/files/search${qs({ root_id: rootId, path, q: search.trim(), limit: 200 })}` : null,
  );
  // Names are cheap; contents are not. This asks the server to read inside the
  // text files under this location, and the server reports its own limits.
  const content = useApi<FileContentSearch>(
    contentMode && !showTrash ? `/files/content-search${qs({ root_id: rootId, path, q: search.trim(), limit: 100 })}` : null,
  );
  const favourites = useApi<{ items: { root_id: string; path: string; name: string }[] }>("/files/favourites");

  const root = useMemo(() => roots.data?.items.find((item) => item.id === rootId) ?? null, [roots.data, rootId]);
  const entries = listing.data?.entries ?? [];
  const favouriteKey = (entry: FileEntry) => `${rootId}:${entry.path}`;
  const favouriteSet = useMemo(
    () => new Set((favourites.data?.items ?? []).map((item) => `${item.root_id}:${item.path}`)),
    [favourites.data],
  );

  useEffect(() => {
    try { localStorage.setItem("aurora.vault.view", view); } catch { /* private mode */ }
  }, [view]);

  useEffect(() => {
    const timer = window.setTimeout(() => { setSearch(query.trim()); setPage(1); }, 320);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => { setSelected(new Set()); }, [rootId, path, showTrash]);

  useEffect(() => {
    if (!roots.data?.items.length) return;
    // A detected USB drive is the Vault. While a drive is connected the server
    // lists only drives (no system library), so the Vault opens on the drive
    // marked as preferred and can never fall back to a system path.
    const preferred = roots.data.preferred;
    if (!rootPicked && preferred && preferred !== rootId && roots.data.items.some((item) => item.id === preferred)) {
      setRootId(preferred);
      setPath("");
      setPage(1);
      return;
    }
    if (!roots.data.items.some((item) => item.id === rootId) && roots.data.items[0]) {
      setRootId(roots.data.items[0].id);
      setPath("");
      setPage(1);
    }
  }, [roots.data, rootId, rootPicked]);

  const crumbs = path ? path.split("/").filter(Boolean) : [];

  function openFolder(entry: FileEntry) {
    if (entry.blocked) {
      toast("error", "Symlink blocked", entry.note || "This link points outside the vault.");
      return;
    }
    setPath(entry.path);
    setPage(1);
    setSelected(new Set());
  }

  function toggle(entryPath: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(entryPath)) next.delete(entryPath);
      else next.add(entryPath);
      return next;
    });
  }

  const refresh = useCallback(() => {
    void listing.reload(true);
    void deep.reload(true);
    void content.reload(true);
    void trash.reload(true);
    void roots.reload(true);
    void favourites.reload(true);
  }, [listing, deep, content, trash, roots, favourites]);

  /**
   * Open the folder a search hit lives in, then the hit itself.
   *
   * Leaving the search behind on the way matters: the destination is then a
   * real folder rather than a result list, which is where delete, rename and
   * upload all expect to be.
   */
  function revealHit(entry: FileEntry) {
    setScope("folder");
    if (entry.folder) setPath(entry.folder);
    setPage(1);
    setSelected(new Set());
    if (!entry.is_dir) setPreview(entry);
  }

  async function uploadFiles(files: FileList | File[]) {
    const list = Array.from(files);
    if (!list.length) return;
    setUploading({ done: 0, total: list.length });
    let ok = 0;
    for (const file of list) {
      const body = new FormData();
      body.set("root_id", rootId);
      body.set("path", path);
      body.set("file", file);
      try {
        await api("/files/upload", { method: "POST", body });
        ok += 1;
      } catch (err) {
        toast("error", `Could not upload ${file.name}`, err instanceof ApiError ? err.message : "Unexpected error.");
      }
      setUploading({ done: ok, total: list.length });
    }
    setUploading(null);
    if (ok) toast("success", `${ok} file${ok === 1 ? "" : "s"} uploaded`, ok < list.length ? "Some files failed — see the messages above." : undefined);
    refresh();
  }

  async function createFolder() {
    if (!folderName.trim()) return;
    try {
      await api("/files/mkdir", { method: "POST", body: { root_id: rootId, path, name: folderName.trim() } });
      setCreating(false);
      setFolderName("");
      toast("success", "Folder created");
      refresh();
    } catch (err) {
      toast("error", "Folder not created", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  async function rename() {
    if (!renaming || !renameValue.trim()) return;
    try {
      await api("/files/rename", { method: "POST", body: { root_id: rootId, path: renaming.path, new_name: renameValue.trim() } });
      setRenaming(null);
      toast("success", "Renamed");
      refresh();
    } catch (err) {
      toast("error", "Rename failed", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  async function remove(paths: string[], isPermanent: boolean) {
    try {
      const result = await api<{ moved?: string[]; failed?: { path: string; error: string }[] }>("/files/delete", {
        method: "POST",
        body: { root_id: rootId, paths, permanent: isPermanent },
      });
      setDeleting([]);
      setSelected(new Set());
      const failed = result.failed?.length ?? 0;
      toast(failed ? "error" : "success", isPermanent ? "Deleted permanently" : "Moved to trash", failed ? `${failed} item(s) could not be removed.` : undefined);
      refresh();
    } catch (err) {
      toast("error", "Delete failed", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  async function startTransfer() {
    if (!transferring) return;
    try {
      await api("/files/transfer", {
        method: "POST",
        body: { op: transferring.op, root_id: rootId, source: transferring.entry.path, dest_root_id: destRoot, destination: destination.trim() },
      });
      toast("success", `${transferring.op === "move" ? "Move" : "Copy"} queued`, "Follow progress in Active jobs.");
      setTransferring(null);
      setDestination("");
      refresh();
    } catch (err) {
      toast("error", "Transfer not started", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  async function toggleFavourite(entry: FileEntry) {
    const active = favouriteSet.has(favouriteKey(entry));
    try {
      await api("/files/favourites", { method: "POST", body: { root_id: rootId, path: entry.path, add: !active } });
      void favourites.reload(true);
    } catch (err) {
      toast("error", "Favourite not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  async function restoreTrash(ids: string[]) {
    try {
      await api("/files/trash/restore", { method: "POST", body: { root_id: rootId, ids } });
      toast("success", "Restored to the vault");
      refresh();
    } catch (err) {
      toast("error", "Restore failed", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  async function emptyTrash() {
    try {
      await api("/files/trash/empty", { method: "POST", body: { root_id: rootId } });
      toast("success", "Trash emptied");
      refresh();
    } catch (err) {
      toast("error", "Trash not emptied", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    if (root?.read_only) {
      toast("error", "Read-only location", "This volume was mounted read-only.");
      return;
    }
    void uploadFiles(event.dataTransfer.files);
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Live</p>
          <h1>Vault</h1>
          <p>Your files. When your chosen USB drive (CHILLDRIVE by default) is plugged into the Pi, Aurora opens it here as the Vault and the Aurora Library.</p>
        </div>
        <div className="page-actions">
          <button className="btn" onClick={() => setShowTrash((value) => !value)}>
            <Icon name="trash" size={15} /> {showTrash ? "Back to files" : "Trash"}
          </button>
          <button className="btn" onClick={() => fileInput.current?.click()} disabled={root?.read_only}>
            <Icon name="upload" size={15} /> Upload
          </button>
          <button className="btn btn-primary" onClick={() => setCreating(true)} disabled={!!root?.read_only}>
            <Icon name="folderPlus" size={15} /> New folder
          </button>
        </div>
      </div>

      {roots.error ? <Callout tone="danger" title="Vault roots unavailable">{roots.error.message}</Callout> : null}

      <div className="vault-layout">
        <aside className="stack">
          <div className="glass panel-tight">
            <div className="label faint tiny" style={{ padding: "2px 4px 8px", textTransform: "uppercase", letterSpacing: ".14em", fontSize: ".65rem" }}>Locations</div>
            <div className="vault-roots">
              {(roots.data?.items ?? []).map((item) => (
                <button
                  key={item.id}
                  className={`root-item ${item.id === rootId && !showTrash ? "active" : ""}`}
                  onClick={() => { setRootId(item.id); setRootPicked(true); setPath(""); setShowTrash(false); setPage(1); }}
                >
                  <span className="ico"><Icon name={item.kind === "volume" ? "drive" : "vault"} size={15} /></span>
                  <span className="meta grow">
                    <span style={{ fontSize: ".84rem", color: "inherit" }} className="truncate">{item.name}</span>
                    <span>{item.capacity ? `${bytes(item.capacity.free)} free` : item.note || item.kind}</span>
                  </span>
                  {item.id === roots.data?.preferred ? <Badge tone="accent">default</Badge> : null}
                  {item.read_only ? <Icon name="lock" size={13} /> : null}
                </button>
              ))}
              {!roots.data?.items.length && !roots.loading ? <p className="tiny faint" style={{ padding: 8 }}>No vault locations are available.</p> : null}
            </div>
          </div>

          {favourites.data?.items.length ? (
            <div className="glass panel-tight">
              <div className="label faint tiny" style={{ padding: "2px 4px 8px", textTransform: "uppercase", letterSpacing: ".14em", fontSize: ".65rem" }}>Favourites</div>
              <div className="vault-roots">
                {favourites.data.items.map((item) => (
                  <button
                    key={`${item.root_id}:${item.path}`}
                    className="root-item"
                    onClick={() => {
                      const parent = item.path.split("/").slice(0, -1).join("/");
                      setRootId(item.root_id);
                      setPath(parent);
                      setShowTrash(false);
                    }}
                  >
                    <span className="ico"><Icon name="star" size={14} /></span>
                    <span className="meta grow"><span className="truncate" style={{ fontSize: ".8rem" }}>{item.name}</span><span className="truncate">{item.path}</span></span>
                  </button>
                ))}
              </div>
            </div>
          ) : null}

          <div className="glass panel-tight">
            <div className="label faint tiny" style={{ padding: "2px 4px 8px", textTransform: "uppercase", letterSpacing: ".14em", fontSize: ".65rem" }}>This location</div>
            {root ? (
              <div className="stack" style={{ gap: 7 }}>
                <div className="cap">
                  <Bar value={root.capacity ? (root.capacity.used / root.capacity.total) * 100 : null} label={`${root.name} capacity usage`} />
                  <div className="txt"><span>{root.capacity ? `${bytes(root.capacity.free)} free` : "Capacity unavailable"}</span><span>{root.capacity ? bytes(root.capacity.total) : ""}</span></div>
                </div>
                <p className="tiny faint">{root.note || (root.kind === "volume" ? "Approved external volume." : "Managed by Aurora.")}</p>
                {root.access?.write === false ? (
                  <>
                    <Badge tone="warn" dot title={root.access.reason}>
                      {root.access.read ? "read-only for Aurora" : "not readable"}
                    </Badge>
                    {root.access.owner ? <span className="tiny faint mono">owner {root.access.owner}</span> : null}
                  </>
                ) : root.read_only ? (
                  <Badge tone="warn" dot>read-only</Badge>
                ) : (
                  <Badge tone="ok" dot>writable</Badge>
                )}
              </div>
            ) : <p className="tiny faint" style={{ padding: 8 }}>Choose a location.</p>}
          </div>
        </aside>

        <div className="stack">
          {!showTrash ? (
            <>
              <div className="row between wrap">
                <div className="breadcrumbs">
                  <button onClick={() => { setPath(""); setPage(1); }}>{root?.name ?? "Vault"}</button>
                  {crumbs.map((crumb, index) => (
                    <span className="row" style={{ gap: 2 }} key={`${crumb}-${index}`}>
                      <span className="sep">/</span>
                      <button onClick={() => { setPath(crumbs.slice(0, index + 1).join("/")); setPage(1); }}>{crumb}</button>
                    </span>
                  ))}
                </div>
                <span className="tiny faint mono">{listing.data ? `${listing.data.total} items` : ""}</span>
              </div>

              {root?.access?.write === false ? (
                <Callout
                  tone="warn"
                  title={root.access.read
                    ? `${root.name} can be read, but not written to`
                    : `${root.name} cannot be read by Aurora`}
                >
                  <p className="small" style={{ margin: "2px 0 8px" }}>{root.access.reason}</p>
                  <a className="btn btn-sm" href="#/storage">
                    <Icon name="drive" size={14} /> Open Storage
                  </a>
                </Callout>
              ) : null}

              <div className="glass vault-toolbar">
                <label className="searchbox" style={{ gap: 7 }}>
                  <Icon name="search" size={14} />
                  <input
                    type="search"
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder={scope === "content" ? "Find a phrase inside text files…" : scope === "everywhere" ? "Search names everywhere…" : "Filter this folder…"}
                    aria-label="Search the vault"
                    style={{ border: 0, background: "transparent", minHeight: 0, padding: 0 }}
                  />
                </label>
                <div className="range-tabs" role="group" aria-label="Search scope">
                  <button className={scope === "folder" ? "active" : ""} onClick={() => setScope("folder")}>This folder</button>
                  <button
                    className={scope === "everywhere" ? "active" : ""}
                    onClick={() => setScope("everywhere")}
                    title="Search the whole location, not just the folder on screen"
                  >
                    Everywhere
                  </button>
                  <button
                    className={scope === "content" ? "active" : ""}
                    onClick={() => setScope("content")}
                    title="Read the text inside files and show the matching lines"
                  >
                    Inside files
                  </button>
                </div>
                <select value={`${sort}:${order}`} onChange={(event) => {
                  const [nextSort, nextOrder] = event.target.value.split(":");
                  setSort(nextSort);
                  setOrder(nextOrder);
                }} aria-label="Sort order" style={{ width: "auto" }}>
                  <option value="name:asc">Name A–Z</option>
                  <option value="name:desc">Name Z–A</option>
                  <option value="modified:desc">Newest first</option>
                  <option value="modified:asc">Oldest first</option>
                  <option value="size:desc">Largest first</option>
                  <option value="kind:asc">Type</option>
                </select>
                <div className="range-tabs" role="group" aria-label="View style">
                  <button className={view === "grid" ? "active" : ""} onClick={() => setView("grid")} aria-label="Grid view"><Icon name="grid" size={14} /></button>
                  <button className={view === "list" ? "active" : ""} onClick={() => setView("list")} aria-label="List view"><Icon name="list" size={14} /></button>
                </div>
                <button className="btn btn-icon btn-sm" onClick={refresh} aria-label="Refresh listing"><Icon name="refresh" size={14} className={listing.loading ? "spin" : ""} /></button>
              </div>

              {selected.size > 0 ? (
                <div className="glass panel-tight row wrap" style={{ gap: 8 }}>
                  <Badge tone="accent">{selected.size} selected</Badge>
                  <button className="btn btn-sm" onClick={() => setDeleting(entries.filter((entry) => selected.has(entry.path)))}><Icon name="trash" size={13} /> Delete</button>
                  <button className="btn btn-sm" onClick={() => { const first = entries.find((entry) => selected.has(entry.path)); if (first) setTransferring({ entry: first, op: "move" }); }}><Icon name="scissors" size={13} /> Move</button>
                  <button className="btn btn-sm" onClick={() => { const first = entries.find((entry) => selected.has(entry.path)); if (first) setTransferring({ entry: first, op: "copy" }); }}><Icon name="copy" size={13} /> Copy</button>
                  <button className="btn btn-sm btn-ghost right" onClick={() => setSelected(new Set())}>Clear</button>
                </div>
              ) : null}

              <div
                className={`glass panel ${dragging ? "upload-drop over" : ""}`}
                style={{ minHeight: 280 }}
                onDragOver={(event) => { event.preventDefault(); if (!root?.read_only) setDragging(true); }}
                onDragLeave={() => setDragging(false)}
                onDrop={onDrop}
              >
                {uploading ? (
                  <div className="row" style={{ gap: 10, marginBottom: 14 }}>
                    <Spinner />
                    <span className="small">Uploading {uploading.done} of {uploading.total}…</span>
                    <div className="grow"><Bar value={(uploading.done / uploading.total) * 100} label="Upload progress" /></div>
                  </div>
                ) : null}

                {deepMode ? (
                  deep.error ? (
                    <Callout tone="danger" title="The search did not run">{deep.error.message}</Callout>
                  ) : deep.loading && !deep.data ? (
                    <div className="empty"><Spinner size={20} /><span>Walking {root?.name ?? "this location"}…</span></div>
                  ) : !(deep.data?.entries.length) ? (
                    <Empty icon="search" title="Nothing matched">
                      No name under {root?.name ?? "this location"} contains “{search.trim()}”. The search covers folders and files, but not the trash.
                    </Empty>
                  ) : (
                    <>
                      <p className="tiny faint" style={{ marginBottom: 10 }}>
                        {deep.data.count} match{deep.data.count === 1 ? "" : "es"} under {root?.name}, from {deep.data.visited.toLocaleString()} names inspected
                        {deep.data.truncated ? " — this is a partial result, so keep typing to narrow it" : ""}.
                      </p>
                      <div className="file-rows">
                        {deep.data.entries.map((entry) => {
                          const kind = fileKind(entry);
                          return (
                            <div key={entry.path} className="file-row">
                              <button className="row-open" onClick={() => revealHit(entry)} aria-label={`Go to ${entry.path}`}>
                                <span className="ico"><Icon name={KIND_ICON[kind] ?? "file"} size={15} /></span>
                                <span className="name">{entry.name}</span>
                                <span className="where">{entry.folder ? `/${entry.folder}` : "/"}</span>
                              </button>
                              <span className="size">{entry.is_dir ? "—" : bytes(entry.size)}</span>
                              <button
                                className={`star ${favouriteSet.has(favouriteKey(entry)) ? "on" : ""}`}
                                onClick={() => void toggleFavourite(entry)}
                                aria-label={favouriteSet.has(favouriteKey(entry)) ? "Remove favourite" : "Add favourite"}
                              >
                                <Icon name="star" size={13} />
                              </button>
                            </div>
                          );
                        })}
                      </div>
                    </>
                  )
                ) : contentMode ? (
                  content.error ? (
                    <Callout tone="danger" title="The content search did not run">{content.error.message}</Callout>
                  ) : content.loading && !content.data ? (
                    <div className="empty"><Spinner size={20} /><span>Reading text files under {root?.name ?? "this location"}…</span></div>
                  ) : !(content.data?.entries.length) ? (
                    <Empty icon="search" title="No text file contains that">
                      Aurora read {content.data?.read ?? 0} text file{content.data?.read === 1 ? "" : "s"} under {root?.name ?? "this location"} and did not find “{search.trim()}”. Images, video and archives are not searched.
                    </Empty>
                  ) : (
                    <>
                      <p className="tiny faint" style={{ marginBottom: 10 }}>
                        {content.data.count} file{content.data.count === 1 ? "" : "s"} contain “{search.trim()}”, found by reading {content.data.read} text files ({bytes(content.data.bytes_read)}).
                        {content.data.truncated ? " This is a partial result — a limit was reached, so keep typing to narrow it." : ""}
                        {content.data.skipped_large ? ` ${content.data.skipped_large} file(s) were larger than ${bytes(content.data.caps.file_bytes)} and were not read.` : ""}
                      </p>
                      <div className="file-rows">
                        {content.data.entries.map((entry) => (
                          <div key={entry.path} className="stack" style={{ gap: 3, padding: "7px 0", borderBottom: "1px solid var(--line)" }}>
                            <button className="row-open" onClick={() => revealHit(entry)} aria-label={`Open ${entry.path}`}>
                              <span className="ico"><Icon name="doc" size={15} /></span>
                              <span className="name">{entry.name}</span>
                              <span className="where">{entry.folder ? `/${entry.folder}` : "/"}</span>
                            </button>
                            {entry.matches.map((hit) => (
                              <span key={`${entry.path}-${hit.line}`} className="tiny mono" style={{ paddingLeft: 30, overflowWrap: "anywhere" }}>
                                <span className="faint">{hit.line}:</span> {hit.text}
                              </span>
                            ))}
                          </div>
                        ))}
                      </div>
                    </>
                  )
                ) : listing.error ? (
                  <Callout tone="danger" title="This folder could not be listed">{listing.error.message}</Callout>
                ) : listing.loading && !listing.data ? (
                  <div className="empty"><Spinner size={20} /><span>Reading this folder…</span></div>
                ) : !entries.length ? (
                  <Empty icon="folder" title={search ? "No matching files" : "This folder is empty"} action={
                    <div className="row">
                      <button className="btn btn-sm" onClick={() => fileInput.current?.click()} disabled={root?.read_only}><Icon name="upload" size={14} /> Upload a file</button>
                    </div>
                  }>
                    {search ? `Nothing matches “${search}”.` : "Drop files here, or use Upload. Large files are streamed and verified."}
                  </Empty>
                ) : view === "grid" ? (
                  <div className="file-grid">
                    {entries.map((entry) => {
                      const kind = fileKind(entry);
                      return (
                        <div key={entry.path} className={`file-tile ${selected.has(entry.path) ? "selected" : ""}`}>
                          <label className="tile-check" title="Select">
                            <input type="checkbox" checked={selected.has(entry.path)} onChange={() => toggle(entry.path)} aria-label={`Select ${entry.name}`} />
                          </label>
                          <button
                            className="tile-open"
                            onClick={() => (entry.is_dir ? openFolder(entry) : setPreview(entry))}
                            aria-label={`${entry.is_dir ? "Open folder" : "Preview"} ${entry.name}`}
                          >
                            <span className="thumb" style={kind === "image" ? { backgroundImage: `url(/api/v1/files/raw?${qs({ root_id: rootId, path: entry.path })})`, backgroundSize: "cover", backgroundPosition: "center" } : undefined}>
                              {kind !== "image" ? <Icon name={KIND_ICON[kind] ?? "file"} size={26} /> : null}
                            </span>
                            <span className="fname" title={entry.name}>{entry.name}</span>
                            <span className="fmeta">{entry.is_dir ? "Folder" : bytes(entry.size)}</span>
                          </button>
                          <button
                            className={`star ${favouriteSet.has(favouriteKey(entry)) ? "on" : ""}`}
                            onClick={() => void toggleFavourite(entry)}
                            aria-label={favouriteSet.has(favouriteKey(entry)) ? "Remove favourite" : "Add favourite"}
                          >
                            <Icon name="star" size={13} />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="file-rows">
                    {entries.map((entry) => {
                      const kind = fileKind(entry);
                      return (
                        <div key={entry.path} className={`file-row ${selected.has(entry.path) ? "selected" : ""}`}>
                          <input type="checkbox" className="row-check" checked={selected.has(entry.path)} onChange={() => toggle(entry.path)} aria-label={`Select ${entry.name}`} />
                          <button className="row-open" onClick={() => (entry.is_dir ? openFolder(entry) : setPreview(entry))}>
                            <span className="ico"><Icon name={KIND_ICON[kind] ?? "file"} size={15} /></span>
                            <span className="name">{entry.is_symlink ? <Icon name="copy" size={12} /> : null} {entry.name}</span>
                          </button>
                          <span className="size">{entry.is_dir ? "—" : bytes(entry.size)}</span>
                          <span className="date">{dateTime(entry.modified)}</span>
                          <button className={`star ${favouriteSet.has(favouriteKey(entry)) ? "on" : ""}`} onClick={() => void toggleFavourite(entry)} aria-label="Toggle favourite">
                            <Icon name="star" size={13} />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>

              {!deepMode && listing.data && listing.data.pages > 1 ? (
                <div className="row" style={{ justifyContent: "center" }}>
                  <button className="btn btn-sm" disabled={page <= 1} onClick={() => setPage(page - 1)}><Icon name="chevronLeft" size={14} /> Previous</button>
                  <span className="tiny faint mono">Page {page} of {listing.data.pages}</span>
                  <button className="btn btn-sm" disabled={page >= listing.data.pages} onClick={() => setPage(page + 1)}>Next <Icon name="chevronRight" size={14} /></button>
                </div>
              ) : null}
            </>
          ) : (
            <>
              <div className="glass panel">
                <div className="card-head">
                  <div><div className="label">Local recovery</div><h2 style={{ marginTop: 4 }}>Trash · {root?.name}</h2></div>
                  <div className="row">
                    <button className="btn btn-sm" onClick={() => setShowTrash(false)}>Files</button>
                    <button className="btn btn-sm btn-danger" onClick={() => void emptyTrash()} disabled={!trash.data?.items.length}>Empty trash</button>
                  </div>
                </div>
                <p className="tiny faint" style={{ marginBottom: 12 }}>
                  Deleted items are moved into a hidden folder on the same volume. Recovery is best-effort and only possible while they remain here.
                </p>
                {!trash.data?.items.length ? (
                  <Empty icon="trash" title="Trash is empty">Deleted files from this location will appear here until you empty it.</Empty>
                ) : (
                  <div className="list">
                    {trash.data.items.map((item) => (
                      <div key={item.id} className="list-item">
                        <span className="ico"><Icon name={item.is_dir ? "folder" : "file"} size={15} /></span>
                        <div className="meta grow">
                          <strong style={{ fontWeight: 540 }}>{item.name}</strong>
                          <span>{item.original || "original path unavailable"} · {dateTime(item.deleted_at)}{item.size !== null ? ` · ${bytes(item.size)}` : ""}</span>
                        </div>
                        <button className="btn btn-sm" onClick={() => void restoreTrash([item.id])}><Icon name="upload" size={13} /> Restore</button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
              <Callout tone="warn" title="Recovery is not a backup">
                Trash lives on the same volume. If a drive is removed or fails, these items go with it — use the Backup Centre for copies.
              </Callout>
            </>
          )}
        </div>
      </div>

      <input
        ref={fileInput}
        type="file"
        multiple
        hidden
        onChange={(event) => {
          if (event.target.files) void uploadFiles(event.target.files);
          event.target.value = "";
        }}
      />

      {preview ? (
        <PreviewModal
          entry={preview}
          rootId={rootId}
          onClose={() => setPreview(null)}
          onRename={() => { setRenaming(preview); setRenameValue(preview.name); setPreview(null); }}
          onDelete={() => { setDeleting([preview]); setPermanent(false); setPreview(null); }}
          onTransfer={(op) => { setTransferring({ entry: preview, op }); setDestRoot(rootId); setDestination(path); setPreview(null); }}
        />
      ) : null}

      {creating ? (
        <Modal
          title="New folder"
          subtitle={path ? `Inside ${path}` : "At the top of this location"}
          onClose={() => setCreating(false)}
          icon="folderPlus"
          footer={<><button className="btn" onClick={() => setCreating(false)}>Cancel</button><button className="btn btn-primary" onClick={() => void createFolder()} disabled={!folderName.trim()}>Create folder</button></>}
        >
          <div className="field">
            <label htmlFor="folder-name">Folder name</label>
            <input id="folder-name" type="text" value={folderName} onChange={(event) => setFolderName(event.target.value)} maxLength={200} placeholder="e.g. Photos 2026" onKeyDown={(event) => { if (event.key === "Enter") void createFolder(); }} />
            <span className="hint">Slashes are not allowed. Aurora validates the path on the server.</span>
          </div>
        </Modal>
      ) : null}

      {renaming ? (
        <Modal
          title="Rename"
          onClose={() => setRenaming(null)}
          icon="edit"
          footer={<><button className="btn" onClick={() => setRenaming(null)}>Cancel</button><button className="btn btn-primary" onClick={() => void rename()} disabled={!renameValue.trim()}>Rename</button></>}
        >
          <div className="field">
            <label htmlFor="rename">New name</label>
            <input id="rename" type="text" value={renameValue} onChange={(event) => setRenameValue(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") void rename(); }} />
          </div>
        </Modal>
      ) : null}

      {deleting.length ? (
        <Modal
          title={deleting.length === 1 ? `Remove ${deleting[0].name}?` : `Remove ${deleting.length} items?`}
          onClose={() => setDeleting([])}
          icon="trash"
          footer={
            <>
              <button className="btn" onClick={() => setDeleting([])}>Cancel</button>
              <button className={permanent ? "btn btn-danger" : "btn btn-primary"} onClick={() => void remove(deleting.map((entry) => entry.path), permanent)}>
                {permanent ? "Delete permanently" : "Move to trash"}
              </button>
            </>
          }
        >
          <div className="stack">
            <p className="small muted">Items are moved to this location's trash by default. Recovery only works while the volume is healthy and the trash is not emptied.</p>
            <label className="check">
              <input type="checkbox" checked={permanent} onChange={(event) => setPermanent(event.target.checked)} />
              <span>Skip the trash and delete permanently. This cannot be undone.</span>
            </label>
            {deleting.length > 1 ? (
              <div className="restore-tree">
                {deleting.map((entry) => <span key={entry.path} className="node"><Icon name={entry.is_dir ? "folder" : "file"} size={12} /><span className="p">{entry.path}</span></span>)}
              </div>
            ) : null}
          </div>
        </Modal>
      ) : null}

      {transferring ? (
        <Modal
          title={`${transferring.op === "move" ? "Move" : "Copy"} ${transferring.entry.name}`}
          subtitle="Cross-volume transfers are staged at the destination, then the source is removed only after success."
          onClose={() => setTransferring(null)}
          icon={transferring.op === "move" ? "scissors" : "copy"}
          footer={<><button className="btn" onClick={() => setTransferring(null)}>Cancel</button><button className="btn btn-primary" onClick={() => void startTransfer()}>Start {transferring.op}</button></>}
        >
          <div className="stack">
            <div className="form-grid">
              <div className="field">
                <label htmlFor="dest-root">Destination location</label>
                <select id="dest-root" value={destRoot} onChange={(event) => setDestRoot(event.target.value)}>
                  {(roots.data?.items ?? []).map((item) => <option key={item.id} value={item.id}>{item.name}{item.read_only ? " (read-only)" : ""}</option>)}
                </select>
              </div>
              <div className="field">
                <label htmlFor="dest-path">Folder path</label>
                <input id="dest-path" type="text" value={destination} onChange={(event) => setDestination(event.target.value)} placeholder="leave empty for the top level" />
              </div>
            </div>
            <Callout>Source: <span className="mono">{rootId}:{transferring.entry.path}</span>. The server validates both sides and refuses traversal or read-only destinations.</Callout>
          </div>
        </Modal>
      ) : null}
    </div>
  );
}

function PreviewModal({
  entry, rootId, onClose, onRename, onDelete, onTransfer,
}: {
  entry: FileEntry;
  rootId: string;
  onClose: () => void;
  onRename: () => void;
  onDelete: () => void;
  onTransfer: (op: "copy" | "move") => void;
}) {
  const kind = fileKind(entry);
  const raw = `/api/v1/files/raw?${qs({ root_id: rootId, path: entry.path })}`;
  const download = `/api/v1/files/download?${qs({ root_id: rootId, path: entry.path })}`;
  const text = useApi<{ text: string; truncated: boolean; size: number }>(
    kind === "text" ? `/files/preview?${qs({ root_id: rootId, path: entry.path })}` : null,
  );

  return (
    <Modal
      title={entry.name}
      subtitle={`${bytes(entry.size)} · modified ${dateTime(entry.modified)}`}
      onClose={onClose}
      wide
      icon={KIND_ICON[kind] ?? "file"}
      footer={
        <>
          <button className="btn btn-sm" onClick={onRename}><Icon name="edit" size={13} /> Rename</button>
          <button className="btn btn-sm" onClick={() => void onTransfer("copy")}><Icon name="copy" size={13} /> Copy</button>
          <button className="btn btn-sm" onClick={() => void onTransfer("move")}><Icon name="scissors" size={13} /> Move</button>
          <a className="btn btn-sm" href={download} download><Icon name="download" size={13} /> Download</a>
          <button className="btn btn-sm btn-danger" onClick={onDelete}><Icon name="trash" size={13} /> Delete</button>
        </>
      }
    >
      <div className="preview-body">
        {kind === "image" ? <img src={raw} alt={entry.name} /> : null}
        {kind === "audio" ? <audio src={raw} controls style={{ width: "100%" }} /> : null}
        {kind === "video" ? <video src={raw} controls /> : null}
        {kind === "document" && entry.name.toLowerCase().endsWith(".pdf") ? (
          <iframe src={raw} title={entry.name} style={{ width: "100%", height: "60vh", border: "1px solid var(--line)", borderRadius: 12, background: "#fff" }} />
        ) : null}
        {kind === "text" ? (
          text.error ? <Callout tone="warn">{text.error.message}</Callout> : text.loading ? <Spinner /> : (
            <>
              <pre>{text.data?.text || "(empty file)"}</pre>
              {text.data?.truncated ? <span className="tiny faint">Showing the first part of a large file. Download for the full contents.</span> : null}
            </>
          )
        ) : null}
        {!PREVIEWABLE.has(entry.kind) && !["image", "audio", "video", "document", "text"].includes(kind) ? (
          <Empty icon="file" title="No inline preview">
            Aurora does not render this file type in the browser. Download it to open it locally.
          </Empty>
        ) : null}
        {kind === "document" && !entry.name.toLowerCase().endsWith(".pdf") ? (
          <Empty icon="doc" title="Document preview unavailable">
            Open this file with Download. Only PDF, text and media are previewed inline.
          </Empty>
        ) : null}
      </div>
    </Modal>
  );
}
