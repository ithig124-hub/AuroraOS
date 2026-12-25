import { useMemo, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { AreaChips, Confirm } from "../components/command";
import { Badge, Callout, Empty, Spinner, useToast } from "../components/ui";
import { api, ApiError, qs } from "../lib/api";
import { AREAS, IDEA_STATUSES, statusTone } from "../lib/command";
import { useApi } from "../lib/hooks";
import type { CommandIdea } from "../lib/types";

/* Questions, not ideas: picking one fills the detail box so the answer is the
   idea. Nothing is written to the vault until "Hold it" is pressed. */
const PROMPTS = [
  "What did I have to do by hand twice this week?",
  "What annoyed me for more than five minutes?",
  "What did I learn in the lab that I would forget by Friday?",
  "What would I build if it had to fit in one evening?",
  "What do I keep re-explaining to other people?",
  "What is the smallest version of this that would still help?",
];

export function Ideas() {
  const toast = useToast();
  const [area, setArea] = useState("");
  const [status, setStatus] = useState("");
  const [query, setQuery] = useState("");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [tags, setTags] = useState("");
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState("");
  const [removing, setRemoving] = useState<CommandIdea | null>(null);
  const [promoting, setPromoting] = useState<CommandIdea | null>(null);
  const titleInput = useRef<HTMLInputElement>(null);

  const path = useMemo(() => `/ideas${qs({ area, status })}`, [area, status]);
  const { data, error, reload } = useApi<{ ideas: CommandIdea[] }>(path);
  const ideas = data?.ideas ?? [];

  const visible = useMemo(() => {
    const text = query.trim().toLowerCase();
    if (!text) return ideas;
    return ideas.filter((idea) =>
      `${idea.title} ${idea.body} ${idea.tags.join(" ")}`.toLowerCase().includes(text),
    );
  }, [ideas, query]);

  async function create() {
    const value = title.trim();
    if (!value) return;
    setSaving(true);
    try {
      await api("/ideas", {
        method: "POST",
        body: { title: value, body: body.trim(), area: area || "personal", tags: tags.split(",") },
      });
      toast("success", "Idea held", value);
      setTitle("");
      setBody("");
      setTags("");
      await reload(true);
    } catch (err) {
      toast("error", "Not captured", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setSaving(false);
    }
  }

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

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Command centre</p>
          <h1>Idea Vault</h1>
          <p className="page-lede">
            Ideas are cheap to keep and expensive to lose. Park them, grow them, or promote one into a project —
            which asks first, because a project is a bigger commitment than a note.
          </p>
        </div>
        <Badge tone="neutral">{data ? `${data.ideas.length} held` : "reading…"}</Badge>
      </div>

      <section className="glass panel capture">
        <div className="row" style={{ gap: 8, alignItems: "flex-start" }}>
          <input
            ref={titleInput}
            type="text"
            value={title}
            maxLength={120}
            placeholder="The idea, in one line"
            aria-label="Idea title"
            onChange={(event) => setTitle(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                void create();
              }
            }}
          />
          <button className="btn btn-primary btn-sm" onClick={() => void create()} disabled={saving || !title.trim()}>
            {saving ? <Spinner size={13} /> : <Icon name="plus" size={14} />} Hold it
          </button>
        </div>
        <textarea
          rows={3}
          value={body}
          maxLength={4000}
          placeholder="Why it might be worth something (optional)"
          aria-label="Idea detail"
          onChange={(event) => setBody(event.target.value)}
        />
        <div className="capture-row">
          <select value={area} onChange={(event) => setArea(event.target.value)} aria-label="Area">
            <option value="">Personal unless chosen</option>
            {AREAS.map((entry) => (
              <option key={entry.id} value={entry.id}>
                {entry.label}
              </option>
            ))}
          </select>
          <input
            type="text"
            value={tags}
            maxLength={120}
            placeholder="tags, comma separated"
            aria-label="Tags"
            onChange={(event) => setTags(event.target.value)}
          />
          <span className="grow" />
          <span className="tiny faint">Up to six tags</span>
        </div>
      </section>

      <div className="idea-prompts">
        <span className="tiny faint">
          Stuck? Pick a question — it lands in the detail box, and nothing is saved until you hold it.
        </span>
        {PROMPTS.map((prompt) => (
          <button
            key={prompt}
            className="task-chip idea-prompt"
            onClick={() => {
              setBody(prompt);
              titleInput.current?.focus();
            }}
          >
            {prompt}
          </button>
        ))}
      </div>

      <div className="glass panel toolbar-panel">
        <AreaChips value={area} onChange={setArea} />
        <select value={status} onChange={(event) => setStatus(event.target.value)} aria-label="Filter by status">
          <option value="">Any stage</option>
          {IDEA_STATUSES.map((entry) => (
            <option key={entry.id} value={entry.id}>
              {entry.label}
            </option>
          ))}
        </select>
        <input
          type="search"
          value={query}
          placeholder="Filter these ideas…"
          aria-label="Filter ideas"
          onChange={(event) => setQuery(event.target.value)}
        />
        <span className="grow" />
        <span className="tiny faint">{visible.length} shown</span>
      </div>

      {error ? (
        <Callout tone="danger" title="The Idea Vault is not reachable">
          {error.message}
        </Callout>
      ) : null}

      {!data ? (
        <div className="glass panel row" style={{ gap: 10, alignItems: "center", padding: 18 }}>
          <Spinner /> <span className="small muted">Reading ideas…</span>
        </div>
      ) : !visible.length ? (
        <div className="glass panel">
          <Empty icon="lightbulb" title={query ? "Nothing matches that filter" : "The vault is empty"}>
            {query
              ? "Try a shorter word, or clear the filter."
              : "Capture the first one above. Nothing here is generated or suggested for you."}
          </Empty>
        </div>
      ) : (
        <div className="idea-grid">
          {visible.map((idea) => (
            <section className="glass panel idea-card" key={idea.id}>
              <div className="row wrap" style={{ gap: 6 }}>
                <Badge tone={statusTone(idea.status)}>{idea.status_label}</Badge>
                <Badge tone="neutral">{idea.area_label}</Badge>
                {idea.project_id ? <Badge tone="info">In a project</Badge> : null}
              </div>
              <h2>{idea.title}</h2>
              {idea.body ? <p className="small muted">{idea.body}</p> : null}
              {idea.tags.length ? (
                <div className="row wrap" style={{ gap: 4 }}>
                  {idea.tags.map((tag) => (
                    <span className="task-chip" key={tag}>
                      #{tag}
                    </span>
                  ))}
                </div>
              ) : null}
              <div className="idea-foot">
                <select
                  value={idea.status}
                  aria-label={`${idea.title} stage`}
                  disabled={busy === `stage-${idea.id}`}
                  onChange={(event) =>
                    void run(`stage-${idea.id}`, () =>
                      api(`/ideas/${idea.id}`, { method: "PATCH", body: { status: event.target.value } }),
                    )
                  }
                >
                  {IDEA_STATUSES.map((entry) => (
                    <option key={entry.id} value={entry.id}>
                      {entry.label}
                    </option>
                  ))}
                </select>
                <span className="grow" />
                {idea.project_id ? (
                  <button
                    className="link-btn"
                    onClick={() => {
                      window.location.hash = `#/projects?project=${idea.project_id}`;
                    }}
                  >
                    Open project
                  </button>
                ) : (
                  <button className="btn btn-sm btn-ghost" onClick={() => setPromoting(idea)}>
                    <Icon name="project" size={13} /> Promote
                  </button>
                )}
                <button
                  className="icon-btn"
                  aria-label={`Delete ${idea.title}`}
                  onClick={() => setRemoving(idea)}
                >
                  <Icon name="trash" size={14} />
                </button>
              </div>
            </section>
          ))}
        </div>
      )}

      {promoting ? (
        <Confirm
          title={`Promote “${promoting.title}”?`}
          body={`This creates a planning-stage project in ${promoting.area_label} with the idea's text as its summary. The idea stays in the vault, linked to the new project.`}
          confirmLabel="Create the project"
          danger={false}
          onClose={() => setPromoting(null)}
          onConfirm={async () => {
            const result = await api<{ project: { name: string; id: string } }>(
              `/ideas/${promoting.id}/promote`,
              { method: "POST", body: { confirm: true } },
            );
            toast("success", "Project created", result.project.name);
            setPromoting(null);
            await reload(true);
          }}
        />
      ) : null}

      {removing ? (
        <Confirm
          title={`Delete “${removing.title}”?`}
          body="The idea is removed for good. If it already became a project, the project is untouched."
          confirmLabel="Delete idea"
          onClose={() => setRemoving(null)}
          onConfirm={async () => {
            await api(`/ideas/${removing.id}/delete`, { method: "POST", body: { confirm: true } });
            setRemoving(null);
            toast("success", "Idea deleted", removing.title);
            await reload(true);
          }}
        />
      ) : null}
    </div>
  );
}
