"""Workshop: component library, lab journal and build history.

A build names the blueprint file it was made from and the project it belongs
to. Blueprints are references to files kept in a Vault location, so the vault's
path rules still decide what may be opened.
"""

from __future__ import annotations

from . import records

COMPONENTS = records.Spec(
    key="workshop.component",
    table="workshop_components",
    label="Component",
    order="name COLLATE NOCASE ASC",
    fields=(
        records.Field("name", "Component", required=True, max_length=120),
        records.Field("part_no", "Part number", max_length=80),
        records.Field("quantity", "Quantity", kind="int", minimum=0, maximum=99999, default=0),
        records.Field("location", "Where it lives", max_length=120),
        records.Field("supplier", "Supplier", max_length=120),
        records.Field("notes", "Notes", max_length=2000),
    ),
)

JOURNAL = records.Spec(
    key="workshop.journal",
    table="workshop_journal",
    label="Journal entry",
    order="entry_on DESC, created_at DESC",
    fields=(
        records.Field("title", "Entry", required=True, max_length=160),
        records.Field("entry_on", "Date", kind="date", required=True, default=records.today),
        records.Field("body", "What happened", max_length=6000),
        records.Field("project_id", "Project id", max_length=40),
    ),
)

BUILDS = records.Spec(
    key="workshop.build",
    table="workshop_builds",
    label="Build",
    order="built_on DESC, created_at DESC",
    fields=(
        records.Field("title", "Build", required=True, max_length=160),
        records.Field("built_on", "Built on", kind="date", required=True, default=records.today),
        records.Field("blueprint_path", "Blueprint path", max_length=500),
        records.Field("project_id", "Project id", max_length=40),
        records.Field("notes", "Notes", max_length=2000),
    ),
)


def overview(settings, *, limit: int = 200) -> dict:
    components = records.list_records(settings, COMPONENTS, limit=limit)
    journal = records.list_records(settings, JOURNAL, limit=limit)
    builds = records.list_records(settings, BUILDS, limit=limit)
    return {
        "components": components["items"],
        "journal": journal["items"],
        "builds": builds["items"],
        "counts": {
            "components": components["count"],
            "journal": journal["count"],
            "builds": builds["count"],
        },
        "note": (
            "Blueprints are paths inside a Vault location, so the same scoping "
            "rules that protect files apply here. Aurora does not copy them."
        ),
    }
