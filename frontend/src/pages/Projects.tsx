import { useMemo, useState } from "react";
import { Icon } from "../components/Icon";
import { AreaChips, Confirm, ProjectProgress } from "../components/command";
import { Badge, Callout, Empty, Modal, Spinner, useToast } from "../components/ui";
import { api, ApiError, qs } from "../lib/api";
import { AREAS, PROJECT_STATUSES, hashQuery, relativeDay, shortDay, statusTone } from "../lib/command";
import { useApi } from "../lib/hooks";
import type { CommandProject } from "../lib/types";

type Draft = {
  name: string;
  area: string;
  status: string;
  summary: string;
  target_date: string;
  progress: number;
};

const BLANK: Draft = { name: "", area: "personal", status: "active", summary: "", target_date: "", progress: 0 };

export function Projects() {
  const toast = useToast();
  const [area, setArea] = useState("");
  const [status, setStatus] = useState("");
  const [archived, setArchived] = useState(false);
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState<Draft>(BLANK);
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState("");
  const [removing, setRemoving] = useState<CommandProject | null>(null);
  const [milestoneDrafts, setMilestoneDrafts] = useState<Record<string, string>>({});
  const [updateDrafts, setUpdateDrafts] = useState<Record<string, string>>({});
  const highlight = useMemo(() => hashQuery().get("project") ?? "", []);

  const path = useMemo(
    () => `/projects${qs({ area, status, include_archived: archived })}`,
    [area, status, archived],
  );
  const { data, error, reload } = useApi<{ projects: CommandProject[]; count: number }>(path);
  const projects = data?.projects ?? [];

  async function run(key: string, task: () => Promise<unknown>, success?: string) {
    setBusy(key);
    try {
      await task();
      await reload(true);
      if (success) toast("success", success);
      return true;
    } catch (err) {
      toast("error", "Not saved", err instanceof ApiError ? err.message : "Unexpected error.");
      return false;
    } finally {
      setBusy("");
    }
  }

  async function create() {
    if (!draft.name.trim()) return;
    setSaving(true);
    try {
      await api("/projects", {
        method: "POST",
        body: {
          name: draft.name.trim(),
          area: draft.area,
          status: draft.status,
          summary: draft.summary,
          target_date: draft.target_date,
          progress: draft.progress,
        },
      });
      toast("success", "Project created", draft.name.trim());
      setDraft(BLANK);
      setCreating(false);
      await reload(true);
    } catch (err) {
      toast("error", "Project not created", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setSaving(false);
    }
  }

  async function addMilestone(project: CommandProject) {
    const title = (milestoneDrafts[project.id] ?? "").trim();
    if (!title) return;
    const ok = await run(`ms-${project.id}`, () =>
      api(`/projects/${project.id}/milestones`, { method: "POST", body: { title } }),
    );
    if (ok) setMilestoneDrafts((current) => ({ ...current, [project.id]: "" }));
  }

  async function addUpdate(project: CommandProject) {
    const body = (updateDrafts[project.id] ?? "").trim();
    if (!body) return;
    const ok = await run(`up-${project.id}`, () =>
      api(`/projects/${project.id}/updates`, { method: "POST", body: { body } }),
    );
    if (ok) setUpdateDrafts((current) => ({ ...current, [project.id]: "" }));
  }

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Command centre</p>
          <h1>My Projects</h1>
          <p className="page-lede">
            Status, progress, milestones and the running log. Progress is computed from milestones whenever a
            project has any; the percentage you set by hand is used only until then.
          </p>
        </div>
        <button className="btn btn-primary" onClick={() => setCreating(true)}>
          <Icon name="plus" size={15} /> New project
        </button>
      </div>

      <div className="glass panel toolbar-panel">
        <AreaChips value={area} onChange={setArea} />
        <select value={status} onChange={(event) => setStatus(event.target.value)} aria-label="Filter by status">
          <option value="">Any status</option>
          {PROJECT_STATUSES.map((entry) => (
            <option key={entry.id} value={entry.id}>
              {entry.label}
            </option>
          ))}
        </select>
        <label className="check small">
          <input type="checkbox" checked={archived} onChange={(event) => setArchived(event.target.checked)} />
          Include archived
        </label>
        <span className="grow" />
        <span className="tiny faint">
          {data ? `${data.count} project${data.count === 1 ? "" : "s"}` : "reading…"}
        </span>
      </div>

      {error ? (
        <Callout tone="danger" title="Projects are not reachable">
          {error.message}
        </Callout>
      ) : null}

      {!data ? (
        <div className="glass panel row" style={{ gap: 10, alignItems: "center", padding: 18 }}>
          <Spinner /> <span className="small muted">Reading projects…</span>
        </div>
      ) : !projects.length ? (
        <div className="glass panel">
          <Empty icon="project" title="No projects yet">
            A project is anything with more than one step. Create one, or promote a captured idea from the Idea
            Vault.
          </Empty>
        </div>
      ) : (
        <div className="project-grid">
          {projects.map((project) => (
            <section
              key={project.id}
              className={`glass panel project-card ${highlight === project.id ? "selected" : ""}`}
            >
              <div className="project-head">
                <div className="grow">
                  <div className="row wrap" style={{ gap: 6 }}>
                    <Badge tone="neutral">{project.area_label}</Badge>
                    <Badge tone={statusTone(project.status)} dot>
                      {project.status_label}
                    </Badge>
                    {project.overdue ? <Badge tone="danger">Past target</Badge> : null}
                    {project.pinned ? <Badge tone="accent">Pinned</Badge> : null}
                  </div>
                  <h2 className="project-name">{project.name}</h2>
                  {project.summary ? <p className="small muted">{project.summary}</p> : null}
                </div>
                <div className="project-actions">
                  <button
                    className="icon-btn"
                    title={project.pinned ? "Unpin" : "Pin to the top"}
                    aria-label={project.pinned ? `Unpin ${project.name}` : `Pin ${project.name}`}
                    disabled={busy === `pin-${project.id}`}
                    onClick={() =>
                      void run(`pin-${project.id}`, () =>
                        api(`/projects/${project.id}`, { method: "PATCH", body: { pinned: !project.pinned } }),
                      )
                    }
                  >
                    <Icon name="pin" size={15} />
                  </button>
                  <button
                    className="icon-btn"
                    title="Delete project"
                    aria-label={`Delete ${project.name}`}
                    onClick={() => setRemoving(project)}
                  >
                    <Icon name="trash" size={15} />
                  </button>
                </div>
              </div>

              <ProjectProgress project={project} />

              <div className="row wrap" style={{ gap: 10 }}>
                <select
                  value={project.status}
                  aria-label={`${project.name} status`}
                  disabled={busy === `status-${project.id}`}
                  onChange={(event) =>
                    void run(`status-${project.id}`, () =>
                      api(`/projects/${project.id}`, { method: "PATCH", body: { status: event.target.value } }),
                    )
                  }
                >
                  {PROJECT_STATUSES.map((entry) => (
                    <option key={entry.id} value={entry.id}>
                      {entry.label}
                    </option>
                  ))}
                </select>
                <span className="tiny faint">
                  {project.tasks.open} open · {project.milestones_done}/{project.milestone_count} milestones
                </span>
              </div>

              <div className="project-section">
                <h3 className="project-label">Milestones</h3>
                {project.milestones.length ? (
                  <div className="stack" style={{ gap: 4 }}>
                    {project.milestones.map((milestone) => (
                      <div className={`milestone ${milestone.done_at ? "done" : ""}`} key={milestone.id}>
                        <label className="check">
                          <input
                            type="checkbox"
                            checked={Boolean(milestone.done_at)}
                            aria-label={`${milestone.done_at ? "Reopen" : "Complete"} ${milestone.title}`}
                            onChange={() =>
                              void run(`ms-${milestone.id}`, () =>
                                api(`/projects/${project.id}/milestones/${milestone.id}`, {
                                  method: "PATCH",
                                  body: { done: !milestone.done_at },
                                }),
                              )
                            }
                          />
                        </label>
                        <span className="grow">{milestone.title}</span>
                        <span className={milestone.due_date && !milestone.done_at && milestone.due_date < today() ? "tiny danger-text" : "tiny faint"}>
                          {milestone.due_date ? shortDay(milestone.due_date) : "No date"}
                        </span>
                        <button
                          className="icon-btn"
                          aria-label={`Delete milestone ${milestone.title}`}
                          onClick={() =>
                            void run(`msdel-${milestone.id}`, () =>
                              api(`/projects/${project.id}/milestones/${milestone.id}/delete`, {
                                method: "POST",
                                body: { confirm: true },
                              }),
                            )
                          }
                        >
                          <Icon name="x" size={13} />
                        </button>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="tiny faint">No milestones. Progress stays manual until you add one.</p>
                )}
                <div className="row" style={{ gap: 6, marginTop: 6 }}>
                  <input
                    type="text"
                    value={milestoneDrafts[project.id] ?? ""}
                    placeholder="Add a milestone…"
                    maxLength={120}
                    onChange={(event) =>
                      setMilestoneDrafts((current) => ({ ...current, [project.id]: event.target.value }))
                    }
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        void addMilestone(project);
                      }
                    }}
                  />
                  <button
                    className="btn btn-sm btn-ghost"
                    disabled={busy === `ms-${project.id}` || !(milestoneDrafts[project.id] ?? "").trim()}
                    onClick={() => void addMilestone(project)}
                  >
                    <Icon name="plus" size={13} /> Add
                  </button>
                </div>
              </div>

              <div className="project-section">
                <h3 className="project-label">Updates</h3>
                {project.updates.length ? (
                  <div className="update-feed">
                    {project.updates.slice(0, 4).map((update) => (
                      <div className="update-row" key={update.id}>
                        <p className="small">{update.body}</p>
                        <span className="tiny faint">{relativeDay(update.ts.slice(0, 10))}</span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="tiny faint">No updates yet. One line a day is enough to remember where you left off.</p>
                )}
                <div className="row" style={{ gap: 6, marginTop: 6, alignItems: "flex-start" }}>
                  <textarea
                    rows={2}
                    maxLength={4000}
                    value={updateDrafts[project.id] ?? ""}
                    placeholder="What moved today?"
                    onChange={(event) =>
                      setUpdateDrafts((current) => ({ ...current, [project.id]: event.target.value }))
                    }
                  />
                  <button
                    className="btn btn-sm"
                    disabled={busy === `up-${project.id}` || !(updateDrafts[project.id] ?? "").trim()}
                    onClick={() => void addUpdate(project)}
                  >
                    Post
                  </button>
                </div>
              </div>
            </section>
          ))}
        </div>
      )}

      {creating ? (
        <Modal
          title="New project"
          subtitle="A name is enough; dates and milestones can come later."
          icon="project"
          onClose={() => setCreating(false)}
          footer={
            <>
              <button className="btn btn-ghost" onClick={() => setCreating(false)} disabled={saving}>
                Cancel
              </button>
              <button className="btn btn-primary" onClick={() => void create()} disabled={saving || !draft.name.trim()}>
                {saving ? <Spinner size={14} /> : <Icon name="plus" size={14} />} Create
              </button>
            </>
          }
        >
          <div className="form-grid">
            <div className="field">
              <label htmlFor="project-name">Name</label>
              <input
                id="project-name"
                type="text"
                value={draft.name}
                maxLength={120}
                placeholder="e.g. Rebuild the bike drivetrain"
                onChange={(event) => setDraft({ ...draft, name: event.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor="project-area">Area</label>
              <select
                id="project-area"
                value={draft.area}
                onChange={(event) => setDraft({ ...draft, area: event.target.value })}
              >
                {AREAS.map((entry) => (
                  <option key={entry.id} value={entry.id}>
                    {entry.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="project-status">Status</label>
              <select
                id="project-status"
                value={draft.status}
                onChange={(event) => setDraft({ ...draft, status: event.target.value })}
              >
                {PROJECT_STATUSES.filter((entry) => entry.id !== "archived").map((entry) => (
                  <option key={entry.id} value={entry.id}>
                    {entry.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="project-target">Target date</label>
              <input
                id="project-target"
                type="date"
                value={draft.target_date}
                onChange={(event) => setDraft({ ...draft, target_date: event.target.value })}
              />
            </div>
            <div className="field" style={{ gridColumn: "1 / -1" }}>
              <label htmlFor="project-summary">What is it?</label>
              <textarea
                id="project-summary"
                rows={3}
                maxLength={4000}
                value={draft.summary}
                placeholder="The outcome you want, in a sentence or two."
                onChange={(event) => setDraft({ ...draft, summary: event.target.value })}
              />
            </div>
          </div>
        </Modal>
      ) : null}

      {removing ? (
        <Confirm
          title={`Delete “${removing.name}”?`}
          body={`This removes the project, its ${removing.milestone_count} milestone${removing.milestone_count === 1 ? "" : "s"} and its update log. Its timeline entries stay. This cannot be undone.`}
          confirmLabel="Delete project"
          onClose={() => setRemoving(null)}
          onConfirm={async () => {
            await api(`/projects/${removing.id}/delete`, { method: "POST", body: { confirm: true } });
            setRemoving(null);
            toast("success", "Project deleted", removing.name);
            await reload(true);
          }}
        />
      ) : null}
    </div>
  );
}

function today(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}
