import { useEffect, useState } from "react";
import { Icon, type IconName } from "../components/Icon";
import { DEFAULT_DOCK, NAV, type PageId } from "../components/Shell";
import { Badge, Callout, Empty, Modal, Spinner, Switch, useToast } from "../components/ui";
import type { MemoryGuardState } from "../components/MemoryGuard";
import { api, ApiError } from "../lib/api";
import { bytes, relative } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { AppStatus, Destination, NaturePreferences, User } from "../lib/types";

/* Mirrors the server's floor: a dock below this would stop being a menu. */
const MIN_DOCK = 3;

type Section = "account" | "sidebar" | "security" | "storage" | "backups" | "notifications" | "network" | "check" | "about" | "updates" | "memory";

const SECTIONS: { id: Section; label: string; icon: IconName }[] = [
  { id: "account", label: "Account", icon: "user" },
  { id: "sidebar", label: "Sidebar", icon: "menu" },
  { id: "security", label: "Security", icon: "shield" },
  { id: "storage", label: "Storage policy", icon: "drive" },
  { id: "backups", label: "Backups", icon: "backup" },
  { id: "notifications", label: "Notifications", icon: "bell" },
  { id: "network", label: "Network", icon: "wifi" },
  { id: "check", label: "System check", icon: "shieldCheck" },
  { id: "about", label: "About & recovery", icon: "info" },
  { id: "updates", label: "Update Centre", icon: "download" },
  { id: "memory", label: "Memory guard", icon: "memory" },
];

type UpdateCheck = {
  ok: boolean;
  current: string;
  latest: string | null;
  update_available: boolean;
  source: string;
  repo: string;
  repo_url?: string;
  checked_at: string;
  message?: string;
  error?: string;
  fix?: string;
  archive_url?: string;
  release?: {
    tag?: string;
    name?: string;
    notes?: string;
    published_at?: string | null;
    html_url?: string;
  } | null;
  asset?: { name?: string; size?: number; browser_download_url?: string } | null;
};

type RestartReadiness = {
  configured: boolean;
  command: string;
  sudo_present?: boolean;
  ready: boolean;
  reason: string;
  fix: string;
  detail?: string;
};

type UpdateDiagnostics = {
  generated_at: string;
  running_version: string;
  health_version: string;
  disk_version: string;
  version_match: boolean;
  last_good: string;
  pending: unknown;
  install_dir: string;
  user: string;
  uid: number;
  data_dir: string;
  data_dir_owner: string;
  data_dir_writable: boolean;
  permissions: { path: string; exists: boolean; writable: boolean; owner: string }[];
  permissions_ok: boolean;
  service: { state: string; started: string; pid: string; restarts: string; exec_status: string; no_new_privileges: string; dropins: string };
  health: { version?: string; build?: { bundle?: string | null }; error?: string };
  listeners: string;
  restart: RestartReadiness;
  last_error: { ts?: string; action?: string; detail?: string } | null;
  watchdog_log: string;
  text: string;
};

type PrivilegedReadiness = {
  configured: boolean;
  ready: boolean;
  helper_version?: string;
  reason?: string;
  fix?: string;
  detail?: string;
};

type UpdatesStatus = {
  current: string;
  disk_version?: string;
  last_good: string;
  pending: { from: string; to: string; backup: string; started_at: string; actor: string } | null;
  history: { ts: string; action: string; ok: boolean; detail: string; from: string; to: string }[];
  repo: string;
  repo_url: string;
  releases_url?: string;
  feed: string;
  install_dir: string;
  restart_configured?: boolean;
  restart?: RestartReadiness;
  restart_ready?: boolean;
  privileged?: PrivilegedReadiness;
  privileged_ready?: boolean;
  last_error?: { ts?: string; action?: string; detail?: string; from?: string; to?: string } | null;
  token_configured?: boolean;
};

/* navigator.clipboard needs HTTPS or localhost. On the Pi's plain-HTTP LAN
   address it is undefined, so fall back to a temporary textarea. */
async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fall through to the textarea fallback
  }
  try {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.focus();
    area.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(area);
    return ok;
  } catch {
    return false;
  }
}

type SettingValues = Record<string, string | number | boolean | string[]>;

type SettingsResponse = {
  values: SettingValues;
  schema: Record<string, { type: string; default: unknown; min?: number; max?: number }>;
  runtime: {
    data_dir: string; library: string; backups: string; mount_root: string; https: boolean;
    metrics_interval: number; max_upload: number; demo_mode: boolean; bind: string;
  };
  platform: { hostname: string; os_name: string; kernel: string; machine: string; linux: boolean; can_mount: boolean; helper_present: boolean; helper_enabled: boolean; limitations: string[] };
  push: { enabled: boolean; url: string; running: boolean; sent: number; last_error: string; last_attempt: string };
};

type SystemCheck = {
  checks: { id: string; label: string; state: string; detail: string; hint: string }[];
  counts: Record<string, number>;
  healthy: boolean;
  checked_at: string;
};

type Compatibility = {
  platform: SettingsResponse["platform"] & { memory_total: number; temperature_sensor: boolean };
  disk: { total: number; free: number } | null;
  checks: { name: string; ok: boolean; detail: string }[];
  filesystems: string[];
};

export function Settings({
  user,
  status,
  prefs,
  onPrefs,
  onPrefsChange,
}: {
  user: User | null;
  status: AppStatus | null;
  prefs?: NaturePreferences;
  onPrefs?: () => void;
  onPrefsChange?: (values: Partial<NaturePreferences>) => Promise<void>;
}) {
  const toast = useToast();
  const [section, setSection] = useState<Section>("account");
  const settings = useApi<SettingsResponse>("/settings");
  const compatibility = useApi<Compatibility>("/settings/compatibility");
  const network = useApi<{ addresses: { interface: string; family: string; address: string }[]; interfaces: { interface: string; rx: number; tx: number; errors: number; drops: number }[]; bind: string; https: boolean; notes: string[] }>("/settings/network");
  const backups = useApi<{ items: unknown[]; destinations: Destination[] }>("/backups?limit=1");
  // The self-check writes nothing and touches no device, but there is no reason
  // to run it until someone opens the section.
  const check = useApi<SystemCheck>(section === "check" ? "/system/self-check" : null);
  const updates = useApi<UpdatesStatus>(section === "updates" ? "/updates" : null);
  const guard = useApi<MemoryGuardState>(section === "memory" ? "/system/memory-guard" : null);
  const [updateCheck, setUpdateCheck] = useState<UpdateCheck | null>(null);
  const [checkingUpdate, setCheckingUpdate] = useState(false);
  const [applyOpen, setApplyOpen] = useState(false);
  const [applyingUpdate, setApplyingUpdate] = useState(false);
  const [rollingBack, setRollingBack] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [updateToken, setUpdateToken] = useState("");
  const [savingToken, setSavingToken] = useState(false);
  const [applyError, setApplyError] = useState<{ title: string; message: string; fix?: string } | null>(null);
  const [waitingFor, setWaitingFor] = useState<string | null>(null);
  const [waitNote, setWaitNote] = useState("");
  const [diag, setDiag] = useState<UpdateDiagnostics | null>(null);
  const [diagLoading, setDiagLoading] = useState(false);
  const [diagCopied, setDiagCopied] = useState("");

  const [values, setValues] = useState<SettingValues>({});
  const [driveNames, setDriveNames] = useState("CHILLDRIVE");
  const [dirty, setDirty] = useState<Set<string>>(new Set());
  const [saving, setSaving] = useState(false);
  const [testingPush, setTestingPush] = useState(false);

  // The dock layout is an appearance preference, not a settings value, so it
  // saves through its own button and lands in the rail immediately.
  const savedDock = prefs?.dock ?? DEFAULT_DOCK;
  const savedDockKey = savedDock.join(",");
  const [dock, setDock] = useState<string[]>(savedDock);
  const [savingDock, setSavingDock] = useState(false);
  const dockDirty = dock.join(",") !== savedDockKey;

  useEffect(() => {
    setDock(prefs?.dock ?? DEFAULT_DOCK);
  }, [savedDockKey]);

  function toggleDock(id: PageId) {
    setDock((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    );
  }

  async function saveDock() {
    if (!onPrefsChange || dock.length < MIN_DOCK) return;
    setSavingDock(true);
    try {
      await onPrefsChange({ dock });
      toast("success", "Sidebar saved", `${dock.length} destinations in the dock.`);
    } catch (err) {
      toast("error", "Sidebar not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setSavingDock(false);
    }
  }

  useEffect(() => {
    if (settings.data) {
      setValues(settings.data.values);
      setDirty(new Set());
      const preferred = settings.data.values["storage.preferred_drives"];
      setDriveNames((Array.isArray(preferred) ? preferred.map(String) : ["CHILLDRIVE"]).join(", "));
    }
  }, [settings.data]);

  const runtime = settings.data?.runtime;
  const destinations = backups.data?.destinations ?? [];

  function update(key: string, value: string | number | boolean | string[]) {
    setValues((current) => ({ ...current, [key]: value }));
    setDirty((current) => new Set(current).add(key));
  }

  async function save() {
    if (!dirty.size) return;
    setSaving(true);
    const patch: SettingValues = {};
    dirty.forEach((key) => { patch[key] = values[key]; });
    try {
      await api("/settings", { method: "PATCH", body: { values: patch } });
      toast("success", "Settings saved", `${dirty.size} value${dirty.size === 1 ? "" : "s"} updated.`);
      setDirty(new Set());
      void settings.reload(true);
      onPrefs?.();
    } catch (err) {
      toast("error", "Settings not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setSaving(false);
    }
  }

  async function copyText(text: string, what: string) {
    if (!text) return;
    const ok = await copyToClipboard(text);
    if (ok) {
      setDiagCopied(what);
      toast("success", `${what} copied`, "Paste it into the message to send.");
      window.setTimeout(() => setDiagCopied(""), 2500);
    } else {
      toast("error", "Copy failed", "Select the text below and copy it by hand.");
    }
  }

  async function loadDiagnostics(quiet = true) {
    setDiagLoading(true);
    try {
      const result = await api<UpdateDiagnostics>("/updates/diagnostics");
      setDiag(result);
      if (!quiet) toast("success", "Diagnostics refreshed", `Checked at ${result.generated_at}.`);
    } catch (err) {
      if (!quiet) toast("error", "Diagnostics unavailable", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setDiagLoading(false);
    }
  }

  async function runUpdateCheck() {
    setCheckingUpdate(true);
    try {
      const result = await api<UpdateCheck>("/updates/check");
      setUpdateCheck(result);
      if (!result.ok) {
        toast("error", "Update check failed", result.error ?? "GitHub could not be reached.");
      } else if (result.update_available) {
        toast("info", `Version ${result.latest} is available`, "Press Update now to download it.");
      } else {
        toast("info", "Aurora is up to date", `Version ${result.current} is the latest on GitHub.`);
      }
    } catch (err) {
      const apiErr = err instanceof ApiError ? err : null;
      const message = apiErr ? apiErr.message : "Unexpected error.";
      setUpdateCheck({
        ok: false,
        current: updates.data?.current ?? status?.app.version ?? "",
        latest: null,
        update_available: false,
        source: "",
        repo: updates.data?.repo ?? "ithig124-hub/AuroraOS",
        checked_at: new Date().toISOString(),
        error: message,
        fix: apiErr?.fix,
      });
      toast("error", "Update check failed", message);
    } finally {
      setCheckingUpdate(false);
    }
  }

  /* The service restarts while this request is in flight, so a fixed timer is
     not proof. Poll /api/health until the new version answers, then reload once
     onto the new interface. If it rolls back, say so with the cause. */
  async function waitForVersion(target: string) {
    setWaitingFor(target);
    setWaitNote(`Aurora is restarting on version ${target}. Waiting for it to answer…`);
    const deadline = Date.now() + 75000;
    while (Date.now() < deadline) {
      await new Promise((resolve) => window.setTimeout(resolve, 2500));
      try {
        const response = await fetch("/api/health", { cache: "no-store" });
        if (response.ok) {
          const health = (await response.json()) as { version?: string };
          if (health.version === target) {
            setWaitNote(`Version ${target} is running. Reloading the page…`);
            window.setTimeout(() => window.location.reload(), 800);
            return;
          }
          setWaitNote(`Version ${health.version ?? "unknown"} is still answering. Waiting for ${target}…`);
        }
      } catch {
        setWaitNote(`Aurora is restarting. Waiting for version ${target}…`);
      }
    }
    let message = `Version ${target} did not answer within 75 seconds.`;
    try {
      const state = await api<UpdatesStatus>("/updates");
      await updates.reload(true);
      if (state.pending) {
        message = `The files for ${target} are installed, but the service has not restarted yet (the old version is still answering). Restart it within 45 seconds or Aurora rolls back to ${state.pending.from}.`;
      } else if (state.history[0]?.action === "rollback") {
        message = `The update rolled back automatically: ${state.history[0].detail}`;
      } else if (state.history[0]?.action === "update_failed") {
        message = `The update did not finish: ${state.history[0].detail}`;
      }
    } catch {
      // keep the plain timeout message
    }
    setWaitingFor(null);
    setApplyError({ title: "Update did not start", message, fix: "sudo systemctl restart aurora-api.service" });
    void loadDiagnostics();
  }

  async function applyUpdate() {
    if (!updateCheck?.latest) return;
    const target = updateCheck.latest;
    setApplyingUpdate(true);
    setApplyError(null);
    try {
      const result = await api<{ from: string; to: string; note: string }>("/updates/apply", {
        method: "POST",
        body: { confirm: true, version: target },
      });
      toast("success", `Update ${result.to} installed`, result.note);
      setApplyOpen(false);
      setUpdateCheck(null);
      void updates.reload(true);
      void settings.reload(true);
      void waitForVersion(result.to);
    } catch (err) {
      const apiErr = err instanceof ApiError ? err : null;
      const message = apiErr ? apiErr.message : "Unexpected error.";
      // Close the dialog so the persistent error box (cause + fix command) is
      // visible at once, not hidden behind the modal.
      setApplyOpen(false);
      setApplyError({ title: "Update not applied", message, fix: apiErr?.fix });
      toast("error", "Update not applied", message);
      void updates.reload(true);
      void loadDiagnostics();
      // A dropped connection can mean the service is already restarting into
      // the new version. Check before reporting a failure.
      if (apiErr && apiErr.status === 0) {
        void waitForVersion(target);
      }
    } finally {
      setApplyingUpdate(false);
    }
  }

  async function restartNow() {
    setRestarting(true);
    setApplyError(null);
    try {
      await api("/updates/restart", { method: "POST" });
      toast("success", "Restart requested", "Aurora is restarting. Waiting for the service to answer…");
      const target = updates.data?.pending?.to;
      if (target) void waitForVersion(target);
      else window.setTimeout(() => window.location.reload(), 6000);
    } catch (err) {
      const apiErr = err instanceof ApiError ? err : null;
      const message = apiErr ? apiErr.message : "Run: sudo systemctl restart aurora-api.service on the Pi.";
      setApplyError({ title: "Restart failed", message, fix: apiErr?.fix || "sudo systemctl restart aurora-api.service" });
      toast("error", "Restart failed", message);
      void loadDiagnostics();
    } finally {
      setRestarting(false);
    }
  }

  async function saveUpdateToken(clear = false) {
    setSavingToken(true);
    try {
      await api("/updates/token", { method: "POST", body: { token: clear ? "" : updateToken.trim() } });
      setUpdateToken("");
      await updates.reload(true);
      toast("success", clear ? "GitHub token removed" : "GitHub token saved", clear ? "Aurora uses the public release again." : "Aurora now sends this token to GitHub when it checks for updates.");
    } catch (err) {
      toast("error", "Token not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setSavingToken(false);
    }
  }

  async function rollBackNow() {
    setRollingBack(true);
    try {
      const result = await api<{ from?: string; to?: string; rolled_back?: boolean; detail?: string }>("/updates/rollback", { method: "POST" });
      if (result.rolled_back) toast("success", "Rolled back", `Aurora is back on version ${result.to} in the files on disk. Restart the service if it is still running the new version.`);
      else toast("info", "Nothing to roll back", result.detail ?? "There is no pending update.");
      await updates.reload(true);
    } catch (err) {
      toast("error", "Rollback failed", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setRollingBack(false);
    }
  }

  useEffect(() => {
    if (section === "updates") {
      setUpdateCheck(null);
      setApplyError(null);
      setWaitingFor(null);
      void runUpdateCheck();
      void loadDiagnostics();
    }
    // Only when the section is opened; the check is never a background request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [section]);

  async function sendTestPush() {
    setTestingPush(true);
    try {
      const result = await api<{ status: number; message: string }>("/settings/push/test", { method: "POST" });
      toast("success", "Test message sent", result.message);
    } catch (err) {
      toast("error", "Test message not sent", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setTestingPush(false);
      void settings.reload(true);
    }
  }

  const pushState = settings.data?.push;
  const changedCount = dirty.size;
  const display = user?.display_name || "Administrator";

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Personal</p>
          <h1>Settings</h1>
          <p>Non-secret configuration only. Passwords and session tokens are never returned by the API or included in exports.</p>
        </div>
        <div className="page-actions">
          {changedCount ? <Badge tone="accent">{changedCount} unsaved</Badge> : null}
          <button className="btn btn-primary" disabled={!changedCount || saving} onClick={() => void save()}>
            {saving ? <Icon name="refresh" size={14} className="spin" /> : <Icon name="save" size={14} />} Save changes
          </button>
        </div>
      </div>

      {settings.error ? <Callout tone="danger" title="Settings unavailable">{settings.error.message}</Callout> : null}

      <div className="settings-grid">
        <aside className="glass panel-tight">
          <nav className="settings-nav" aria-label="Settings sections">
            {SECTIONS.map((item) => (
              <button key={item.id} className={section === item.id ? "active" : ""} onClick={() => setSection(item.id)}>
                <Icon name={item.icon} size={16} /> {item.label}
              </button>
            ))}
          </nav>
          <div className="divider" />
          <div className="stack" style={{ gap: 6, padding: "0 4px" }}>
            <span className="tiny faint">Running as</span>
            <strong style={{ fontSize: ".9rem" }}>{display}</strong>
            <Badge tone="warn">no login</Badge>
          </div>
        </aside>

        <div className="stack">
          {section === "account" ? (
            <div className="glass panel">
              <div className="card-head"><div><div className="label">Account</div><h2 style={{ marginTop: 4 }}>Local administrator</h2></div><Badge tone="warn">no login</Badge></div>
              <div className="setting-row">
                <div className="info"><strong>Identity</strong><span>This build has no accounts and no sign-in. Every request runs as the local administrator.</span></div>
                <span className="mono small">{user?.username ?? "local"}</span>
              </div>
              <div className="setting-row">
                <div className="info">
                  <strong>Your name</strong>
                  <span>Used in the greeting and the sidebar. Leave it blank and Aurora stays neutral.</span>
                </div>
                <input
                  aria-label="Your name"
                  value={String(values["general.owner_name"] ?? "")}
                  maxLength={48}
                  placeholder="e.g. Ithiel"
                  onChange={(event) => update("general.owner_name", event.target.value)}
                  style={{ maxWidth: 220 }}
                />
              </div>
              <div className="setting-row">
                <div className="info">
                  <strong>Site name</strong>
                  <span>Your Aurora's web name: the sidebar wordmark and every browser tab.</span>
                </div>
                <input
                  aria-label="Site name"
                  value={String(values["general.site_name"] ?? "")}
                  maxLength={48}
                  placeholder="Aurora"
                  onChange={(event) => update("general.site_name", event.target.value)}
                  style={{ maxWidth: 220 }}
                />
              </div>
              <div className="setting-row">
                <div className="info"><strong>Permissions</strong><span>Full administrator access on this device, including storage and backup actions.</span></div>
                <Badge tone="accent">{user?.role ?? "admin"}</Badge>
              </div>
              <div className="setting-row">
                <div className="info"><strong>Listening on</strong><span>Anyone who can reach this address uses Aurora as the administrator. Keep it on a network you trust.</span></div>
                <span className="mono small">{status?.access.bind ?? "—"}</span>
              </div>
            </div>
          ) : null}

          {section === "security" ? (
            <>
              <Callout tone="warn" title="This Aurora has no login">
                Authentication is not part of this build: there is no password, session or sign-out. Every device that can reach this address has full administrator access, so keep Aurora on a trusted home network and never forward its port to the internet.
              </Callout>

              <div className="glass panel">
                <div className="card-head"><div><div className="label">Transport</div><h2 style={{ marginTop: 4 }}>Network exposure</h2></div><Badge tone={status?.access.https ? "ok" : "warn"}>{status?.access.https ? "HTTPS" : "HTTP"}</Badge></div>
                <div className="setting-row">
                  <div className="info"><strong>Encryption</strong><span>{status?.access.https ? "HTTPS is active for this origin." : "This origin is plain HTTP: traffic, including file contents, is not encrypted on the wire."}</span></div>
                  <Badge tone={status?.access.https ? "ok" : "warn"}>{status?.access.https ? "on" : "off"}</Badge>
                </div>
                <div className="setting-row">
                  <div className="info"><strong>Listen address</strong><span>Set <code>AURORA_BIND</code> to 127.0.0.1 to restrict Aurora to this machine only.</span></div>
                  <span className="mono small">{status?.access.bind ?? "—"}</span>
                </div>
                <Callout title="Transport">Only put HTTPS in front of Aurora if you understand the proxy setup; Aurora does not manage certificates or DNS.</Callout>
              </div>

              <div className="glass panel">
                <div className="card-head"><div><div className="label">Request safety</div><h2 style={{ marginTop: 4 }}>What still protects the API</h2></div><Badge tone="ok" dot>origin checks</Badge></div>
                <div className="stack" style={{ gap: 7, fontSize: ".84rem" }}>
                  <span className="row"><Icon name="check" size={14} /> Cross-origin and cross-site writes are rejected</span>
                  <span className="row"><Icon name="check" size={14} /> File actions stay inside approved roots, with traversal checks</span>
                  <span className="row"><Icon name="check" size={14} /> Mount and eject go through the privileged helper allowlist</span>
                  <span className="row"><Icon name="check" size={14} /> Every action is written to the local audit log</span>
                </div>
                <Callout tone="warn" title="Why the network is the boundary">
                  Without a login there is no session cookie and no CSRF token to check. The origin check stops other websites from writing through your browser, but it does not stop anyone who can reach Aurora directly.
                </Callout>
              </div>
            </>
          ) : null}

          {section === "storage" ? (
            <div className="glass panel">
              <div className="card-head"><div><div className="label">Storage policy</div><h2 style={{ marginTop: 4 }}>Device handling</h2></div><Icon name="drive" size={18} /></div>
              <div className="setting-row">
                <div className="info"><strong>Mount new volumes read-only</strong><span>Recommended default for approved devices you have not used with Aurora before.</span></div>
                <Switch checked={Boolean(values["storage.read_only_by_default"])} onChange={(value) => update("storage.read_only_by_default", value)} label="Read-only by default" />
              </div>
              <div className="setting-row">
                <div className="info"><strong>Auto-mount approved devices</strong><span>Also needs “auto-mount” on the device itself. Aurora then mounts it at startup and when it is plugged back in — only the exact stable identity you approved.</span></div>
                <Switch checked={Boolean(values["storage.auto_mount_approved"])} onChange={(value) => update("storage.auto_mount_approved", value)} label="Auto-mount approved" />
              </div>
              <div className="setting-row">
                <div className="info">
                  <strong>Drive names Aurora should use</strong>
                  <span>Drive labels in order, separated by commas. The Vault, the Aurora Library and Chronicle uploads use the first connected drive with a matching name, unless you pick a drive with “Use for Aurora Library” in Storage. Default: CHILLDRIVE.</span>
                </div>
                <input
                  aria-label="Drive names Aurora should use"
                  value={driveNames}
                  maxLength={240}
                  placeholder="CHILLDRIVE"
                  onChange={(event) => {
                    const text = event.target.value;
                    setDriveNames(text);
                    const names = text.split(/[,\n]/).map((item) => item.trim()).filter(Boolean);
                    update("storage.preferred_drives", names);
                  }}
                  style={{ maxWidth: 260 }}
                />
              </div>
              <div className="setting-row">
                <div className="info"><strong>Plug-in drives only</strong><span>USB drives, SD/eMMC cards and other removable or hotplug devices, plus anything already mounted under /media. Internal disks are never listed — there is no setting that widens this.</span></div>
                <Badge tone="ok">always on</Badge>
              </div>
              <div className="setting-row">
                <div className="info"><strong>Confirm permanent delete</strong><span>Keeps the extra confirmation when bypassing the trash.</span></div>
                <Switch checked={Boolean(values["vault.confirm_permanent_delete"])} onChange={(value) => update("vault.confirm_permanent_delete", value)} label="Confirm permanent delete" />
              </div>
              <Callout tone="warn" title="Destructive operations stay disabled">
                Aurora has no format, repartition, erase or destructive filesystem repair endpoint — not in setup, hotplug, update or recovery. Mount/unmount/eject are the only storage actions exposed.
              </Callout>
              <div className="row" style={{ marginTop: 12 }}>
                <a className="btn btn-sm" href="#/storage"><Icon name="drive" size={14} /> Open Storage Manager</a>
              </div>
            </div>
          ) : null}

          {section === "backups" ? (
            <div className="glass panel">
              <div className="card-head"><div><div className="label">Backups</div><h2 style={{ marginTop: 4 }}>Defaults & retention</h2></div><Icon name="backup" size={18} /></div>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="retention">Keep this many archives</label>
                  <input id="retention" type="number" min={1} max={90} value={Number(values["backups.retention"] ?? 7)} onChange={(event) => update("backups.retention", Number(event.target.value))} />
                  <span className="hint">After each successful backup, Aurora deletes older archives in that destination beyond this number — only files it named itself. The Backup Centre previews exactly what would go before a manual cleanup.</span>
                </div>
                <div className="field">
                  <label htmlFor="default-dest">Default destination</label>
                  <select id="default-dest" value={String(values["backups.default_destination"] ?? "local")} onChange={(event) => update("backups.default_destination", event.target.value)}>
                    {destinations.map((item) => <option key={item.id} value={item.id} disabled={!item.available}>{item.name}</option>)}
                    {!destinations.length ? <option value="local">Aurora backups folder</option> : null}
                  </select>
                </div>
              </div>
              <div className="setting-row">
                <div className="info"><strong>Verify after creation</strong><span>Every archive records a SHA-256 checksum. Verify on demand from the Backup Centre.</span></div>
                <Badge tone="ok">always recorded</Badge>
              </div>
              <a className="btn btn-sm" href="#/backups" style={{ marginTop: 8 }}><Icon name="backup" size={14} /> Open Backup Centre</a>
            </div>
          ) : null}

          {section === "notifications" ? (
            <div className="glass panel">
              <div className="card-head"><div><div className="label">Notifications</div><h2 style={{ marginTop: 4 }}>Alerts</h2></div><Icon name="bell" size={18} /></div>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="low-space">Low-space warning threshold</label>
                  <input id="low-space" type="number" min={1} max={50} value={Number(values["notifications.low_space_pct"] ?? 10)} onChange={(event) => update("notifications.low_space_pct", Number(event.target.value))} />
                  <span className="hint">Percent free on the library volume before a warning is recorded.</span>
                </div>
                <div className="field">
                  <label htmlFor="tz-note">Time zone note</label>
                  <input id="tz-note" type="text" maxLength={80} value={String(values["general.timezone_note"] ?? "")} onChange={(event) => update("general.timezone_note", event.target.value)} placeholder="e.g. Europe/Berlin" />
                  <span className="hint">Documentation only; the host clock governs timestamps.</span>
                </div>
              </div>
              <div className="setting-row">
                <div className="info"><strong>Webhooks</strong><span>Off by default. Enabling allows automation rules to POST a small status summary to your endpoint.</span></div>
                <Switch checked={Boolean(values["automation.webhooks_enabled"])} onChange={(value) => update("automation.webhooks_enabled", value)} label="Enable webhooks" />
              </div>
              <div className="setting-row">
                <div className="info"><strong>Telemetry & analytics</strong><span>Aurora has no telemetry code path. This switch exists to document that it stays off.</span></div>
                <Badge tone="ok">no telemetry</Badge>
              </div>
              <Callout>Low-space checks, drive events, backup results and service errors are recorded locally. The two optional outbound paths — webhooks and phone push — require explicit configuration.</Callout>

              <div className="divider" />
              <div className="card-head">
                <div><div className="label">Phone push</div><h2 style={{ marginTop: 4 }}>Send alerts to an ntfy topic</h2></div>
                <Badge tone={pushState?.enabled ? "ok" : "warn"} dot>{pushState?.enabled ? "on" : "off"}</Badge>
              </div>
              <div className="setting-row">
                <div className="info">
                  <strong>Forward new alerts</strong>
                  <span>Every notification this server records — disk filling up, a backup finishing or failing, an automation that could not run — is posted to the topic below. Off means nothing leaves the device.</span>
                </div>
                <Switch checked={Boolean(values["notifications.push_enabled"])} onChange={(value) => update("notifications.push_enabled", value)} label="Enable phone push" />
              </div>
              <div className="form-grid">
                <div className="field" style={{ gridColumn: "1 / -1" }}>
                  <label htmlFor="push-url">ntfy topic URL</label>
                  <input
                    id="push-url"
                    type="url"
                    inputMode="url"
                    maxLength={300}
                    placeholder="https://ntfy.sh/my-aurora-alerts"
                    value={String(values["notifications.push_url"] ?? "")}
                    onChange={(event) => update("notifications.push_url", event.target.value)}
                  />
                  <span className="hint">
                    The full topic address, including the topic name — your own ntfy server or ntfy.sh. Save first, then send a test.
                  </span>
                </div>
              </div>
              <div className="row wrap" style={{ gap: 8, marginTop: 4 }}>
                <button className="btn btn-sm" onClick={() => void sendTestPush()} disabled={testingPush || !pushState?.url}>
                  {testingPush ? <Icon name="refresh" size={14} className="spin" /> : <Icon name="bell" size={14} />} Send test message
                </button>
                {pushState?.last_attempt ? (
                  <span className="tiny faint mono">last attempt {pushState.last_attempt} · {pushState.sent} delivered</span>
                ) : null}
              </div>
              {pushState?.last_error ? (
                <Callout tone="warn" title="The last delivery was refused">
                  {pushState.last_error} — alerts are kept and retried, so nothing is lost while the topic is unreachable.
                </Callout>
              ) : null}
            </div>
          ) : null}

          {section === "sidebar" ? (
            <div className="glass panel">
              <div className="card-head">
                <div><div className="label">Sidebar</div><h2 style={{ marginTop: 4 }}>What lives in the dock</h2></div>
                <Badge tone="ok">{dock.length} in the dock</Badge>
              </div>
              <p className="small muted">
                The dock is the icon strip down the left edge. Switch off anything you never reach for;
                every page you remove stays in the section tabs, the More menu, Ctrl K and the mobile
                drawer, so nothing becomes unreachable.
              </p>
              <div className="dock-picker">
                {NAV.map((item) => {
                  const on = dock.includes(item.id);
                  const locked = on && dock.length <= MIN_DOCK;
                  return (
                    <div className="dock-pick" key={item.id} data-on={on ? "on" : "off"}>
                      <span className="ico"><Icon name={item.icon} size={17} /></span>
                      <div className="meta grow">
                        <strong>{item.label}</strong>
                        <span>{item.hint}</span>
                      </div>
                      {locked ? <span className="tiny faint">minimum</span> : null}
                      <Switch
                        checked={on}
                        disabled={locked}
                        onChange={() => toggleDock(item.id)}
                        label={`Show ${item.label} in the dock`}
                      />
                    </div>
                  );
                })}
              </div>
              <div className="row wrap" style={{ gap: 8, marginTop: 12, alignItems: "center" }}>
                <button
                  className="btn btn-primary btn-sm"
                  onClick={() => void saveDock()}
                  disabled={!dockDirty || savingDock || dock.length < MIN_DOCK || !onPrefsChange}
                >
                  {savingDock ? <Icon name="refresh" size={14} className="spin" /> : <Icon name="save" size={14} />} Save sidebar
                </button>
                <button
                  className="btn btn-sm"
                  onClick={() => setDock(DEFAULT_DOCK)}
                  disabled={savingDock || !dockDirty}
                >
                  Restore default
                </button>
                {dockDirty ? <Badge tone="accent">unsaved layout</Badge> : null}
              </div>
              <p className="tiny faint" style={{ marginTop: 8 }}>
                Search, alerts, capture and your avatar sit below the divider and stay on every layout.
                The dock scrolls once it holds more than fits the screen.
              </p>
            </div>
          ) : null}

          {section === "check" ? (
            <div className="glass panel">
              <div className="card-head">
                <div><div className="label">System check</div><h2 style={{ marginTop: 4 }}>Is this server healthy?</h2></div>
                <div className="row" style={{ gap: 8 }}>
                  {check.data ? (
                    <Badge tone={check.data.healthy ? "ok" : "danger"} dot>
                      {check.data.healthy ? "no failures" : `${check.data.counts.error} failure(s)`}
                    </Badge>
                  ) : null}
                  <button className="btn btn-sm" onClick={() => void check.reload(true)} disabled={check.loading}>
                    <Icon name="refresh" size={14} className={check.loading ? "spin" : ""} /> Run again
                  </button>
                </div>
              </div>
              <p className="tiny faint" style={{ marginBottom: 12 }}>
                Read-only: these checks write a probe file, open the database and look at the workers already running. They never mount, format or restart anything.
                {check.data ? ` Checked ${check.data.checked_at}.` : ""}
              </p>
              {check.error ? (
                <Callout tone="danger" title="The check could not run">{check.error.message}</Callout>
              ) : check.loading && !check.data ? (
                <div className="empty"><Spinner size={20} /><span>Running the checks…</span></div>
              ) : !check.data ? null : (
                <div className="list">
                  {check.data.checks.map((item) => {
                    const tone = item.state === "ok" ? "ok" : item.state === "error" ? "danger" : item.state === "warn" ? "warn" : "info";
                    const icon: IconName = item.state === "ok" ? "check" : item.state === "error" ? "alert" : item.state === "warn" ? "alert" : "info";
                    return (
                      <div key={item.id} className="list-item">
                        <span className="ico"><Icon name={icon} size={15} /></span>
                        <div className="meta">
                          <strong>{item.label}</strong>
                          <span>{item.detail}{item.hint ? ` — ${item.hint}` : ""}</span>
                        </div>
                        <Badge tone={tone}>{item.state}</Badge>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          ) : null}

          {section === "network" ? (
            <div className="glass panel">
              <div className="card-head"><div><div className="label">Network</div><h2 style={{ marginTop: 4 }}>LAN exposure</h2></div><Badge tone={network.data?.https ? "ok" : "warn"}>{network.data?.https ? "HTTPS" : "HTTP"}</Badge></div>
              <dl className="kv">
                <dt>Bind address</dt><dd>{network.data?.bind ?? runtime?.bind ?? "—"}</dd>
                <dt>Hostname</dt><dd>{network.data?.addresses?.length ? `${network.data.addresses[0].address}` : "—"}</dd>
              </dl>
              <div className="divider" />
              <div className="table-wrap">
                <table className="data">
                  <thead><tr><th>Interface</th><th>Address</th><th>Received</th><th>Sent</th></tr></thead>
                  <tbody>
                    {(network.data?.addresses ?? []).filter((item) => item.family === "AF_INET").map((address) => {
                      const stats = network.data?.interfaces.find((item) => item.interface === address.interface);
                      return (
                        <tr key={`${address.interface}-${address.address}`}>
                          <td className="mono tiny">{address.interface}</td>
                          <td className="mono tiny">{address.address}</td>
                          <td className="mono tiny">{stats ? bytes(stats.rx) : "—"}</td>
                          <td className="mono tiny">{stats ? bytes(stats.tx) : "—"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              {(network.data?.notes ?? []).map((note) => <p key={note} className="tiny faint" style={{ marginTop: 8 }}>{note}</p>)}
              <Callout tone="warn" title="Public exposure is opt-in">
                Aurora binds to 127.0.0.1 by default. Changing AURORA_BIND exposes it on the LAN; exposing it to the internet is not supported without a reverse proxy, HTTPS and deliberate firewall rules.
              </Callout>
            </div>
          ) : null}

          {section === "about" ? (
            <>
              <div className="glass panel">
                <div className="card-head"><div><div className="label">About</div><h2 style={{ marginTop: 4 }}>Aurora {status?.app.version ?? ""}</h2></div><img src="/logo.svg" alt="" width={40} height={40} style={{ borderRadius: 12 }} /></div>
                <p className="small muted">Your home. Your data. Your OS. A local-first home server built to run alongside the existing Armbian installation — no reflash, no partition changes, no forced desktop.</p>
                <div className="divider" />
                <dl className="kv">
                  <dt>Data directory</dt><dd>{runtime?.data_dir ?? "—"}</dd>
                  <dt>Vault library</dt><dd>{runtime?.library ?? "—"}</dd>
                  <dt>Backups</dt><dd>{runtime?.backups ?? "—"}</dd>
                  <dt>Mount root</dt><dd>{runtime?.mount_root ?? "—"}</dd>
                  <dt>Metrics interval</dt><dd>{runtime ? `${runtime.metrics_interval}s` : "—"}</dd>
                  <dt>Upload limit</dt><dd>{runtime ? bytes(runtime.max_upload) : "—"}</dd>
                  <dt>Demo mode</dt><dd>{runtime?.demo_mode ? "on (labelled)" : "off — real values only"}</dd>
                </dl>
              </div>

              <div className="glass panel">
                <div className="card-head"><div><div className="label">Compatibility</div><h2 style={{ marginTop: 4 }}>This host</h2></div><Icon name="monitor" size={18} /></div>
                {compatibility.data ? (
                  <>
                    <div className="list">
                      {compatibility.data.checks.map((check) => (
                        <div className="list-item" key={check.name}>
                          <span className="ico" style={{ color: check.ok ? "var(--ok)" : "var(--warn)" }}><Icon name={check.ok ? "check" : "alert"} size={14} /></span>
                          <div className="meta grow"><span style={{ fontSize: ".84rem" }}>{check.name}</span><span>{check.detail || (check.ok ? "available" : "unavailable")}</span></div>
                          <Badge tone={check.ok ? "ok" : "warn"}>{check.ok ? "ready" : "limited"}</Badge>
                        </div>
                      ))}
                    </div>
                    <div className="divider" />
                    <dl className="kv">
                      <dt>Platform</dt><dd>{compatibility.data.platform.os_name} · {compatibility.data.platform.machine}</dd>
                      <dt>Kernel</dt><dd>{compatibility.data.platform.kernel}</dd>
                      <dt>Disk</dt><dd>{compatibility.data.disk ? `${bytes(compatibility.data.disk.free)} free of ${bytes(compatibility.data.disk.total)}` : "unavailable"}</dd>
                      <dt>Filesystems</dt><dd>{compatibility.data.filesystems.join(", ")}</dd>
                    </dl>
                  </>
                ) : <Empty icon="monitor" title="Reading host capabilities"><Spinner /></Empty>}
              </div>

              <div className="glass panel">
                <div className="card-head"><div><div className="label">Recovery</div><h2 style={{ marginTop: 4 }}>Config export</h2></div><Icon name="save" size={18} /></div>
                <p className="small muted">Export settings, approved-volume policy, automation rules and backup metadata as JSON. The export intentionally contains no passwords, session tokens or keys.</p>
                <div className="row wrap" style={{ marginTop: 12 }}>
                  <a className="btn btn-primary" href="/api/v1/settings/export" download><Icon name="download" size={15} /> Export configuration</a>
                  <a className="btn" href="#/backups"><Icon name="backup" size={15} /> Back up data</a>
                </div>
                <Callout title="Recovery outline">
                  Keep the export and at least one verified archive on a separate disk. Reinstall Aurora alongside the OS, restore the data folder, then re-approve volumes using the exported policy. Aurora never rewrites boot media or the base OS.
                </Callout>
              </div>
            </>
          ) : null}

          {section === "updates" ? (
            <>
              <div className="glass panel">
                <div className="card-head">
                  <div><div className="label">Update Centre</div><h2 style={{ marginTop: 4 }}>Wireless updates from GitHub</h2></div>
                  <Badge tone="ok">version {status?.app.version ?? updates.data?.current ?? "—"}</Badge>
                </div>
                <p className="small muted">
                  Aurora reads the latest published release from GitHub ({updates.data?.repo ?? "ithig124-hub/AuroraOS"}), downloads
                  the update ZIP attached to that release when you press Update now, swaps the code, restarts itself and watches
                  the new version answer. If it does not answer, the previous version is restored by itself. Your files, settings
                  and databases under the data folder are never touched. The repository and its release ZIP are public, so no
                  GitHub token is needed.
                </p>
                <div className="row wrap" style={{ gap: 8, marginTop: 12, alignItems: "center" }}>
                  <button className="btn btn-sm" onClick={() => void runUpdateCheck()} disabled={checkingUpdate}>
                    <Icon name="refresh" size={14} className={checkingUpdate ? "spin" : ""} /> {checkingUpdate ? "Checking GitHub…" : "Check for updates"}
                  </button>
                  {updateCheck?.ok && updateCheck.update_available ? (
                    <button
                      className="btn btn-primary btn-sm"
                      onClick={() => setApplyOpen(true)}
                      disabled={updates.data?.restart?.ready === false || waitingFor !== null}
                      title={updates.data?.restart?.ready === false ? "Aurora cannot restart itself yet; see the warning below." : undefined}
                    >
                      <Icon name="download" size={14} /> Update now
                    </button>
                  ) : null}
                  {updates.data ? (
                    <a className="tiny faint" href={updates.data.repo_url} target="_blank" rel="noreferrer">
                      {updates.data.repo}
                    </a>
                  ) : null}
                </div>
                {applyError ? (
                  <div style={{ marginTop: 12 }}>
                    <Callout tone="danger" title={applyError.title}>
                      <span>{applyError.message}</span>
                      {applyError.fix ? (
                        <div className="stack" style={{ gap: 6, marginTop: 8 }}>
                          <span className="tiny faint">Run this on the Pi:</span>
                          <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
                            <code className="mono small">{applyError.fix}</code>
                            <button className="btn btn-sm" onClick={() => void copyText(applyError.fix ?? "", "Command")}>
                              <Icon name="save" size={13} /> {diagCopied === "Command" ? "Copied" : "Copy command"}
                            </button>
                          </div>
                        </div>
                      ) : null}
                    </Callout>
                  </div>
                ) : null}

                {waitingFor ? (
                  <div style={{ marginTop: 12 }}>
                    <Callout tone="info" title={`Restarting to version ${waitingFor}`}>
                      <span className="row" style={{ gap: 8, alignItems: "center" }}>
                        <Icon name="refresh" size={14} className="spin" /> {waitNote}
                      </span>
                      <span className="tiny faint" style={{ display: "block", marginTop: 6 }}>
                        Do not close the browser. The page reloads by itself when the new version answers.
                      </span>
                    </Callout>
                  </div>
                ) : null}

                {updateCheck ? (
                  updateCheck.ok ? (
                    <div className="stack" style={{ gap: 6, marginTop: 12 }}>
                      <span className="small">
                        This install: <strong>{updateCheck.current}</strong> · latest release on GitHub: <strong>{updateCheck.latest}</strong> · checked {updateCheck.checked_at}
                      </span>
                      {updateCheck.release?.name || updateCheck.asset?.name ? (
                        <span className="tiny faint">
                          {updateCheck.release?.name ? `Release: ${updateCheck.release.name}` : ""}
                          {updateCheck.release?.published_at ? ` · published ${relative(updateCheck.release.published_at)}` : ""}
                          {updateCheck.asset?.name ? ` · ${updateCheck.asset.name}` : ""}
                          {updateCheck.asset?.size ? ` (${bytes(updateCheck.asset.size)})` : ""}
                        </span>
                      ) : null}
                      {updateCheck.update_available ? (
                        <Callout title={`Version ${updateCheck.latest} is available`}>
                          Press <strong>Update now</strong> to download the release ZIP from GitHub. Aurora confirms the archive is an Aurora
                          release with the expected version before anything is replaced.
                          {updateCheck.release?.notes ? (
                            <span className="small" style={{ display: "block", marginTop: 6, whiteSpace: "pre-wrap" }}>
                              {updateCheck.release.notes.slice(0, 600)}
                            </span>
                          ) : null}
                        </Callout>
                      ) : (
                        <Callout title="Aurora is up to date">
                          Version {updateCheck.current} is the latest published release on GitHub.
                        </Callout>
                      )}
                    </div>
                  ) : (
                    <div style={{ marginTop: 12 }}>
                      <Callout tone="warn" title="GitHub could not be read">
                        <span>{updateCheck.error} Nothing was changed.</span>
                        {updateCheck.fix ? (
                          <div className="stack" style={{ gap: 6, marginTop: 8 }}>
                            <span className="tiny faint">Test GitHub from the Pi:</span>
                            <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
                              <code className="mono small">{updateCheck.fix}</code>
                              <button className="btn btn-sm" onClick={() => void copyText(updateCheck.fix ?? "", "Command")}>
                                <Icon name="save" size={13} /> Copy command
                              </button>
                            </div>
                          </div>
                        ) : null}
                      </Callout>
                    </div>
                  )
                ) : null}

                {updates.data?.restart && updates.data.restart.ready === false ? (
                  <div style={{ marginTop: 12 }}>
                    <Callout tone="warn" title="Aurora cannot restart itself yet">
                      <span>
                        Update now is blocked because the new version could not start and the old version would keep running. Cause:{" "}
                        {updates.data.restart.reason || "Automatic restart is not set up on this install."}
                      </span>
                      <div className="stack" style={{ gap: 6, marginTop: 8 }}>
                        <span className="tiny faint">Fix it once on the Pi with the new unzipped Aurora folder:</span>
                        <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
                          <code className="mono small">{updates.data.restart.fix || "sudo bash deploy/update.sh"}</code>
                          <button className="btn btn-sm" onClick={() => void copyText(updates.data?.restart?.fix ?? "sudo bash deploy/update.sh", "Command")}>
                            <Icon name="save" size={13} /> {diagCopied === "Command" ? "Copied" : "Copy command"}
                          </button>
                        </div>
                      </div>
                    </Callout>
                  </div>
                ) : null}

                {updates.data?.privileged && updates.data.privileged.ready === false ? (
                  <div style={{ marginTop: 12 }}>
                    <Callout tone="warn" title="Update Centre cannot replace the helper and systemd units yet">
                      <span>
                        Update now is blocked because the app files would update while the old helper and units stayed behind. Cause:{" "}
                        {updates.data.privileged.reason || "The installed helper is older than this Aurora version."}
                      </span>
                      <div className="stack" style={{ gap: 6, marginTop: 8 }}>
                        <span className="tiny faint">Open Aurora's Terminal page and run the one-time setup. No keyboard on the Pi is needed:</span>
                        <div className="row wrap" style={{ gap: 8, alignItems: "center" }}>
                          <button className="btn btn-sm btn-primary" onClick={() => { window.location.hash = "#/terminal"; }}>
                            <Icon name="terminal" size={13} /> Open Terminal
                          </button>
                          <code className="mono small">{updates.data.privileged.fix || "sudo aurora-update"}</code>
                          <button className="btn btn-sm" onClick={() => void copyText(updates.data?.privileged?.fix || "sudo aurora-update", "Command")}>
                            <Icon name="save" size={13} /> {diagCopied === "Command" ? "Copied" : "Copy command"}
                          </button>
                        </div>
                        <span className="tiny faint">Terminal → One-time setup asks for your Pi login once and installs the helper, units and sudo rule. After that, sudo aurora-update works from Terminal or SSH.</span>
                      </div>
                    </Callout>
                  </div>
                ) : null}

                {updates.data?.pending ? (
                  <div style={{ marginTop: 12 }}>
                    <Callout tone="warn" title={`Update ${updates.data.pending.to} is waiting to start`}>
                      Installed {updates.data.pending.started_at} from {updates.data.pending.from}. A watchdog is watching for
                      version {updates.data.pending.to} to answer; if it does not, the previous app files, helper and systemd units return by themselves.
                      <div className="row wrap" style={{ gap: 8, marginTop: 8 }}>
                        <button className="btn btn-sm btn-primary" onClick={() => void restartNow()} disabled={restarting}>
                          <Icon name={restarting ? "refresh" : "restart"} size={14} className={restarting ? "spin" : undefined} />
                          {restarting ? "Restarting…" : "Restart Aurora now"}
                        </button>
                        <button className="btn btn-sm" onClick={() => void rollBackNow()} disabled={rollingBack}>
                          {rollingBack ? <Icon name="refresh" size={14} className="spin" /> : <Icon name="restart" size={14} />} Roll back now
                        </button>
                      </div>
                    </Callout>
                  </div>
                ) : null}

                <div className="divider" />
                <dl className="kv">
                  <dt>Last good version</dt><dd>{updates.data?.last_good ?? status?.app.version ?? "—"}</dd>
                  <dt>Version on disk</dt><dd>{updates.data?.disk_version ?? "—"}</dd>
                  <dt>Install folder</dt><dd className="mono tiny">{updates.data?.install_dir ?? "—"}</dd>
                  <dt>Source</dt>
                  <dd className="mono tiny">
                    <a href={updates.data?.releases_url ?? updates.data?.repo_url ?? "https://github.com/ithig124-hub/AuroraOS/releases"} target="_blank" rel="noreferrer">
                      {updates.data?.repo_url ?? "https://github.com/ithig124-hub/AuroraOS"} (releases)
                    </a>
                  </dd>
                  <dt>Auto-restart</dt>
                  <dd>
                    {updates.data?.restart
                      ? updates.data.restart.ready
                        ? "Ready — Aurora can restart itself"
                        : `Blocked — ${updates.data.restart.reason}`
                      : updates.data
                        ? "Checking…"
                        : "—"}
                  </dd>
                  <dt>Last error</dt>
                  <dd>
                    {updates.data?.last_error
                      ? `${updates.data.last_error.action ?? "error"} at ${updates.data.last_error.ts ?? "?"}: ${updates.data.last_error.detail ?? ""}`
                      : "None recorded"}
                  </dd>
                </dl>
                <Callout title="What happens on Update now">
                  Aurora reads the latest GitHub release, downloads its Aurora ZIP asset, checks that the VERSION inside matches
                  the release and that the backend is present, snapshots backend, migrations, the frontend build and VERSION, then
                  replaces them. It asks systemd to restart Aurora through a narrow sudo rule, and a watchdog process waits for the
                  restarted service to answer with the new version. If it does not answer in time, the snapshot is restored and the
                  rollback is logged. The base OS is never updated and the Pi is never rebooted automatically.
                </Callout>

                <div className="divider" />
                <div className="stack" style={{ gap: 8 }}>
                  <span className="label">GitHub token (optional)</span>
                  <p className="tiny faint">
                    Only needed if you make the AuroraOS repository private. The public repository and its release ZIP need no token.
                    {updates.data?.token_configured ? " A token is saved on this Pi." : " No token is saved."}
                  </p>
                  <div className="row wrap" style={{ gap: 8 }}>
                    <input
                      type="password"
                      value={updateToken}
                      onChange={(event) => setUpdateToken(event.target.value)}
                      placeholder="github_pat_… (optional)"
                      aria-label="GitHub token for a private repository"
                      autoComplete="off"
                      style={{ flex: "1 1 220px", maxWidth: 340 }}
                    />
                    <button className="btn btn-sm" onClick={() => void saveUpdateToken(false)} disabled={savingToken || !updateToken.trim()}>
                      <Icon name={savingToken ? "refresh" : "save"} size={14} className={savingToken ? "spin" : undefined} /> Save token
                    </button>
                    {updates.data?.token_configured ? (
                      <button className="btn btn-sm btn-ghost" onClick={() => void saveUpdateToken(true)} disabled={savingToken}>Clear token</button>
                    ) : null}
                  </div>
                </div>
              </div>

              <div className="glass panel">
                <div className="card-head">
                  <div><div className="label">Diagnostics</div><h2 style={{ marginTop: 4 }}>What Aurora sees on this Pi</h2></div>
                  <div className="row wrap" style={{ gap: 8 }}>
                    <button className="btn btn-sm" onClick={() => void loadDiagnostics(false)} disabled={diagLoading}>
                      <Icon name="refresh" size={13} className={diagLoading ? "spin" : ""} /> Refresh
                    </button>
                    <button className="btn btn-primary btn-sm" onClick={() => void copyText(diag?.text ?? "", "Diagnostics")} disabled={!diag?.text}>
                      <Icon name="save" size={13} /> {diagCopied === "Diagnostics" ? "Copied" : "Copy diagnostics"}
                    </button>
                  </div>
                </div>
                <p className="small muted">
                  Current version, service state, permissions and the last error. If an update fails, copy this text and send it
                  with your message.
                </p>
                {diag ? (
                  <>
                    <dl className="kv">
                      <dt>Running version</dt>
                      <dd>
                        {diag.running_version}{" "}
                        {diag.version_match ? "(matches the files on disk)" : `(files on disk: ${diag.disk_version || "missing"})`}
                      </dd>
                      <dt>Service</dt>
                      <dd>
                        {diag.service.state}
                        {diag.service.started ? ` since ${diag.service.started}` : ""}
                        {diag.service.no_new_privileges === "yes" ? " · NoNewPrivileges=yes blocks wireless restart" : ""}
                      </dd>
                      <dt>Permissions</dt>
                      <dd>{diag.permissions_ok ? "OK — the service user can write the update folders" : "Blocked — see the full text below"}</dd>
                      <dt>Restart</dt>
                      <dd>{diag.restart.ready ? "Ready" : `Blocked — ${diag.restart.reason}`}</dd>
                      <dt>Last error</dt>
                      <dd>
                        {diag.last_error
                          ? `${diag.last_error.action} (${diag.last_error.ts}): ${diag.last_error.detail}`
                          : "None recorded"}
                      </dd>
                    </dl>
                    <label className="label" htmlFor="update-diagnostics" style={{ display: "block", marginTop: 10 }}>
                      Full diagnostics text
                    </label>
                    <textarea
                      id="update-diagnostics"
                      className="mono"
                      readOnly
                      value={diag.text}
                      onFocus={(event) => event.currentTarget.select()}
                      style={{ width: "100%", minHeight: 220, marginTop: 6, whiteSpace: "pre", overflow: "auto" }}
                    />
                  </>
                ) : (
                  <div className="row" style={{ gap: 10, alignItems: "center", padding: 12 }}>
                    <Spinner /> <span className="small muted">Reading diagnostics…</span>
                  </div>
                )}
              </div>

              <div className="glass panel">
                <div className="card-head">
                  <div><div className="label">Update history</div><h2 style={{ marginTop: 4 }}>What Aurora did</h2></div>
                  <button className="btn btn-sm btn-ghost" onClick={() => void updates.reload(true)} disabled={updates.loading}>
                    <Icon name="refresh" size={13} className={updates.loading ? "spin" : ""} /> Refresh
                  </button>
                </div>
                {!updates.data?.history?.length ? (
                  <Empty icon="history" title="No updates yet">
                    When you press Update now, every install, confirmation and rollback is recorded here.
                  </Empty>
                ) : (
                  <div className="list">
                    {updates.data.history.map((entry, index) => {
                      const label =
                        entry.action === "update_applied" ? "Downloaded and installed"
                          : entry.action === "update_confirmed" ? "Started and kept"
                            : entry.action === "rollback" ? "Rolled back to the previous version"
                              : entry.action === "rollback_failed" ? "Rollback failed"
                                : entry.action === "update_failed" ? "Update failed — nothing changed"
                                  : entry.action;
                      const tone = !entry.ok ? "danger" : entry.action === "rollback" ? "warn" : entry.action === "update_confirmed" ? "ok" : "info";
                      return (
                        <div className="list-item" key={`${entry.ts}-${index}`}>
                          <span className="ico"><Icon name={entry.ok ? "check" : "alert"} size={15} /></span>
                          <div className="meta grow">
                            <strong>{label}{entry.from && entry.to ? ` (${entry.from} → ${entry.to})` : ""}</strong>
                            <span>{entry.detail}</span>
                            <span className="tiny faint">{entry.ts}</span>
                          </div>
                          <Badge tone={tone}>{entry.action === "rollback" ? "rolled back" : entry.ok ? "ok" : "failed"}</Badge>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </>
          ) : null}

          {section === "memory" ? (
            <div className="glass panel">
              <div className="card-head">
                <div><div className="label">Memory guard</div><h2 style={{ marginTop: 4 }}>Protecting the 2 GB board</h2></div>
                <Badge tone={guard.data?.level === "critical" ? "danger" : guard.data?.level === "tight" ? "warn" : "ok"} dot>
                  {guard.data ? guard.data.level : "reading…"}
                </Badge>
              </div>
              <p className="small muted">
                The guard reads RAM use from the existing metrics sampler and lowers what the interface loads when memory is
                tight. It never kills a process and never deletes data. Every raise, clear and held panel is logged below.
              </p>
              {guard.data ? (
                <>
                  <div className="setting-row">
                    <div className="info"><strong>Current reading</strong><span>{guard.data.updated_at ?? "No reading yet"}</span></div>
                    <span className="mono small">
                      {guard.data.mem_pct !== null && guard.data.mem_pct !== undefined ? `${Math.round(guard.data.mem_pct)}% used` : "—"}
                      {guard.data.avail_mb !== null && guard.data.avail_mb !== undefined ? ` · ${Math.round(guard.data.avail_mb)} MB available` : ""}
                    </span>
                  </div>
                  <div className="setting-row">
                    <div className="info"><strong>Watch memory</strong><span>When off, no panel is held. Transitions stop being recorded.</span></div>
                    <Switch checked={Boolean(values["memory.guard_enabled"])} onChange={(value) => update("memory.guard_enabled", value)} label="Memory guard enabled" />
                  </div>
                  <div className="form-grid">
                    <div className="field">
                      <label htmlFor="guard-soft">Tight at (% RAM used)</label>
                      <input id="guard-soft" type="number" min={50} max={95} value={Number(values["memory.guard_soft_pct"] ?? 82)} onChange={(event) => update("memory.guard_soft_pct", Number(event.target.value))} />
                      <span className="hint">Heavy panels show a notice instead of loading; “Load anyway” stays available.</span>
                    </div>
                    <div className="field">
                      <label htmlFor="guard-hard">Critical at (% RAM used)</label>
                      <input id="guard-hard" type="number" min={55} max={99} value={Number(values["memory.guard_hard_pct"] ?? 92)} onChange={(event) => update("memory.guard_hard_pct", Number(event.target.value))} />
                      <span className="hint">Heavy panels stay unloaded until memory recovers below tight minus 4 points.</span>
                    </div>
                  </div>
                  <p className="tiny faint" style={{ marginTop: 8 }}>Saved with the Save changes button at the top of Settings.</p>
                  <div className="divider" />
                  <div className="label">Heavy panels held while memory is tight</div>
                  <div className="row wrap" style={{ gap: 6, marginTop: 6 }}>
                    {(guard.data.heavy_panels ?? []).map((panel) => (
                      <Badge key={panel.page} tone="info">{panel.label}</Badge>
                    ))}
                  </div>
                  <div className="divider" />
                  <div className="card-head">
                    <div><div className="label">Action log</div><h2 style={{ marginTop: 4 }}>What the guard did</h2></div>
                    <button className="btn btn-sm btn-ghost" onClick={() => void guard.reload(true)} disabled={guard.loading}>
                      <Icon name="refresh" size={13} className={guard.loading ? "spin" : ""} /> Refresh
                    </button>
                  </div>
                  {!guard.data.log?.length ? (
                    <Empty icon="memory" title="No guard actions yet">
                      Memory has stayed in the normal range. If it gets tight, the guard records what it held and when it cleared.
                    </Empty>
                  ) : (
                    <div className="list">
                      {guard.data.log.map((entry, index) => (
                        <div className="list-item" key={`${entry.ts}-${index}`}>
                          <span className="ico"><Icon name={entry.level === "normal" ? "check" : "alert"} size={15} /></span>
                          <div className="meta grow">
                            <strong>{entry.action.replace(/_/g, " ")}</strong>
                            <span>{entry.detail}</span>
                            <span className="tiny faint">
                              {entry.ts}{entry.mem_pct !== null && entry.mem_pct !== undefined ? ` · ${Math.round(entry.mem_pct)}% used` : ""}
                            </span>
                          </div>
                          <Badge tone={entry.level === "normal" ? "ok" : entry.level === "critical" ? "danger" : "warn"}>{entry.level}</Badge>
                        </div>
                      ))}
                    </div>
                  )}
                </>
              ) : (
                <div className="row" style={{ gap: 10, alignItems: "center", padding: 12 }}><Spinner /> <span className="small muted">Reading the guard…</span></div>
              )}
            </div>
          ) : null}

          {applyOpen && updateCheck ? (
            <Modal
              title={`Update Aurora to ${updateCheck.latest}?`}
              subtitle="This changes the files on this device."
              icon="download"
              onClose={() => { if (!applyingUpdate) setApplyOpen(false); }}
              footer={
                <>
                  <button className="btn btn-sm" onClick={() => setApplyOpen(false)} disabled={applyingUpdate}>Cancel</button>
                  <button className="btn btn-primary btn-sm" onClick={() => void applyUpdate()} disabled={applyingUpdate}>
                    {applyingUpdate ? <Icon name="refresh" size={14} className="spin" /> : <Icon name="download" size={14} />} {applyingUpdate ? "Downloading and installing…" : "Update now"}
                  </button>
                </>
              }
            >
              <div className="stack" style={{ gap: 10 }}>
                <p className="small">
                  Aurora will download version {updateCheck.latest} from github.com/{updateCheck.repo}, check it is an Aurora
                  release, snapshot the current version, and replace:
                </p>
                <ul className="small" style={{ margin: 0, paddingLeft: 18 }}>
                  <li>backend code</li>
                  <li>database migrations (additive only)</li>
                  <li>the frontend build</li>
                  <li>the VERSION file</li>
                </ul>
                <p className="small">
                  Your data folder, settings, files and databases are not touched. The service restarts into the new version.
                  If it does not answer with version {updateCheck.latest} within 45 seconds, the previous version is restored
                  automatically and the rollback is logged.
                </p>
              </div>
            </Modal>
          ) : null}

          <div className="glass panel">
            <div className="card-head"><div><div className="label">Audit</div><h2 style={{ marginTop: 4 }}>Accountability</h2></div><a className="btn btn-sm btn-ghost" href="#/observatory">Open Observatory <Icon name="chevronRight" size={13} /></a></div>
            <p className="small muted">Sign-ins, storage policy changes, file deletes, backups, app actions and settings edits are recorded locally with the actor, time, target and outcome. Secrets are never written to the audit log.</p>
            <div className="row wrap" style={{ marginTop: 8 }}>
              <Badge tone="info">local only</Badge>
              <Badge tone="info">no telemetry</Badge>
              <Badge tone="info">redacted logs</Badge>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
