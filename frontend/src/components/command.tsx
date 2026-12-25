import { useState } from "react";
import { Icon } from "./Icon";
import { Badge, Bar, Empty, Modal, Spinner, useToast } from "./ui";
import { api, ApiError } from "../lib/api";
import {
  AREAS,
  CAPTURE_KINDS,
  dayHeading,
  kindIcon,
  kindLabel,
  localDayKey,
  relativeDay,
  shortDay,
  timeOf,
} from "../lib/command";
import type { CommandProject, CommandTask, TimelineEvent } from "../lib/types";

/** The five fixed areas as a filter row. */
export function AreaChips({
  value,
  onChange,
  allLabel = "All areas",
  allowAll = true,
}: {
  value: string;
  onChange: (area: string) => void;
  allLabel?: string;
  allowAll?: boolean;
}) {
  return (
    <div className="chip-row" role="group" aria-label="Area">
      {allowAll ? (
        <button type="button" className={`chip ${value === "" ? "active" : ""}`} onClick={() => onChange("")}>
          {allLabel}
        </button>
      ) : null}
      {AREAS.map((area) => (
        <button
          type="button"
          key={area.id}
          className={`chip ${value === area.id ? "active" : ""}`}
          onClick={() => onChange(area.id)}
          title={area.note}
        >
          <Icon name={area.icon} size={13} />
          {area.label}
        </button>
      ))}
    </div>
  );
}

/**
 * A confirmation dialog that actually names the consequence.
 *
 * Every consequential call in the command centre goes through this: deleting a
 * project, promoting an idea, confirming one of Xander's proposals. The service
 * enforces the same rule, so this is the readable half of it, not the only one.
 */
export function Confirm({
  title,
  body,
  confirmLabel = "Confirm",
  onConfirm,
  onClose,
  danger = true,
}: {
  title: string;
  body: string;
  confirmLabel?: string;
  onConfirm: () => Promise<unknown>;
  onClose: () => void;
  danger?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return (
    <Modal
      title={title}
      icon="alert"
      onClose={onClose}
      footer={
        <>
          <button className="btn btn-ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button
            className={`btn ${danger ? "btn-danger" : "btn-primary"}`}
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              setError("");
              try {
                await onConfirm();
              } catch (err) {
                setError(err instanceof ApiError ? err.message : "That could not be done.");
              } finally {
                setBusy(false);
              }
            }}
          >
            {busy ? <Spinner size={14} /> : null} {confirmLabel}
          </button>
        </>
      }
    >
      <p className="small muted">{body}</p>
      {error ? <p className="small danger-text">{error}</p> : null}
    </Modal>
  );
}

export function ProjectProgress({ project }: { project: CommandProject }) {
  const source =
    project.progress_source === "milestones"
      ? `${project.milestones_done}/${project.milestone_count} milestones`
      : project.progress_source === "status"
        ? "marked done"
        : "set by hand";
  return (
    <div className="project-progress">
      <Bar value={project.progress} label={`${project.name} progress`} />
      <div className="row between tiny faint">
        <span>
          {project.progress}% · {source}
        </span>
        {project.target_date ? (
          <span className={project.overdue ? "danger-text" : ""}>
            {project.overdue ? "Was due " : "Target "}
            {shortDay(project.target_date)}
          </span>
        ) : null}
      </div>
    </div>
  );
}

export function TaskLine({
  task,
  onToggle,
  onDelete,
  showArea = true,
  busy = false,
}: {
  task: CommandTask;
  onToggle: (task: CommandTask) => void;
  onDelete?: (task: CommandTask) => void;
  showArea?: boolean;
  busy?: boolean;
}) {
  return (
    <div className={`task-line ${task.open ? "" : "done"}`}>
      <label className="check">
        <input
          type="checkbox"
          checked={!task.open}
          disabled={busy}
          onChange={() => onToggle(task)}
          aria-label={`${task.open ? "Complete" : "Reopen"} ${task.title}`}
        />
      </label>
      <div className="task-main">
        <strong>{task.title}</strong>
        <div className="task-meta">
          {showArea ? <span className="task-chip">{task.area_label}</span> : null}
          {task.project_name ? <span className="task-chip">{task.project_name}</span> : null}
          {task.due_date ? (
            <span className={task.overdue ? "task-due late" : "task-due"}>
              {task.overdue ? "Overdue · " : "Due "}
              {relativeDay(task.due_date)}
            </span>
          ) : null}
          {task.priority !== "normal" ? <Badge tone={task.priority === "high" ? "danger" : "neutral"}>{task.priority}</Badge> : null}
          {task.notes ? <span className="task-note" title={task.notes}>{task.notes}</span> : null}
        </div>
      </div>
      {onDelete ? (
        <button className="icon-btn" onClick={() => onDelete(task)} aria-label={`Delete ${task.title}`}>
          <Icon name="trash" size={15} />
        </button>
      ) : null}
    </div>
  );
}

/** Quick Capture: one box, five destinations, one request. */
export function CaptureBox({
  area = "personal",
  projectId = "",
  compact = false,
  onSaved,
}: {
  area?: string;
  projectId?: string;
  compact?: boolean;
  onSaved?: () => void;
}) {
  const toast = useToast();
  const [kind, setKind] = useState("task");
  const [text, setText] = useState("");
  const [areaValue, setAreaValue] = useState(area);
  const [due, setDue] = useState("");
  const [busy, setBusy] = useState(false);

  async function save() {
    const value = text.trim();
    if (!value || busy) return;
    setBusy(true);
    try {
      const result = await api<{ kind: string; href: string; created: { title?: string; text?: string } }>(
        "/command/capture",
        {
          method: "POST",
          body: {
            kind,
            text: value,
            area: areaValue,
            project_id: projectId,
            due_at: kind === "reminder" && due ? new Date(due).toISOString() : "",
          },
        },
      );
      toast(
        "success",
        `${kindLabel(result.kind)} captured`,
        result.created?.title || result.created?.text || "Saved on this device.",
      );
      setText("");
      setDue("");
      onSaved?.();
    } catch (err) {
      toast("error", "Not captured", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={`capture ${compact ? "compact" : ""}`}>
      <div className="capture-kinds" role="group" aria-label="What to capture">
        {CAPTURE_KINDS.map((entry) => (
          <button
            type="button"
            key={entry.id}
            className={`chip ${kind === entry.id ? "active" : ""}`}
            onClick={() => setKind(entry.id)}
          >
            <Icon name={entry.icon} size={13} />
            {entry.label}
          </button>
        ))}
      </div>
      <textarea
        rows={compact ? 2 : 3}
        value={text}
        maxLength={4000}
        placeholder={
          kind === "note"
            ? "Write the thought; the first line becomes the title."
            : kind === "reminder"
              ? "What should Aurora remind you about?"
              : `Capture a ${kind}…`
        }
        aria-label={`New ${kind}`}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) {
            event.preventDefault();
            void save();
          }
        }}
      />
      <div className="capture-row">
        <select value={areaValue} onChange={(event) => setAreaValue(event.target.value)} aria-label="Area">
          {AREAS.map((entry) => (
            <option key={entry.id} value={entry.id}>
              {entry.label}
            </option>
          ))}
        </select>
        {kind === "reminder" ? (
          <input
            type="datetime-local"
            value={due}
            aria-label="Remind me at"
            onChange={(event) => setDue(event.target.value)}
          />
        ) : null}
        <span className="grow" />
        <span className="tiny faint">Ctrl + Enter</span>
        <button className="btn btn-primary btn-sm" onClick={() => void save()} disabled={busy || !text.trim()}>
          {busy ? <Spinner size={13} /> : <Icon name="plus" size={14} />} Capture
        </button>
      </div>
      <p className="tiny faint">
        Captured into this device's database. A reminder raises a real notification when it comes due.
      </p>
    </div>
  );
}

export function TimelineFeed({
  events,
  onDelete,
  emptyTitle = "Nothing recorded yet",
  emptyHint = "Finishing a task, reaching a milestone or capturing something writes the first entry.",
}: {
  events: TimelineEvent[];
  onDelete?: (event: TimelineEvent) => void;
  emptyTitle?: string;
  emptyHint?: string;
}) {
  if (!events.length) {
    return (
      <Empty icon="history" title={emptyTitle}>
        {emptyHint}
      </Empty>
    );
  }
  const groups = new Map<string, TimelineEvent[]>();
  for (const event of events) {
    const key = localDayKey(event.ts);
    const list = groups.get(key);
    if (list) list.push(event);
    else groups.set(key, [event]);
  }
  return (
    <div className="timeline-feed">
      {Array.from(groups.entries()).map(([day, items]) => (
        <section className="tl-group" key={day}>
          <h4 className="day-head">{dayHeading(day)}</h4>
          {items.map((event) => (
            <div className="tl-item" key={event.id}>
              <span className="tl-ico" title={kindLabel(event.kind)}>
                <Icon name={kindIcon(event.kind)} size={14} />
              </span>
              <div className="tl-body">
                <div className="tl-head">
                  <strong>{event.title}</strong>
                  <span className="tiny faint">{timeOf(event.ts)}</span>
                </div>
                {event.body ? <p className="small muted">{event.body}</p> : null}
                <div className="row wrap" style={{ gap: 6 }}>
                  {event.area ? <span className="task-chip">{event.area}</span> : null}
                  <span className="tiny faint">{kindLabel(event.kind)}</span>
                  {event.source !== "manual" ? <span className="tiny faint">· written by Aurora</span> : null}
                </div>
              </div>
              {onDelete && event.source === "manual" ? (
                <button className="icon-btn" onClick={() => onDelete(event)} aria-label={`Delete ${event.title}`}>
                  <Icon name="trash" size={14} />
                </button>
              ) : null}
            </div>
          ))}
        </section>
      ))}
    </div>
  );
}
