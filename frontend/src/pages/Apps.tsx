import { useMemo, useState } from "react";
import { Icon, type IconName } from "../components/Icon";
import { Badge, Callout, Empty, Modal, Spinner, useToast } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { useApi } from "../lib/hooks";
import type { CatalogueApp } from "../lib/types";

const ICONS: Record<string, IconName> = {
  Sharing: "folder", Access: "terminal", Sync: "refresh", Media: "video",
  Network: "wifi", Security: "shield", Storage: "drive", Tools: "settings",
  Containers: "layers", Database: "memory", Downloads: "download", Music: "music",
  Printing: "doc", Web: "globe", Monitoring: "monitor", Backup: "archive",
  Hardware: "cpu", Utilities: "terminal",
};

const ACTION_LABEL: Record<string, string> = {
  install: "Install", remove: "Uninstall", start: "Start", stop: "Stop", restart: "Restart",
};

const WEIGHT_ORDER: Record<string, number> = { light: 0, moderate: 1, heavy: 2 };

/** A service's own web UI lives on the host that serves this dashboard. */
function webUiUrl(web: NonNullable<CatalogueApp["web_ui"]>): string {
  const host = typeof window === "undefined" ? "127.0.0.1" : window.location.hostname || "127.0.0.1";
  return `http://${host}:${web.port}${web.path}`;
}

type SortMode = "catalogue" | "installed" | "lightest" | "name";

export function Apps() {
  const toast = useToast();
  const { data, error, loading, reload } = useApi<{ items: CatalogueApp[]; platform: { linux: boolean; helper_present: boolean; helper_enabled: boolean; can_mount: boolean }; categories: string[] }>("/apps", { poll: 20000 });
  const [category, setCategory] = useState("all");
  const [query, setQuery] = useState("");
  const [onlyInstalled, setOnlyInstalled] = useState(false);
  const [sort, setSort] = useState<SortMode>("catalogue");
  const [busy, setBusy] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<{ app: CatalogueApp; action: string } | null>(null);
  const [detail, setDetail] = useState<CatalogueApp | null>(null);
  const [logs, setLogs] = useState<{ app: CatalogueApp; busy: boolean; lines?: string[]; available?: boolean; reason?: string } | null>(null);

  const all = data?.items ?? [];

  const counts = useMemo(() => {
    const byCategory = new Map<string, number>();
    for (const item of all) byCategory.set(item.category, (byCategory.get(item.category) ?? 0) + 1);
    return byCategory;
  }, [data?.items]);

  const items = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const matching = all.filter((item) => {
      if (category !== "all" && item.category !== category) return false;
      if (onlyInstalled && !item.installed) return false;
      if (!needle) return true;
      return `${item.name} ${item.tagline} ${item.category} ${item.package}`.toLowerCase().includes(needle);
    });
    if (sort === "catalogue") return matching;
    return [...matching].sort((a, b) => {
      if (sort === "name") return a.name.localeCompare(b.name);
      if (sort === "lightest") {
        return (WEIGHT_ORDER[a.weight] ?? 3) - (WEIGHT_ORDER[b.weight] ?? 3) || a.name.localeCompare(b.name);
      }
      return Number(b.installed) - Number(a.installed)
        || (WEIGHT_ORDER[a.weight] ?? 3) - (WEIGHT_ORDER[b.weight] ?? 3)
        || a.name.localeCompare(b.name);
    });
  }, [data?.items, category, onlyInstalled, query, sort]);

  const installedCount = all.filter((item) => item.installed).length;

  function clearFilters() {
    setQuery("");
    setCategory("all");
    setOnlyInstalled(false);
  }

  async function act(app: CatalogueApp, action: string) {
    setConfirming(null);
    setBusy(`${app.id}:${action}`);
    try {
      await api(`/apps/${app.id}/${action}`, { method: "POST" });
      toast("success", `${app.name}: ${ACTION_LABEL[action]?.toLowerCase()} complete`);
      void reload(true);
    } catch (err) {
      toast("error", `${app.name}: ${ACTION_LABEL[action]?.toLowerCase()} failed`, err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  async function openLogs(app: CatalogueApp) {
    setLogs({ app, busy: true });
    try {
      const result = await api<{ available: boolean; reason?: string; lines: string[] }>(`/apps/${app.id}/logs?lines=160`);
      setLogs({ app, busy: false, lines: result.lines, available: result.available, reason: result.reason });
    } catch (err) {
      setLogs({ app, busy: false, available: false, reason: err instanceof ApiError ? err.message : "Logs unavailable." });
    }
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Live</p>
          <h1>App Garden</h1>
          <p>A curated catalogue of native packages and services. Aurora never runs arbitrary install scripts or unreviewed commands.</p>
        </div>
        <div className="page-actions">
          <Badge tone="ok">{installedCount} installed</Badge>
          <button className="btn" onClick={() => void reload()}><Icon name="refresh" size={15} /> Refresh</button>
        </div>
      </div>

      {error ? <Callout tone="danger" title="Catalogue unavailable">{error.message}</Callout> : null}

      {data && !data.platform.linux ? (
        <Callout tone="warn" title="Service management is unavailable on this host">
          Aurora is running on {data.platform.helper_present ? "a host without systemd" : "a non-Linux development host"}. Catalogue entries and their compatibility checks are shown honestly; install and service controls need Linux + the privileged helper.
        </Callout>
      ) : null}

      <div className="row wrap">
        <div className="searchbox" style={{ maxWidth: 320, flex: "1 1 220px" }}>
          <Icon name="search" size={15} />
          <input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search the catalogue…"
            aria-label="Search applications"
            style={{ border: 0, background: "transparent", padding: 0, minHeight: 0 }}
          />
        </div>
        <div className="chip-row">
          <button className={`chip ${category === "all" ? "active" : ""}`} onClick={() => setCategory("all")}>
            All <span className="chip-count">{all.length}</span>
          </button>
          {(data?.categories ?? []).map((item) => (
            <button key={item} className={`chip ${category === item ? "active" : ""}`} onClick={() => setCategory(item)}>
              {item} <span className="chip-count">{counts.get(item) ?? 0}</span>
            </button>
          ))}
          <button
            className={`chip ${onlyInstalled ? "active" : ""}`}
            aria-pressed={onlyInstalled}
            onClick={() => setOnlyInstalled((value) => !value)}
            title="Show only packages already on this host"
          >
            <Icon name="check" size={12} /> Installed <span className="chip-count">{installedCount}</span>
          </button>
        </div>
        <label className="row tiny faint" style={{ gap: 7, marginLeft: "auto" }}>
          Sort
          <select
            value={sort}
            onChange={(event) => setSort(event.target.value as SortMode)}
            aria-label="Sort the catalogue"
            style={{ width: 168, minHeight: 34, padding: "4px 8px" }}
          >
            <option value="catalogue">Curated</option>
            <option value="installed">Installed first</option>
            <option value="lightest">Lightest first</option>
            <option value="name">A–Z</option>
          </select>
        </label>
      </div>

      {data && all.length ? (
        <p className="tiny faint" style={{ margin: 0 }}>
          Showing {items.length} of {all.length}{category === "all" ? "" : ` in ${category}`}{onlyInstalled ? " · installed only" : ""}
        </p>
      ) : null}

      {loading && !data ? (
        <div className="glass panel"><div className="empty"><Spinner size={20} /><span>Checking package and service state…</span></div></div>
      ) : !items.length ? (
        <div className="glass panel">
          <Empty
            icon="apps"
            title="Nothing matches"
            action={(query || category !== "all" || onlyInstalled) ? <button className="btn btn-sm" onClick={clearFilters}>Clear filters</button> : undefined}
          >
            {query
              ? `No catalogue item matches “${query}”.`
              : onlyInstalled
                ? "Nothing on this host is installed yet — clear the filter to browse the catalogue."
                : "The catalogue is empty on this host."}
          </Empty>
        </div>
      ) : (
        <section className="grid grid-auto">
          {items.map((app) => {
            const pending = busy?.startsWith(`${app.id}:`);
            return (
              <article className="glass app-card" key={app.id}>
                <div className="app-head">
                  <span className="app-icon"><Icon name={ICONS[app.category] ?? "apps"} size={19} /></span>
                  <div className="grow">
                    <div className="row between">
                      <h3>{app.name}</h3>
                      <Badge tone={app.running ? "ok" : app.installed ? "warn" : "neutral"} dot>
                        {app.running ? "running" : app.installed ? app.unit_state || "installed" : "not installed"}
                      </Badge>
                    </div>
                    <span className="tiny faint">{app.category} · {app.weight} · {app.package}</span>
                  </div>
                </div>
                <p className="desc">{app.tagline}</p>
                <div className="facts">
                  <Badge tone={app.installable ? "info" : "danger"}>{app.installable ? "compatible" : "blocked"}</Badge>
                  {app.installed_version ? <Badge>{app.installed_version}</Badge> : null}
                  <Badge>≥{app.min_ram_mb} MB RAM</Badge>
                </div>
                {!app.installable && app.blocked_reason ? <p className="tiny" style={{ color: "var(--warn)" }}>{app.blocked_reason}</p> : null}
                <div className="foot">
                  <button className="btn btn-sm btn-ghost" onClick={() => setDetail(app)}>Details</button>
                  {app.web_ui && app.running ? (
                    <a
                      className="btn btn-sm btn-ghost"
                      href={webUiUrl(app.web_ui)}
                      target="_blank"
                      rel="noreferrer"
                      title={`${app.web_ui.label} runs on port ${app.web_ui.port} of this host`}
                    >
                      <Icon name="arrowUpRight" size={13} /> Open
                    </a>
                  ) : null}
                  <button className="btn btn-sm btn-ghost" onClick={() => void openLogs(app)} disabled={!app.unit}><Icon name="terminal" size={13} /> Logs</button>
                  <div className="right row" style={{ gap: 5 }}>
                    {app.actions.start ? <button className="btn btn-sm" disabled={pending} onClick={() => void act(app, "start")}>Start</button> : null}
                    {app.actions.stop ? <button className="btn btn-sm" disabled={pending} onClick={() => void act(app, "stop")}>Stop</button> : null}
                    {app.actions.restart ? <button className="btn btn-sm btn-icon" disabled={pending} onClick={() => void act(app, "restart")} aria-label="Restart"><Icon name="restart" size={13} className={pending ? "spin" : ""} /></button> : null}
                    {app.actions.install ? (
                      <button className="btn btn-sm btn-primary" disabled={pending} onClick={() => setConfirming({ app, action: "install" })}>
                        {pending ? <Spinner size={13} /> : <Icon name="download" size={13} />} Install
                      </button>
                    ) : null}
                    {app.actions.remove ? (
                      <button className="btn btn-sm btn-danger" disabled={pending} onClick={() => setConfirming({ app, action: "remove" })}>Uninstall</button>
                    ) : null}
                  </div>
                </div>
              </article>
            );
          })}
        </section>
      )}

      <Callout title="Why is this catalogue small?">
        Every entry names a Debian package, an expected systemd unit and real resource limits. Optional services that fail never stop the dashboard or Storage Manager, and Aurora will not install anything you did not select.
      </Callout>

      {confirming ? (
        <Modal
          title={`${ACTION_LABEL[confirming.action]} ${confirming.app.name}?`}
          subtitle="This uses the narrow privileged helper and is recorded in the audit log."
          onClose={() => setConfirming(null)}
          icon={confirming.action === "remove" ? "trash" : "download"}
          footer={
            <>
              <button className="btn" onClick={() => setConfirming(null)}>Cancel</button>
              <button className={`btn ${confirming.action === "remove" ? "btn-danger" : "btn-primary"}`} onClick={() => void act(confirming.app, confirming.action)}>
                {ACTION_LABEL[confirming.action]} {confirming.app.package}
              </button>
            </>
          }
        >
          <div className="stack">
            <p className="small muted">{confirming.app.security}</p>
            <dl className="kv">
              <dt>Package</dt><dd>{confirming.app.package}</dd>
              <dt>Service unit</dt><dd>{confirming.app.unit || "none — tool only"}</dd>
              <dt>Resource guidance</dt><dd>{confirming.app.min_ram_mb} MB RAM · {confirming.app.min_disk_mb} MB disk · {confirming.app.weight}</dd>
            </dl>
            {confirming.action === "remove" ? (
              <Callout tone="warn" title="Configuration may be kept or removed by the package">
                Aurora does not delete your data. Removing a server stops its service; shared folders and files stay where they are.
              </Callout>
            ) : null}
          </div>
        </Modal>
      ) : null}

      {detail ? (
        <Modal
          title={detail.name}
          subtitle={`${detail.category} · ${detail.package}`}
          onClose={() => setDetail(null)}
          icon={ICONS[detail.category] ?? "apps"}
          footer={<button className="btn" onClick={() => setDetail(null)}>Close</button>}
        >
          <div className="stack">
            <p className="small muted">{detail.tagline}</p>
            <div className="stack" style={{ gap: 7 }}>
              {detail.checks.map((check) => (
                <div className="row" key={check.name} style={{ fontSize: ".84rem" }}>
                  <Icon name={check.ok ? "check" : "alert"} size={15} style={{ color: check.ok ? "var(--ok)" : "var(--warn)" }} />
                  <span className="grow">{check.name}</span>
                  <span className="tiny faint">{check.detail}</span>
                </div>
              ))}
            </div>
            {detail.web_ui ? (
              <dl className="kv">
                <dt>Web interface</dt>
                <dd>
                  {detail.running ? (
                    <a href={webUiUrl(detail.web_ui)} target="_blank" rel="noreferrer" style={{ textDecoration: "underline" }}>
                      {webUiUrl(detail.web_ui)}
                    </a>
                  ) : (
                    <span className="muted">{webUiUrl(detail.web_ui)} — start the service to reach it</span>
                  )}
                </dd>
              </dl>
            ) : null}
            <Callout tone="warn" title="Security note">{detail.security}</Callout>
            <dl className="kv">
              <dt>Notes</dt><dd style={{ fontFamily: "inherit" }}>{detail.notes}</dd>
              <dt>Documentation</dt><dd><a href={detail.docs} target="_blank" rel="noreferrer" style={{ textDecoration: "underline" }}>{detail.docs}</a></dd>
              <dt>Unit state</dt><dd>{detail.unit_state || "none"}</dd>
              <dt>Installed</dt><dd>{detail.installed ? detail.installed_version || "yes" : "no"}</dd>
            </dl>
          </div>
        </Modal>
      ) : null}

      {logs ? (
        <Modal
          title={`${logs.app.name} logs`}
          subtitle={logs.app.unit || "No service unit"}
          onClose={() => setLogs(null)}
          icon="terminal"
          wide
          footer={<button className="btn" onClick={() => setLogs(null)}>Close</button>}
        >
          {logs.busy ? <div className="empty"><Spinner /><span>Reading the journal…</span></div> : logs.available === false ? (
            <Callout tone="warn" title="Logs unavailable">{logs.reason || "This item has no readable journal."}</Callout>
          ) : !logs.lines?.length ? (
            <Empty icon="terminal" title="No log lines">The unit may not have produced output yet.</Empty>
          ) : (
            <div className="log-view" tabIndex={0} role="log" aria-label={`${logs.app.name} journal lines`}>
              {logs.lines.map((line, index) => <div key={index} className={`log-line ${/error|fail/i.test(line) ? "err" : /warn/i.test(line) ? "warn" : ""}`}>{line}</div>)}
            </div>
          )}
        </Modal>
      ) : null}
    </div>
  );
}
