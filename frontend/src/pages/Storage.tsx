import { useMemo, useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, Bar, Callout, Empty, Ring, Switch, useToast } from "../components/ui";
import { api, ApiError, qs } from "../lib/api";
import { bytes, dateTime } from "../lib/format";
import { useApi } from "../lib/hooks";
import { DuplicatesPanel, GrowthPanel } from "../components/StorageExtras";
import type { FileInventory, Root, StorageDiagnostics, StorageEvent, StorageSettings, StorageSummary } from "../lib/types";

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

function stateTone(state: string): "ok" | "warn" | "danger" | "accent" | "neutral" {
  if (state === "mounted") return "ok";
  if (state === "read-only") return "accent";
  if (state === "error") return "danger";
  if (state === "busy" || state === "missing") return "warn";
  return "neutral";
}

export function Storage() {
  const toast = useToast();
  const { data, error, loading, reload, setData } = useApi<Overview>("/storage", { poll: 10000 });
  const [filter, setFilter] = useState<"all" | "external" | "mounted">("all");
  const [scanning, setScanning] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const roots = useApi<{ items: Root[] }>("/files/roots");
  const events = useApi<{ items: StorageEvent[] }>("/storage/events?limit=20", { poll: 30000 });
  const [diagnostics, setDiagnostics] = useState<StorageDiagnostics | null>(null);
  const [diagBusy, setDiagBusy] = useState(false);
  const [auditRoot, setAuditRoot] = useState("library");
  const [audit, setAudit] = useState<FileInventory | null>(null);
  const [auditBusy, setAuditBusy] = useState(false);
  const [auditError, setAuditError] = useState("");

  const volumes = useMemo(() => {
    const items = data?.volumes ?? [];
    switch (filter) {
      case "external": return items.filter((volume) => !volume.system);
      case "mounted": return items.filter((volume) => Boolean(volume.mountpoint));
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

  async function run(key: string, path: string, body: unknown | undefined, success: string) {
    setBusy(key);
    try {
      const result = await api<{ message?: string } | null>(path, { method: "POST", body });
      toast("success", result && typeof result === "object" && result.message ? result.message : success);
      void reload(true);
      void roots.reload(true);
    } catch (err) {
      toast("error", "Action did not complete", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  // A plain reload can be served from the short discovery cache, so an explicit
  // rescan asks the API for a fresh kernel enumeration instead.
  async function setSetting(name: keyof StorageSettings, value: boolean, success: string) {
    await run(`setting:${name}`, "/storage/settings", { [name]: value }, success);
  }

  async function runDiagnostics() {
    setDiagBusy(true);
    try {
      const result = await api<StorageDiagnostics>("/storage/diagnostics");
      setDiagnostics(result);
    } catch (err) {
      toast("error", "Diagnostics did not finish", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setDiagBusy(false);
    }
  }

  async function backupConfig() {
    setBusy("backup-config");
    try {
      const result = await api<{ path: string }>("/storage/config/backup", { method: "POST" });
      toast("success", "Storage configuration backed up", result.path);
    } catch (err) {
      toast("error", "Backup did not complete", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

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

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">System</p>
          <h1>Storage Manager</h1>
          <p>
            Plug in a USB drive or SD card: Aurora finds it and mounts it by itself, remembers each drive by its
            UUID and keeps the same mount path across reboots. If the computer desktop already mounted the drive
            (for example in the media folder), it appears here too: tap Use for Aurora Library to make it the
            Vault and the Library. Internal disks never appear here, and Aurora never formats, repartitions or
            erases storage. When the external drive is missing, writes to the system disk are blocked.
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
              {data.mount_reason || "The privileged helper is not available."} Discovery and the Vault still work. Install the allowlisted helper on the Pi to mount volumes.
            </Callout>
          ) : null}

          {data.demo_mode ? (
            <Callout title="Demo mode is on">
              These volumes are labelled demo data and never touch real devices. Set <span className="mono">AURORA_DEMO=0</span> for production.
            </Callout>
          ) : null}

          <section className="glass panel">
            <div className="card-head">
              <div>
                <div className="label">Storage Manager settings</div>
                <h2 style={{ marginTop: 4 }}>Automatic behaviour</h2>
              </div>
              <button className="btn btn-sm" onClick={() => void backupConfig()} disabled={busy === "backup-config"}>
                <Icon name={busy === "backup-config" ? "refresh" : "shield"} size={14} className={busy === "backup-config" ? "spin" : undefined} /> Back up configuration
              </button>
            </div>
            <p className="tiny faint">
              Changes are saved by drive identity and backed up to a small JSON file under backups/storage-config before
              they are applied. The backup includes the saved drives and a copy of /etc/fstab.
            </p>
            <div className="grid grid-3">
              <div className="stack" style={{ gap: 5 }}>
                <span className="row" style={{ gap: 8 }}>
                  <Switch
                    checked={data.settings?.automount_enabled ?? true}
                    disabled={busy === "setting:automount_enabled"}
                    label="Mount plug-in drives automatically"
                    onChange={(checked) => void setSetting("automount_enabled", checked, `Auto-mount is now ${checked ? "on" : "off"}`)}
                  />
                  <b style={{ fontWeight: 540 }}>Mount plug-in drives automatically</b>
                </span>
                <span className="tiny faint">When off, a connected drive waits until you press Mount. Manual mounts still work.</span>
              </div>
              <div className="stack" style={{ gap: 5 }}>
                <span className="row" style={{ gap: 8 }}>
                  <Switch
                    checked={data.settings?.auto_repair_enabled ?? true}
                    disabled={busy === "setting:auto_repair_enabled"}
                    label="Repair drive permissions automatically"
                    onChange={(checked) => void setSetting("auto_repair_enabled", checked, `Permission repair is now ${checked ? "on" : "off"}`)}
                  />
                  <b style={{ fontWeight: 540 }}>Repair drive permissions automatically</b>
                </span>
                <span className="tiny faint">Lets the helper give Aurora ownership of a mounted drive it cannot write to. Never uses chmod 777.</span>
              </div>
              <div className="stack" style={{ gap: 5 }}>
                <span className="row" style={{ gap: 8 }}>
                  <Switch
                    checked={data.settings?.allow_local_writes ?? false}
                    disabled={busy === "setting:allow_local_writes"}
                    label="Allow writes to system storage"
                    onChange={(checked) => void setSetting("allow_local_writes", checked, `Writes to system storage are now ${checked ? "allowed" : "blocked"}`)}
                  />
                  <b style={{ fontWeight: 540 }}>Allow writes to system storage</b>
                </span>
                <span className="tiny faint">
                  Off by default. While off, the Vault refuses writes if the external drive is missing instead of saving to the Orange Pi system disk.
                </span>
              </div>
            </div>
          </section>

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
              <div className="card-head"><div className="label">Mounted</div><Badge tone={data.mounted ? "ok" : "neutral"}>{data.mounted} mounted</Badge></div>
              <div className="row" style={{ alignItems: "baseline", gap: 8 }}>
                <b className="mono" style={{ fontSize: "1.9rem", fontWeight: 500 }}>{data.mounted}</b>
                <span className="muted small">of {data.count} discovered</span>
              </div>
              <div className="divider" />
              <div className="row wrap">
                {data.read_only ? (
                  <Badge tone="warn" dot title="Mounted, but Aurora cannot save files to them">
                    {data.read_only} read-only for Aurora
                  </Badge>
                ) : (
                  <span className="tiny faint">Plug in a drive and Aurora mounts it by itself.</span>
                )}
              </div>
            </div>
            <div className="glass panel">
              <div className="card-head"><div className="label">Safety policy</div><Icon name="shield" size={16} /></div>
              <div className="stack" style={{ gap: 7, fontSize: ".82rem" }}>
                <span className="row"><Icon name="ban" size={14} /> Formatting and repartitioning disabled</span>
                <span className="row"><Icon name="lock" size={14} /> Internal disks are never touched</span>
                <span className="row"><Icon name="check" size={14} /> Plug-in drives mount automatically</span>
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
                  ? "No plug-in drives are connected. Plug in a USB drive or SD card and Aurora finds and mounts it by itself. Internal disks are never listed."
                  : "Choose another filter to see the other volumes."}
              </Empty>
            </div>
          ) : (
            <section className="grid grid-auto">
              {volumes.map((volume) => {
                const actionKey = `mount:${volume.stable_id}`;
                const accessKey = `access:${volume.stable_id}`;
                const mounted = Boolean(volume.mountpoint);
                const mountRoot = (data.mount_root || "").replace(/\/+$/, "");
                const managed = mounted && (volume.mountpoint === mountRoot || (volume.mountpoint || "").startsWith(`${mountRoot}/`));
                const isLibrary = Boolean(volume.is_library || (data.library_drive && data.library_drive === volume.stable_id));
                const readable = volume.access?.read !== false;
                const writable = volume.access?.write !== false;
                const usable = readable && (writable || Boolean(volume.read_only && managed));
                const libraryKey = `library:${volume.stable_id}`;
                // One tap connects a connected drive to the Aurora Library. A
                // desktop mount is offered again when it is the chosen drive but
                // the desktop has taken it back (unplug and plug-in again).
                const canUseForLibrary = mounted && !volume.system && (!isLibrary || (!managed && !usable));
                return (
                  <article className="glass device-card" data-state={volume.state} key={volume.stable_id}>
                    <div className="dev-head">
                      <span className="dev-icon"><Icon name={volume.removable ? "plug" : "drive"} size={20} /></span>
                      <div className="dev-title grow">
                        <strong>{volume.display_name}</strong>
                        <span>{volume.device || volume.stable_id}</span>
                        <div className="row wrap" style={{ gap: 5, marginTop: 4 }}>
                          <Badge tone={stateTone(mounted ? (volume.read_only ? "read-only" : "mounted") : volume.state)} dot>
                            {mounted ? (volume.read_only ? "mounted · read-only" : "mounted") : volume.state}
                          </Badge>
                          {isLibrary && mounted ? <Badge tone="accent">Aurora Library</Badge> : null}
                          {volume.host_only_mount ? <Badge tone="warn">mount hidden from service</Badge> : null}
                          {volume.system ? <Badge tone="info">system</Badge> : null}
                          {volume.demo ? <Badge tone="warn">demo</Badge> : null}
                        </div>
                      </div>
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
                      <div><span>Free space</span><b>{volume.free === null ? (volume.host_only_mount ? "unavailable until services are updated" : mounted && !managed ? "after you connect" : "—") : bytes(volume.free)}</b></div>
                      <div><span>Mounted at</span><b title={volume.mountpoint ?? ""}>{volume.mountpoint ?? "not mounted"}</b></div>
                    </div>

                    {volume.health ? (
                      <div className="stack" style={{ gap: 3 }}>
                        <span className="row wrap" style={{ gap: 6 }}>
                          <Badge tone={volume.health.supported ? (volume.health.passed === false ? "danger" : "ok") : "neutral"} dot>
                            {volume.health.supported
                              ? (volume.health.passed === false ? "Drive health: failing" : "Drive health: good")
                              : "Drive health: not available"}
                          </Badge>
                          {volume.health.temperature_c != null ? <span className="tiny faint">{volume.health.temperature_c} °C</span> : null}
                          {volume.health.power_on_hours != null ? <span className="tiny faint">{volume.health.power_on_hours} h on</span> : null}
                        </span>
                        <span className="tiny faint">{volume.health.summary}</span>
                        {volume.health.faults?.length ? (
                          <span className="tiny" style={{ color: "var(--warn)" }}>{volume.health.faults.join(" · ")}</span>
                        ) : null}
                      </div>
                    ) : null}

                    {volume.warnings.length ? (
                      <div className="stack" style={{ gap: 4 }}>
                        {volume.warnings.map((warning) => (
                          <span key={warning} className="tiny row" style={{ color: "var(--warn)", alignItems: "flex-start" }}>
                            <Icon name="alert" size={13} /> {warning}
                          </span>
                        ))}
                      </div>
                    ) : null}

                    {volume.host_only_mount ? (
                      <Callout tone="warn" title="The drive is mounted, but Aurora's service cannot see the mount">
                        Run <span className="mono">sudo bash deploy/update.sh</span> on the Pi to install the current
                        service unit, then reload this page. {volume.mountpoint}
                      </Callout>
                    ) : null}

                    {mounted && !managed ? (
                      <Callout>
                        {volume.capabilities?.reason ?? "Mounted by the computer desktop. Aurora uses it where it is."}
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
                      {canUseForLibrary ? (
                        <button
                          className="btn btn-sm btn-primary"
                          disabled={busy === libraryKey}
                          title={managed
                            ? "Use this drive as the Aurora Library and the Vault"
                            : "Let Aurora manage this drive and use it for the Vault and the Aurora Library"}
                          onClick={() => void run(libraryKey, `/storage/volumes/${encodeURIComponent(volume.stable_id)}/library`, undefined, `${volume.display_name} is now the Aurora Library`)}
                        >
                          {busy === libraryKey ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="check" size={13} />} Use for Aurora Library
                        </button>
                      ) : null}
                      {!mounted && volume.capabilities?.mount ? (
                        <button
                          className="btn btn-sm btn-primary"
                          disabled={busy === actionKey}
                          title="Mount this drive under Aurora's mount root"
                          onClick={() => void run(actionKey, `/storage/volumes/${encodeURIComponent(volume.stable_id)}/mount`, undefined, `${volume.display_name} mounted`)}
                        >
                          {busy === actionKey ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="plug" size={13} />} Mount
                        </button>
                      ) : null}
                      {!mounted && !volume.capabilities?.mount && volume.capabilities?.reason ? (
                        <span className="tiny faint">{volume.capabilities.reason}</span>
                      ) : null}
                      {!volume.system ? (
                        <span className="row" style={{ gap: 6 }} title="Mount this exact drive automatically when it is plugged in">
                          <Switch
                            checked={volume.auto_mount_choice !== false}
                            disabled={busy === `automount:${volume.stable_id}`}
                            label="Auto-mount this drive"
                            onChange={(checked) => void run(
                              `automount:${volume.stable_id}`,
                              `/storage/volumes/${encodeURIComponent(volume.stable_id)}/auto-mount`,
                              { auto_mount: checked },
                              `${volume.display_name} auto-mount is now ${checked ? "on" : "off"}`,
                            )}
                          />
                          <span className="tiny">Auto-mount</span>
                        </span>
                      ) : null}
                      {mounted ? (
                        <span
                          className="row"
                          style={{ gap: 6 }}
                          title={managed
                            ? "Read/write lets Aurora and the Vault save files. Read-only lets Aurora only read them."
                            : "Mounted by the system. Change its mode where it is mounted."}
                        >
                          <Switch
                            checked={!volume.read_only}
                            disabled={!managed || busy === accessKey}
                            label="Read/write"
                            onChange={(checked) => void run(
                              accessKey,
                              `/storage/volumes/${encodeURIComponent(volume.stable_id)}/access`,
                              { read_only: !checked },
                              `${volume.display_name} is now ${checked ? "read/write" : "read-only"}`,
                            )}
                          />
                          <span className="tiny">{volume.read_only ? "Read-only" : "Read/write"}</span>
                        </span>
                      ) : null}
                      {volume.capabilities?.unmount ? (
                        <button
                          className="btn btn-sm"
                          disabled={busy === actionKey}
                          title="Unmount so the drive is safe to remove"
                          onClick={() => void run(actionKey, `/storage/volumes/${encodeURIComponent(volume.stable_id)}/unmount`, undefined, `${volume.display_name} unmounted — safe to remove`)}
                        >
                          {busy === actionKey ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="eject" size={13} />} Unmount
                        </button>
                      ) : null}
                      {!mounted && volume.capabilities?.eject ? (
                        <button
                          className="btn btn-sm btn-ghost"
                          disabled={busy === `eject:${volume.stable_id}`}
                          title="Power the drive down so it is safe to remove"
                          onClick={() => void run(`eject:${volume.stable_id}`, `/storage/volumes/${encodeURIComponent(volume.stable_id)}/eject`, undefined, `${volume.display_name} is safe to remove`)}
                        >
                          {busy === `eject:${volume.stable_id}` ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="eject" size={13} />} Eject
                        </button>
                      ) : null}
                    </div>
                  </article>
                );
              })}
            </section>
          )}

          <section className="glass panel">
            <div className="card-head">
              <div>
                <div className="label">Diagnostics</div>
                <h2 style={{ marginTop: 4 }}>Check the storage stack</h2>
              </div>
              <button className="btn btn-sm" onClick={() => void runDiagnostics()} disabled={diagBusy}>
                <Icon name={diagBusy ? "refresh" : "search"} size={14} className={diagBusy ? "spin" : undefined} /> {diagBusy ? "Checking…" : "Run diagnostics"}
              </button>
            </div>
            <p className="tiny faint">
              Read-only checks of the helper, mount root, filesystem drivers, the expected external drive and every
              connected drive. Each warning comes with a repair recommendation. No drive is changed.
            </p>
            {diagnostics ? (
              <div className="stack" style={{ gap: 10 }}>
                <div className="row wrap" style={{ gap: 8 }}>
                  <Badge tone={diagnostics.ok ? "ok" : "warn"}>{diagnostics.ok ? "No blocking errors" : "Needs attention"}</Badge>
                  <span className="tiny faint">checked {dateTime(diagnostics.ts)}</span>
                  {diagnostics.recommendations.length ? <Badge tone="warn">{diagnostics.recommendations.length} recommendation{diagnostics.recommendations.length === 1 ? "" : "s"}</Badge> : null}
                </div>
                <div className="list">
                  {diagnostics.checks.map((check) => (
                    <div className="list-item" key={check.id}>
                      <span className="ico"><Icon name={check.status === "ok" ? "check" : check.status === "info" ? "info" : "alert"} size={15} /></span>
                      <div className="meta grow">
                        <strong style={{ fontWeight: 540 }}>{check.label}</strong>
                        <span>{check.message}</span>
                        {check.recommendation ? <span className="tiny" style={{ color: "var(--warn)" }}>Fix: {check.recommendation}</span> : null}
                      </div>
                      <Badge tone={check.status === "ok" ? "ok" : check.status === "info" ? "info" : check.status === "error" ? "danger" : "warn"}>{check.status}</Badge>
                    </div>
                  ))}
                </div>
                {diagnostics.samba ? <span className="tiny faint">Samba: {diagnostics.samba.note} {diagnostics.samba.shares_on_mount_root.length ? `Shares on Aurora mounts: ${diagnostics.samba.shares_on_mount_root.join(", ")}.` : ""}</span> : null}
                {diagnostics.kernel_logs.lines.length ? (
                  <details>
                    <summary className="tiny" style={{ cursor: "pointer" }}>Recent kernel log lines ({diagnostics.kernel_logs.lines.length})</summary>
                    <pre className="tiny mono" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", marginTop: 8 }}>{diagnostics.kernel_logs.lines.join("\n")}</pre>
                  </details>
                ) : diagnostics.kernel_logs.reason ? (
                  <span className="tiny faint">Kernel log: {diagnostics.kernel_logs.reason}</span>
                ) : null}
                {diagnostics.config_backups.length ? (
                  <div className="stack" style={{ gap: 3 }}>
                    <span className="label">Configuration backups</span>
                    {diagnostics.config_backups.slice(0, 3).map((item) => (
                      <span key={item.name} className="tiny faint mono">{item.name} · {dateTime(item.modified)}</span>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : !diagBusy ? (
              <Empty icon="shield" title="No diagnostics run yet">
                Run diagnostics to check the helper, mount root, filesystem drivers and every connected drive.
              </Empty>
            ) : null}
          </section>

          <section className="glass panel">
            <div className="card-head">
              <div>
                <div className="label">Event log</div>
                <h2 style={{ marginTop: 4 }}>Recent storage events</h2>
              </div>
              <Badge tone="info">{events.data?.items.length ?? 0} shown</Badge>
            </div>
            <p className="tiny faint">
              Drives connecting and disconnecting, lost mounts, permission problems, low space, settings changes and
              storage checks. Important events also appear in Notifications.
            </p>
            {events.data?.items.length ? (
              <div className="list">
                {events.data.items.map((item) => (
                  <div className="list-item" key={item.id}>
                    <span className="ico"><Icon name={item.kind === "disconnected" || item.kind === "mount_lost" ? "alert" : item.kind === "check" ? "shield" : "drive"} size={15} /></span>
                    <div className="meta grow">
                      <strong style={{ fontWeight: 540 }}>{item.message}</strong>
                      <span>{dateTime(item.ts)}{item.detail ? ` · ${item.detail}` : ""}</span>
                    </div>
                    <Badge tone={item.severity === "error" ? "danger" : item.severity === "warning" ? "warn" : item.severity === "success" ? "ok" : "neutral"}>{item.kind}</Badge>
                  </div>
                ))}
              </div>
            ) : !events.loading ? (
              <Empty icon="clock" title="No storage events yet">
                Plug in a drive or run diagnostics to see storage activity here.
              </Empty>
            ) : null}
          </section>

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
              <dt>Storage policy</dt><dd>plug-in drives mount automatically · internal disks untouched · destructive operations {data.policy.destructive_operations}</dd>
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
    </div>
  );
}
