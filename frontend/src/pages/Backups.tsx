import { useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, Callout, Empty, Modal, Spinner, useToast } from "../components/ui";
import { api, ApiError, qs } from "../lib/api";
import { bytes, dateTime, relative } from "../lib/format";
import { useApi } from "../lib/hooks";
import type {
  Backup, BackupContents, BackupRehearsal, Destination, Job, RetentionPreview, Root,
} from "../lib/types";

type Preview = {
  backup: { id: string; label: string; created_at: string; file_count: number; size_bytes: number };
  destination: string;
  destination_root: string;
  overwrites: number;
  conflicts: string[];
  matched: number;
  total: number;
  files: { path: string; size?: number }[];
  truncated: boolean;
  confirm_token: string;
  expires_in: number;
  notes: string[];
};

function backupTone(state: string): "ok" | "warn" | "danger" | "info" {
  if (state === "verified") return "ok";
  if (state === "complete" || state === "ready") return "info";
  if (state === "failed" || state === "error") return "danger";
  if (state === "running" || state === "queued") return "info";
  return "warn";
}

export function Backups() {
  const toast = useToast();
  const backups = useApi<{ items: Backup[]; destinations: Destination[] }>("/backups", { poll: 15000 });
  const roots = useApi<{ items: Root[] }>("/files/roots");
  const jobs = useApi<{ items: Job[] }>("/jobs?limit=20&kind=backup.create", { poll: 4000 });
  const [label, setLabel] = useState("Aurora backup");
  const [selectedRoots, setSelectedRoots] = useState<string[]>(["library"]);
  const [destination, setDestination] = useState("local");
  const [excludes, setExcludes] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [deleting, setDeleting] = useState<Backup | null>(null);
  const [verification, setVerification] = useState<{ id: string; checksum_ok: boolean; readable: boolean; members: number; sha256: string } | null>(null);
  const [rehearsal, setRehearsal] = useState<BackupRehearsal | null>(null);
  const [contents, setContents] = useState<BackupContents | null>(null);
  const [contentsQuery, setContentsQuery] = useState("");
  const [retention, setRetention] = useState<RetentionPreview | null>(null);

  const items = backups.data?.items ?? [];
  const destinations = backups.data?.destinations ?? [];
  const active = (jobs.data?.items ?? []).filter((job) => job.state === "running" || job.state === "queued");
  const verified = items.filter((item) => item.state === "verified").length;
  const totalSize = items.reduce((sum, item) => sum + (item.size_bytes ?? 0), 0);

  function toggleRoot(id: string) {
    setSelectedRoots((current) => current.includes(id) ? current.filter((item) => item !== id) : [...current, id]);
  }

  async function createBackup() {
    setBusy("create");
    try {
      await api("/backups", {
        method: "POST",
        body: {
          label: label.trim() || "Aurora backup",
          roots: selectedRoots,
          destination_id: destination,
          excludes: excludes.split(",").map((value) => value.trim()).filter(Boolean),
        },
      });
      toast("success", "Backup queued", "Progress is shown below and survives a refresh.");
      void jobs.reload(true);
      void backups.reload(true);
    } catch (err) {
      toast("error", "Backup not started", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  async function verify(item: Backup) {
    setBusy(`verify:${item.id}`);
    try {
      const result = await api<{ checksum_ok: boolean; readable: boolean; members: number; sha256: string; id: string }>(`/backups/${item.id}/verify`, { method: "POST" });
      setVerification(result);
      toast(result.checksum_ok && result.readable ? "success" : "error", result.checksum_ok ? "Archive verified" : "Archive check failed", result.checksum_ok ? `${result.members} entries readable.` : "The checksum does not match the recorded archive.");
      void backups.reload(true);
    } catch (err) {
      toast("error", "Verification failed", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  async function rehearse(item: Backup) {
    setBusy(`rehearse:${item.id}`);
    try {
      const report = await api<BackupRehearsal>(`/backups/${item.id}/rehearse`, { method: "POST" });
      setRehearsal(report);
      toast(
        report.conforms ? "success" : "error",
        report.conforms ? "Rehearsal passed" : "Rehearsal failed",
        report.detail,
      );
      void backups.reload(true);
    } catch (err) {
      toast("error", "Rehearsal did not run", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  async function browse(item: Backup, query = contentsQuery) {
    setBusy(`browse:${item.id}`);
    try {
      const result = await api<BackupContents>(
        `/backups/${item.id}/contents${qs({ limit: 400, q: query })}`,
      );
      setContents(result);
    } catch (err) {
      toast("error", "Archive could not be read", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  async function loadRetention() {
    try {
      setRetention(await api<RetentionPreview>("/backups/retention"));
    } catch (err) {
      toast("error", "Retention preview unavailable", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  async function applyRetention() {
    setBusy("retention");
    try {
      const result = await api<RetentionPreview>("/backups/retention", { method: "POST" });
      toast("success", `${result.removed ?? 0} old archive(s) removed`, `${bytes(result.freed ?? 0)} reclaimed.`);
      setRetention(result);
      void backups.reload(true);
    } catch (err) {
      toast("error", "Cleanup failed", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  async function openRestore(item: Backup) {
    setPreviewBusy(true);
    setBusy(`preview:${item.id}`);
    try {
      const result = await api<Preview>(`/backups/${item.id}/restore-preview`, { method: "POST", body: { filter: "" } });
      setPreview(result);
    } catch (err) {
      toast("error", "Restore preview unavailable", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
      setPreviewBusy(false);
    }
  }

  async function restore() {
    if (!preview) return;
    setBusy("restore");
    try {
      await api(`/backups/${preview.backup.id}/restore`, {
        method: "POST",
        body: { confirm_token: preview.confirm_token, root_id: preview.destination_root || "library" },
      });
      setPreview(null);
      toast("success", "Restore queued", "Aurora restores into a new folder and verifies the checksum first.");
      void jobs.reload(true);
    } catch (err) {
      toast("error", "Restore not started", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  async function remove() {
    if (!deleting) return;
    setBusy("delete");
    try {
      await api(`/backups/${deleting.id}`, { method: "DELETE" });
      toast("success", "Backup removed");
      setDeleting(null);
      void backups.reload(true);
    } catch (err) {
      toast("error", "Backup not removed", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">System</p>
          <h1>Backup Centre</h1>
          <p>Persistent, verified archives. Restores are previewed first and always land in a new folder.</p>
        </div>
        <div className="page-actions">
          <button className="btn" onClick={() => { void backups.reload(); void jobs.reload(); }}>
            <Icon name="refresh" size={15} /> Refresh
          </button>
        </div>
      </div>

      <section className="grid grid-3">
        <div className="glass panel">
          <div className="card-head"><div className="label">Archives</div><Icon name="backup" size={16} /></div>
          <div className="row" style={{ alignItems: "baseline", gap: 8 }}><b className="mono" style={{ fontSize: "1.9rem", fontWeight: 500 }}>{items.length}</b><span className="muted small">stored</span></div>
          <p className="tiny faint" style={{ marginTop: 8 }}>{verified} verified · {items.length - verified} awaiting verification</p>
        </div>
        <div className="glass panel">
          <div className="card-head"><div className="label">Size on disk</div><Icon name="layers" size={16} /></div>
          <div className="row" style={{ alignItems: "baseline", gap: 8 }}><b className="mono" style={{ fontSize: "1.9rem", fontWeight: 500 }}>{bytes(totalSize)}</b></div>
          <p className="tiny faint" style={{ marginTop: 8 }}>Archives live in your chosen destination. Same-disk copies are not disaster protection.</p>
        </div>
        <div className="glass panel">
          <div className="card-head"><div className="label">Destinations</div><Icon name="drive" size={16} /></div>
          <div className="stack" style={{ gap: 5 }}>
            {destinations.map((item) => (
              <div key={item.id} className="row" style={{ fontSize: ".8rem" }}>
                <Icon name={item.kind === "volume" ? "drive" : "layers"} size={14} />
                <span className="truncate grow">{item.name}</span>
                <Badge tone={item.available ? "ok" : "warn"}>{item.available ? "ready" : "read-only"}</Badge>
              </div>
            ))}
            {!destinations.length ? <span className="tiny faint">No destinations available.</span> : null}
          </div>
        </div>
      </section>

      {active.length ? (
        <div className="glass panel">
          <div className="card-head"><div className="label">Running now</div><Badge tone="info">{active.length}</Badge></div>
          {active.map((job) => (
            <div key={job.id} className="list-item">
              <span className="ico"><Icon name="backup" size={15} /></span>
              <div className="meta grow">
                <strong style={{ fontWeight: 540 }}>{job.title}</strong>
                <span>{job.message || job.state}</span>
                <div style={{ marginTop: 6 }}><div className="bar"><i style={{ width: `${job.progress}%` }} /></div></div>
              </div>
              <span className="when mono">{job.progress.toFixed(0)}%</span>
            </div>
          ))}
        </div>
      ) : null}

      <section className="grid grid-main">
        <div className="stack">
          <div className="glass panel">
            <div className="card-head">
              <div><div className="label">History</div><h2 style={{ marginTop: 4 }}>Your backups</h2></div>
              <Badge>{items.length}</Badge>
            </div>
            {backups.error ? <Callout tone="danger">{backups.error.message}</Callout> : null}
            {!items.length && !backups.loading ? (
              <Empty icon="backup" title="No backups yet">
                Create your first archive on the right. Aurora records every job and verifies the checksum before a restore.
              </Empty>
            ) : (
              items.map((item) => (
                <div className="backup-row" key={item.id}>
                  <div className="meta">
                    <div className="row wrap">
                      <strong>{item.label}</strong>
                      <Badge tone={backupTone(item.state)} dot>{item.state}</Badge>
                      {!item.exists ? <Badge tone="danger">archive missing</Badge> : null}
                    </div>
                    <span>{dateTime(item.created_at)} · {bytes(item.size_bytes)} · {item.file_count ?? 0} files · {item.destination_id}</span>
                    <span className="truncate" title={item.archive_path}>{item.archive_path}</span>
                    {item.error ? <span style={{ color: "var(--danger)" }}>{item.error}</span> : null}
                    <span className="tiny faint">locations: {item.roots?.join(", ") || "unknown"}</span>
                    {item.rehearsed_at ? (
                      <span className="tiny faint">
                        last rehearsal {dateTime(item.rehearsed_at)} · {item.rehearsal_state === "ok" ? "extracted cleanly" : "failed"}
                      </span>
                    ) : null}
                  </div>
                  <div className="backup-actions">
                    <button className="btn btn-sm" disabled={!item.exists || busy === `verify:${item.id}`} onClick={() => void verify(item)}>
                      {busy === `verify:${item.id}` ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="shieldCheck" size={13} />} Verify
                    </button>
                    <button className="btn btn-sm" disabled={!item.exists || busy === `rehearse:${item.id}`} onClick={() => void rehearse(item)} title="Extract a sample and compare it with the manifest">
                      {busy === `rehearse:${item.id}` ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="check" size={13} />} Rehearse
                    </button>
                    <button className="btn btn-sm" disabled={!item.exists} onClick={() => { setContentsQuery(""); void browse(item, ""); }} title="List what is inside without restoring">
                      <Icon name="search" size={13} /> Browse
                    </button>
                    <button className="btn btn-sm" disabled={!item.exists || busy === `preview:${item.id}`} onClick={() => void openRestore(item)}>
                      {previewBusy && busy === `preview:${item.id}` ? <Spinner size={13} /> : <Icon name="history" size={13} />} Restore
                    </button>
                    <button className="btn btn-sm btn-ghost" onClick={() => setDeleting(item)} aria-label={`Delete ${item.label}`}>
                      <Icon name="trash" size={14} />
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>

          {verification ? (
            <Callout tone={verification.checksum_ok && verification.readable ? "info" : "danger"} title={verification.checksum_ok && verification.readable ? "Integrity confirmed" : "Integrity check failed"}>
              Checksum {verification.checksum_ok ? "matches" : "does not match"} the recorded value · archive {verification.readable ? "readable" : "unreadable"} · {verification.members} entries.
              <div className="mono tiny" style={{ marginTop: 4, overflowWrap: "anywhere" }}>{verification.sha256}</div>
            </Callout>
          ) : null}

          {rehearsal ? (
            <Callout
              tone={rehearsal.conforms ? "info" : "danger"}
              title={rehearsal.conforms ? "Rehearsal passed — this archive restores" : "Rehearsal failed — do not rely on this archive"}
            >
              {rehearsal.detail} {rehearsal.checked > 0 ? `Checksum ${rehearsal.checksum_ok ? "matched" : "did not match"}; ${bytes(rehearsal.bytes)} extracted and discarded.` : ""}
              {rehearsal.files.length ? (
                <ul className="tiny" style={{ margin: "6px 0 0 16px", padding: 0 }}>
                  {rehearsal.files.map((file) => (
                    <li key={file.path}>
                      <span className="mono">{file.path}</span> · {bytes(file.bytes)} {file.ok ? "✓" : `✗ ${file.detail}`}
                    </li>
                  ))}
                </ul>
              ) : null}
            </Callout>
          ) : null}
        </div>

        <div className="stack">
          <div className="glass panel">
            <div className="card-head"><div className="label">New archive</div><Icon name="plus" size={16} /></div>
            <div className="stack">
              <div className="field">
                <label htmlFor="backup-label">Label</label>
                <input id="backup-label" type="text" value={label} maxLength={80} onChange={(event) => setLabel(event.target.value)} />
              </div>
              <div className="field">
                <label>Locations to include</label>
                <div className="stack" style={{ gap: 7 }}>
                  {(roots.data?.items ?? []).map((root) => (
                    <label key={root.id} className="check">
                      <input type="checkbox" checked={selectedRoots.includes(root.id)} onChange={() => toggleRoot(root.id)} />
                      <span>{root.name}<span className="faint tiny"> · {root.read_only ? "read-only" : "writable"}</span></span>
                    </label>
                  ))}
                  {!roots.data?.items.length ? <span className="tiny faint">No locations available.</span> : null}
                </div>
              </div>
              <div className="field">
                <label htmlFor="backup-dest">Destination</label>
                <select id="backup-dest" value={destination} onChange={(event) => setDestination(event.target.value)}>
                  {destinations.map((item) => (
                    <option key={item.id} value={item.id} disabled={!item.available}>{item.name}{item.available ? "" : " — unavailable"}</option>
                  ))}
                </select>
                {destinations.find((item) => item.id === destination)?.note ? <span className="hint">{destinations.find((item) => item.id === destination)?.note}</span> : null}
              </div>
              <div className="field">
                <label htmlFor="backup-excludes">Extra exclusions</label>
                <input id="backup-excludes" type="text" value={excludes} onChange={(event) => setExcludes(event.target.value)} placeholder="cache, *.tmp, node_modules (comma separated)" />
                <span className="hint">The trash, temporary uploads and Aurora's own archives are always excluded.</span>
              </div>
              <button className="btn btn-primary" onClick={() => void createBackup()} disabled={busy === "create" || !selectedRoots.length}>
                {busy === "create" ? <Icon name="refresh" size={15} className="spin" /> : <Icon name="backup" size={15} />} Create backup
              </button>
            </div>
          </div>

          <div className="glass panel">
            <div className="card-head">
              <div><div className="label">Retention</div><h2 style={{ marginTop: 4 }}>Old archives</h2></div>
              <Badge tone="info">keep {retention?.keep ?? "—"}</Badge>
            </div>
            <p className="tiny faint">
              After each successful backup Aurora deletes archives beyond the configured number, per destination.
              Only files it named itself are ever touched. This shows exactly what the policy would remove.
            </p>
            <div className="row wrap" style={{ gap: 8 }}>
              <button className="btn btn-sm" onClick={() => void loadRetention()} disabled={busy === "retention"}>
                <Icon name="search" size={13} /> Preview
              </button>
              <button
                className="btn btn-sm btn-danger"
                onClick={() => void applyRetention()}
                disabled={busy === "retention" || !retention?.removable}
              >
                <Icon name="trash" size={13} /> Clean up now
              </button>
            </div>
            {retention ? (
              <div className="stack" style={{ gap: 6, marginTop: 10 }}>
                <span className="tiny">
                  {retention.removable
                    ? `${retention.removable} archive(s) · ${bytes(retention.bytes)} would be removed.`
                    : "Nothing is beyond the policy right now."}
                </span>
                {retention.destinations.map((item) => (
                  <div key={item.id} className="tiny faint">
                    {item.name} · {item.count} archive(s), keep {item.keep}
                    {item.removable.length ? (
                      <span className="mono" style={{ display: "block", overflowWrap: "anywhere" }}>
                        {item.removable.slice(0, 5).map((entry) => entry.name).join(", ")}
                        {item.removable.length > 5 ? ` +${item.removable.length - 5} more` : ""}
                      </span>
                    ) : null}
                  </div>
                ))}
              </div>
            ) : null}
          </div>

          <Callout tone="warn" title="Restores never overwrite silently">
            Aurora writes a restore into a new timestamped folder, then verifies the archive checksum before extracting. A checksum proves integrity, not that you backed up the right files.
          </Callout>
        </div>
      </section>

      {contents ? (
        <Modal
          title={`Inside · ${contents.backup.label}`}
          subtitle={`${contents.matched} of ${contents.total} files · ${bytes(contents.bytes)} · ${contents.manifest ? "read from the manifest" : "read from the archive"}`}
          onClose={() => setContents(null)}
          icon="layers"
          wide
          footer={<button className="btn" onClick={() => setContents(null)}>Close</button>}
        >
          <div className="stack">
            <div className="row wrap" style={{ gap: 8 }}>
              <label className="searchbox grow" style={{ gap: 7 }}>
                <Icon name="search" size={14} />
                <input
                  type="search"
                  value={contentsQuery}
                  onChange={(event) => setContentsQuery(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") void browse({ id: contents.backup.id } as Backup, contentsQuery);
                  }}
                  placeholder="Filter by path…"
                  aria-label="Filter archive contents"
                  style={{ border: 0, background: "transparent", minHeight: 0, padding: 0 }}
                />
              </label>
              <button className="btn btn-sm" onClick={() => void browse({ id: contents.backup.id } as Backup, contentsQuery)}>
                Filter
              </button>
            </div>
            <div className="row wrap" style={{ gap: 8 }}>
              {contents.folders.map((folder) => (
                <Badge key={folder.name} tone="neutral">
                  {folder.name} · {folder.files} file{folder.files === 1 ? "" : "s"} · {bytes(folder.bytes)}
                </Badge>
              ))}
            </div>
            <div className="restore-tree">
              {contents.entries.map((entry) => (
                <span key={entry.path} className="node">
                  <Icon name="file" size={12} />
                  <span className="p">{entry.path}</span>
                  {entry.size !== null ? <span className="tag">{bytes(entry.size)}</span> : null}
                </span>
              ))}
              {!contents.entries.length ? <span className="faint">Nothing in this archive matches that filter.</span> : null}
            </div>
            {contents.truncated ? (
              <span className="tiny faint">Showing {contents.shown} of {contents.matched}. Narrow the filter to see the rest.</span>
            ) : null}
            <Callout>This is a read-only listing. Nothing was extracted, restored or changed.</Callout>
          </div>
        </Modal>
      ) : null}

      {preview ? (
        <Modal
          title={`Restore preview · ${preview.backup.label}`}
          subtitle={`${preview.matched} of ${preview.total} files selected · destination ${preview.destination}`}
          onClose={() => setPreview(null)}
          icon="history"
          wide
          footer={
            <>
              <button className="btn" onClick={() => setPreview(null)}>Cancel</button>
              <button className="btn btn-primary" onClick={() => void restore()} disabled={busy === "restore" || !preview.matched}>
                {busy === "restore" ? <Icon name="refresh" size={14} className="spin" /> : <Icon name="download" size={14} />} Restore {preview.matched} files
              </button>
            </>
          }
        >
          <div className="stack">
            <Callout title="Review before restoring">
              Restoring writes into <span className="mono">{preview.destination}</span>. Existing files are not overwritten: {preview.overwrites} collisions would occur and {preview.conflicts.length} path conflicts were detected.
            </Callout>
            <div className="restore-tree">
              {preview.files.map((file) => (
                <span key={file.path} className="node"><Icon name="file" size={12} /><span className="p">{file.path}</span>{file.size ? <span className="tag">{bytes(file.size)}</span> : null}</span>
              ))}
              {!preview.files.length ? <span className="faint">The manifest contains no file entries.</span> : null}
            </div>
            {preview.truncated ? <span className="tiny faint">Showing the first 200 entries of {preview.matched}.</span> : null}
            <p className="tiny faint">{preview.notes.join(" ")} Confirmation expires in {preview.expires_in} seconds.</p>
          </div>
        </Modal>
      ) : null}

      {deleting ? (
        <Modal
          title={`Delete “${deleting.label}”?`}
          subtitle="This removes the archive from disk. Your original files are untouched."
          onClose={() => setDeleting(null)}
          icon="trash"
          footer={<><button className="btn" onClick={() => setDeleting(null)}>Cancel</button><button className="btn btn-danger" onClick={() => void remove()} disabled={busy === "delete"}>Delete archive</button></>}
        >
          <p className="small muted">{relative(deleting.created_at)} · {bytes(deleting.size_bytes)} · {deleting.file_count ?? 0} files. This cannot be undone — Aurora does not keep a second copy of a deleted backup.</p>
        </Modal>
      ) : null}
    </div>
  );
}
