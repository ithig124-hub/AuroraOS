import { useMemo, useState } from "react";
import { Icon } from "../components/Icon";
import { AreaChips, Confirm, TaskLine } from "../components/command";
import { Badge, Callout, Empty, Modal, Spinner, useToast } from "../components/ui";
import { api, ApiError, qs } from "../lib/api";
import { AREAS, hashQuery, areaLabel } from "../lib/command";
import { useApi } from "../lib/hooks";
import type { CommandProject, CommandTask } from "../lib/types";

const STATUSES = [
  { id: "open", label: "Open" },
  { id: "done", label: "Done" },
  { id: "all", label: "Everything" },
];

export function Tasks() {
  const toast = useToast();
  const initialArea = useMemo(() => hashQuery().get("area") ?? "", []);
  const [area, setArea] = useState(initialArea);
  const [status, setStatus] = useState("open");
  const [title, setTitle] = useState("");
  const [priority, setPriority] = useState("normal");
  const [due, setDue] = useState("");
  const [project, setProject] = useState("");
  const [busy, setBusy] = useState("");
  const [removing, setRemoving] = useState<CommandTask | null>(null);
  const [editing, setEditing] = useState<CommandTask | null>(null);
  const [editDraft, setEditDraft] = useState({ title: "", notes: "", due_date: "", priority: "normal", area: "personal", project_id: "" });

  const path = useMemo(() => `/tasks${qs({ area, status })}`, [area, status]);
  const { data, error, reload } = useApi<{ tasks: CommandTask[] }>(path);
  const projects = useApi<{ projects: CommandProject[] }>("/projects");
  const tasks = data?.tasks ?? [];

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

  async function add() {
    const value = title.trim();
    if (!value) return;
    const ok = await run("new", () =>
      api("/tasks", {
        method: "POST",
        body: {
          title: value,
          area: area || "personal",
          priority,
          due_date: due,
          project_id: project,
        },
      }),
    );
    if (ok) {
      setTitle("");
      setDue("");
    }
  }

  function beginEdit(task: CommandTask) {
    setEditing(task);
    setEditDraft({
      title: task.title,
      notes: task.notes,
      due_date: task.due_date ?? "",
      priority: task.priority,
      area: task.area,
      project_id: task.project_id,
    });
  }

  async function saveEdit() {
    if (!editing) return;
    const ok = await run(`edit-${editing.id}`, () =>
      api(`/tasks/${editing.id}`, {
        method: "PATCH",
        body: {
          title: editDraft.title,
          notes: editDraft.notes,
          due_date: editDraft.due_date,
          priority: editDraft.priority,
          area: editDraft.area,
          project_id: editDraft.project_id,
        },
      }),
      "Task updated",
    );
    if (ok) setEditing(null);
  }

  const grouped = useMemo(() => {
    if (area) return [{ area, items: tasks }];
    return AREAS.map((entry) => ({ area: entry.id, items: tasks.filter((task) => task.area === entry.id) })).filter(
      (group) => group.items.length,
    );
  }, [tasks, area]);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Command centre</p>
          <h1>Tasks</h1>
          <p className="page-lede">
            Five areas, one list. Overdue work sorts first, high priority before normal, and everything else by
            the date it is due.
          </p>
        </div>
        <Badge tone={area ? "accent" : "neutral"}>{area ? areaLabel(area) : "All areas"}</Badge>
      </div>

      <div className="glass panel capture">
        <div className="capture-row" style={{ alignItems: "flex-start" }}>
          <input
            type="text"
            value={title}
            maxLength={120}
            placeholder="What needs doing?"
            aria-label="New task"
            onChange={(event) => setTitle(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                void add();
              }
            }}
          />
          <button className="btn btn-primary btn-sm" onClick={() => void add()} disabled={busy === "new" || !title.trim()}>
            {busy === "new" ? <Spinner size={13} /> : <Icon name="plus" size={14} />} Add
          </button>
        </div>
        <div className="capture-row">
          <select value={area} onChange={(event) => setArea(event.target.value)} aria-label="Area">
            <option value="">Personal unless chosen</option>
            {AREAS.map((entry) => (
              <option key={entry.id} value={entry.id}>
                {entry.label}
              </option>
            ))}
          </select>
          <select value={priority} onChange={(event) => setPriority(event.target.value)} aria-label="Priority">
            <option value="low">Low</option>
            <option value="normal">Normal</option>
            <option value="high">High</option>
          </select>
          <input type="date" value={due} aria-label="Due date" onChange={(event) => setDue(event.target.value)} />
          <select value={project} onChange={(event) => setProject(event.target.value)} aria-label="Project">
            <option value="">No project</option>
            {(projects.data?.projects ?? []).map((entry) => (
              <option key={entry.id} value={entry.id}>
                {entry.name}
              </option>
            ))}
          </select>
        </div>
        <p className="tiny faint">
          {area ? `New tasks go to ${areaLabel(area)}.` : "With no area chosen, a task goes to Personal."} The date
          is optional; an undated task simply stays in the list.
        </p>
      </div>

      <div className="glass panel toolbar-panel">
        <AreaChips value={area} onChange={setArea} />
        <div className="range-tabs" role="group" aria-label="Task status">
          {STATUSES.map((entry) => (
            <button
              key={entry.id}
              className={status === entry.id ? "active" : ""}
              onClick={() => setStatus(entry.id)}
            >
              {entry.label}
            </button>
          ))}
        </div>
        <span className="grow" />
        <span className="tiny faint">{data ? `${data.tasks.length} shown` : "reading…"}</span>
      </div>

      {error ? (
        <Callout tone="danger" title="Tasks are not reachable">
          {error.message}
        </Callout>
      ) : null}

      {!data ? (
        <div className="glass panel row" style={{ gap: 10, alignItems: "center", padding: 18 }}>
          <Spinner /> <span className="small muted">Reading tasks…</span>
        </div>
      ) : !tasks.length ? (
        <div className="glass panel">
          <Empty icon="checkSquare" title={status === "done" ? "Nothing finished yet" : "Nothing open here"}>
            {status === "done"
              ? "Finished tasks stay here, with the day they were completed."
              : "Add a task above. It is written to this device straight away, with no confirmation needed to capture work."}
          </Empty>
        </div>
      ) : (
        <div className="stack">
          {grouped.map((group) => (
            <section className="glass panel" key={group.area}>
              <div className="card-head">
                <div>
                  <span className="label">{areaLabel(group.area)}</span>
                  <h2>
                    {group.items.length} task{group.items.length === 1 ? "" : "s"}
                  </h2>
                </div>
                <button className="link-btn" onClick={() => setArea(group.area)}>
                  Focus
                </button>
              </div>
              <div className="task-list">
                {group.items.map((task) => (
                  <div className="task-wrap" key={task.id}>
                    <TaskLine
                      task={task}
                      busy={busy === task.id}
                      showArea={!area}
                      onToggle={(item) =>
                        void run(item.id, () =>
                          api(`/tasks/${item.id}`, { method: "PATCH", body: { done: item.open } }),
                        )
                      }
                      onDelete={(item) => setRemoving(item)}
                    />
                    <button className="link-btn task-edit" onClick={() => beginEdit(task)}>
                      Edit
                    </button>
                  </div>
                ))}
              </div>
            </section>
          ))}
        </div>
      )}

      {editing ? (
        <Modal
          title="Edit task"
          icon="checkSquare"
          onClose={() => setEditing(null)}
          footer={
            <>
              <button className="btn btn-ghost" onClick={() => setEditing(null)}>
                Cancel
              </button>
              <button
                className="btn btn-primary"
                disabled={busy === `edit-${editing.id}` || !editDraft.title.trim()}
                onClick={() => void saveEdit()}
              >
                Save
              </button>
            </>
          }
        >
          <div className="form-grid">
            <div className="field" style={{ gridColumn: "1 / -1" }}>
              <label htmlFor="task-title">Title</label>
              <input
                id="task-title"
                type="text"
                value={editDraft.title}
                maxLength={120}
                onChange={(event) => setEditDraft({ ...editDraft, title: event.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor="task-area">Area</label>
              <select
                id="task-area"
                value={editDraft.area}
                onChange={(event) => setEditDraft({ ...editDraft, area: event.target.value })}
              >
                {AREAS.map((entry) => (
                  <option key={entry.id} value={entry.id}>
                    {entry.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="task-priority">Priority</label>
              <select
                id="task-priority"
                value={editDraft.priority}
                onChange={(event) => setEditDraft({ ...editDraft, priority: event.target.value })}
              >
                <option value="low">Low</option>
                <option value="normal">Normal</option>
                <option value="high">High</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="task-due">Due date</label>
              <input
                id="task-due"
                type="date"
                value={editDraft.due_date}
                onChange={(event) => setEditDraft({ ...editDraft, due_date: event.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor="task-project">Project</label>
              <select
                id="task-project"
                value={editDraft.project_id}
                onChange={(event) => setEditDraft({ ...editDraft, project_id: event.target.value })}
              >
                <option value="">No project</option>
                {(projects.data?.projects ?? []).map((entry) => (
                  <option key={entry.id} value={entry.id}>
                    {entry.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="field" style={{ gridColumn: "1 / -1" }}>
              <label htmlFor="task-notes">Notes</label>
              <textarea
                id="task-notes"
                rows={3}
                value={editDraft.notes}
                maxLength={2000}
                onChange={(event) => setEditDraft({ ...editDraft, notes: event.target.value })}
              />
            </div>
          </div>
        </Modal>
      ) : null}

      {removing ? (
        <Confirm
          title={`Delete “${removing.title}”?`}
          body="The task is removed from the list. The timeline keeps the fact that it existed, and a finished task can be recreated in a moment."
          confirmLabel="Delete task"
          onClose={() => setRemoving(null)}
          onConfirm={async () => {
            await api(`/tasks/${removing.id}/delete`, { method: "POST", body: { confirm: true } });
            setRemoving(null);
            toast("success", "Task deleted", removing.title);
            await reload(true);
          }}
        />
      ) : null}
    </div>
  );
}
