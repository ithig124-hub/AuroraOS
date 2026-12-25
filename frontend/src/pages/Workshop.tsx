import { Callout } from "../components/ui";
import { PageFrame, RecordsTabs, type RecordSpec } from "../components/records";
import { useApi } from "../lib/hooks";

type WorkshopOverview = {
  counts: { components: number; journal: number; builds: number };
  note: string;
};

const COMPONENTS: RecordSpec = {
  key: "components",
  label: "Components",
  path: "/workshop/components",
  primary: "name",
  detail: "notes",
  fields: [
    { name: "name", label: "Component", required: true, max_length: 120, placeholder: "M3 hex bolt" },
    { name: "part_no", label: "Part number", max_length: 80 },
    { name: "quantity", label: "Quantity", kind: "int" },
    { name: "location", label: "Where it lives", max_length: 120, placeholder: "Drawer 2" },
    { name: "supplier", label: "Supplier", max_length: 120 },
    { name: "notes", label: "Notes", max_length: 2000 },
  ],
  emptyHint: "The library is for parts you actually own. Quantity is a number you can correct, not a guess.",
};

const JOURNAL: RecordSpec = {
  key: "journal",
  label: "Lab journal",
  path: "/workshop/journal",
  primary: "title",
  detail: "body",
  date: "entry_on",
  fields: [
    { name: "title", label: "Entry", required: true, max_length: 160, placeholder: "What happened" },
    { name: "entry_on", label: "Date", kind: "date", required: true },
    { name: "body", label: "Detail", max_length: 6000 },
  ],
  emptyHint: "One entry per session is enough. Dates are the point: the journal is how a build stops being a mystery.",
};

const BUILDS: RecordSpec = {
  key: "builds",
  label: "Builds",
  path: "/workshop/builds",
  primary: "title",
  detail: "blueprint_path",
  date: "built_on",
  fields: [
    { name: "title", label: "Build", required: true, max_length: 160, placeholder: "Desk frame" },
    { name: "built_on", label: "Built on", kind: "date", required: true },
    { name: "blueprint_path", label: "Blueprint path", max_length: 500, placeholder: "library/blueprints/desk.pdf" },
    { name: "notes", label: "Notes", max_length: 2000 },
  ],
  emptyHint: "A build records what was actually made, when, and from which blueprint — a reference, not a copy.",
};

export function Workshop() {
  const overview = useApi<WorkshopOverview>("/workshop");
  const counts = overview.data?.counts;
  return (
    <PageFrame
      eyebrow="Workshop"
      title="Bench"
      lede="What you have, what you did, and what you built. Blueprints stay in the Vault where the same path rules protect them."
      badge={overview.data ? `${(counts?.components ?? 0) + (counts?.journal ?? 0) + (counts?.builds ?? 0)} records` : "reading…"}
    >
      {overview.error ? (
        <Callout tone="danger" title="The workshop is not reachable">
          {overview.error.message}
        </Callout>
      ) : null}

      <div className="cmd-stats">
        <div className="glass stat-tile">
          <span className="stat-value">{counts?.components ?? "—"}</span>
          <span className="stat-label">Components</span>
        </div>
        <div className="glass stat-tile">
          <span className="stat-value">{counts?.journal ?? "—"}</span>
          <span className="stat-label">Journal entries</span>
        </div>
        <div className="glass stat-tile">
          <span className="stat-value">{counts?.builds ?? "—"}</span>
          <span className="stat-label">Builds</span>
        </div>
      </div>

      <RecordsTabs specs={[COMPONENTS, JOURNAL, BUILDS]} onChanged={() => void overview.reload(true)} />
      {overview.data ? <p className="tiny faint">{overview.data.note}</p> : null}
    </PageFrame>
  );
}
