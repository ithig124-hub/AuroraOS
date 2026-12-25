import { Badge, Callout } from "../components/ui";
import { PageFrame, RecordsTabs, type RecordSpec } from "../components/records";
import { useApi } from "../lib/hooks";

type Achievement = { id: string; label: string; detail: string; value: number };
type HubOverview = {
  totals: { sport_minutes: number; practice_minutes: number; books_finished: number; school_open: number };
  achievements: Achievement[];
  note: string;
};

const SCHOOL: RecordSpec = {
  key: "school",
  label: "School",
  path: "/hub/school",
  primary: "title",
  detail: "subject",
  date: "due_on",
  fields: [
    { name: "title", label: "What", required: true, max_length: 160, placeholder: "Physics problem set" },
    { name: "subject", label: "Subject", max_length: 80 },
    { name: "kind", label: "Kind", kind: "choice", choices: ["assignment", "exam", "study"] },
    { name: "due_on", label: "Due", kind: "date" },
    { name: "status", label: "Status", kind: "choice", choices: ["planned", "doing", "done"] },
    { name: "notes", label: "Notes", max_length: 2000 },
  ],
  emptyHint: "Assignments, exams and study blocks all live here, with the date they are actually due.",
};

const SPORT: RecordSpec = {
  key: "sport",
  label: "Sport",
  path: "/hub/sport",
  primary: "activity",
  detail: "notes",
  date: "played_on",
  fields: [
    { name: "activity", label: "Activity", required: true, max_length: 80, placeholder: "Basketball" },
    { name: "minutes", label: "Minutes", kind: "int" },
    { name: "played_on", label: "Played on", kind: "date", required: true },
    { name: "intensity", label: "Intensity", kind: "choice", choices: ["light", "moderate", "hard"] },
    { name: "notes", label: "Notes", max_length: 1000 },
  ],
  emptyHint: "Log the session you actually did. Minutes are yours to enter; nothing is estimated for you.",
};

const MUSIC: RecordSpec = {
  key: "music",
  label: "Music",
  path: "/hub/music",
  primary: "piece",
  detail: "notes",
  date: "practised_on",
  fields: [
    { name: "piece", label: "Piece", required: true, max_length: 120, placeholder: "Clair de Lune" },
    { name: "minutes", label: "Minutes", kind: "int" },
    { name: "practised_on", label: "Practised on", kind: "date", required: true },
    { name: "tempo", label: "Tempo (BPM)", kind: "int" },
    { name: "notes", label: "Notes", max_length: 1000 },
  ],
  emptyHint: "A practice log is a record, not a streak counter: enter the session, and the totals follow.",
};

const READING: RecordSpec = {
  key: "reading",
  label: "Reading",
  path: "/hub/reading",
  primary: "title",
  detail: "author",
  fields: [
    { name: "title", label: "Title", required: true, max_length: 160, placeholder: "The Left Hand of Darkness" },
    { name: "author", label: "Author", max_length: 120 },
    { name: "status", label: "Status", kind: "choice", choices: ["want", "reading", "finished"] },
    { name: "progress", label: "Progress %", kind: "int" },
    { name: "notes", label: "Notes", max_length: 2000 },
  ],
  emptyHint: "Want, reading and finished are the only states. Progress is the number you set, not a guess from page counts.",
};

export function Hub() {
  const overview = useApi<HubOverview>("/hub");
  const totals = overview.data?.totals;
  return (
    <PageFrame
      eyebrow="Personal Hub"
      title="Your week"
      lede="School work, sport, practice and reading, all recorded where they happen. Achievements are counted from these tables — on a new install there are none."
      badge={overview.data ? `${overview.data.achievements.length} earned` : "reading…"}
    >
      {overview.error ? (
        <Callout tone="danger" title="The hub is not reachable">
          {overview.error.message}
        </Callout>
      ) : null}

      <div className="cmd-stats">
        <div className="glass stat-tile">
          <span className="stat-value">{totals ? `${totals.sport_minutes}` : "—"}</span>
          <span className="stat-label">Sport minutes</span>
        </div>
        <div className="glass stat-tile">
          <span className="stat-value">{totals ? `${totals.practice_minutes}` : "—"}</span>
          <span className="stat-label">Practice minutes</span>
        </div>
        <div className="glass stat-tile">
          <span className="stat-value">{totals ? totals.books_finished : "—"}</span>
          <span className="stat-label">Books finished</span>
        </div>
        <div className="glass stat-tile">
          <span className="stat-value">{totals ? totals.school_open : "—"}</span>
          <span className="stat-label">School open</span>
        </div>
      </div>

      <section className="glass panel">
        <h2 className="small">Earned so far</h2>
        {overview.data && !overview.data.achievements.length ? (
          <p className="small muted">
            Nothing yet — achievements are counted from the records below, so the first session or
            finished book is the first badge.
          </p>
        ) : (
          <div className="row wrap" style={{ gap: 8 }}>
            {(overview.data?.achievements ?? []).map((badge) => (
              <Badge key={badge.id} tone="ok" title={badge.detail}>
                {badge.label}
              </Badge>
            ))}
          </div>
        )}
      </section>

      <RecordsTabs specs={[SCHOOL, SPORT, MUSIC, READING]} onChanged={() => void overview.reload(true)} />
      {overview.data ? <p className="tiny faint">{overview.data.note}</p> : null}
    </PageFrame>
  );
}
