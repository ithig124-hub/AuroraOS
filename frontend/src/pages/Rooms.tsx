import { useState, type ReactNode } from "react";
import type { PageId } from "../components/Shell";
import { Icon } from "../components/Icon";
import { CaptureBox, ProjectProgress, TaskLine, TimelineFeed } from "../components/command";
import { Badge, Callout, Empty, Spinner, useToast } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { shortDay, statusTone } from "../lib/command";
import { useApi } from "../lib/hooks";
import type { CommandRoom, CommandTask } from "../lib/types";

/**
 * One room, three areas.
 *
 * The Lab, the Centre and the Music Room are the same page with a different
 * lens: that area's projects, open tasks, ideas and recent history. Nothing is
 * duplicated into a separate database and nothing is invented for the room —
 * if the area is empty, the room says it is empty.
 */
function Room({
  area,
  title,
  lede,
  icon,
  focusLabel,
  navigate,
  extra,
}: {
  area: "engineering" | "basketball" | "music";
  title: string;
  lede: string;
  icon: "flask" | "ball" | "music";
  focusLabel: string;
  navigate: (page: PageId) => void;
  extra?: ReactNode;
}) {
  const toast = useToast();
  const { data, error, reload } = useApi<CommandRoom>(`/command/room/${area}`, { poll: 60000 });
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

  const counts = data?.counts;

  return (
    <div className="page room-page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Command centre</p>
          <h1 className="row" style={{ gap: 10, alignItems: "center" }}>
            <span className="room-icon">
              <Icon name={icon} size={22} />
            </span>
            {title}
          </h1>
          <p className="page-lede">{lede}</p>
        </div>
        <button className="btn btn-sm" onClick={() => navigate("command")}>
          <Icon name="arrowLeft" size={14} /> Command centre
        </button>
      </div>

      {error ? (
        <Callout tone="danger" title={`${title} is not reachable`}>
          {error.message}
        </Callout>
      ) : null}

      {extra}

      {!data ? (
        <div className="glass panel row" style={{ gap: 10, alignItems: "center", padding: 18 }}>
          <Spinner /> <span className="small muted">Opening the room…</span>
        </div>
      ) : (
        <>
          <div className="cmd-stats">
            <div className="glass stat-tile">
              <span className="stat-value">{counts?.active_projects ?? 0}</span>
              <span className="stat-label">Active projects</span>
            </div>
            <div className="glass stat-tile">
              <span className="stat-value">{counts?.open_tasks ?? 0}</span>
              <span className="stat-label">Open tasks</span>
            </div>
            <div className="glass stat-tile">
              <span className="stat-value">{counts?.overdue ?? 0}</span>
              <span className="stat-label">Overdue</span>
            </div>
            <div className="glass stat-tile">
              <span className="stat-value">{counts?.ideas ?? 0}</span>
              <span className="stat-label">Ideas</span>
            </div>
            <div className="glass stat-tile">
              <span className="stat-value">{counts?.events ?? 0}</span>
              <span className="stat-label">Recorded events</span>
            </div>
          </div>

          <div className="cmd-grid">
            <div className="stack">
              <section className="glass panel">
                <div className="card-head">
                  <div>
                    <span className="label">Projects</span>
                    <h2>{data.area.label} work</h2>
                  </div>
                  <button className="link-btn" onClick={() => navigate("projects")}>
                    My Projects
                  </button>
                </div>
                {data.projects.length ? (
                  <div className="stack" style={{ gap: 14 }}>
                    {data.projects.map((project) => (
                      <div className="room-project" key={project.id}>
                        <div className="row between" style={{ gap: 8 }}>
                          <button
                            className="link-btn"
                            onClick={() => {
                              window.location.hash = `#/projects?project=${project.id}`;
                            }}
                          >
                            <strong>{project.name}</strong>
                          </button>
                          <Badge tone={statusTone(project.status)}>{project.status_label}</Badge>
                        </div>
                        {project.summary ? <p className="small muted">{project.summary}</p> : null}
                        <ProjectProgress project={project} />
                        <p className="tiny faint">
                          {project.next_milestone
                            ? `Next: ${project.next_milestone.title}${
                                project.next_milestone.due_date ? ` · ${shortDay(project.next_milestone.due_date)}` : ""
                              }`
                            : project.milestone_count
                              ? "Every milestone is done."
                              : "No milestones yet."}
                        </p>
                      </div>
                    ))}
                  </div>
                ) : (
                  <Empty icon="project" title={`No ${data.area.label.toLowerCase()} projects`}>
                    Create one on My Projects and choose this area — it will appear here.
                  </Empty>
                )}
              </section>

              <section className="glass panel">
                <div className="card-head">
                  <div>
                    <span className="label">Timeline</span>
                    <h2>Recent history</h2>
                  </div>
                  <button className="link-btn" onClick={() => navigate("timeline")}>
                    Full timeline
                  </button>
                </div>
                <TimelineFeed
                  events={data.timeline}
                  emptyTitle={`Nothing recorded in ${data.area.label.toLowerCase()} yet`}
                  emptyHint="Finishing a task or capturing an idea writes the first line."
                />
              </section>
            </div>

            <div className="stack">
              <section className="glass panel">
                <div className="card-head">
                  <div>
                    <span className="label">Capture</span>
                    <h2>{focusLabel}</h2>
                  </div>
                  <Icon name={icon} size={16} />
                </div>
                <CaptureBox area={area} compact onSaved={() => void reload(true)} />
              </section>

              <section className="glass panel">
                <div className="card-head">
                  <div>
                    <span className="label">Tasks</span>
                    <h2>Open right now</h2>
                  </div>
                  <button className="link-btn" onClick={() => navigate("tasks")}>
                    All tasks
                  </button>
                </div>
                {data.tasks.length ? (
                  <div className="task-list">
                    {data.tasks.map((task) => (
                      <TaskLine
                        key={task.id}
                        task={task}
                        busy={busy === task.id}
                        showArea={false}
                        onToggle={toggle}
                      />
                    ))}
                  </div>
                ) : (
                  <Empty icon="checkSquare" title="Nothing open">
                    Capture a task above, or open the Tasks page.
                  </Empty>
                )}
              </section>

              <section className="glass panel">
                <div className="card-head">
                  <div>
                    <span className="label">Idea Vault</span>
                    <h2>Kept for later</h2>
                  </div>
                  <button className="link-btn" onClick={() => navigate("ideas")}>
                    All ideas
                  </button>
                </div>
                {data.ideas.length ? (
                  <div className="stack" style={{ gap: 8 }}>
                    {data.ideas.slice(0, 5).map((idea) => (
                      <button
                        className="cmd-upcoming"
                        key={idea.id}
                        onClick={() => {
                          window.location.hash = `#/ideas?idea=${idea.id}`;
                        }}
                      >
                        <Icon name="lightbulb" size={15} />
                        <span className="grow">
                          <strong>{idea.title}</strong>
                          <span className="tiny faint">{idea.status_label}</span>
                        </span>
                        <Icon name="chevronRight" size={14} />
                      </button>
                    ))}
                  </div>
                ) : (
                  <p className="small muted">No ideas held in this area.</p>
                )}
              </section>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

export function Engineering({ navigate }: { navigate: (page: PageId) => void }) {
  return (
    <Room
      area="engineering"
      title="Engineering Lab"
      icon="flask"
      focusLabel="Log a build step"
      lede="Builds, repairs and systems. Milestones are the working method here: a project with no milestones reports progress from the number you set yourself, and says so."
      navigate={navigate}
    />
  );
}

export function Sports({ navigate }: { navigate: (page: PageId) => void }) {
  return (
    <Room
      area="basketball"
      title="Sports Centre"
      icon="ball"
      focusLabel="Log a session"
      lede="Training, games and recovery. A session recorded here is a timeline entry you typed; Aurora does not invent drills, scores or minutes."
      navigate={navigate}
      extra={
        <section className="glass panel sport-room-card">
          <div className="row wrap" style={{ gap: 12, alignItems: "center" }}>
            <span className="room-icon"><Icon name="route" size={20} /></span>
            <div className="grow">
              <span className="label">Sports tracker</span>
              <h2 style={{ marginTop: 2 }}>Runs, rides, walks and gym sessions</h2>
              <p className="small muted" style={{ margin: "4px 0 0" }}>
                Record a run with your phone's GPS, add a manual session, or import a GPX file. You get a route map,
                per-kilometre and 400 m / 100 m splits, personal records and a weekly goal ring.
              </p>
            </div>
            <button className="btn btn-primary" onClick={() => navigate("sporttracker")}>
              <Icon name="route" size={15} /> Open Sports tracker
            </button>
          </div>
        </section>
      }
    />
  );
}

export function Music({ navigate }: { navigate: (page: PageId) => void }) {
  return (
    <Room
      area="music"
      title="Music Room"
      icon="music"
      focusLabel="Note what you played"
      lede="Practice, writing and recording. Keep a project for an album, tasks for the parts, and an idea for the riff you do not want to lose."
      navigate={navigate}
    />
  );
}
