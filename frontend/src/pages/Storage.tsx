import { useMemo, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, Bar, Callout, Empty, Modal, Ring, Switch, useToast } from "../components/ui";
import { api, ApiError, qs } from "../lib/api";
import { bytes, dateTime } from "../lib/format";
import { useApi } from "../lib/hooks";
import { DuplicatesPanel, GrowthPanel } from "../components/StorageExtras";
import type { FileInventory, Root, StorageSummary, Volume } from "../lib/types";

type Overview = StorageSummary & {
  platform: {
    hostname: string;
    os_name: string;
    kernel: string;
    machine: string;
    linux: boolean;
    can_mount: boolean;
    helper_present: boolean;
    helper_enabled: boolean;
    capability_notes: string[];
  };
  policy: {
    auto_mount_default: boolean;
    destructive_operations: string;
    supported_filesystems: string[];
    roles: string[];
    scope_policy: string;
    media_roots: string[];
  };
};

const ROLE_LABEL: Record<string, string> = {
  general: "General", media: "Media", backups: "Backups", projects: "Projects", archive: "Archive",
};

function stateTone(state: string, approved: boolean): "ok" | "warn" | "danger" | "accent" | "neutral" {
  if (state === "mounted") return "ok";
  if (state === "error") return "danger";
  if (state === "unmounted" || state === "detected") return approved ? "accent" : "neutral";
  if (state === "busy" || state === "missing") return "warn";
  return "neutral";
}

export function Storage() {
  const toast = useToast();
  const { data, error, loading, reload, setData } = useApi<Overview>("/storage", { poll: 10000 });
  const [filter, setFilter] = useState<"all" | "external" | "mounted" | "approved">("all");
  const [scanning, setScanning] = useState(false);
  const [editing, setEditing] = useState<Volume | null>(null);
  const [confirmEject, setConfirmEject] = useState<Volume | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [form, setForm] = useState({ label: "", role: "general", approved: true, auto_mount: true, read_only: false });
  const roots = useApi<{ items: Root[] }>("/files/roots");
  const [auditRoot, setAuditRoot] = useState("library");
  const [audit, setAudit] = useState<FileInventory | null>(null);
  const [auditBusy, setAuditBusy] = useState(false);
  const [auditError, setAuditError] = useState("");

  const volumes = useMemo(() => {
    const items = data?.volumes ?? [];
    switch (filter) {
      case "external": return items.filter((volume) => !volume.system);
      case "mounted": return items.filter((volume) => volume.state === "mounted");
      case "approved": return items.filter((volume) => volume.approved);
      default: return items;
    }
  }, [data?.volumes, filter]);

  async function runAudit() {
    setAuditBusy(true);
    setAuditError("");
    try {
      const result = await api<FileInventory>(
        `/files/inventory${qs({ root_id: auditRoot, largest: 15, folders: 10 })}`,
      );
      setAudit(result);
    } catch (err) {
      setAuditError(err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setAuditBusy(false);
    }
  }

  function openEdit(volume: Volume) {
    setEditing(volume);
    setForm({
      label: volume.label_override,
      role: volume.role || "general",
      approved: volume.approved,
      auto_mount: volume.auto_mount,
      read_only: volume.read_only,
    });
  }

  async function run(key: string, path: string, body: unknown | undefined, success: string) {
    setBusy(key);
    try {
      await api(path, { method: "POST", body });
      toast("success", success);
      void reload(true);
    } catch (err) {
      toast("error", "Action did not complete", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  // A plain reload can be served from the short discovery cache, so an explicit
  // rescan asks the API for a fresh kernel enumeration instead.
  async function rescan() {
    setScanning(true);
    try {
      const result = await api<Overview>("/storage?fresh=1");
      setData(result);
      toast("success", "Scan complete", result.count === 0
        ? "No mass-storage devices are connected."
        : `${result.count} device${result.count === 1 ? "" : "s"} detected.`);
    } catch (err) {
      toast("error", "Scan failed", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setScanning(false);
    }
  }

  async function saveApproval() {
    if (!editing) return;
    setBusy("approve");
    try {
      await api(`/storage/devices/${encodeURIComponent(editing.stable_id)}/approve`, {
        method: "POST",
        body: { ...form, label: form.label.trim() },
      });
      toast("success", form.approved ? "Device policy saved" : "Approval removed", `${editing.display_name} · ${form.approved ? "approved" : "unapproved"}`);
      setEditing(null);
      void reload(true);
    } catch (err) {
      toast("error", "Policy not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">System</p>
          <h1>Storage</h1>
          <p>
            Plug-in drives only: USB drives, SD/eMMC cards and other removable devices, plus anything already
            mounted under /media. Nothing is mounted until you approve it, and an internal disk never appears
            here at all. Aurora never formats, repartitions or erases storage.
          </p>
        </div>
        <div className="page-actions">
          <button className="btn" onClick={() => void rescan()} disabled={scanning}>
            <Icon name="refresh" size={15} className={scanning ? "spin" : undefined} /> {scanning ? "Scanning…" : "Rescan"}
          </button>
        </div>
      </div>

      {error ? (
        <Callout tone="danger" title="Storage discovery is unavailable">{error.message}</Callout>
      ) : null}

      {data ? (
        <>
          {/** mount support */}
          {!data.mount_supported ? (
            <Callout tone="warn" title="Mounting is gated on this host">
              {data.mount_reason || "The privileged helper is not available."} Discovery, approvals and the Vault still work. Install the allowlisted helper on the Orange Pi to mount volumes.
            </Callout>
          ) : null}

          {data.demo_mode ? (
            <Callout title="Demo mode is on">
              These volumes are labelled demo data and never touch real devices. Set <span className="mono">AURORA_DEMO=0</span> for production.
            </Callout>
          ) : null}

          <section className="grid grid-3">
            <div className="glass panel">
              <div className="card-head"><div className="label">Combined capacity</div><Badge tone="info">Navigation only</Badge></div>
              <div className="volume-total">
                <Ring value={data.capacity && data.used !== null ? (data.used / data.capacity) * 100 : null} size={86} label="of volumes" />
                <div className="stack" style={{ gap: 4 }}>
                  <b className="mono" style={{ fontSize: "1.15rem", fontWeight: 500 }}>{bytes(data.used)} <span className="faint" style={{ fontSize: ".8rem" }}>used</span></b>
                  <span className="small muted">{bytes(data.capacity)} across {data.count} volume{data.count === 1 ? "" : "s"}</span>
                  <span className="tiny faint">Each volume stays separate — this is not a merged filesystem.</span>
                </div>
              </div>
            </div>
            <div className="glass panel">
              <div className="card-head"><div className="label">Mounted</div><Badge tone={data.mounted ? "ok" : "neutral"}>{data.mounted} active</Badge></div>
              <div className="row" style={{ alignItems: "baseline", gap: 8 }}>
                <b className="mono" style={{ fontSize: "1.9rem", fontWeight: 500 }}>{data.mounted}</b>
                <span className="muted small">of {data.count} discovered</span>
              </div>
              {data.mounted_external ? (
                <>
                  <div className="divider" />
                  <span className="tiny faint">
                    {data.mounted_external} more mounted by the system outside Aurora — take one over to bring it in.
                  </span>
                </>
              ) : null}
              <div className="divider" />
              <div className="row wrap">
                <Badge tone="accent">{data.approved} approved</Badge>
                <Badge tone="warn">{Math.max(0, data.count - data.approved)} awaiting review</Badge>
                {data.read_only ? (
                  <Badge tone="warn" dot title="Mounted, but Aurora cannot save files to them">
                    {data.read_only} read-only for Aurora
                  </Badge>
                ) : null}
              </div>
            </div>
            <div className="glass panel">
              <div className="card-head"><div className="label">Safety policy</div><Icon name="shield" size={16} /></div>
              <div className="stack" style={{ gap: 7, fontSize: ".82rem" }}>
                <span className="row"><Icon name="ban" size={14} /> Formatting and repartitioning disabled</span>
                <span className="row"><Icon name="lock" size={14} /> Unknown drives remain unmounted</span>
                <span className="row"><Icon name="check" size={14} /> Manual mount by default</span>
              </div>
              <p className="tiny faint" style={{ marginTop: 10 }}>Supported: {data.policy.supported_filesystems.join(", ") || "none detected"}</p>
            </div>
          </section>

          <GrowthPanel />

          <div className="row wrap">
            <div className="chip-row">
              {([
                ["all", `All (${data.volumes.length})`],
                ["external", "External"],
                ["mounted", "Mounted"],
                ["approved", "Approved"],
              ] as const).map(([key, label]) => (
                <button key={key} className={`chip ${filter === key ? "active" : ""}`} onClick={() => setFilter(key)}>{label}</button>
              ))}
            </div>
            <span className="tiny faint right mono" style={{ minWidth: 0, overflowWrap: "anywhere" }}>
              scope · plug-in mass storage only · mount root · {data.mount_root}
            </span>
          </div>

          {!volumes.length ? (
            <div className="glass panel">
              <Empty icon="drive" title={data.count === 0 ? "No drives detected" : "Nothing matches this filter"}>
                {data.count === 0
                  ? "No plug-in drives are connected. Plug in a USB drive or SD card and rescan — nothing is mounted or written automatically. Internal disks are never listed."
                  : "Choose another filter to see the other volumes."}
              </Empty>
            </div>
          ) : (
            <section className="grid grid-auto">
              {volumes.map((volume) => {
                const actionKey = `mount:${volume.stable_id}`;
                const mountable = data.mount_supported && volume.approved && !volume.system;
                return (
                  <article className="glass device-card" data-state={volume.state} key={volume.stable_id}>
                    <div className="dev-head">
                      <span className="dev-icon"><Icon name={volume.removable ? "plug" : "drive"} size={20} /></span>
                      <div className="dev-title grow">
                        <strong>{volume.display_name}</strong>
                        <span>{volume.device || volume.stable_id}</span>
                        <div className="row wrap" style={{ gap: 5, marginTop: 4 }}>
                          <Badge tone={stateTone(volume.state, volume.approved)} dot>{volume.state}</Badge>
                          {volume.read_only ? <Badge>read-only</Badge> : null}
                          {volume.system ? <Badge tone="info">system</Badge> : null}
                          {volume.demo ? <Badge tone="warn">demo</Badge> : null}
                        </div>
                      </div>
                      {volume.approved ? <Icon name="shieldCheck" size={17} /> : null}
                    </div>

                    <div className="cap">
                      <Bar value={volume.percent} tone={(volume.percent ?? 0) > 92 ? "danger" : (volume.percent ?? 0) > 80 ? "warn" : "accent"} label={`${volume.display_name} capacity usage`} />
                      <div className="txt">
                        <span>{volume.size ? `${bytes(volume.used)} of ${bytes(volume.size)}` : "Capacity unavailable"}</span>
                        <span>{volume.percent === null ? "—" : `${volume.percent.toFixed(0)}%`}</span>
                      </div>
                    </div>

                    <div className="specs">
                      <div><span>Filesystem</span><b>{volume.fstype || "unknown"}{volume.fsver ? ` ${volume.fsver}` : ""}</b></div>
                      <div><span>Transport</span><b>{volume.transport || "unknown"}</b></div>
                      <div><span>Model</span><b title={volume.model}>{volume.model || "unavailable"}</b></div>
                      <div><span>Identity</span><b title={volume.identity_source}>{volume.identity_source || "path only"}</b></div>
                      <div><span>Role</span><b>{ROLE_LABEL[volume.role] ?? volume.role}</b></div>
                      <div><span>Mounted at</span><b title={volume.mountpoint ?? ""}>{volume.mountpoint ?? "not mounted"}</b></div>
                    </div>

                    {volume.warnings.length ? (
                      <div className="stack" style={{ gap: 4 }}>
                        {volume.warnings.map((warning) => (
                          <span key={warning} className="tiny row" style={{ color: "var(--warn)", alignItems: "flex-start" }}>
                            <Icon name="alert" size={13} /> {warning}
                          </span>
                        ))}
                      </div>
                    ) : null}

                    {volume.state === "mounted-external" ? (
                      <Callout>
                        {volume.capabilities?.reason ?? "Mounted by the system outside Aurora."}
                      </Callout>
                    ) : null}

                    {volume.mountpoint && volume.access?.checked ? (
                      <div className="stack" style={{ gap: 5 }}>
                        <span className="row wrap" style={{ gap: 6 }}>
                          <Badge tone={volume.access.write ? "ok" : "warn"} dot>
                            {volume.access.write
                              ? "Aurora can read and write"
                              : volume.access.read
                                ? "read-only for Aurora"
                                : "Aurora cannot read this drive"}
                          </Badge>
                          {volume.access.owner ? (
                            <span className="tiny faint mono">owner {volume.access.owner} · {volume.access.mode}</span>
                          ) : null}
                        </span>
                        {volume.access.reason ? (
                          <span className="tiny" style={{ color: "var(--warn)", lineHeight: 1.45 }}>
                            {volume.access.reason}
                          </span>
                        ) : null}
                      </div>
                    ) : null}

                    <div className="dev-actions">
                      {volume.capabilities?.adopt ? (
                        <button
                          className="btn btn-sm btn-primary"
                          disabled={busy === actionKey}
                          title="Unmount it where the system put it, then mount it under Aurora's mount root"
                          onClick={() => void run(actionKey, `/storage/volumes/${encodeURIComponent(volume.stable_id)}/adopt`, undefined, `${volume.display_name} is now managed by Aurora`)}
                        >
                          {busy === actionKey ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="plug" size={13} />} Take over
                        </button>
                      ) : volume.state !== "mounted-external" ? (
                        <button
                          className="btn btn-sm btn-primary"
                          disabled={!mountable || busy === actionKey}
                          title={!volume.approved ? "Approve this device before mounting" : !data.mount_supported ? "Privileged helper unavailable" : ""}
                          onClick={() => void run(actionKey, `/storage/volumes/${encodeURIComponent(volume.stable_id)}/mount`, undefined, `${volume.display_name} mounted`)}
                        >
                          {busy === actionKey ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="plug" size={13} />} Mount
                        </button>
                      ) : null}
                      {volume.capabilities?.unmount ? (
                        <button
                          className="btn btn-sm"
                          disabled={busy === actionKey}
                          title={volume.state === "mounted-external" ? "Release the system's mount without taking it over" : "Unmount from Aurora's mount root"}
                          onClick={() => void run(actionKey, `/storage/volumes/${encodeURIComponent(volume.stable_id)}/unmount`, undefined, `${volume.display_name} unmounted`)}
                        >
                          {busy === actionKey ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="eject" size={13} />} Unmount
                        </button>
                      ) : null}
                      {volume.mountpoint && volume.read_only && volume.approved ? (
                        <button
                          className="btn btn-sm"
                          disabled={busy === `access:${volume.stable_id}`}
                          title="Unmount and mount again read/write, so Aurora can save files here"
                          onClick={() => void run(
                            `access:${volume.stable_id}`,
                            `/storage/volumes/${encodeURIComponent(volume.stable_id)}/access`,
                            { read_only: false },
                            `${volume.display_name} is now read/write`,
                          )}
                        >
                          {busy === `access:${volume.stable_id}` ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="edit" size={13} />} Allow writes
                        </button>
                      ) : null}
                      {volume.mountpoint && !volume.read_only && volume.access?.write === false ? (
                        <>
                          <button
                            className="btn btn-sm"
                            disabled={busy === `grant:${volume.stable_id}`}
                            title="Give Aurora's service user ownership of the drive's top folder"
                            onClick={() => void run(
                              `grant:${volume.stable_id}`,
                              `/storage/volumes/${encodeURIComponent(volume.stable_id)}/grant-access`,
                              { recursive: false },
                              `Write access repaired on ${volume.display_name}`,
                            )}
                          >
                            {busy === `grant:${volume.stable_id}` ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="shieldCheck" size={13} />} Fix write access
                          </button>
                          <button
                            className="btn btn-sm btn-ghost"
                            disabled={busy === `grantAll:${volume.stable_id}`}
                            title="Also repair every existing folder on the drive (can take a while)"
                            onClick={() => void run(
                              `grantAll:${volume.stable_id}`,
                              `/storage/volumes/${encodeURIComponent(volume.stable_id)}/grant-access`,
                              { recursive: true },
                              `Ownership repaired across ${volume.display_name}`,
                            )}
                          >
                            {busy === `grantAll:${volume.stable_id}` ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="folder" size={13} />} All folders
                          </button>
                        </>
                      ) : null}
                      <button className="btn btn-sm" onClick={() => openEdit(volume)}>
                        <Icon name="settings" size={13} /> Policy
                      </button>
                      {volume.state === "mounted" && volume.capabilities?.eject ? (
                        <button className="btn btn-sm btn-ghost" onClick={() => setConfirmEject(volume)} title="Unmount and power down">
                          <Icon name="eject" size={13} /> Eject
                        </button>
                      ) : null}
                    </div>
                  </article>
                );
              })}
            </section>
          )}

          <section className="glass panel">
            <div className="card-head"><div className="label">Device details</div><Badge tone="info">Read-only discovery</Badge></div>
            <dl className="kv">
              <dt>Host</dt><dd>{data.platform.hostname} · {data.platform.machine}</dd>
              <dt>Platform</dt><dd>{data.platform.os_name} · kernel {data.platform.kernel}</dd>
              <dt>Discovery</dt>
              <dd>
                {data.platform.linux
                  ? "lsblk + kernel mount tables · plug-in mass storage only"
                  : "unsupported host — no block devices assumed"}
              </dd>
              <dt>Approved policy</dt><dd>{data.policy.auto_mount_default ? "auto-mount allowed" : "manual mount only"} · destructive operations {data.policy.destructive_operations}</dd>
            </dl>
            {data.discovery ? (
              <div className="stack" style={{ gap: 5, marginTop: 12 }}>
                {data.discovery.count ? (
                  <>
                    <span className="label">Ignored on purpose · {data.discovery.count}</span>
                    {data.discovery.groups.map((group) => (
                      <span key={group.kind} className="tiny faint">
                        {group.kind} × {group.count} — {group.examples.join(", ")}
                      </span>
                    ))}
                  </>
                ) : (
                  <span className="tiny faint">Nothing else on this host needed ignoring.</span>
                )}
                {data.discovery.filtered_count ? (
                  <>
                    <span className="label" style={{ marginTop: 6 }}>
                      Left out by the scope · {data.discovery.filtered_count}
                    </span>
                    {(data.discovery.filtered ?? []).map((group) => (
                      <span key={group.kind} className="tiny faint">
                        {group.kind} × {group.count} — {group.examples.join(", ")}
                      </span>
                    ))}
                    <span className="tiny faint">
                      Internal disks and other non-plug-in devices are left out entirely and never mounted by Aurora.
                    </span>
                  </>
                ) : null}
                <p className="tiny faint" style={{ margin: "4px 0 0" }}>{data.discovery.policy}</p>
                {data.discovery.scope_policy ? (
                  <p className="tiny faint" style={{ margin: 0 }}>{data.discovery.scope_policy}</p>
                ) : null}
              </div>
            ) : null}
            {data.platform.capability_notes?.length ? (
              <ul className="tiny faint" style={{ margin: "12px 0 0 16px", padding: 0 }}>
                {data.platform.capability_notes.map((item) => <li key={item}>{item}</li>)}
              </ul>
            ) : null}
          </section>
        </>
      ) : loading ? (
        <div className="glass panel"><div className="empty"><Icon name="refresh" size={20} className="spin" /><span>Discovering storage…</span></div></div>
      ) : null}

      <div className="glass panel">
        <div className="card-head">
          <div>
            <div className="label">Space audit</div>
            <h2 style={{ marginTop: 4 }}>What is using the space</h2>
          </div>
          <div className="row wrap" style={{ gap: 8 }}>
            <select
              value={auditRoot}
              onChange={(event) => { setAuditRoot(event.target.value); setAudit(null); }}
              aria-label="Location to audit"
              style={{ width: "auto" }}
            >
              {(roots.data?.items ?? [{ id: "library", name: "Aurora Library", path: "", kind: "library", read_only: false, note: "" }]).map((item) => (
                <option key={item.id} value={item.id}>{item.name}</option>
              ))}
            </select>
            <button className="btn btn-sm" onClick={() => void runAudit()} disabled={auditBusy}>
              <Icon name="search" size={14} className={auditBusy ? "spin" : ""} /> {audit ? "Scan again" : "Scan"}
            </button>
          </div>
        </div>
        <p className="tiny faint">
          An on-demand walk of up to 40,000 files, counting what is really on the disk: every file it read, the biggest ones, and the total per folder.
          It reads no file contents and changes nothing.
        </p>
        {auditError ? <Callout tone="danger" title="The audit did not finish">{auditError}</Callout> : null}
        {!audit && !auditBusy ? (
          <Empty icon="layers" title="Nothing scanned yet">
            Choose a location and scan it to see where the space went — useful before deciding what to back up or move.
          </Empty>
        ) : null}
        {auditBusy ? <div className="empty"><Icon name="refresh" size={20} className="spin" /><span>Counting files…</span></div> : null}
        {audit ? (
          <>
            <div className="row wrap" style={{ gap: 8, margin: "4px 0 12px" }}>
              <Badge tone="accent">{audit.files.toLocaleString()} files</Badge>
              <Badge tone="info">{bytes(audit.bytes)}</Badge>
              {audit.truncated ? <Badge tone="warn">partial: stopped at the file limit</Badge> : null}
              {audit.unreadable ? <Badge tone="warn">{audit.unreadable} unreadable</Badge> : null}
            </div>
            <div className="grid grid-2">
              <div className="stack" style={{ gap: 8 }}>
                <h3>Biggest files</h3>
                {!audit.largest.length ? <p className="tiny faint">Nothing counted in this location.</p> : (
                  <div className="list">
                    {audit.largest.map((item) => (
                      <div className="list-item" key={item.path}>
                        <span className="ico"><Icon name="file" size={15} /></span>
                        <div className="meta">
                          <strong className="truncate" title={item.path}>{item.path}</strong>
                          <span>{bytes(item.size)}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
              <div className="stack" style={{ gap: 8 }}>
                <h3>Heaviest folders</h3>
                {!audit.folders.length ? <p className="tiny faint">Nothing counted in this location.</p> : (
                  <div className="list">
                    {audit.folders.map((item) => (
                      <div className="list-item" key={item.name}>
                        <span className="ico"><Icon name="folder" size={15} /></span>
                        <div className="meta grow">
                          <strong className="truncate" title={item.name}>{item.name === "." ? "Files in this folder" : item.name}</strong>
                          <span>{item.files.toLocaleString()} file{item.files === 1 ? "" : "s"} · {bytes(item.bytes)}</span>
                        </div>
                        <span className="right" style={{ minWidth: 92 }}>
                          <Bar value={audit.bytes ? (item.bytes / audit.bytes) * 100 : 0} label={`${item.name} share`} />
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </>
        ) : null}
      </div>

      <DuplicatesPanel roots={roots.data?.items ?? []} />

      {editing ? (
        <Modal
          title={`Policy for ${editing.display_name}`}
          subtitle="Saved against the stable identity, revalidated before every mount."
          onClose={() => setEditing(null)}
          icon="shield"
          footer={
            <>
              <button className="btn" onClick={() => setEditing(null)}>Cancel</button>
              <button className="btn btn-primary" onClick={() => void saveApproval()} disabled={busy === "approve"}>
                {busy === "approve" ? <Icon name="refresh" size={14} className="spin" /> : <Icon name="save" size={14} />} Save policy
              </button>
            </>
          }
        >
          <div className="stack">
            <div className="setting-row">
              <div className="info"><strong>Approve this device</strong><span>Only approved devices can be mounted by Aurora.</span></div>
              <Switch checked={form.approved} onChange={(value) => setForm({ ...form, approved: value })} label="Approve device" />
            </div>
            <div className="setting-row">
              <div className="info"><strong>Mount read-only</strong><span>Recommended. Writes can be enabled later by changing this policy.</span></div>
              <Switch checked={form.read_only} onChange={(value) => setForm({ ...form, read_only: value })} label="Mount read-only" />
            </div>
            <div className="setting-row">
              <div className="info"><strong>Auto-mount on connect</strong><span>Off by default. Only this exact stable identity will be mounted.</span></div>
              <Switch checked={form.auto_mount} onChange={(value) => setForm({ ...form, auto_mount: value })} label="Auto-mount" />
            </div>
            <div className="form-grid">
              <div className="field">
                <label htmlFor="label">Custom label</label>
                <input id="label" type="text" value={form.label} maxLength={64} onChange={(event) => setForm({ ...form, label: event.target.value })} placeholder="e.g. Studio SSD" />
              </div>
              <div className="field">
                <label htmlFor="role">Role</label>
                <select id="role" value={form.role} onChange={(event) => setForm({ ...form, role: event.target.value })}>
                  {Object.entries(ROLE_LABEL).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </div>
            </div>
            <dl className="kv" style={{ marginTop: 4 }}>
              <dt>Stable identity</dt><dd>{editing.stable_id}</dd>
              <dt>Device path</dt><dd>{editing.device || "unavailable"}</dd>
              <dt>Capacity</dt><dd>{bytes(editing.size)}</dd>
              <dt>Last seen</dt><dd>{dateTime(new Date().toISOString())}</dd>
            </dl>
            <Callout>
              Aurora will never format, repartition or repair this device. Unknown devices stay unmounted, and a failed read-only mount never falls back to writable.
            </Callout>
          </div>
        </Modal>
      ) : null}

      {confirmEject ? (
        <Modal
          title={`Eject ${confirmEject.display_name}?`}
          subtitle="Only offered when the volume supports a safe eject."
          onClose={() => setConfirmEject(null)}
          icon="eject"
          footer={
            <>
              <button className="btn" onClick={() => setConfirmEject(null)}>Cancel</button>
              <button
                className="btn btn-primary"
                onClick={() => {
                  const volume = confirmEject;
                  setConfirmEject(null);
                  void run(`eject:${volume.stable_id}`, `/storage/volumes/${encodeURIComponent(volume.stable_id)}/eject`, undefined, `${volume.display_name} ejected`);
                }}
              >
                Unmount and eject
              </button>
            </>
          }
        >
          <p className="small muted">
            Aurora will unmount the volume gracefully and ask the device to power down. If it is busy, the eject is refused — no forced unmount is attempted.
          </p>
        </Modal>
      ) : null}
    </div>
  );
}
