import { useState } from "react";
import type { PageId } from "../components/Shell";
import { Icon, type IconName } from "../components/Icon";
import { CaptureBox, ProjectProgress, TaskLine, TimelineFeed } from "../components/command";
import { Badge, Callout, Empty, Spinner, useToast } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { areaIcon, relativeDay, statusTone } from "../lib/command";
import { useApi } from "../lib/hooks";
import type { CommandOverview, CommandTask } from "../lib/types";

const QUICK_LINKS: { page: PageId; label: string; icon: IconName }[] = [
  { page: "projects", label: "Projects", icon: "project" },
  { page: "tasks", label: "Tasks", icon: "checkSquare" },
  { page: "ideas", label: "Idea Vault", icon: "lightbulb" },
  { page: "timeline", label: "Timeline", icon: "history" },
  { page: "ambient", label: "Ambient Mode", icon: "moon" },
];

const AREA_ROOMS: Record<string, PageId> = {
  engineering: "engineering",
  basketball: "sports",
  music: "music",
};

export function Command({ navigate }: { navigate: (page: PageId) => void }) {
  const { data, error, reload } = useApi<CommandOverview>("/command/overview", { poll: 60000 });
  const toast = useToast();
  const [busy, setBusy] = useState("");

  async function toggle(task: CommandTask) {
    setBusy(task.id);
    try {
      await api(`/tasks/${task.id}`, { method: "PATCH", body: { done: task.open } });
      await reload(true);
    } catch (err) {
      toast("error", "Task not changed", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy("");
    }
  }

  function openProject(id: string) {
    window.location.hash = `#/projects?project=${id}`;
  }

  const counts = data?.counts;

  return (
    <div className="page cmd-page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Command centre</p>
          <h1>Today</h1>
          <p className="page-lede">
            One place for school, engineering, personal, basketball and music. Every number below is read
            from this device — if a list is empty it says so, because there is nothing to show yet.
          </p>
        </div>
        <div className="row wrap" style={{ gap: 8 }}>
          <button className="btn btn-sm" onClick={() => navigate("ambient")}>
            <Icon name="moon" size={14} /> Ambient
          </button>
          <button className="btn btn-sm" onClick={() => void reload()}>
            <Icon name="refresh" size={14} /> Refresh
          </button>
        </div>
      </div>

      {error ? (
        <Callout tone="danger" title="The command centre is not reachable">
          {error.message}
          <div style={{ marginTop: 8 }}>
            <button className="btn btn-sm" onClick={() => void reload()}>
              <Icon name="refresh" size={14} /> Retry
            </button>
          </div>
        </Callout>
      ) : null}

      {!data ? (
        <div className="glass panel row" style={{ gap: 10, alignItems: "center", padding: 18 }}>
          <Spinner /> <span className="small muted">Reading the command centre…</span>
        </div>
      ) : (
        <>
          <div className="cmd-stats">
            <Stat label="Due today" value={counts?.due_today ?? 0} icon="clock" onClick={() => navigate("tasks")} />
            <Stat label="Open tasks" value={counts?.open_tasks ?? 0} icon="checkSquare" onClick={() => navigate("tasks")} />
            <Stat label="Active projects" value={counts?.active_projects ?? 0} icon="project" onClick={() => navigate("projects")} />
            <Stat label="Ideas held" value={counts?.ideas ?? 0} icon="lightbulb" onClick={() => navigate("ideas")} />
            <Stat label="Reminders due" value={counts?.reminders_due ?? 0} icon="bell" onClick={() => navigate("timeline")} />
          </div>

          {data.attention.length ? (
            <Callout tone="warn" title="Worth a look">
              <ul className="plain-list">
                {data.attention.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </Callout>
          ) : null}

          <div className="cmd-grid">
            <div className="stack">
              <section className="glass panel">
                <div className="card-head">
                  <div>
                    <span className="label">Focus</span>
                    <h2>Next tasks</h2>
                  </div>
                  <button className="link-btn" onClick={() => navigate("tasks")}>
                    All tasks
                  </button>
                </div>
                {data.focus.length ? (
                  <div className="task-list">
                    {data.focus.map((entry) => (
                      <TaskLine
                        key={entry.id}
                        busy={busy === entry.id}
                        task={{ ...entry, notes: "", done_at: null, open: true, created_at: "", updated_at: "" }}
                        onToggle={toggle}
                      />
                    ))}
                  </div>
                ) : (
                  <Empty icon="checkSquare" title="No open tasks">
                    Add one below, or from the Tasks page. Overdue work sorts first once there is any.
                  </Empty>
                )}
              </section>

              <section className="glass panel">
                <div className="card-head">
                  <div>
                    <span className="label">Projects</span>
                    <h2>In flight</h2>
                  </div>
                  <button className="link-btn" onClick={() => navigate("projects")}>
                    My Projects
                  </button>
                </div>
                {data.projects.length ? (
                  <div className="stack" style={{ gap: 12 }}>
                    {data.projects.map((project) => (
                      <button
                        key={project.id}
                        className="cmd-project-row"
                        onClick={() => openProject(project.id)}
                      >
                        <div className="row between" style={{ gap: 10 }}>
                          <strong>{project.name}</strong>
                          <Badge tone={statusTone(project.status)}>{project.status_label}</Badge>
                        </div>
                        <ProjectProgress
                          project={{
                            ...project,
                            milestones: [],
                            milestone_count: project.milestones,
                            milestones_done: project.milestones_done,
                            updates: [],
                            tasks: { open: project.open_tasks, total: project.open_tasks },
                            manual_progress: project.progress,
                            next_milestone: null,
                            overdue_milestones: [],
                            pinned: false,
                            summary: "",
                            created_at: "",
                            updated_at: "",
                            start_date: null,
                            area: project.area,
                            area_label: project.area_label,
                          }}
                        />
                        <span className="tiny faint">
                          {project.area_label} · {project.open_tasks} open task{project.open_tasks === 1 ? "" : "s"}
                        </span>
                      </button>
                    ))}
                  </div>
                ) : (
                  <Empty icon="project" title="No projects yet">
                    Create one on My Projects, or promote an idea from the Idea Vault.
                  </Empty>
                )}
              </section>

              <section className="glass panel">
                <div className="card-head">
                  <div>
                    <span className="label">Milestones</span>
                    <h2>Coming up</h2>
                  </div>
                </div>
                {data.upcoming.length ? (
                  <div className="stack" style={{ gap: 8 }}>
                    {data.upcoming.map((item) => (
                      <div className="cmd-upcoming" key={`${item.project_id}-${item.title}`}>
                        <Icon name="checkSquare" size={15} />
                        <div className="grow">
                          <strong>{item.title}</strong>
                          <span className="tiny faint">
                            {item.project} · {item.area_label}
                          </span>
                        </div>
                        <span className={item.due_date ? "tiny" : "tiny faint"}>
                          {item.due_date ? relativeDay(item.due_date) : "No date"}
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="small muted">
                    No upcoming milestones. Add one to a project and it will appear here with its date.
                  </p>
                )}
              </section>
            </div>

            <div className="stack">
              <section className="glass panel">
                <div className="card-head">
                  <div>
                    <span className="label">Quick Capture</span>
                    <h2>Get it out of your head</h2>
                  </div>
                  <Icon name="sparkles" size={16} />
                </div>
                <CaptureBox onSaved={() => void reload(true)} />
              </section>

              <section className="glass panel">
                <div className="card-head">
                  <div>
                    <span className="label">Areas</span>
                    <h2>Five rooms</h2>
                  </div>
                </div>
                <div className="cmd-areas">
                  {data.areas.map((area) => {
                    const room = AREA_ROOMS[area.id];
                    return (
                      <button
                        key={area.id}
                        className="cmd-area"
                        onClick={() => {
                          if (room) navigate(room);
                          else window.location.hash = `#/tasks?area=${area.id}`;
                        }}
                      >
                        <span className="cmd-area-ico">
                          <Icon name={areaIcon(area.id)} size={17} />
                        </span>
                        <span className="grow">
                          <strong>{area.label}</strong>
                          <span className="tiny faint">
                            {area.active_projects} project{area.active_projects === 1 ? "" : "s"} ·{" "}
                            {area.open_tasks} open · {area.ideas} idea{area.ideas === 1 ? "" : "s"}
                          </span>
                        </span>
                        <Icon name="chevronRight" size={15} />
                      </button>
                    );
                  })}
                </div>
              </section>

              <section className="glass panel">
                <div className="card-head">
                  <div>
                    <span className="label">Timeline</span>
                    <h2>Recently</h2>
                  </div>
                  <button className="link-btn" onClick={() => navigate("timeline")}>
                    Full timeline
                  </button>
                </div>
                <TimelineFeed
                  events={data.timeline}
                  emptyTitle="The timeline is empty"
                  emptyHint="It fills as you finish tasks, reach milestones and capture ideas."
                />
              </section>

              <section className="glass panel">
                <div className="card-head">
                  <div>
                    <span className="label">Shortcuts</span>
                    <h2>Jump straight in</h2>
                  </div>
                </div>
                <div className="row wrap" style={{ gap: 8 }}>
                  {QUICK_LINKS.map((link) => (
                    <button key={link.page} className="chip" onClick={() => navigate(link.page)}>
                      <Icon name={link.icon} size={13} />
                      {link.label}
                    </button>
                  ))}
                </div>
                <p className="tiny faint" style={{ marginTop: 10 }}>
                  Ctrl + K searches every project, task, idea, note and timeline entry. Ctrl + Shift + K opens
                  Quick Capture from anywhere.
                </p>
              </section>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

function Stat({
  label,
  value,
  icon,
  onClick,
}: {
  label: string;
  value: number;
  icon: IconName;
  onClick: () => void;
}) {
  return (
    <button className="glass stat-tile" onClick={onClick}>
      <span className="stat-ico">
        <Icon name={icon} size={17} />
      </span>
      <span className="stat-value">{value}</span>
      <span className="stat-label">{label}</span>
    </button>
  );
}
