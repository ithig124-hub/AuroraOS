import { useState } from "react";
import { Icon } from "../components/Icon";
import { Badge, Callout, Empty, Modal, Switch, useToast } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { relative } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { AutomationRule, Destination, Root } from "../lib/types";

type AutomationResponse = {
  items: AutomationRule[];
  kinds: { id: string; description: string }[];
  context: {
    roots: Root[];
    destinations: Destination[];
    services: { id: string; name: string; unit: string }[];
    webhooks_enabled: boolean;
    min_interval: number;
  };
};

type Draft = {
  id?: string;
  name: string;
  kind: string;
  interval_min: number;
  enabled: boolean;
  config: Record<string, unknown>;
};

function newDraft(kind = "backup"): Draft {
  return { name: "", kind, interval_min: 60, enabled: true, config: kind === "backup" ? { root_ids: ["library"], destination_id: "local", label: "Scheduled backup" } : kind === "service-restart" ? { app_id: "openssh" } : kind === "webhook" ? { url: "" } : {} };
}

export function Automation() {
  const toast = useToast();
  const { data, error, loading, reload } = useApi<AutomationResponse>("/automation", { poll: 20000 });
  const [draft, setDraft] = useState<Draft | null>(null);
  const [deleting, setDeleting] = useState<AutomationRule | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  async function save() {
    if (!draft) return;
    setBusy("save");
    try {
      await api("/automation", { method: "POST", body: draft });
      toast("success", draft.id ? "Rule updated" : "Rule created");
      setDraft(null);
      void reload(true);
    } catch (err) {
      toast("error", "Rule not saved", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  async function toggle(rule: AutomationRule, enabled: boolean) {
    setBusy(`toggle:${rule.id}`);
    try {
      await api("/automation", {
        method: "POST",
        body: { id: rule.id, name: rule.name, kind: rule.kind, interval_min: rule.interval_min, enabled, config: rule.config },
      });
      void reload(true);
    } catch (err) {
      toast("error", "Rule not updated", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  async function run(rule: AutomationRule) {
    setBusy(`run:${rule.id}`);
    try {
      const result = await api<{ outcome: string; detail: string }>(`/automation/${rule.id}/run`, { method: "POST" });
      toast(result.outcome === "ok" ? "success" : "error", `${rule.name}: ${result.outcome}`, result.detail);
      void reload(true);
    } catch (err) {
      toast("error", "Rule failed to run", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  async function remove() {
    if (!deleting) return;
    setBusy("delete");
    try {
      await api(`/automation/${deleting.id}`, { method: "DELETE" });
      toast("success", "Rule removed");
      setDeleting(null);
      void reload(true);
    } catch (err) {
      toast("error", "Rule not removed", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(null);
    }
  }

  function edit(rule: AutomationRule) {
    setDraft({
      id: rule.id,
      name: rule.name,
      kind: rule.kind,
      interval_min: rule.interval_min,
      enabled: rule.enabled,
      config: { ...rule.config },
    });
  }

  const kindLabel = (kind: string) => data?.kinds.find((item) => item.id === kind)?.description ?? kind;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Personal</p>
          <h1>Automation</h1>
          <p>Schedules call existing Aurora services. Rules never contain shell commands, and webhooks stay off until you opt in.</p>
        </div>
        <div className="page-actions">
          <button className="btn" onClick={() => void reload()}><Icon name="refresh" size={15} /> Refresh</button>
          <button className="btn btn-primary" onClick={() => setDraft(newDraft())}><Icon name="plus" size={15} /> New rule</button>
        </div>
      </div>

      {error ? <Callout tone="danger" title="Automation unavailable">{error.message}</Callout> : null}

      {data && !data.context.webhooks_enabled ? (
        <Callout title="Webhooks are off">
          Aurora sends no data off this device unless you enable webhooks in Settings and add a rule. Backups, space checks, trash cleanup and service restarts are local-only.
        </Callout>
      ) : null}

      {loading && !data ? <div className="glass panel"><div className="empty"><Icon name="refresh" size={18} className="spin" /><span>Loading rules…</span></div></div> : null}

      {data && !data.items.length ? (
        <div className="glass panel">
          <Empty icon="automation" title="No automation yet" action={<button className="btn btn-sm" onClick={() => setDraft(newDraft())}><Icon name="plus" size={14} /> Create a rule</button>}>
            Start with a weekly backup or a low-space check. Every run is recorded with its outcome.
          </Empty>
        </div>
      ) : null}

      {data?.items.length ? (
        <section className="grid grid-auto">
          {data.items.map((rule) => (
            <article className="glass app-card" key={rule.id}>
              <div className="app-head">
                <span className="app-icon"><Icon name={rule.kind === "backup" ? "backup" : rule.kind === "webhook" ? "globe" : rule.kind === "service-restart" ? "restart" : rule.kind === "trash-cleanup" ? "trash" : "drive"} size={19} /></span>
                <div className="grow">
                  <div className="row between">
                    <h3 className="truncate">{rule.name}</h3>
                    <Badge tone={rule.enabled ? "ok" : "neutral"} dot>{rule.enabled ? "enabled" : "paused"}</Badge>
                  </div>
                  <span className="tiny faint">every {rule.interval_min} min · {rule.kind}</span>
                </div>
              </div>
              <p className="desc">{kindLabel(rule.kind)}</p>
              <div className="facts">
                <Badge tone="info">Last run {rule.last_run_at ? relative(rule.last_run_at) : "never"}</Badge>
                {rule.last_outcome ? <Badge tone={rule.last_outcome === "ok" ? "ok" : "danger"}>{rule.last_outcome}</Badge> : null}
                {rule.due_at ? <Badge>due {relative(rule.due_at)}</Badge> : null}
              </div>
              <div className="foot">
                <Switch checked={rule.enabled} onChange={(value) => void toggle(rule, value)} label={`Enable ${rule.name}`} />
                <button className="btn btn-sm btn-ghost" onClick={() => edit(rule)}><Icon name="edit" size={13} /> Edit</button>
                <div className="right row" style={{ gap: 5 }}>
                  <button className="btn btn-sm" disabled={busy === `run:${rule.id}`} onClick={() => void run(rule)}>
                    {busy === `run:${rule.id}` ? <Icon name="refresh" size={13} className="spin" /> : <Icon name="play" size={13} />} Run now
                  </button>
                  <button className="btn btn-sm btn-ghost" onClick={() => setDeleting(rule)} aria-label={`Delete ${rule.name}`}><Icon name="trash" size={14} /></button>
                </div>
              </div>
            </article>
          ))}
        </section>
      ) : null}

      <Callout tone="warn" title="Schedules are not a substitute for monitoring">
        Aurora checks due rules at most once a minute while the service is running. If the device is off, the rule waits. Missed runs are not backfilled.
      </Callout>

      {draft ? (
        <Modal
          title={draft.id ? "Edit rule" : "New automation rule"}
          subtitle="Aurora validates every field on the server before saving."
          onClose={() => setDraft(null)}
          icon="automation"
          footer={<><button className="btn" onClick={() => setDraft(null)}>Cancel</button><button className="btn btn-primary" onClick={() => void save()} disabled={busy === "save"}>{busy === "save" ? <Icon name="refresh" size={14} className="spin" /> : <Icon name="save" size={14} />} Save rule</button></>}
        >
          <div className="stack">
            <div className="form-grid">
              <div className="field">
                <label htmlFor="rule-name">Name</label>
                <input id="rule-name" type="text" value={draft.name} maxLength={80} onChange={(event) => setDraft({ ...draft, name: event.target.value })} placeholder="e.g. Weekly photo backup" />
              </div>
              <div className="field">
                <label htmlFor="rule-interval">Every (minutes)</label>
                <input id="rule-interval" type="number" min={data?.context.min_interval ?? 5} max={10080} value={draft.interval_min} onChange={(event) => setDraft({ ...draft, interval_min: Number(event.target.value) || 60 })} />
              </div>
            </div>

            <div className="field">
              <label htmlFor="rule-kind">What should it do?</label>
              <select id="rule-kind" value={draft.kind} onChange={(event) => {
                const kind = event.target.value;
                setDraft({ ...draft, kind, config: kind === "backup" ? { root_ids: ["library"], destination_id: "local", label: "Scheduled backup" } : kind === "service-restart" ? { app_id: data?.context.services[0]?.id ?? "" } : kind === "webhook" ? { url: "" } : {} });
              }}>
                {(data?.kinds ?? []).map((kind) => <option key={kind.id} value={kind.id}>{kind.description}</option>)}
              </select>
            </div>

            {draft.kind === "backup" ? (
              <div className="stack" style={{ gap: 10 }}>
                <div className="field">
                  <label>Locations</label>
                  {(data?.context.roots ?? []).map((root) => {
                    const selected = ((draft.config.root_ids as string[]) ?? []).includes(root.id);
                    return (
                      <label key={root.id} className="check">
                        <input type="checkbox" checked={selected} onChange={(event) => {
                          const current = (draft.config.root_ids as string[]) ?? [];
                          const next = event.target.checked ? [...current, root.id] : current.filter((id) => id !== root.id);
                          setDraft({ ...draft, config: { ...draft.config, root_ids: next } });
                        }} />
                        <span>{root.name}</span>
                      </label>
                    );
                  })}
                </div>
                <div className="field">
                  <label htmlFor="rule-dest">Destination</label>
                  <select id="rule-dest" value={(draft.config.destination_id as string) ?? "local"} onChange={(event) => setDraft({ ...draft, config: { ...draft.config, destination_id: event.target.value } })}>
                    {(data?.context.destinations ?? []).map((item) => <option key={item.id} value={item.id} disabled={!item.available}>{item.name}</option>)}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="rule-label">Backup label</label>
                  <input id="rule-label" type="text" value={(draft.config.label as string) ?? ""} onChange={(event) => setDraft({ ...draft, config: { ...draft.config, label: event.target.value } })} />
                </div>
              </div>
            ) : null}

            {draft.kind === "service-restart" ? (
              <div className="field">
                <label htmlFor="rule-service">Service</label>
                <select id="rule-service" value={(draft.config.app_id as string) ?? ""} onChange={(event) => setDraft({ ...draft, config: { ...draft.config, app_id: event.target.value } })}>
                  {(data?.context.services ?? []).map((service) => <option key={service.id} value={service.id}>{service.name} · {service.unit}</option>)}
                </select>
                <span className="hint">Aurora only restarts allowlisted catalogue services through the privileged helper.</span>
              </div>
            ) : null}

            {draft.kind === "webhook" ? (
              <div className="field">
                <label htmlFor="rule-webhook">Endpoint URL</label>
                <input id="rule-webhook" type="text" value={(draft.config.url as string) ?? ""} onChange={(event) => setDraft({ ...draft, config: { ...draft.config, url: event.target.value } })} placeholder="https://example.com/aurora-hook" />
                <span className="hint">Only a small status summary is sent. Localhost and link-local targets are rejected.</span>
              </div>
            ) : null}

            {draft.kind === "space-check" || draft.kind === "trash-cleanup" ? (
              <Callout>{kindLabel(draft.kind)}. It will create a notification when it acts; no configuration is needed.</Callout>
            ) : null}

            <label className="check">
              <input type="checkbox" checked={draft.enabled} onChange={(event) => setDraft({ ...draft, enabled: event.target.checked })} />
              <span>Enable this rule after saving</span>
            </label>
          </div>
        </Modal>
      ) : null}

      {deleting ? (
        <Modal
          title={`Delete “${deleting.name}”?`}
          onClose={() => setDeleting(null)}
          icon="trash"
          footer={<><button className="btn" onClick={() => setDeleting(null)}>Cancel</button><button className="btn btn-danger" onClick={() => void remove()} disabled={busy === "delete"}>Delete rule</button></>}
        >
          <p className="small muted">The schedule stops immediately. Backups and notifications it already created are kept.</p>
        </Modal>
      ) : null}
    </div>
  );
}
