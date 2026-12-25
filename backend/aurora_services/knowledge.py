"""Knowledge Garden: decisions, and the graph they create with real records.

The graph is not a new store. It is computed from what already exists: each
decision names the project and the idea it belongs to, so the edges are joins
over real rows. An empty install draws an empty graph rather than a demo one.
"""

from __future__ import annotations

from aurora_api import db
from aurora_api.config import Settings

from . import records

DECISIONS = records.Spec(
    key="knowledge.decision",
    table="knowledge_decisions",
    label="Decision",
    order="decided_on DESC, created_at DESC",
    fields=(
        records.Field("title", "Decision", required=True, max_length=160),
        records.Field("context", "Context", max_length=4000),
        records.Field("options", "Options considered", max_length=4000),
        records.Field("choice", "What was chosen", max_length=2000),
        records.Field("outcome", "Outcome", max_length=2000),
        records.Field("project_id", "Project id", max_length=40),
        records.Field("idea_id", "Idea id", max_length=40),
        records.Field("decided_on", "Decided on", kind="date", required=True, default=records.today),
    ),
)


def graph(settings: Settings) -> dict:
    """Nodes and edges built from decisions and the records they point at."""
    with db.session(settings) as conn:
        rows = [
            dict(row)
            for row in conn.execute(
                "SELECT d.id, d.title, d.decided_on, d.project_id, p.name AS project_name, "
                "d.idea_id, i.title AS idea_title "
                "FROM knowledge_decisions d "
                "LEFT JOIN projects p ON p.id = d.project_id "
                "LEFT JOIN ideas i ON i.id = d.idea_id "
                "ORDER BY d.decided_on DESC LIMIT 400"
            )
        ]

    nodes: list[dict] = []
    edges: list[dict] = []
    seen: set[str] = set()

    def node(key: str, label: str, kind: str) -> None:
        if key in seen:
            return
        seen.add(key)
        nodes.append({"id": key, "label": label, "kind": kind})

    for row in rows:
        decision_key = f"d:{row['id']}"
        node(decision_key, row["title"], "decision")
        if row["project_id"] and row["project_name"]:
            node(f"p:{row['project_id']}", row["project_name"], "project")
            edges.append({"from": decision_key, "to": f"p:{row['project_id']}", "label": "affects"})
        if row["idea_id"] and row["idea_title"]:
            node(f"i:{row['idea_id']}", row["idea_title"], "idea")
            edges.append({"from": decision_key, "to": f"i:{row['idea_id']}", "label": "came from"})

    return {
        "nodes": nodes,
        "edges": edges,
        "decisions": len(rows),
        "linked": len(edges),
        "note": (
            "Every node is a stored record. Links come from the project and idea "
            "a decision names, so an empty install shows an empty graph."
        ),
    }
