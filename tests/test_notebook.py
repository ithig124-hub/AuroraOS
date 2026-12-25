"""Notebook: pages, tags, search, trash and export/import.

Content is stored verbatim: the server never renders or sanitises markdown, so
these tests assert storage behaviour, limits, identity and the file round-trip.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aurora_api import db
from aurora_api.config import ensure_directories, load_settings
from aurora_services import notebook


@pytest.fixture()
def settings(admin):
    current = load_settings()
    ensure_directories(current)
    return current


def create(client, title: str, parent_id: str = "") -> dict:
    response = client.post("/api/v1/notebook/pages", json={"title": title, "parent_id": parent_id})
    assert response.status_code == 200, response.text
    return response.json()["page"]


def test_pages_nest_into_a_tree(admin):
    root = create(admin, "Ideas")
    child = create(admin, "Home network", root["id"])
    grandchild = create(admin, "Wi-Fi", child["id"])

    body = admin.get("/api/v1/notebook").json()
    assert body["count"] == 3
    tree = body["tree"]
    assert [page["id"] for page in tree] == [root["id"]]
    assert [page["id"] for page in tree[0]["children"]] == [child["id"]]
    assert [page["id"] for page in tree[0]["children"][0]["children"]] == [grandchild["id"]]

    page = admin.get(f"/api/v1/notebook/pages/{grandchild['id']}").json()["page"]
    assert [entry["title"] for entry in page["path"]] == ["Ideas", "Home network", "Wi-Fi"]


def test_page_body_is_stored_verbatim(admin):
    markdown = "# Title\n\n- **bold**\n- <script>alert(1)</script>\n\n```py\nprint('hi')\n```\n"
    page = create(admin, "Raw")
    updated = admin.patch(f"/api/v1/notebook/pages/{page['id']}", json={"body": markdown, "rev": page["rev"]})
    assert updated.status_code == 200
    stored = admin.get(f"/api/v1/notebook/pages/{page['id']}").json()["page"]
    # The server stores text and nothing else; rendering and sanitising happen
    # in the browser. Round-tripping must not alter what was written.
    assert stored["body"] == markdown


def test_title_and_body_limits_are_explained(admin):
    page = create(admin, "Limits")
    too_long = admin.patch(
        f"/api/v1/notebook/pages/{page['id']}",
        json={"title": "x" * (notebook.MAX_TITLE + 1), "rev": page["rev"]},
    )
    assert too_long.status_code == 400
    assert too_long.json()["error"]["code"] == "title_too_long"

    body = admin.patch(
        f"/api/v1/notebook/pages/{page['id']}",
        json={"body": "y" * (notebook.MAX_BODY + 10), "rev": page["rev"]},
    )
    assert body.status_code == 400
    assert body.json()["error"]["code"] == "body_too_long"


def test_an_empty_title_becomes_untitled(admin):
    page = create(admin, "   ")
    assert page["title"] == "Untitled"


def test_tags_are_normalised_and_validated(admin):
    page = create(admin, "Tagged")
    response = admin.patch(
        f"/api/v1/notebook/pages/{page['id']}",
        json={"tags": ["#Home", "home", " wifi ", ""], "rev": page["rev"]},
    )
    assert response.status_code == 200
    assert response.json()["page"]["tags"] == ["home", "wifi"]

    tags = admin.get("/api/v1/notebook").json()["tags"]
    assert {entry["tag"] for entry in tags} == {"home", "wifi"}

    for bad, code in (
        (["a" * (notebook.MAX_TAG + 1)], "tag_too_long"),
        (["two words"], "invalid_tag"),
        ([f"t{i}" for i in range(notebook.MAX_TAGS + 1)], "too_many_tags"),
    ):
        response = admin.patch(f"/api/v1/notebook/pages/{page['id']}", json={"tags": bad})
        assert response.status_code == 400
        assert response.json()["error"]["code"] == code


def test_a_stale_revision_is_refused(admin):
    page = create(admin, "Shared")
    first = admin.patch(
        f"/api/v1/notebook/pages/{page['id']}", json={"body": "one", "rev": page["rev"]}
    )
    assert first.status_code == 200
    assert first.json()["page"]["rev"] == page["rev"] + 1

    # A second editor still holding the old revision must not win silently.
    stale = admin.patch(
        f"/api/v1/notebook/pages/{page['id']}", json={"body": "two", "rev": page["rev"]}
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "stale_revision"
    assert admin.get(f"/api/v1/notebook/pages/{page['id']}").json()["page"]["body"] == "one"


def test_a_page_cannot_be_moved_inside_itself(admin):
    parent = create(admin, "Parent")
    child = create(admin, "Child", parent["id"])
    nested = create(admin, "Nested", child["id"])

    cycle = admin.post(
        f"/api/v1/notebook/pages/{parent['id']}/move", json={"parent_id": nested["id"]}
    )
    assert cycle.status_code == 400
    assert cycle.json()["error"]["code"] == "invalid_parent"

    moved = admin.post(f"/api/v1/notebook/pages/{nested['id']}/move", json={"parent_id": ""})
    assert moved.status_code == 200
    assert moved.json()["page"]["parent_id"] == ""


def test_duplicate_copies_the_body_and_tags(admin):
    page = create(admin, "Recipe")
    admin.patch(
        f"/api/v1/notebook/pages/{page['id']}",
        json={"body": "mix", "tags": ["food"], "pinned": True, "rev": page["rev"]},
    )
    copy = admin.post(f"/api/v1/notebook/pages/{page['id']}/duplicate").json()["page"]
    assert copy["id"] != page["id"]
    assert copy["title"] == "Recipe (copy)"
    assert copy["body"] == "mix"
    assert copy["tags"] == ["food"]


def test_trash_restore_and_purge_a_subtree(admin):
    parent = create(admin, "Trip")
    child = create(admin, "Packing", parent["id"])
    note = create(admin, "Loosely")

    trashed = admin.delete(f"/api/v1/notebook/pages/{parent['id']}")
    assert trashed.status_code == 200
    assert trashed.json()["trashed"] == 2

    body = admin.get("/api/v1/notebook").json()
    assert body["count"] == 1
    assert {page["id"] for page in body["trash"]} == {parent["id"], child["id"]}
    # A trashed page is not readable as a live page.
    assert admin.get(f"/api/v1/notebook/pages/{child['id']}").json()["page"]["deleted_at"]

    restored = admin.post(f"/api/v1/notebook/pages/{parent['id']}/restore")
    assert restored.status_code == 200
    assert admin.get("/api/v1/notebook").json()["count"] == 3

    # A child whose parent is still in the trash comes back at the top level
    # rather than being hidden again behind the trash.
    admin.delete(f"/api/v1/notebook/pages/{parent['id']}")
    revived = admin.post(f"/api/v1/notebook/pages/{child['id']}/restore").json()["page"]
    assert revived["parent_id"] == ""

    unconfirmed = admin.post(f"/api/v1/notebook/pages/{note['id']}/purge", json={"confirm": False})
    assert unconfirmed.status_code == 400
    assert unconfirmed.json()["error"]["code"] == "confirmation_required"

    admin.delete(f"/api/v1/notebook/pages/{note['id']}")
    purged = admin.post(f"/api/v1/notebook/pages/{note['id']}/purge", json={"confirm": True})
    assert purged.status_code == 200
    assert purged.json()["purged"] == 1
    assert admin.get(f"/api/v1/notebook/pages/{note['id']}").status_code == 404


def test_search_matches_title_and_body(admin):
    page = create(admin, "Groceries")
    admin.patch(
        f"/api/v1/notebook/pages/{page['id']}",
        json={"body": "buy oat milk and a router", "rev": page["rev"]},
    )
    create(admin, "Something else")

    by_body = admin.get("/api/v1/notebook/search?q=oat milk").json()
    assert by_body["count"] == 1
    assert by_body["items"][0]["id"] == page["id"]
    assert "oat milk" in by_body["items"][0]["match"]

    by_title = admin.get("/api/v1/notebook/search?q=grocer").json()
    assert [item["id"] for item in by_title["items"]] == [page["id"]]

    by_tag = admin.get("/api/v1/notebook/search?q=grocer").json()
    assert [item["id"] for item in by_tag["items"]] == [page["id"]]

    # A tag is searchable too, so a page filed under a word can be found by it.
    admin.patch(f"/api/v1/notebook/pages/{page['id']}", json={"tags": ["shopping"]})
    by_tag = admin.get("/api/v1/notebook/search?q=shopping").json()
    assert [item["id"] for item in by_tag["items"]] == [page["id"]]

    short = admin.get("/api/v1/notebook/search?q=a")
    assert short.status_code == 400
    assert short.json()["error"]["code"] == "query_too_short"


def test_export_writes_markdown_to_the_library(admin, settings):
    page = create(admin, "Home network plan")
    admin.patch(
        f"/api/v1/notebook/pages/{page['id']}",
        json={"body": "## Router\n\n- move to the hall", "tags": ["home"], "rev": page["rev"]},
    )
    exported = admin.post(f"/api/v1/notebook/pages/{page['id']}/export").json()
    assert exported["path"] == "Notes/home-network-plan.md"

    target = settings.library_root / exported["path"]
    assert target.is_file()
    text = target.read_text(encoding="utf-8")
    assert text.startswith("---\ntitle: Home network plan\n")
    assert "## Router" in text
    assert "tags: home" in text

    # Exporting again reuses the file instead of piling up copies.
    again = admin.post(f"/api/v1/notebook/pages/{page['id']}/export").json()
    assert again["path"] == exported["path"]
    assert len(list((settings.library_root / "Notes").iterdir())) == 1

    # A different page with the same title never overwrites a note.
    other = create(admin, "Home network plan")
    admin.patch(
        f"/api/v1/notebook/pages/{other['id']}",
        json={"body": "other", "rev": other["rev"]},
    )
    second = admin.post(f"/api/v1/notebook/pages/{other['id']}/export").json()
    assert second["path"] == "Notes/home-network-plan-2.md"
    assert target.read_text(encoding="utf-8").count("## Router") == 1

    # Editing the page forgets the recorded file, so the interface can say the
    # export on disk is behind rather than pretending it is current.
    current = admin.get(f"/api/v1/notebook/pages/{page['id']}").json()["page"]
    assert current["source"] == exported["path"]
    edited = admin.patch(
        f"/api/v1/notebook/pages/{page['id']}", json={"body": "changed", "rev": current["rev"]}
    ).json()["page"]
    assert edited["source"] == ""
    assert admin.get("/api/v1/notebook").json()["summary"]["export_folder"] == "Notes"


def test_import_brings_markdown_in_and_skips_what_it_already_imported(admin, settings):
    folder = settings.library_root / "Notes"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "field-notes.md").write_text(
        "---\ntitle: Field notes\ntags: trips, home\n---\n\nSaw a heron.\n", encoding="utf-8"
    )
    (folder / "plain.md").write_text("no front matter here\n", encoding="utf-8")
    (folder / "ignore.bin").write_bytes(b"\x00\x01")

    first = admin.post("/api/v1/notebook/import", json={"folder": "Notes"}).json()
    assert first["count"] == 2
    assert sorted(first["imported"]) == ["Notes/field-notes.md", "Notes/plain.md"]
    assert "Notes/ignore.bin" not in first["skipped"]

    titles = {page["title"]: page for page in admin.get("/api/v1/notebook").json()["items"]}
    # Tags come back sorted, which is what the tag filter lists.
    assert titles["Field notes"]["tags"] == ["home", "trips"]
    assert titles["Field notes"]["body"].strip() == "Saw a heron."
    assert titles["plain"]["body"].strip() == "no front matter here"

    # A repeated import must not duplicate the notebook.
    second = admin.post("/api/v1/notebook/import", json={"folder": "Notes"}).json()
    assert second["count"] == 0
    assert sorted(second["skipped"]) == ["Notes/field-notes.md", "Notes/plain.md"]


def test_import_only_reads_one_library_folder(admin):
    for folder in ("/etc", "..", "../..", "", ".ssh"):
        response = admin.post("/api/v1/notebook/import", json={"folder": folder})
        assert response.status_code in {400, 404}, folder
        assert response.json()["error"]["code"] in {"invalid_folder", "not_found"}

    missing = admin.post("/api/v1/notebook/import", json={"folder": "NotThere"})
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_notebook_rejects_malformed_and_unknown_pages(admin):
    unknown = admin.get("/api/v1/notebook/pages/0123456789abcdef")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "not_found"

    malformed = admin.get("/api/v1/notebook/pages/../../etc/passwd")
    assert malformed.status_code in {400, 404}

    empty = admin.patch("/api/v1/notebook/pages/0123456789abcdef", json={"rev": 1})
    assert empty.status_code == 400
    assert empty.json()["error"]["code"] == "empty_update"

    orphan = admin.post("/api/v1/notebook/pages", json={"title": "x", "parent_id": "0123456789abcdef"})
    assert orphan.status_code == 404
    assert orphan.json()["error"]["code"] == "invalid_parent"


def test_notebook_writes_are_audited(admin, settings):
    page = create(admin, "Audited")
    admin.patch(f"/api/v1/notebook/pages/{page['id']}", json={"body": "hello", "rev": page["rev"]})
    admin.delete(f"/api/v1/notebook/pages/{page['id']}")
    with db.session(settings) as conn:
        actions = {
            row["action"]
            for row in conn.execute(
                "SELECT action FROM audit_log WHERE target = ?", (page["id"],)
            ).fetchall()
        }
    assert {"notebook.create", "notebook.update", "notebook.trash"} <= actions


def test_summary_counts_pages_tags_and_words(admin):
    page = create(admin, "Counted")
    admin.patch(
        f"/api/v1/notebook/pages/{page['id']}",
        json={"body": "one two three four", "tags": ["metrics"], "pinned": True, "rev": page["rev"]},
    )
    summary = admin.get("/api/v1/notebook").json()["summary"]
    assert summary["pages"] == 1
    assert summary["pinned"] == 1
    assert summary["words"] == 4
    assert summary["tags"] == [{"tag": "metrics", "count": 1}]
    assert summary["limits"]["body"] == notebook.MAX_BODY


def test_wiki_links_resolve_and_report_backlinks(admin):
    target = create(admin, "Ferry times")
    source = create(admin, "Trip plan")
    admin.patch(
        f"/api/v1/notebook/pages/{source['id']}",
        json={"body": "See [[ferry times]] and [[Tide table]].", "rev": source["rev"]},
    )

    # Titles match case-insensitively, and an unknown title is reported as
    # something to create rather than dropped.
    detail = admin.get(f"/api/v1/notebook/pages/{source['id']}").json()["page"]
    assert [ref["id"] for ref in detail["links"]] == [target["id"]]
    assert detail["links"][0]["title"] == "Ferry times"
    assert detail["missing_links"] == ["Tide table"]

    # The other end knows about the reference, and the overview carries both
    # sides so the sidebar and the backlink panel agree.
    back = admin.get(f"/api/v1/notebook/pages/{target['id']}").json()["page"]
    assert [ref["id"] for ref in back["backlinks"]] == [source["id"]]
    items = {page["id"]: page for page in admin.get("/api/v1/notebook").json()["items"]}
    assert items[source["id"]]["missing_links"] == ["Tide table"]
    assert [ref["id"] for ref in items[target["id"]]["backlinks"]] == [source["id"]]


def test_code_samples_are_not_page_links(admin):
    other = create(admin, "Trip plan")
    page = create(admin, "Syntax notes")
    admin.patch(
        f"/api/v1/notebook/pages/{page['id']}",
        json={
            "body": "Write `[[Trip plan]]` in a note.\n\n```\n[[Trip plan]]\n```\n\n![[Trip plan]]",
            "rev": page["rev"],
        },
    )
    fresh = admin.get(f"/api/v1/notebook/pages/{page['id']}").json()["page"]
    # Only the reference outside the code is a link to the other page.
    assert [ref["id"] for ref in fresh["links"]] == [other["id"]]
    assert fresh["missing_links"] == []


def test_a_page_does_not_link_to_itself(admin):
    page = create(admin, "Loop")
    admin.patch(
        f"/api/v1/notebook/pages/{page['id']}",
        json={"body": "[[Loop]] again", "rev": page["rev"]},
    )
    fresh = admin.get(f"/api/v1/notebook/pages/{page['id']}").json()["page"]
    assert fresh["links"] == []
    assert fresh["backlinks"] == []


def test_templates_seed_a_page(admin):
    offered = {template["id"] for template in admin.get("/api/v1/notebook").json()["templates"]}
    assert {"blank", "daily", "meeting", "checklist"} <= offered

    from_template = admin.post(
        "/api/v1/notebook/pages", json={"template": "meeting"}
    ).json()["page"]
    assert from_template["title"] == "Meeting notes"
    assert from_template["icon"] == "🗣️"
    assert from_template["tags"] == ["meeting"]
    assert "## Agenda" in from_template["body"]

    blank = admin.post("/api/v1/notebook/pages", json={"template": "blank"}).json()["page"]
    assert blank["title"] == "Untitled"
    assert blank["body"] == ""
    assert blank["tags"] == []

    unknown = admin.post("/api/v1/notebook/pages", json={"template": "shopping"})
    assert unknown.status_code == 400
    assert unknown.json()["error"]["code"] == "unknown_template"



def test_the_daily_page_is_created_once_under_journal(admin):
    first = admin.post("/api/v1/notebook/daily", json={"day": "2026-10-26"})
    assert first.status_code == 200, first.text
    created = first.json()
    assert created["created"] is True
    assert created["day"] == "2026-10-26"
    assert created["page"]["title"] == "2026-10-26"
    assert created["page"]["tags"] == ["journal"]

    journal = admin.get(f"/api/v1/notebook/pages/{created['journal_id']}").json()["page"]
    assert journal["title"] == "Journal"
    assert created["page"]["parent_id"] == journal["id"]

    # Opening the same day again reads the page it already made.
    again = admin.post("/api/v1/notebook/daily", json={"day": "2026-10-26"}).json()
    assert again["created"] is False
    assert again["page"]["id"] == created["page"]["id"]
    assert again["journal_id"] == created["journal_id"]

    # Any calendar day works, so a missed day can be filled in.
    other = admin.post("/api/v1/notebook/daily", json={"day": "2026-10-25"}).json()
    assert other["page"]["id"] != created["page"]["id"]

    for bad in ("26-10-2026", "2026-13-01", "yesterday"):
        refused = admin.post("/api/v1/notebook/daily", json={"day": bad})
        assert refused.status_code == 400, bad
        assert refused.json()["error"]["code"] == "invalid_day"


def test_history_keeps_versions_and_restores_one(admin):
    page = create(admin, "Draft")
    first = admin.patch(
        f"/api/v1/notebook/pages/{page['id']}",
        json={"body": "# One\n\nfirst", "tags": ["draft"], "rev": page["rev"]},
    ).json()["page"]
    second = admin.patch(
        f"/api/v1/notebook/pages/{page['id']}",
        json={"body": "# Two\n\nsecond", "rev": first["rev"]},
    ).json()["page"]

    listing = admin.get(f"/api/v1/notebook/pages/{page['id']}/revisions").json()
    assert listing["current_rev"] == second["rev"]
    assert [entry["rev"] for entry in listing["items"]] == [first["rev"], page["rev"]]
    assert listing["items"][0]["preview"].startswith("One first")
    assert listing["items"][1]["tags"] == []

    kept = admin.get(f"/api/v1/notebook/pages/{page['id']}/revisions/{page['rev']}").json()["revision"]
    assert kept["body"] == ""
    assert kept["title"] == "Draft"

    # Saving the same text twice does not add a version.
    unchanged = admin.patch(
        f"/api/v1/notebook/pages/{page['id']}", json={"body": "# Two\n\nsecond", "rev": second["rev"]}
    ).json()["page"]
    assert admin.get(f"/api/v1/notebook/pages/{page['id']}/revisions").json()["count"] == 2

    restored = admin.post(
        f"/api/v1/notebook/pages/{page['id']}/revisions/{first['rev']}/restore"
    ).json()["page"]
    assert restored["body"] == "# One\n\nfirst"
    assert restored["tags"] == ["draft"]
    assert restored["rev"] == unchanged["rev"] + 1

    # A restore is an ordinary save, so what it replaced is still there.
    after = admin.get(f"/api/v1/notebook/pages/{page['id']}/revisions").json()
    assert after["items"][0]["rev"] == unchanged["rev"]

    missing = admin.get(f"/api/v1/notebook/pages/{page['id']}/revisions/999")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"


def test_history_is_bounded_and_is_deleted_with_the_page(admin, settings, monkeypatch):
    monkeypatch.setattr(notebook, "MAX_REVISIONS", 3)
    page = create(admin, "Churn")
    rev = page["rev"]
    for index in range(6):
        rev = admin.patch(
            f"/api/v1/notebook/pages/{page['id']}", json={"body": f"pass {index}", "rev": rev}
        ).json()["page"]["rev"]

    listing = admin.get(f"/api/v1/notebook/pages/{page['id']}/revisions").json()
    assert listing["limit"] == 3
    assert [entry["rev"] for entry in listing["items"]] == [rev - 1, rev - 2, rev - 3]

    admin.delete(f"/api/v1/notebook/pages/{page['id']}")
    admin.post(f"/api/v1/notebook/pages/{page['id']}/purge", json={"confirm": True})
    with db.session(settings) as conn:
        left = conn.execute(
            "SELECT COUNT(*) AS n FROM notebook_revisions WHERE page_id = ?", (page["id"],)
        ).fetchone()["n"]
    assert left == 0
