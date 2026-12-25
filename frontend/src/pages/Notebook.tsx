import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import { Icon } from "../components/Icon";
import { Badge, Callout, Empty, Modal, Spinner, useToast } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { relative } from "../lib/format";
import { useApi } from "../lib/hooks";
import {
  decorateWiki,
  headingId,
  headings,
  htmlToMarkdown,
  renderMarkdown,
  TASK_LINE,
  wikiTarget,
  wordCount,
} from "../lib/markdown";
import type {
  NotebookOverview,
  NotebookPage,
  NotebookRevision,
  NotebookRevisionDetail,
  NotebookRevisions,
  NotebookSearchHit,
} from "../lib/types";

type Mode = "write" | "rich" | "read";
type SaveState = "clean" | "dirty" | "saving" | "saved" | "conflict" | "error";

/** Page icons are chosen from a fixed set: one glyph, no picker to load and
 *  nothing to keep in sync with a third-party library. */
const ICONS = [
  "📄", "📝", "📓", "📚", "🎯", "✅", "🔧", "🍲", "💡", "🏠", "🖥️", "🌐",
  "🔐", "💰", "🛒", "✈️", "🎵", "🎬", "🧪", "🧭", "📌", "⭐", "❤️", "🎉",
  "🗓️", "⚙️", "🔍", "🧠", "🪴", "🐾",
];

/** Anchors written by [[wiki links]]; the editor and the preview both need to
 *  recognise them so a click never turns into a stray location change. */
const WIKI_SELECTOR = 'a[href^="#aurora-page:"]';

const MODES: { id: Mode; label: string; hint: string }[] = [
  { id: "write", label: "Write", hint: "Markdown source, with the formatted page beside it" },
  { id: "rich", label: "Rich", hint: "Format with a toolbar; still saved as markdown" },
  { id: "read", label: "Read", hint: "The formatted page, full width" },
];

function readHashPage(): string {
  const match = /[?&]page=([A-Za-z0-9_-]+)/.exec(window.location.hash);
  return match ? match[1] : "";
}

/** Ancestors of a page, root first. Built from the list, which is all the
 *  interface has: the server only sends a breadcrumb for a single page. */
function pathOf(pages: NotebookPage[], page: NotebookPage): { id: string; title: string }[] {
  const chain: { id: string; title: string }[] = [];
  const seen = new Set<string>();
  let current: NotebookPage | undefined = page;
  while (current && !seen.has(current.id)) {
    seen.add(current.id);
    chain.push({ id: current.id, title: current.title || "Untitled" });
    current = pages.find((candidate) => candidate.id === current!.parent_id);
  }
  return chain.reverse();
}

export function Notebook() {
  const toast = useToast();
  const { data, error, loading, reload } = useApi<NotebookOverview>("/notebook");
  const [selectedId, setSelectedId] = useState<string>(readHashPage);
  const [expanded, setExpanded] = useState<Set<string>>(() => new Set());
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<NotebookSearchHit[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [activeTag, setActiveTag] = useState("");
  const [trashOpen, setTrashOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [importFolder, setImportFolder] = useState("");
  const [busy, setBusy] = useState("");
  const [view, setView] = useState<"pages" | "doc">("pages");
  const [templateOpen, setTemplateOpen] = useState(false);
  const [journalBusy, setJournalBusy] = useState(false);
  const [focus, setFocus] = useState(false);

  // Focus mode is for writing: Escape is the way out of it, the same key that
  // closes a dialog, so it never traps anyone in a mode they cannot name.
  useEffect(() => {
    if (!focus) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setFocus(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [focus]);

  const items = data?.items ?? [];
  const selected = useMemo(
    () => items.find((page) => page.id === selectedId) ?? null,
    [items, selectedId],
  );

  // Default to the first page once the notebook has loaded, unless the URL
  // already named one. A page that was just created is not in this list yet,
  // so a deliberate choice must never be overridden while it arrives.
  const chosen = useRef(Boolean(readHashPage()));
  useEffect(() => {
    if (!data || chosen.current) return;
    const pinned = items.find((page) => page.pinned);
    const next = pinned?.id ?? items[0]?.id ?? "";
    if (next) {
      chosen.current = true;
      setSelectedId(next);
    }
  }, [data, items]);

  // Filtering by tag is only useful if the tagged pages are actually on
  // screen, so their branches open while the filter is on.
  useEffect(() => {
    if (!activeTag) return;
    const list = data?.items ?? [];
    setExpanded((current) => {
      const next = new Set(current);
      let changed = false;
      list.forEach((page) => {
        if (!page.tags.includes(activeTag)) return;
        pathOf(list, page).forEach((entry) => {
          if (!next.has(entry.id)) {
            next.add(entry.id);
            changed = true;
          }
        });
      });
      return changed ? next : current;
    });
  }, [activeTag, data]);

  useEffect(() => {
    if (selectedId) {
      window.history.replaceState(null, "", `#/notebook?page=${selectedId}`);
    } else {
      window.history.replaceState(null, "", "#/notebook");
    }
  }, [selectedId]);

  // The command palette (and the back button) change the hash outside this
  // component, so a named page is opened when it arrives that way. Only the
  // page parameter is honoured: it never navigates away from the Notebook.
  useEffect(() => {
    const onHash = () => {
      const id = readHashPage();
      if (!id || id === selectedId) return;
      chosen.current = true;
      setSelectedId(id);
      setView("doc");
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [selectedId]);

  // Keep the selected page visible in the tree.
  useEffect(() => {
    if (!selected?.path) return;
    setExpanded((current) => {
      const next = new Set(current);
      selected.path!.forEach((entry) => next.add(entry.id));
      if (selected.parent_id) next.add(selected.parent_id);
      return next;
    });
  }, [selected]);

  useEffect(() => {
    const text = query.trim();
    if (text.length < 2) {
      setResults(null);
      return;
    }
    let cancelled = false;
    setSearching(true);
    const timer = window.setTimeout(async () => {
      try {
        const found = await api<{ items: NotebookSearchHit[] }>(`/notebook/search?q=${encodeURIComponent(text)}`);
        if (!cancelled) setResults(found.items);
      } catch (err) {
        if (!cancelled) {
          setResults([]);
          toast("error", "Search failed", err instanceof ApiError ? err.message : "Unexpected error.");
        }
      } finally {
        if (!cancelled) setSearching(false);
      }
    }, 260);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [query, toast]);

  const visibleTree = useMemo(() => {
    const tree = data?.tree ?? [];
    if (!activeTag) return tree;
    // A tagged page is shown with the pages it lives under, or the tree would
    // lose its shape; the parent chain is read from the list, not from the
    // single-page breadcrumb the API only sends on a detail request.
    const keep = new Set<string>();
    items.forEach((page) => {
      if (!page.tags.includes(activeTag)) return;
      pathOf(items, page).forEach((entry) => keep.add(entry.id));
    });
    const prune = (nodes: NotebookPage[]): NotebookPage[] =>
      nodes
        .filter((node) => keep.has(node.id))
        .map((node) => ({ ...node, children: prune(node.children ?? []) }));
    return prune(tree);
  }, [data?.tree, items, activeTag]);

  const openPage = useCallback((id: string) => {
    chosen.current = true;
    setSelectedId(id);
    setView("doc");
    setQuery("");
    setResults(null);
  }, []);

  async function run(key: string, action: () => Promise<unknown>, success?: string) {
    setBusy(key);
    try {
      await action();
      if (success) toast("success", success);
      void reload(true);
    } catch (err) {
      toast("error", "That did not work", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy("");
    }
  }

  async function createPage(parent = "", template = "") {
    await run(
      template ? `template:${template}` : "create",
      async () => {
        const created = await api<{ page: NotebookPage }>("/notebook/pages", {
          method: "POST",
          body: { title: "", parent_id: parent, template },
        });
        if (parent) setExpanded((current) => new Set(current).add(parent));
        openPage(created.page.id);
      },
      template ? "Page created from the template" : parent ? "Subpage created" : "Page created",
    );
  }

  /** Today's journal page: created under Journal the first time it is opened. */
  async function openJournal() {
    setJournalBusy(true);
    try {
      const result = await api<{ page: NotebookPage; created: boolean; day: string }>("/notebook/daily", {
        method: "POST",
        body: {},
      });
      openPage(result.page.id);
      void reload(true);
      toast(
        "success",
        result.created ? "Journal page created" : "Opened today's journal",
        `${result.day} · edit it like any other page.`,
      );
    } catch (err) {
      toast("error", "The journal did not open", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setJournalBusy(false);
    }
  }

  /**
   * Follow a [[Page title]] reference. An unresolved one is offered as a new
   * page instead of doing nothing: that is how a wiki grows.
   */
  async function openWikiLink(name: string) {
    const trimmed = name.trim();
    if (!trimmed) return;
    const target = items.find((page) => (page.title || "").toLowerCase() === trimmed.toLowerCase());
    if (target) {
      openPage(target.id);
      return;
    }
    if (!window.confirm(`There is no page called “${trimmed}” yet. Create it now?`)) return;
    await run(
      "wiki-create",
      async () => {
        const created = await api<{ page: NotebookPage }>("/notebook/pages", {
          method: "POST",
          body: { title: trimmed },
        });
        openPage(created.page.id);
      },
      `Created “${trimmed}”`,
    );
  }

  /** A click on a page reference: the click is ours, never a location change. */
  function onDocClick(event: ReactMouseEvent<HTMLElement>) {
    const anchor = (event.target as HTMLElement).closest?.(WIKI_SELECTOR);
    if (!anchor) return;
    event.preventDefault();
    void openWikiLink(wikiTarget(anchor));
  }

  async function trashPage(id: string) {
    await run(`trash:${id}`, () => api(`/notebook/pages/${id}`, { method: "DELETE" }), "Moved to the Notebook trash");
    if (id === selectedId) {
      // Let the next page be chosen automatically.
      chosen.current = false;
      setSelectedId("");
    }
  }

  async function restorePage(id: string) {
    await run(`restore:${id}`, () => api(`/notebook/pages/${id}/restore`, { method: "POST" }), "Page restored");
  }

  async function purgePage(id: string) {
    await run(
      `purge:${id}`,
      () => api(`/notebook/pages/${id}/purge`, { method: "POST", body: { confirm: true } }),
      "Page deleted permanently",
    );
  }

  async function importPages() {
    const folder = importFolder.trim() || (data?.summary.export_folder ?? "Notes");
    await run(
      "import",
      async () => {
        const result = await api<{ count: number; imported: string[] }>("/notebook/import", {
          method: "POST",
          body: { folder },
        });
        toast(
          result.count ? "success" : "info",
          result.count ? `Imported ${result.count} file${result.count === 1 ? "" : "s"}` : "Nothing new to import",
          result.count ? result.imported.join(", ") : `Every markdown file in “${folder}” is already in the Notebook.`,
        );
      },
    );
    setImportOpen(false);
  }

  const tags = data?.tags ?? [];

  return (
    <div className="page notebook-page">
      <div className="page-head">
        <div>
          <p className="eyebrow">Personal</p>
          <h1>Notebook</h1>
          <p>
            Pages of markdown, nested as deep as you like, linked together with{" "}
            <span className="mono">[[Page title]]</span>, stored on this device and included in Aurora's
            backups. Export writes a page into the library as a <span className="mono">.md</span> file you can
            open anywhere.
          </p>
        </div>
        <div className="page-actions">
          <button className="btn" onClick={() => void openJournal()} disabled={journalBusy} title="Today's journal page">
            {journalBusy ? <Spinner /> : <Icon name="calendar" size={15} />} Today
          </button>
          <button className="btn" onClick={() => setTemplateOpen(true)} disabled={!data}>
            <Icon name="sparkles" size={15} /> Templates
          </button>
          <button
            className={`btn ${focus ? "btn-primary" : ""}`}
            onClick={() => setFocus((current) => !current)}
            aria-pressed={focus}
            title="Focus mode: hide the page list while you write (Escape to leave)"
          >
            <Icon name="panelLeft" size={15} /> Focus
          </button>
          <button className="btn btn-primary" onClick={() => void createPage(selected?.id ?? "")} disabled={busy === "create"}>
            {busy === "create" ? <Spinner /> : <Icon name="plus" size={15} />} New page
          </button>
        </div>
      </div>

      {error ? <Callout tone="danger" title="The Notebook is unavailable">{error.message}</Callout> : null}

      {data && data.count === 0 && data.trash.length === 0 ? (
        <div className="glass panel">
          <Empty icon="book" title="No pages yet">
            Write the first one — a note, a plan, a shopping list. Pages can hold subpages, tags and search, and
            nothing leaves this device.
          </Empty>
        </div>
      ) : null}

      {(data?.count ?? 0) > 0 || (data?.trash.length ?? 0) > 0 ? (
        <div className="notebook" data-view={view} data-focus={focus ? "on" : "off"}>
          <aside className="glass panel notebook-side" aria-label="Pages">
            <div className="notebook-side-head">
              <label className="notebook-search">
                <Icon name="search" size={14} />
                <input
                  type="search"
                  value={query}
                  placeholder="Search pages"
                  aria-label="Search pages"
                  onChange={(event) => setQuery(event.target.value)}
                />
                {searching ? <Spinner size={13} /> : null}
              </label>
              <button className="icon-btn" onClick={() => setImportOpen(true)} title="Import markdown from the library" aria-label="Import markdown from the library">
                <Icon name="download" size={16} />
              </button>
            </div>

            {tags.length ? (
              <div className="chip-row notebook-tags">
                <button className={`chip ${activeTag ? "" : "active"}`} onClick={() => setActiveTag("")}>
                  All {items.length}
                </button>
                {tags.map((entry) => (
                  <button
                    key={entry.tag}
                    className={`chip ${activeTag === entry.tag ? "active" : ""}`}
                    onClick={() => setActiveTag(activeTag === entry.tag ? "" : entry.tag)}
                    title={`${entry.count} page${entry.count === 1 ? "" : "s"}`}
                  >
                    <Icon name="tag" size={12} /> {entry.tag}
                  </button>
                ))}
              </div>
            ) : null}

            <div className="notebook-scroll">
              {results ? (
                <div className="notebook-results">
                  <span className="label">
                    {results.length ? `${results.length} result${results.length === 1 ? "" : "s"}` : "No matches"}
                  </span>
                  {results.map((hit) => (
                    <button key={hit.id} className="notebook-result" onClick={() => openPage(hit.id)}>
                      <strong>{hit.icon ? `${hit.icon} ` : ""}{hit.title || "Untitled"}</strong>
                      <span>{hit.match}</span>
                    </button>
                  ))}
                </div>
              ) : activeTag && !visibleTree.length ? (
                <p className="tiny faint" style={{ padding: "10px 4px" }}>
                  No page carries “{activeTag}” yet.
                </p>
              ) : (
                <>
                  {items.some((page) => page.pinned) ? (
                    <div className="notebook-group">
                      <span className="label"><Icon name="pin" size={12} /> Pinned</span>
                      {items
                        .filter((page) => page.pinned)
                        .map((page) => (
                          <button
                            key={`pin-${page.id}`}
                            className={`notebook-link ${page.id === selectedId ? "active" : ""}`}
                            onClick={() => openPage(page.id)}
                          >
                            {page.icon ? <span className="notebook-ico" aria-hidden="true">{page.icon}</span> : <Icon name="pin" size={13} />}
                            <span className="truncate">{page.title || "Untitled"}</span>
                          </button>
                        ))}
                    </div>
                  ) : null}
                  <PageTree
                    nodes={visibleTree}
                    selectedId={selectedId}
                    expanded={expanded}
                    onToggle={(id) =>
                      setExpanded((current) => {
                        const next = new Set(current);
                        if (next.has(id)) next.delete(id);
                        else next.add(id);
                        return next;
                      })
                    }
                    onSelect={openPage}
                  />
                </>
              )}
            </div>

            <div className="notebook-side-foot">
              <button className="btn btn-sm" onClick={() => setTrashOpen((open) => !open)} aria-expanded={trashOpen}>
                <Icon name="trash" size={14} /> Trash
                {data?.trash.length ? <Badge tone="warn">{data.trash.length}</Badge> : null}
              </button>
              <span className="tiny faint right">
                {data?.summary.words ?? 0} words · {data?.count ?? 0} pages
              </span>
            </div>

            {trashOpen ? (
              <div className="notebook-trash">
                {!data?.trash.length ? (
                  <p className="tiny faint">The trash is empty.</p>
                ) : (
                  data.trash.map((page) => (
                    <div key={page.id} className="notebook-trash-row">
                      <span className="truncate grow" title={page.title}>{page.title || "Untitled"}</span>
                      <button className="icon-btn" onClick={() => void restorePage(page.id)} disabled={busy === `restore:${page.id}`} title="Restore" aria-label={`Restore ${page.title}`}>
                        <Icon name="refresh" size={14} />
                      </button>
                      <button
                        className="icon-btn"
                        onClick={() => {
                          if (window.confirm(`Delete “${page.title || "Untitled"}” and its subpages permanently? This cannot be undone.`)) {
                            void purgePage(page.id);
                          }
                        }}
                        disabled={busy === `purge:${page.id}`}
                        title="Delete permanently"
                        aria-label={`Delete ${page.title} permanently`}
                      >
                        <Icon name="x" size={14} />
                      </button>
                    </div>
                  ))
                )}
              </div>
            ) : null}
          </aside>

          <section className="notebook-main">
            {selected ? (
              <Editor
                key={selected.id}
                page={selected}
                pages={items}
                onChanged={() => void reload(true)}
                onTrash={() => void trashPage(selected.id)}
                onCreateChild={() => void createPage(selected.id)}
                onBack={() => setView("pages")}
                onOpen={openPage}
                onCreateLink={(name) => void openWikiLink(name)}
                onDocClick={onDocClick}
                exportFolder={data?.summary.export_folder ?? "Notes"}
              />
            ) : (
              <div className="glass panel">
                <Empty icon="book" title="Nothing selected">
                  Pick a page on the left, or create a new one.
                </Empty>
              </div>
            )}
          </section>
        </div>
      ) : loading && !data ? (
        <div className="glass panel">
          <div className="empty"><Spinner size={20} /><span>Opening the Notebook…</span></div>
        </div>
      ) : null}

      {templateOpen ? (
        <Modal
          title="Start a page"
          subtitle="Each starting point is plain markdown you can edit, rename or delete."
          icon="sparkles"
          wide
          onClose={() => setTemplateOpen(false)}
          footer={<button className="btn" onClick={() => setTemplateOpen(false)}>Close</button>}
        >
          <div className="template-grid">
            {(data?.templates ?? []).map((template) => (
              <button
                key={template.id}
                className="template-card"
                disabled={Boolean(busy)}
                onClick={() => {
                  setTemplateOpen(false);
                  void createPage(selected?.id ?? "", template.id);
                }}
              >
                <span className="template-icon" aria-hidden="true">{template.icon}</span>
                <strong>{template.name}</strong>
                <span>{template.description}</span>
                {template.tags.length ? <em className="tiny faint">#{template.tags.join(" #")}</em> : null}
              </button>
            ))}
          </div>
          <p className="tiny faint" style={{ marginTop: 10 }}>
            A new page is created under “{selected?.title || "the top level"}” and opens straight away.
          </p>
        </Modal>
      ) : null}

      {importOpen ? (
        <Modal
          title="Import markdown"
          subtitle="Reads one folder in the library and adds a page per markdown file. Files already imported are skipped."
          icon="download"
          onClose={() => setImportOpen(false)}
          footer={
            <>
              <button className="btn" onClick={() => setImportOpen(false)}>Cancel</button>
              <button className="btn btn-primary" onClick={() => void importPages()} disabled={busy === "import"}>
                {busy === "import" ? <Spinner /> : <Icon name="download" size={14} />} Import
              </button>
            </>
          }
        >
          <div className="field">
            <label htmlFor="import-folder">Library folder</label>
            <input
              id="import-folder"
              type="text"
              value={importFolder}
              placeholder={data?.summary.export_folder ?? "Notes"}
              onChange={(event) => setImportFolder(event.target.value)}
            />
            <span className="hint">
              Just the folder name inside the library — Aurora will not read anywhere else. Exports from the
              Notebook land in “{data?.summary.export_folder ?? "Notes"}”.
            </span>
          </div>
        </Modal>
      ) : null}

      <span hidden data-notebook-pages={data?.count ?? 0} />
    </div>
  );
}

/* ------------------------------------------------------------------ tree */

function PageTree({
  nodes,
  selectedId,
  expanded,
  onToggle,
  onSelect,
}: {
  nodes: NotebookPage[];
  selectedId: string;
  expanded: Set<string>;
  onToggle: (id: string) => void;
  onSelect: (id: string) => void;
}) {
  return (
    <div className="notebook-tree" role="tree" aria-label="Notebook pages">
      {nodes.map((node) => {
        const children = node.children ?? [];
        const open = expanded.has(node.id);
        return (
          <div key={node.id} role="treeitem" aria-expanded={children.length ? open : undefined} aria-selected={node.id === selectedId}>
            <div className={`notebook-row ${node.id === selectedId ? "active" : ""}`}>
              {children.length ? (
                <button className="icon-btn notebook-caret" onClick={() => onToggle(node.id)} aria-label={open ? `Collapse ${node.title}` : `Expand ${node.title}`}>
                  <Icon name={open ? "chevronDown" : "chevronRight"} size={14} />
                </button>
              ) : (
                <span className="notebook-caret" aria-hidden="true" />
              )}
              <button className="notebook-link grow" onClick={() => onSelect(node.id)}>
                {node.icon ? <span className="notebook-ico" aria-hidden="true">{node.icon}</span> : null}
                <span className="truncate" title={node.title}>{node.title || "Untitled"}</span>
                {node.source ? <Icon name="check" size={12} /> : null}
              </button>
            </div>
            {children.length && open ? (
              <div className="notebook-children">
                <PageTree nodes={children} selectedId={selectedId} expanded={expanded} onToggle={onToggle} onSelect={onSelect} />
              </div>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

/* ---------------------------------------------------------------- editor */

function Editor({
  page,
  pages,
  onChanged,
  onTrash,
  onCreateChild,
  onBack,
  onOpen,
  onCreateLink,
  onDocClick,
  exportFolder,
}: {
  page: NotebookPage;
  pages: NotebookPage[];
  onChanged: () => void;
  onTrash: () => void;
  onCreateChild: () => void;
  onBack: () => void;
  onOpen: (id: string) => void;
  onCreateLink: (name: string) => void;
  onDocClick: (event: ReactMouseEvent<HTMLElement>) => void;
  exportFolder: string;
}) {
  const toast = useToast();
  const [mode, setMode] = useState<Mode>("write");
  const [split, setSplit] = useState(true);
  const [title, setTitle] = useState(page.title);
  const [body, setBody] = useState(page.body);
  const [icon, setIcon] = useState(page.icon);
  const [tags, setTags] = useState<string[]>(page.tags);
  const [pinned, setPinned] = useState(page.pinned);
  const [tagDraft, setTagDraft] = useState("");
  const [rev, setRev] = useState(page.rev);
  const [source, setSource] = useState(page.source);
  const [state, setState] = useState<SaveState>("clean");
  const [moveOpen, setMoveOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [iconOpen, setIconOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [outlineOpen, setOutlineOpen] = useState(true);
  /** The `[[` reference being typed in the markdown editor, if any. */
  const [suggestion, setSuggestion] = useState<{ query: string; start: number; end: number } | null>(null);
  const [suggestionIndex, setSuggestionIndex] = useState(0);

  const rich = useRef<HTMLDivElement>(null);
  const sourceBox = useRef<HTMLTextAreaElement>(null);
  const previewPane = useRef<HTMLDivElement>(null);
  const latest = useRef({ title, body, tags, pinned, rev, icon });
  latest.current = { title, body, tags, pinned, rev, icon };
  const dirtyRef = useRef(false);
  const timer = useRef<number | null>(null);

  // Titles the notebook knows about, so a [[link]] to a missing page is shown
  // as something to create rather than as an ordinary link.
  const knownTitles = useMemo(
    () => new Set(pages.map((entry) => (entry.title || "").toLowerCase())),
    [pages],
  );
  const previewHtml = useMemo(
    () => decorateWiki(renderMarkdown(body), knownTitles),
    [body, knownTitles],
  );
  const outline = useMemo(() => headings(body), [body]);
  // Pages offered for the reference being typed, closest title first.
  const candidates = useMemo(() => {
    const query = (suggestion?.query ?? "").trim().toLowerCase();
    const others = pages.filter((entry) => entry.id !== page.id);
    if (!query) return others.slice(0, 8);
    return others
      .filter((entry) => (entry.title || "").toLowerCase().includes(query))
      .sort(
        (a, b) =>
          Number(!(a.title || "").toLowerCase().startsWith(query)) -
            Number(!(b.title || "").toLowerCase().startsWith(query)) ||
          (a.title || "").localeCompare(b.title || ""),
      )
      .slice(0, 8);
  }, [pages, suggestion?.query, page.id]);
  const highlighted = Math.min(suggestionIndex, Math.max(0, candidates.length - 1));

  // A shorter query is a different list, so the highlight starts at the top.
  useEffect(() => setSuggestionIndex(0), [suggestion?.query]);

  const markDirty = useCallback(() => {
    dirtyRef.current = true;
    setState("dirty");
  }, []);

  const save = useCallback(
    async (override?: { title?: string; body?: string; tags?: string[]; pinned?: boolean; icon?: string }) => {
      if (!dirtyRef.current && !override) return;
      const current = { ...latest.current, ...override };
      setState("saving");
      try {
        const result = await api<{ page: NotebookPage }>(`/notebook/pages/${page.id}`, {
          method: "PATCH",
          body: {
            rev: current.rev,
            title: current.title,
            body: current.body,
            tags: current.tags,
            pinned: current.pinned,
            icon: current.icon,
          },
        });
        dirtyRef.current = false;
        setRev(result.page.rev);
        setSource(result.page.source);
        setState("saved");
        onChanged();
      } catch (err) {
        if (err instanceof ApiError && err.code === "stale_revision") {
          dirtyRef.current = false;
          setState("conflict");
          return;
        }
        setState("error");
        toast("error", "Not saved", err instanceof ApiError ? err.message : "Unexpected error.");
      }
    },
    [page.id, onChanged, toast],
  );

  const schedule = useCallback(() => {
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => void save(), 900);
  }, [save]);

  useEffect(() => () => {
    if (timer.current) window.clearTimeout(timer.current);
  }, []);

  // Ctrl/Cmd+S writes immediately instead of waiting for the debounce.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        if (timer.current) window.clearTimeout(timer.current);
        void save();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [save]);

  // The rich editor owns its DOM while it is open: markdown is written into it
  // on entry, and read back out on every change. Nothing re-renders over it.
  useEffect(() => {
    if (mode === "rich" && rich.current) {
      rich.current.innerHTML = renderMarkdown(body);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, page.id]);

  function syncFromRich() {
    if (!rich.current) return;
    const markdown = htmlToMarkdown(rich.current.innerHTML);
    setBody(markdown);
    markDirty();
    schedule();
  }

  function format(kind: string, value?: string) {
    rich.current?.focus();
    document.execCommand(kind, false, value);
    syncFromRich();
  }

  /* -------------------------------------------------------------- to-dos */

  /**
   * A tick in the rendered page edits the markdown line behind it.
   *
   * The line is found by the same walk over the source that drew the box, so
   * the nth box on screen is always the nth to-do line in the text — and a
   * `- [ ]` inside a code sample, which is not drawn as a box, is never it.
   */
  function toggleTask(box: HTMLInputElement) {
    const line = Number(box.getAttribute("data-line"));
    const lines = body.split("\n");
    if (typeof lines[line] !== "string" || !TASK_LINE.test(lines[line])) return;
    lines[line] = lines[line].replace(/\[([ xX])\]/, (_match, state: string) =>
      state.toLowerCase() === "x" ? "[ ]" : "[x]",
    );
    const next = lines.join("\n");
    setBody(next);
    markDirty();
    // A tick is saved straight away: it should survive a reload, and waiting
    // for the typing debounce would make it feel like it had not taken.
    void save({ body: next });
  }

  function onPreviewClick(event: ReactMouseEvent<HTMLElement>) {
    const box = (event.target as HTMLElement).closest?.(
      'input[type="checkbox"][data-line]',
    ) as HTMLInputElement | null;
    if (box) {
      event.preventDefault();
      toggleTask(box);
      return;
    }
    onDocClick(event);
  }

  /* --------------------------------------------------------- rich editor */

  /** The block the caret sits in — what a shortcut rewrites. */
  function caretBlock(): HTMLElement | null {
    const selection = window.getSelection();
    if (!selection || selection.rangeCount === 0) return null;
    const node = selection.getRangeAt(0).startContainer;
    const element = node.nodeType === 1 ? (node as HTMLElement) : node.parentElement;
    const block = (element?.closest?.("div,p,li,h1,h2,h3,h4,h5,h6,blockquote,pre") as HTMLElement | null) ?? null;
    return block && rich.current?.contains(block) ? block : null;
  }

  /** The text between the start of the caret's block and the caret. */
  function textBeforeCaret(): string {
    const selection = window.getSelection();
    const block = caretBlock();
    if (!selection || !block || selection.rangeCount === 0) return "";
    const caret = selection.getRangeAt(0);
    const range = document.createRange();
    range.selectNodeContents(block);
    range.setEnd(caret.startContainer, caret.startOffset);
    return range.toString();
  }

  /** Take the shortcut marker back out of the block it was typed in. */
  function removeMarker(length: number) {
    const block = caretBlock();
    if (!block) return;
    const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT);
    const ranges: Range[] = [];
    let left = length;
    for (let node = walker.nextNode(); node && left > 0; node = walker.nextNode()) {
      const text = node as Text;
      const take = Math.min(left, text.data.length);
      const range = document.createRange();
      range.setStart(text, 0);
      range.setEnd(text, take);
      ranges.push(range);
      left -= take;
    }
    if (left > 0) return;
    ranges.forEach((range) => range.deleteContents());
  }

  function insertTask() {
    rich.current?.focus();
    if (!enclosing("li")) document.execCommand("insertUnorderedList");
    // contenteditable=false keeps the caret after the box, not inside it.
    document.execCommand(
      "insertHTML",
      false,
      '<input type="checkbox" contenteditable="false" data-task="rich"> ',
    );
    syncFromRich();
  }

  /**
   * Markdown shortcuts, typed the way the text reads: `## ` becomes a heading,
   * `- ` a list, `[] ` a to-do. Every action goes through the same commands as
   * the toolbar, so the two cannot drift apart.
   *
   * The space is left to arrive with the key's own default action. A command
   * applied to a block that is still empty lands on the block *above* it in
   * Chromium, which is never the block the marker was typed in; with the space
   * in place the target is unambiguous, and the marker is taken back out once
   * the command has landed. Because the page title is the h1, `#` is the first
   * heading below it.
   */
  function onRichKeyDown(event: React.KeyboardEvent<HTMLDivElement>) {
    if (event.key !== " ") return;
    const marker = textBeforeCaret();
    const heading = /^(#{1,3})$/.exec(marker);
    const shortcuts: [RegExp, () => void][] = [
      [/^[-*]$/, () => format("insertUnorderedList")],
      [/^1\.$/, () => format("insertOrderedList")],
      [/^\[\s?\]$/, insertTask],
      [/^>$/, () => format("formatBlock", "blockquote")],
      [/^```$/, () => format("formatBlock", "pre")],
    ];
    const apply = heading
      ? () => format("formatBlock", ["h2", "h3", "h4"][heading[1].length - 1])
      : shortcuts.find(([pattern]) => pattern.test(marker))?.[1];
    if (!apply) return;
    // A timer, not a frame callback: this must run whether or not the window
    // is being painted, and the space is already in the block by the time the
    // task that dispatched the key has finished.
    window.setTimeout(() => {
      apply();
      // The marker and the space that triggered it are both spent.
      removeMarker(marker.length + 1);
      syncFromRich();
    }, 0);
  }

  /* ------------------------------------------------- page link autocomplete */

  /** The `[[` reference the caret is inside, if it is inside one. */
  function draftFrom(box: HTMLTextAreaElement) {
    const caret = box.selectionStart ?? 0;
    const line = box.value.slice(0, caret).split("\n").pop() ?? "";
    const open = line.lastIndexOf("[[");
    if (open < 0) return null;
    const query = line.slice(open + 2);
    if (query.includes("]]") || query.length > 60) return null;
    return { query, start: caret - query.length - 2, end: caret };
  }

  function updateLinkDraft(box: HTMLTextAreaElement) {
    const draft = draftFrom(box);
    setSuggestion((current) =>
      current && draft && current.query === draft.query && current.start === draft.start ? current : draft,
    );
  }

  function insertWikiTitle(title: string) {
    const draft = suggestion;
    if (!draft) return;
    const source = `${body.slice(0, draft.start)}[[${title}]]${body.slice(draft.end)}`;
    setSuggestion(null);
    setBody(source);
    markDirty();
    void save({ body: source });
    // Leave the caret after the closing brackets, ready for the next word.
    window.requestAnimationFrame(() => {
      const box = sourceBox.current;
      if (!box) return;
      const at = draft.start + title.length + 4;
      box.focus();
      box.setSelectionRange(at, at);
    });
  }

  function onSourceKeyDown(event: React.KeyboardEvent<HTMLTextAreaElement>) {
    if (!suggestion) return;
    if (event.key === "Escape") {
      setSuggestion(null);
      return;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const count = candidates.length;
      if (!count) return;
      const step = event.key === "ArrowDown" ? 1 : -1;
      setSuggestionIndex((current) => (current + step + count) % count);
      return;
    }
    if ((event.key === "Enter" || event.key === "Tab") && candidates.length) {
      event.preventDefault();
      insertWikiTitle(candidates[highlighted].title || "Untitled");
    }
  }

  /** The inline wrapper around the caret, or null when there is none. */
  function enclosing(tag: string): HTMLElement | null {
    const selection = window.getSelection();
    if (!selection || selection.rangeCount === 0) return null;
    let node: Node | null = selection.getRangeAt(0).commonAncestorContainer;
    if (node.nodeType !== 1) node = node.parentNode;
    while (node && node !== rich.current) {
      if (node.nodeType === 1 && (node as HTMLElement).tagName.toLowerCase() === tag) {
        return node as HTMLElement;
      }
      node = node.parentNode;
    }
    return null;
  }

  /**
   * Bold and italic wrap the selection in a real element instead of using
   * execCommand: a command button inside a heading toggles the *computed*
   * style off, which produces an unstyled span rather than bold text.
   */
  function wrap(tag: "strong" | "em") {
    const selection = window.getSelection();
    if (!selection || selection.rangeCount === 0) return;
    const existing = enclosing(tag);
    if (existing) {
      const parent = existing.parentNode;
      if (parent) {
        while (existing.firstChild) parent.insertBefore(existing.firstChild, existing);
        parent.removeChild(existing);
        syncFromRich();
      }
      return;
    }
    if (selection.isCollapsed) return;
    const range = selection.getRangeAt(0);
    const node = document.createElement(tag);
    try {
      range.surroundContents(node);
    } catch {
      node.appendChild(range.extractContents());
      range.insertNode(node);
    }
    const after = document.createRange();
    after.selectNodeContents(node);
    selection.removeAllRanges();
    selection.addRange(after);
    syncFromRich();
  }

  function addLink() {
    const url = window.prompt("Link address", "https://");
    if (!url) return;
    if (/^javascript:/i.test(url.trim())) {
      toast("error", "That link was refused", "Local scripts are not allowed in a page.");
      return;
    }
    format("createLink", url.trim());
  }

  function addTag(raw: string) {
    const tag = raw.trim().replace(/^#/, "").toLowerCase();
    if (!tag) return;
    if (tags.includes(tag)) {
      setTagDraft("");
      return;
    }
    if (tags.length >= 20) {
      toast("error", "Too many tags", "A page can carry at most 20 tags.");
      return;
    }
    if (/\s|,|\//.test(tag)) {
      toast("error", "Tag not added", "A tag cannot contain spaces, commas or slashes.");
      return;
    }
    const next = [...tags, tag];
    setTags(next);
    setTagDraft("");
    markDirty();
    void save({ tags: next });
  }

  function removeTag(tag: string) {
    const next = tags.filter((entry) => entry !== tag);
    setTags(next);
    markDirty();
    void save({ tags: next });
  }

  async function exportPage() {
    try {
      const result = await api<{ path: string; bytes: number }>(`/notebook/pages/${page.id}/export`, { method: "POST" });
      setSource(result.path);
      toast("success", "Exported to the library", `${result.path} · ${result.bytes} bytes — it is in the Vault now.`);
      onChanged();
    } catch (err) {
      toast("error", "Export failed", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  const words = wordCount(body);
  const status: Record<SaveState, string> = {
    clean: "Saved",
    dirty: "Unsaved changes",
    saving: "Saving…",
    saved: "Saved",
    conflict: "Changed elsewhere",
    error: "Not saved",
  };

  return (
    <div className="glass panel notebook-editor">
      <div className="notebook-editor-head">
        <button className="icon-btn mobile-only" onClick={onBack} aria-label="Back to the page list">
          <Icon name="arrowLeft" size={17} />
        </button>
        <div className="notebook-icon-wrap">
          <button
            className={`icon-btn notebook-icon ${icon ? "active" : ""}`}
            onClick={() => setIconOpen((open) => !open)}
            aria-expanded={iconOpen}
            title="Page icon"
            aria-label="Choose a page icon"
          >
            {icon ? <span aria-hidden="true">{icon}</span> : <Icon name="smile" size={17} />}
          </button>
          {iconOpen ? (
            <div className="notebook-icon-pop" role="group" aria-label="Page icons">
              {ICONS.map((choice) => (
                <button
                  key={choice}
                  className={`icon-btn ${choice === icon ? "active" : ""}`}
                  aria-label={`Use ${choice} as the page icon`}
                  onClick={() => {
                    setIconOpen(false);
                    const next = choice === icon ? "" : choice;
                    setIcon(next);
                    markDirty();
                    void save({ icon: next });
                  }}
                >
                  {choice}
                </button>
              ))}
            </div>
          ) : null}
        </div>
        <div className="grow">
          <div className="notebook-breadcrumb tiny faint">
            {pathOf(pages, page).map((entry, index) => (
              <span key={entry.id}>
                {index ? <Icon name="chevronRight" size={11} /> : null}
                {entry.title}
              </span>
            ))}
          </div>
          <input
            className="notebook-title"
            value={title}
            placeholder="Untitled"
            aria-label="Page title"
            onChange={(event) => {
              setTitle(event.target.value);
              markDirty();
              schedule();
            }}
          />
        </div>
        <div className="notebook-editor-actions">
          <button
            className={`icon-btn ${pinned ? "active" : ""}`}
            onClick={() => {
              const next = !pinned;
              setPinned(next);
              markDirty();
              void save({ pinned: next });
            }}
            title={pinned ? "Unpin this page" : "Pin this page"}
            aria-pressed={pinned}
            aria-label={pinned ? "Unpin this page" : "Pin this page"}
          >
            <Icon name="pin" size={16} />
          </button>
          <button className="icon-btn" onClick={() => setMoveOpen(true)} title="Move this page" aria-label="Move this page">
            <Icon name="folderPlus" size={16} />
          </button>
          <button
            className="icon-btn"
            onClick={() =>
              void (async () => {
                try {
                  const copy = await api<{ page: NotebookPage }>(`/notebook/pages/${page.id}/duplicate`, { method: "POST" });
                  toast("success", "Page duplicated", copy.page.title);
                  onChanged();
                } catch (err) {
                  toast("error", "Not duplicated", err instanceof ApiError ? err.message : "Unexpected error.");
                }
              })()
            }
            title="Duplicate this page"
            aria-label="Duplicate this page"
          >
            <Icon name="copy" size={16} />
          </button>
          <button className="icon-btn" onClick={() => void exportPage()} title={`Export to the library folder ${exportFolder}`} aria-label="Export this page to the library">
            <Icon name="save" size={16} />
          </button>
          <button className="icon-btn" onClick={() => setHistoryOpen(true)} title="Version history" aria-label="This page's version history">
            <Icon name="history" size={16} />
          </button>
          <button className="icon-btn" onClick={onCreateChild} title="Add a subpage" aria-label="Add a subpage">
            <Icon name="plus" size={16} />
          </button>
          <button className="icon-btn" onClick={() => setDeleteOpen(true)} title="Move to trash" aria-label="Move this page to the trash">
            <Icon name="trash" size={16} />
          </button>
        </div>
      </div>

      <div className="notebook-edit-meta">
        <div className="chip-row mode-switch" role="group" aria-label="Editor mode">
          {MODES.map((entry) => (
            <button
              key={entry.id}
              className={`chip ${mode === entry.id ? "active" : ""}`}
              title={entry.hint}
              aria-pressed={mode === entry.id}
              onClick={() => {
                if (mode === "rich" && entry.id === "write" && rich.current) {
                  setBody(htmlToMarkdown(rich.current.innerHTML));
                }
                setMode(entry.id);
              }}
            >
              {entry.label}
            </button>
          ))}
        </div>
        {mode === "write" ? (
          <button className={`btn btn-sm ${split ? "btn-primary" : ""}`} onClick={() => setSplit(!split)} aria-pressed={split}>
            <Icon name="panelLeft" size={13} /> Preview
          </button>
        ) : null}
        <div className="notebook-tagbox grow">
          {tags.map((tag) => (
            <span key={tag} className="badge">
              <Icon name="tag" size={11} /> {tag}
              <button className="tag-remove" onClick={() => removeTag(tag)} aria-label={`Remove tag ${tag}`}>
                <Icon name="x" size={11} />
              </button>
            </span>
          ))}
          <input
            className="notebook-tag-input"
            value={tagDraft}
            placeholder={tags.length ? "Add tag" : "Add a tag"}
            aria-label="Add a tag"
            onChange={(event) => setTagDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === ",") {
                event.preventDefault();
                addTag(tagDraft);
              }
              if (event.key === "Backspace" && !tagDraft && tags.length) removeTag(tags[tags.length - 1]);
            }}
            onBlur={() => tagDraft && addTag(tagDraft)}
          />
        </div>
      </div>

      {state === "conflict" ? (
        <Callout tone="warn" title="This page changed somewhere else">
          Another tab or device saved a newer version, so Aurora kept that one. Your text is still here —
          reload to see the newer version, or copy your text out first.
          <div className="row" style={{ marginTop: 8 }}>
            <button
              className="btn btn-sm"
              onClick={() =>
                void (async () => {
                  const fresh = await api<{ page: NotebookPage }>(`/notebook/pages/${page.id}`);
                  setTitle(fresh.page.title);
                  setBody(fresh.page.body);
                  setTags(fresh.page.tags);
                  setPinned(fresh.page.pinned);
                  setRev(fresh.page.rev);
                  setState("clean");
                  if (rich.current) rich.current.innerHTML = renderMarkdown(fresh.page.body);
                })()
              }
            >
              <Icon name="refresh" size={13} /> Reload the newer version
            </button>
          </div>
        </Callout>
      ) : null}

      {outline.length >= 2 && mode !== "rich" ? (
        <details
          className="notebook-outline"
          open={outlineOpen}
          onToggle={(event) => setOutlineOpen(event.currentTarget.open)}
        >
          <summary className="tiny">
            <Icon name="list" size={13} /> Contents <span className="faint">· {outline.length} headings</span>
          </summary>
          <div className="notebook-outline-list">
            {outline.map((entry, index) => (
              <button
                key={`${entry.text}-${index}`}
                className="notebook-outline-item"
                data-level={entry.level}
                onClick={() => {
                  const target = previewPane.current?.querySelector(`#${headingId(index)}`);
                  target?.scrollIntoView({ block: "start", behavior: "smooth" });
                }}
              >
                {entry.text || "Untitled section"}
              </button>
            ))}
          </div>
        </details>
      ) : null}

      <div className={`notebook-body ${mode === "write" && split ? "split" : ""}`}>
        {mode === "write" ? (
          <div className="notebook-source-wrap">
            <textarea
              className="notebook-source mono"
              value={body}
              ref={sourceBox}
              onChange={(event) => {
                setBody(event.target.value);
                markDirty();
                schedule();
                updateLinkDraft(event.target);
              }}
              onKeyDown={onSourceKeyDown}
              onClick={(event) => updateLinkDraft(event.currentTarget)}
              onBlur={() => setSuggestion(null)}
              spellCheck
              aria-label="Markdown source"
              placeholder={"# Heading\n\n- a list\n- **bold** and _italic_\n\nLink a page with [[Page title]]\n\n> a quote\n\n```\ncode\n```"}
            />
            {suggestion ? (
              <div className="notebook-suggest" role="listbox" aria-label="Pages to link to">
                <span className="label">
                  <Icon name="link" size={12} /> Link a page
                </span>
                {candidates.length ? (
                  candidates.map((entry, index) => (
                    <button
                      key={entry.id}
                      role="option"
                      aria-selected={index === highlighted}
                      className={`notebook-suggest-row ${index === highlighted ? "active" : ""}`}
                      // Mouse down, not click: the textarea must not lose the
                      // caret before the title is written into it.
                      onMouseDown={(event) => {
                        event.preventDefault();
                        insertWikiTitle(entry.title || "Untitled");
                      }}
                    >
                      {entry.icon ? <span aria-hidden="true">{entry.icon}</span> : <Icon name="file" size={13} />}
                      <span className="truncate">{entry.title || "Untitled"}</span>
                    </button>
                  ))
                ) : (
                  <p className="tiny faint" style={{ padding: "6px 8px", margin: 0 }}>
                    No page called “{suggestion.query}” yet. Keep typing — a link to a page that does not exist is
                    fine, and clicking it later creates it.
                  </p>
                )}
              </div>
            ) : null}
          </div>
        ) : null}

        {mode === "rich" ? (
          <div className="notebook-rich-wrap">
            {/* Pressing a button must not steal the text selection: without
                this the browser collapses it on mousedown and every toolbar
                action silently applies to nothing. */}
            <div
              className="notebook-toolbar"
              role="toolbar"
              aria-label="Formatting"
              onMouseDown={(event) => event.preventDefault()}
            >
              <button className="icon-btn" onClick={() => format("formatBlock", "h2")} title="Heading" aria-label="Heading"><Icon name="heading" size={15} /></button>
              <button className="icon-btn" onClick={() => wrap("strong")} title="Bold" aria-label="Bold"><Icon name="bold" size={15} /></button>
              <button className="icon-btn" onClick={() => wrap("em")} title="Italic" aria-label="Italic"><Icon name="italic" size={15} /></button>
              <button className="icon-btn" onClick={() => format("insertUnorderedList")} title="Bulleted list" aria-label="Bulleted list"><Icon name="list" size={15} /></button>
              <button className="icon-btn" onClick={() => format("insertOrderedList")} title="Numbered list" aria-label="Numbered list"><Icon name="orderedList" size={15} /></button>
              <button className="icon-btn" onClick={insertTask} title="To-do" aria-label="To-do"><Icon name="check" size={15} /></button>
              <button className="icon-btn" onClick={() => format("formatBlock", "blockquote")} title="Quote" aria-label="Quote"><Icon name="quote" size={15} /></button>
              <button className="icon-btn" onClick={() => format("formatBlock", "pre")} title="Code block" aria-label="Code block"><Icon name="code" size={15} /></button>
              <button className="icon-btn" onClick={addLink} title="Link" aria-label="Link"><Icon name="link" size={15} /></button>
              <span className="tiny faint">Saved as markdown</span>
            </div>
            <div
              className="notebook-rich md"
              contentEditable
              role="textbox"
              aria-multiline="true"
              aria-label="Page content"
              ref={rich}
              onInput={syncFromRich}
              onKeyDown={onRichKeyDown}
              onBlur={() => void save()}
              onClick={(event) => {
                // While editing, a page link is text: following it would drop
                // unsaved keystrokes.
                if ((event.target as HTMLElement).closest?.(WIKI_SELECTOR)) event.preventDefault();
              }}
              onPaste={(event) => {
                // Paste as plain text: pasted styles and markup would not
                // survive the markdown round-trip anyway.
                event.preventDefault();
                document.execCommand("insertText", false, event.clipboardData.getData("text/plain"));
                syncFromRich();
              }}
              suppressContentEditableWarning
            />
          </div>
        ) : null}

        {mode === "read" || (mode === "write" && split) ? (
          <div className="notebook-preview" ref={previewPane} onClick={onPreviewClick}>
            <div className="md" dangerouslySetInnerHTML={{ __html: previewHtml }} />
            <p className="tiny faint">
              Remote images stay unloaded — Aurora makes no outbound requests. Link another page by writing{" "}
              <span className="mono">[[Page title]]</span>. Tick a to-do box here and the line behind it changes.
            </p>
          </div>
        ) : null}
      </div>

      {page.links?.length || page.backlinks?.length || page.missing_links?.length ? (
        <div className="notebook-links">
          {page.links?.length ? (
            <div className="notebook-link-group">
              <span className="label"><Icon name="arrowUpRight" size={12} /> Links to</span>
              <div className="chip-row">
                {page.links.map((ref) => (
                  <button key={ref.id} className="chip" onClick={() => onOpen(ref.id)} title={`Open “${ref.title}”`}>
                    {ref.title}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
          {page.backlinks?.length ? (
            <div className="notebook-link-group">
              <span className="label"><Icon name="link" size={12} /> Linked from</span>
              <div className="chip-row">
                {page.backlinks.map((ref) => (
                  <button key={ref.id} className="chip" onClick={() => onOpen(ref.id)} title={`Open “${ref.title}”`}>
                    {ref.title}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
          {page.missing_links?.length ? (
            <div className="notebook-link-group">
              <span className="label"><Icon name="plus" size={12} /> Not created yet</span>
              <div className="chip-row">
                {page.missing_links.map((name) => (
                  <button
                    key={name}
                    className="chip chip-missing"
                    onClick={() => onCreateLink(name)}
                    title={`Create “${name}”`}
                  >
                    <Icon name="plus" size={11} /> {name}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="notebook-foot">
        <span className={`tiny ${state === "conflict" || state === "error" ? "" : "faint"}`} data-save-state={state}>
          {status[state]}
        </span>
        <span className="tiny faint">{words} words · {Math.max(1, Math.round(words / 200))} min read</span>
        <span className="tiny faint">Updated {relative(page.updated_at)}</span>
        {source ? <span className="tiny faint mono">exported · {source}</span> : null}
        {state === "dirty" || state === "error" ? (
          <button className="btn btn-sm btn-primary right" onClick={() => void save()}>
            <Icon name="save" size={13} /> Save now
          </button>
        ) : null}
      </div>

      {moveOpen ? (
        <Modal
          title={`Move “${page.title || "Untitled"}”`}
          subtitle="A page can move anywhere except inside itself."
          icon="folderPlus"
          onClose={() => setMoveOpen(false)}
          footer={<button className="btn" onClick={() => setMoveOpen(false)}>Close</button>}
        >
          <div className="stack">
            <button
              className="btn btn-sm"
              onClick={() =>
                void (async () => {
                  try {
                    await api(`/notebook/pages/${page.id}/move`, { method: "POST", body: { parent_id: "" } });
                    toast("success", "Moved", "It is now at the top level.");
                    setMoveOpen(false);
                    onChanged();
                  } catch (err) {
                    toast("error", "Not moved", err instanceof ApiError ? err.message : "Unexpected error.");
                  }
                })()
              }
            >
              <Icon name="arrowUpRight" size={14} /> Top level
            </button>
            <div className="notebook-move-list">
              {pages
                .filter((candidate) => candidate.id !== page.id)
                .map((candidate) => (
                  <button
                    key={candidate.id}
                    className="notebook-result"
                    onClick={() =>
                      void (async () => {
                        try {
                          await api(`/notebook/pages/${page.id}/move`, {
                            method: "POST",
                            body: { parent_id: candidate.id },
                          });
                          toast("success", "Moved", `Under “${candidate.title || "Untitled"}”.`);
                          setMoveOpen(false);
                          onChanged();
                        } catch (err) {
                          toast("error", "Not moved", err instanceof ApiError ? err.message : "Unexpected error.");
                        }
                      })()
                    }
                  >
                    <strong>{pathOf(pages, candidate).map((entry) => entry.title).join(" / ")}</strong>
                    <span>make it a subpage</span>
                  </button>
                ))}
            </div>
          </div>
        </Modal>
      ) : null}

      {historyOpen ? (
        <HistoryModal
          page={page}
          dirty={state === "dirty" || state === "saving" || state === "error"}
          onClose={() => setHistoryOpen(false)}
          onRestored={(restored) => {
            setTitle(restored.title);
            setBody(restored.body);
            setTags(restored.tags);
            setRev(restored.rev);
            setSource(restored.source);
            dirtyRef.current = false;
            setState("saved");
            if (rich.current) rich.current.innerHTML = renderMarkdown(restored.body);
            onChanged();
          }}
        />
      ) : null}

      {deleteOpen ? (
        <Modal
          title="Move to the Notebook trash?"
          subtitle="Nothing is deleted: the page and its subpages go to the trash, where you can restore them."
          icon="trash"
          onClose={() => setDeleteOpen(false)}
          footer={
            <>
              <button className="btn" onClick={() => setDeleteOpen(false)}>Cancel</button>
              <button
                className="btn btn-primary"
                onClick={() => {
                  setDeleteOpen(false);
                  onTrash();
                }}
              >
                Move to trash
              </button>
            </>
          }
        >
          <p className="small muted">
            “{page.title || "Untitled"}” and everything nested under it will be hidden. Restore it from the
            trash at any time.
          </p>
        </Modal>
      ) : null}

    </div>
  );
}

/* --------------------------------------------------------------- history */

/**
 * The versions a page has been through.
 *
 * Kept versions are snapshots the server wrote when the text changed, so this
 * panel never depends on the editor's own state: reading one is a plain fetch,
 * and restoring one is an ordinary save that the history then contains as well.
 */
function HistoryModal({
  page,
  dirty,
  onClose,
  onRestored,
}: {
  page: NotebookPage;
  dirty: boolean;
  onClose: () => void;
  onRestored: (page: NotebookPage) => void;
}) {
  const toast = useToast();
  const { data, error, loading, reload } = useApi<NotebookRevisions>(
    `/notebook/pages/${page.id}/revisions`,
  );
  const [openRev, setOpenRev] = useState<number | null>(null);
  const [detail, setDetail] = useState<NotebookRevisionDetail | null>(null);
  const [busy, setBusy] = useState(false);

  async function show(entry: NotebookRevision) {
    if (openRev === entry.rev) {
      setOpenRev(null);
      setDetail(null);
      return;
    }
    setOpenRev(entry.rev);
    setDetail(null);
    try {
      const result = await api<{ revision: NotebookRevisionDetail }>(
        `/notebook/pages/${page.id}/revisions/${entry.rev}`,
      );
      setDetail(result.revision);
    } catch (err) {
      setOpenRev(null);
      toast("error", "That version could not be read", err instanceof ApiError ? err.message : "Unexpected error.");
    }
  }

  async function restore(entry: NotebookRevision) {
    if (dirty && !window.confirm("This page has unsaved changes. Restore the older version anyway?")) return;
    setBusy(true);
    try {
      const result = await api<{ page: NotebookPage }>(
        `/notebook/pages/${page.id}/revisions/${entry.rev}/restore`,
        { method: "POST" },
      );
      toast(
        "success",
        `Version ${entry.rev} restored`,
        "What you were on is kept too, so this can be undone.",
      );
      onRestored(result.page);
      void reload(true);
    } catch (err) {
      toast("error", "Not restored", err instanceof ApiError ? err.message : "Unexpected error.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      title="Version history"
      subtitle={`“${page.title || "Untitled"}” — the last ${data?.limit ?? 25} versions that changed its text.`}
      icon="history"
      wide
      onClose={onClose}
      footer={<button className="btn" onClick={onClose}>Close</button>}
    >
      {error ? (
        <Callout tone="danger" title="History is unavailable">{error.message}</Callout>
      ) : null}
      {loading && !data ? (
        <div className="empty"><Spinner size={18} /><span>Reading the history…</span></div>
      ) : null}
      {data && !data.count ? (
        <Empty icon="history" title="No versions kept yet">
          A version is kept each time the text changes, so this list fills up as the page is edited.
        </Empty>
      ) : null}

      <div className="notebook-history">
        {(data?.items ?? []).map((entry) => (
          <div key={entry.rev} className={`notebook-history-row ${openRev === entry.rev ? "open" : ""}`}>
            <div className="notebook-history-head">
              <span className="badge">v{entry.rev}</span>
              <span className="grow truncate" title={entry.title}>{entry.title || "Untitled"}</span>
              <span className="tiny faint">{relative(entry.saved_at)} · {entry.words} words</span>
              <button className="btn btn-sm" onClick={() => void show(entry)} aria-expanded={openRev === entry.rev}>
                <Icon name="eye" size={13} /> {openRev === entry.rev ? "Hide" : "View"}
              </button>
              <button className="btn btn-sm" onClick={() => void restore(entry)} disabled={busy}>
                <Icon name="history" size={13} /> Restore
              </button>
            </div>
            {openRev === entry.rev ? (
              <div className="notebook-history-body">
                {detail ? (
                  <div className="md" dangerouslySetInnerHTML={{ __html: renderMarkdown(detail.body) }} />
                ) : (
                  <Spinner size={15} />
                )}
              </div>
            ) : null}
          </div>
        ))}
      </div>

      {data?.count ? (
        <p className="tiny faint" style={{ marginTop: 10 }}>
          This page is at version {data.current_rev}. Restoring writes an older version back as the newest one, so
          undoing a restore is another click here.
        </p>
      ) : null}
    </Modal>
  );
}
