import { useMemo, useState } from "react";
import { Icon } from "../components/Icon";
import { AreaChips, Confirm, TimelineFeed } from "../components/command";
import { Badge, Callout, Spinner, useToast } from "../components/ui";
import { api, ApiError, qs } from "../lib/api";
import { TIMELINE_KINDS, areaLabel, kindLabel, relativeDay, shortDay, timeOf } from "../lib/command";
import { useApi } from "../lib/hooks";
import type { Reminder, TimelineEvent } from "../lib/types";

export function Timeline() {
  const toast = useToast();
  const [area, setArea] = useState("");
  const [kind, setKind] = useState("");
  const [limit, setLimit] = useState(60);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [newKind, setNewKind] = useState("note");
  const [when, setWhen] = useState("");
  const [busy, setBusy] = useState("");
  const [removing, setRemoving] = useState<TimelineEvent | null>(null);
  const [removingReminder, setRemovingReminder] = useState<Reminder | null>(null);
  const [reminderText, setReminderText] = useState("");
  const [reminderDue, setReminderDue] = useState("");

  const path = useMemo(() => `/timeline${qs({ area, kind, limit })}`, [area, kind, limit]);
  const { data, error, reload } = useApi<{ events: TimelineEvent[] }>(path);
  const reminders = useApi<{ reminders: Reminder[] }>("/reminders?include_done=false", { poll: 60000 });

  async function run(key: string, task: () => Promise<unknown>, success?: string) {
    setBusy(key);
    try {
      await task();
      await Promise.all([reload(true), reminders.reload(true)]);
      if (success) toast("success", success);
      return true;
    } catch (err) {
      toast("error", "Not saved", err instanceof ApiError ? err.message : "Unexpected error.");
      return false;
    } finally {
      setBusy("");
    }
  }

  async function addEvent() {
    const value = title.trim();
    if (!value) return;
    const ok = await run("event", () =>
      api("/timeline", {
        method: "POST",
        body: {
          title: value,
          body: body.trim(),
          kind: newKind,
          area,
          ts: when ? new Date(when).toISOString() : "",
        },
      }),
    );
    if (ok) {
      setTitle("");
      setBody("");
      setWhen("");
    }
  }

  async function addReminder() {
    const value = reminderText.trim();
    if (!value || !reminderDue) return;
    const ok = await run("reminder", () =>
      api("/reminders", {
        method: "POST",
        body: { text: value, due_at: new Date(reminderDue).toISOString(), area: area || "personal" },
      }),
    );
    if (ok) {
      setReminderText("");
      setReminderDue("");
    }
  }

  const events = data?.events ?? [];

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Command centre</p>
          <h1>Personal Timeline</h1>
          <p className="page-lede">
            What happened, in the order it happened. Aurora writes an entry when you finish a task, reach a
            milestone or capture an idea; you can add your own. Entries Aurora wrote cannot be deleted, because
            they record something that occurred.
          </p>
        </div>
        <Badge tone="neutral">{data ? `${data.events.length} shown` : "reading…"}</Badge>
      </div>

      <div className="cmd-split">
        <div className="stack">
          <section className="glass panel">
            <div className="card-head">
              <div>
                <span className="label">Filters</span>
                <h2>Narrow the record</h2>
              </div>
              <button className="link-btn" onClick={() => { setArea(""); setKind(""); }}>
                Clear
              </button>
            </div>
            <AreaChips value={area} onChange={setArea} />
            <div className="row" style={{ gap: 8, marginTop: 8 }}>
              <select value={kind} onChange={(event) => setKind(event.target.value)} aria-label="Filter by kind">
                <option value="">Every kind</option>
                {TIMELINE_KINDS.map((entry) => (
                  <option key={entry} value={entry}>
                    {kindLabel(entry)}
                  </option>
                ))}
              </select>
              <span className="grow" />
              <button className="btn btn-sm btn-ghost" onClick={() => setLimit(limit === 60 ? 200 : 60)}>
                {limit === 60 ? "Show more" : "Show fewer"}
              </button>
            </div>
          </section>

          <section className="glass panel">
            <div className="card-head">
              <div>
                <span className="label">Add</span>
                <h2>Write it down</h2>
              </div>
            </div>
            <div className="form-grid">
              <div className="field" style={{ gridColumn: "1 / -1" }}>
                <label htmlFor="event-title">What happened</label>
                <input
                  id="event-title"
                  type="text"
                  value={title}
                  maxLength={120}
                  placeholder="e.g. First full-court scrimmage"
                  onChange={(event) => setTitle(event.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="event-kind">Kind</label>
                <select id="event-kind" value={newKind} onChange={(event) => setNewKind(event.target.value)}>
                  {TIMELINE_KINDS.map((entry) => (
                    <option key={entry} value={entry}>
                      {kindLabel(entry)}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="event-when">When</label>
                <input
                  id="event-when"
                  type="datetime-local"
                  value={when}
                  onChange={(event) => setWhen(event.target.value)}
                />
                <span className="hint">Leave empty for now.</span>
              </div>
              <div className="field" style={{ gridColumn: "1 / -1" }}>
                <label htmlFor="event-body">Detail</label>
                <textarea
                  id="event-body"
                  rows={2}
                  value={body}
                  maxLength={4000}
                  onChange={(event) => setBody(event.target.value)}
                />
              </div>
            </div>
            <div className="row" style={{ gap: 8, marginTop: 8 }}>
              <span className="tiny faint">
                Filed under {area ? areaLabel(area) : "no area unless one is filtered above"}
              </span>
              <span className="grow" />
              <button className="btn btn-primary btn-sm" onClick={() => void addEvent()} disabled={busy === "event" || !title.trim()}>
                {busy === "event" ? <Spinner size={13} /> : <Icon name="plus" size={14} />} Add to timeline
              </button>
            </div>
          </section>

          <section className="glass panel">
            <div className="card-head">
              <div>
                <span className="label">Reminders</span>
                <h2>Waiting</h2>
              </div>
              <Badge tone={reminders.data?.reminders.length ? "accent" : "neutral"}>
                {reminders.data?.reminders.length ?? 0}
              </Badge>
            </div>
            <div className="row" style={{ gap: 6, alignItems: "flex-start" }}>
              <input
                type="text"
                value={reminderText}
                maxLength={120}
                placeholder="Remind me to…"
                aria-label="Reminder text"
                onChange={(event) => setReminderText(event.target.value)}
              />
              <input
                type="datetime-local"
                value={reminderDue}
                aria-label="Remind me at"
                onChange={(event) => setReminderDue(event.target.value)}
              />
              <button
                className="btn btn-sm btn-primary"
                onClick={() => void addReminder()}
                disabled={busy === "reminder" || !reminderText.trim() || !reminderDue}
              >
                Set
              </button>
            </div>
            {reminders.data?.reminders.length ? (
              <div className="stack" style={{ gap: 4, marginTop: 10 }}>
                {reminders.data.reminders.map((reminder) => (
                  <div className={`reminder-row ${reminder.done ? "done" : ""}`} key={reminder.id}>
                    <label className="check">
                      <input
                        type="checkbox"
                        checked={reminder.done}
                        aria-label={`${reminder.done ? "Reopen" : "Complete"} ${reminder.text}`}
                        onChange={() =>
                          void run(`rem-${reminder.id}`, () =>
                            api(`/reminders/${reminder.id}/done`, {
                              method: "POST",
                              body: { done: !reminder.done },
                            }),
                          )
                        }
                      />
                    </label>
                    <div className="grow">
                      <strong>{reminder.text}</strong>
                      <span className={reminder.overdue && !reminder.done ? "tiny danger-text" : "tiny faint"}>
                        {relativeDay(reminder.due_at.slice(0, 10))} · {timeOf(reminder.due_at)} · {reminder.area_label}
                      </span>
                    </div>
                    <button
                      className="icon-btn"
                      aria-label={`Delete reminder ${reminder.text}`}
                      onClick={() => setRemovingReminder(reminder)}
                    >
                      <Icon name="trash" size={14} />
                    </button>
                  </div>
                ))}
              </div>
            ) : (
              <p className="tiny faint" style={{ marginTop: 8 }}>
                No reminders waiting. When one comes due, Aurora raises a notification in the bell — and pushes it
                to your phone if that is configured.
              </p>
            )}
          </section>
        </div>

        <section className="glass panel">
          <div className="card-head">
            <div>
              <span className="label">Record</span>
              <h2>{area ? areaLabel(area) : "Everything"}</h2>
            </div>
            <span className="tiny faint">Newest first</span>
          </div>
          {error ? (
            <Callout tone="danger" title="The timeline is not reachable">
              {error.message}
            </Callout>
          ) : null}
          {!data ? (
            <div className="row" style={{ gap: 10, alignItems: "center", padding: 10 }}>
              <Spinner /> <span className="small muted">Reading the timeline…</span>
            </div>
          ) : (
            <TimelineFeed
              events={events}
              onDelete={(event) => setRemoving(event)}
              emptyTitle="Nothing recorded here"
              emptyHint="A finished task or a new project writes the first entry. You can also add one on the left."
            />
          )}
          {events.length && events.length >= limit ? (
            <p className="tiny faint" style={{ marginTop: 10 }}>
              Showing the newest {limit} entries. Use “Show more” to widen the window.
            </p>
          ) : null}
        </section>
      </div>

      {removing ? (
        <Confirm
          title={`Delete “${removing.title}”?`}
          body={`Only the entry you typed is removed. It was recorded on ${shortDay(removing.ts.slice(0, 10))}.`}
          confirmLabel="Delete entry"
          onClose={() => setRemoving(null)}
          onConfirm={async () => {
            await api(`/timeline/${removing.id}/delete`, { method: "POST", body: { confirm: true } });
            setRemoving(null);
            toast("success", "Entry deleted", removing.title);
            await reload(true);
          }}
        />
      ) : null}

      {removingReminder ? (
        <Confirm
          title={`Delete “${removingReminder.text}”?`}
          body="The reminder is removed. Its timeline entry stays, because it records that the reminder was set."
          confirmLabel="Delete reminder"
          onClose={() => setRemovingReminder(null)}
          onConfirm={async () => {
            await api(`/reminders/${removingReminder.id}/delete`, { method: "POST", body: { confirm: true } });
            setRemovingReminder(null);
            toast("success", "Reminder deleted", removingReminder.text);
            await reminders.reload(true);
          }}
        />
      ) : null}

    </div>
  );
}
