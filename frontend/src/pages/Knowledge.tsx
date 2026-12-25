import { Callout, Empty } from "../components/ui";
import { PageFrame, RecordsTabs, type RecordSpec } from "../components/records";
import { useApi } from "../lib/hooks";

type GraphNode = { id: string; label: string; kind: string };
type GraphEdge = { from: string; to: string; label: string };
type Graph = { nodes: GraphNode[]; edges: GraphEdge[]; decisions: number; linked: number; note: string };

const KIND_TONE: Record<string, string> = {
  decision: "info",
  project: "neutral",
  idea: "neutral",
};

const DECISIONS: RecordSpec = {
  key: "decisions",
  label: "Decision",
  path: "/knowledge/decisions",
  primary: "title",
  detail: "choice",
  date: "decided_on",
  fields: [
    { name: "title", label: "Decision", required: true, max_length: 160, placeholder: "What was decided" },
    { name: "choice", label: "What was chosen", max_length: 2000, placeholder: "The option taken" },
    { name: "context", label: "Context", max_length: 4000, placeholder: "Why it came up" },
    { name: "options", label: "Options considered", max_length: 4000, placeholder: "What else was on the table" },
    { name: "outcome", label: "Outcome", max_length: 2000, placeholder: "How it turned out, later" },
    { name: "decided_on", label: "Decided on", kind: "date", required: true },
  ],
  emptyHint: "A decision log is only useful if it is honest: write the option you took, and what you rejected.",
};

export function Knowledge() {
  const graph = useApi<Graph>("/knowledge/graph");
  const nodes = graph.data?.nodes ?? [];
  const edges = graph.data?.edges ?? [];
  const byId = new Map(nodes.map((node) => [node.id, node]));

  return (
    <PageFrame
      eyebrow="Knowledge Garden"
      title="Decision log"
      lede="Every decision names the project and the idea it belongs to, so the graph below is built from stored records rather than drawn by hand. Notes keep living in the Notebook; this is the part that remembers why."
      badge={graph.data ? `${graph.data.decisions} decisions · ${graph.data.linked} links` : "reading…"}
    >
      {graph.error ? (
        <Callout tone="danger" title="The knowledge graph is not reachable">
          {graph.error.message}
        </Callout>
      ) : null}

      {graph.data && !nodes.length ? (
        <section className="glass panel">
          <Empty icon="book" title="Nothing has been decided here yet">
            Write the first decision below. The graph stays empty until there is a record with a real
            link, because an invented edge would be worse than an empty picture.
          </Empty>
        </section>
      ) : null}

      {edges.length ? (
        <section className="glass panel">
          <h2 className="small">Links between real records</h2>
          <div className="timeline-feed">
            {edges.map((edge) => (
              <div className="tl-item" key={`${edge.from}-${edge.to}-${edge.label}`}>
                <span className="tl-ico">
                  <i className={`badge badge-${KIND_TONE[byId.get(edge.from)?.kind ?? ""] ?? ""}`}>
                    {byId.get(edge.from)?.kind ?? "record"}
                  </i>
                </span>
                <div className="tl-body">
                  <div className="tl-head">
                    <strong>{byId.get(edge.from)?.label ?? edge.from}</strong>
                    <span className="tiny faint">{edge.label}</span>
                  </div>
                  <p className="small muted">{byId.get(edge.to)?.label ?? edge.to}</p>
                </div>
              </div>
            ))}
          </div>
        </section>
      ) : null}

      <RecordsTabs specs={[DECISIONS]} onChanged={() => void graph.reload(true)} />

      {graph.data ? <p className="tiny faint">{graph.data.note}</p> : null}
    </PageFrame>
  );
}
