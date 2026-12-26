import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { BrandMark } from "./BrandMark";
import { CaptureBox } from "./command";
import { Icon, type IconName } from "./Icon";
import { api } from "../lib/api";
import { kindIcon } from "../lib/command";
import { initials, relative } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { NaturePreferences, Notification, SearchHit, User } from "../lib/types";
import { Badge, Modal } from "./ui";
import { StatusBar } from "./StatusBar";
import { ErrorBoundary } from "./ErrorBoundary";

export type PageId =
  | "home" | "command" | "projects" | "tasks" | "ideas" | "timeline" | "ambient"
  | "engineering" | "sports" | "music"
  | "xander" | "start" | "vault" | "apps" | "daily" | "observatory"
  | "storage" | "backups" | "automation" | "notebook" | "focus" | "utilities" | "nature" | "settings"
  | "knowledge" | "memory" | "workshop" | "hub" | "network" | "sporttracker" | "chronicle" | "gdrive" | "terminal" | "remote-access";

export const NAV: { id: PageId; label: string; icon: IconName; group: string; hint: string }[] = [
  { id: "home", label: "Home", icon: "home", group: "Live", hint: "Dashboard" },
  { id: "daily", label: "Daily", icon: "sun", group: "Live", hint: "Photo, facts and the moon" },
  { id: "start", label: "Aether", icon: "sparkles", group: "Live", hint: "Startpage" },
  { id: "vault", label: "Vault", icon: "vault", group: "Live", hint: "Files" },
  { id: "apps", label: "Apps", icon: "apps", group: "Live", hint: "App Garden" },
  { id: "xander", label: "Xander", icon: "sparkles", group: "Live", hint: "Your assistant" },
  { id: "command", label: "Command", icon: "layers", group: "Live", hint: "Today across every area" },
  { id: "ambient", label: "Ambient Mode", icon: "moon", group: "Live", hint: "A calm full-screen view" },
  { id: "observatory", label: "Observatory", icon: "observatory", group: "System", hint: "Metrics and logs" },
  { id: "storage", label: "Storage", icon: "drive", group: "System", hint: "Devices and mounts" },
  { id: "backups", label: "Backups", icon: "backup", group: "System", hint: "Backups and restore" },
  { id: "automation", label: "Automation", icon: "automation", group: "Personal", hint: "Schedules and rules" },
  { id: "notebook", label: "Notebook", icon: "book", group: "Personal", hint: "Notes and pages" },
  { id: "focus", label: "Focus", icon: "timer", group: "Personal", hint: "Focus sessions and breaks" },
  { id: "utilities", label: "Utilities", icon: "calculator", group: "Personal", hint: "Calculator, timer, QR and more" },
  { id: "nature", label: "Nature Studio", icon: "nature", group: "Personal", hint: "Appearance" },
  { id: "settings", label: "Settings", icon: "settings", group: "Personal", hint: "Preferences and access" },
  { id: "projects", label: "Projects", icon: "project", group: "Work", hint: "Status, progress and milestones" },
  { id: "tasks", label: "Tasks", icon: "checkSquare", group: "Work", hint: "Five areas, one list" },
  { id: "ideas", label: "Idea Vault", icon: "lightbulb", group: "Work", hint: "Ideas worth keeping" },
  { id: "timeline", label: "Timeline", icon: "history", group: "Work", hint: "What happened, in order" },
  { id: "engineering", label: "Engineering Lab", icon: "flask", group: "Work", hint: "Builds and systems" },
  { id: "sports", label: "Sports Centre", icon: "ball", group: "Work", hint: "Basketball and training" },
  { id: "sporttracker", label: "Sports tracker", icon: "route", group: "Work", hint: "Runs, rides, routes and progress" },
  { id: "music", label: "Music Room", icon: "music", group: "Work", hint: "Practice and writing" },
  { id: "knowledge", label: "Knowledge", icon: "book", group: "Personal", hint: "Decision log and what it links to" },
  { id: "memory", label: "Memory Archive", icon: "archive", group: "Personal", hint: "Kept photos and documents" },
  { id: "workshop", label: "Workshop", icon: "flask", group: "Work", hint: "Components, journal and builds" },
  { id: "hub", label: "Personal Hub", icon: "calendar", group: "Work", hint: "School, sport, practice and reading" },
  { id: "network", label: "Network", icon: "wifi", group: "System", hint: "Devices on this network" },
  { id: "chronicle", label: "Chronicle", icon: "archive", group: "Live", hint: "Phone auto-connect status" },
  { id: "gdrive", label: "Google Drive", icon: "cloud", group: "Live", hint: "Upload to CHILLDRIVE" },
  { id: "terminal", label: "Terminal", icon: "terminal", group: "System", hint: "Shell on the Pi and updates" },
  { id: "remote-access", label: "Remote Access", icon: "cloud", group: "System", hint: "Cloudflare tunnel, remote key and pairing" },
];

/* The factory layout for the dock. Settings → Sidebar replaces it with
   whatever the owner picks; this is also what "Restore default" puts back. */
export const DEFAULT_DOCK: PageId[] = [
  "home", "daily", "start", "vault", "apps", "observatory", "storage",
  "backups", "automation", "notebook", "focus", "utilities", "nature", "settings",
];

const TABS: PageId[] = ["home", "command", "projects", "tasks", "xander"];
const ON_TABS = new Set<PageId>(TABS);
const MORE: PageId[] = NAV.filter((item) => !ON_TABS.has(item.id) && item.id !== "settings").map((item) => item.id);
const PAGE_MAP = new Map(NAV.map((item) => [item.id, item]));

function navItem(id: PageId) {
  return PAGE_MAP.get(id)!;
}

type Props = {
  user: User;
  prefs: NaturePreferences;
  version: string;
  siteName: string;
  active: PageId;
  navigate: (page: PageId) => void;
  onNotificationCount: (count: number) => void;
  children: ReactNode;
};

export function Shell({ user, prefs, version, siteName, active, navigate, onNotificationCount, children }: Props) {
  const [mobileNav, setMobileNav] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [captureOpen, setCaptureOpen] = useState(false);
  const content = useRef<HTMLDivElement>(null);
  const [notifyOpen, setNotifyOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const moreMenu = useRef<HTMLDivElement>(null);
  const [unread, setUnread] = useState(0);
  // Five taps on the mark draw a constellation for a few seconds. Nothing
  // loads, nothing is stored, and it never touches navigation.
  const taps = useRef(0);
  const [constellation, setConstellation] = useState(false);
  const constellationTimer = useRef<number | null>(null);
  const { data, reload } = useApi<{ items: Notification[]; unread: number }>("/notifications?limit=40", { poll: 45000 });

  const display = user?.display_name || "Administrator";
  const current = NAV.find((item) => item.id === active) ?? NAV[0];
  // A saved layout decides what the dock shows. Unknown ids are dropped, and
  // a row that lost too many pages falls back to the factory set instead of
  // leaving a rail with nothing to click.
  const dock = useMemo(() => {
    const wanted = (prefs.dock?.length ? prefs.dock : DEFAULT_DOCK).filter((id) =>
      PAGE_MAP.has(id as PageId),
    ) as PageId[];
    return wanted.length >= 3 ? wanted : DEFAULT_DOCK;
  }, [prefs.dock]);

  useEffect(() => {
    document.title = `${current.label} · ${siteName}`;
  }, [current.label, siteName]);

  useEffect(() => {
    if (typeof data?.unread === "number") {
      setUnread(data.unread);
      onNotificationCount(data.unread);
    }
  }, [data?.unread, onNotificationCount]);

  // Bind before the first paint so the shortcuts exist as soon as the shell is
  // visible. Ctrl+K is the palette; Ctrl+Shift+K is Quick Capture.
  useLayoutEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "k") return;
      event.preventDefault();
      if (event.shiftKey) setCaptureOpen(true);
      else setPaletteOpen((open) => !open);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    const close = () => setMobileNav(false);
    window.addEventListener("hashchange", close);
    return () => window.removeEventListener("hashchange", close);
  }, []);

  // "More" closes on a click outside it or on Escape, so it never sits open
  // over the page it navigates to.
  useEffect(() => {
    if (!moreOpen) return;
    const onDown = (event: MouseEvent) => {
      if (!moreMenu.current?.contains(event.target as Node)) setMoreOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMoreOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [moreOpen]);

  useEffect(
    () => () => {
      if (constellationTimer.current) window.clearTimeout(constellationTimer.current);
    },
    [],
  );

  function tapBrand() {
    taps.current += 1;
    if (taps.current < 5) return;
    taps.current = 0;
    setConstellation(true);
    if (constellationTimer.current) window.clearTimeout(constellationTimer.current);
    constellationTimer.current = window.setTimeout(() => setConstellation(false), 7000);
  }

  async function markAllRead() {
    try {
      await api("/notifications/read", { method: "POST", body: { all: true } });
      setUnread(0);
      onNotificationCount(0);
      void reload(true);
    } catch {
      /* the drawer keeps the previous state */
    }
  }

  function go(page: PageId) {
    navigate(page);
    setMobileNav(false);
    setPaletteOpen(false);
    setMoreOpen(false);
  }

  const grouped = useMemo(() => {
    const groups = ["Live", "Work", "System", "Personal"];
    return groups.map((group) => ({ group, items: NAV.filter((item) => item.group === group) }));
  }, []);

  return (
    <div className="app-shell" data-sidebar={prefs.sidebar} data-mobile-nav={mobileNav ? "open" : "closed"}>
      {/* Hash routing owns the URL fragment, so the skip link moves focus
          directly instead of navigating to #main-content. */}
      <a
        className="skip-link"
        href="#main-content"
        onClick={(event) => {
          event.preventDefault();
          content.current?.focus();
        }}
      >
        Skip to content
      </a>

      <aside className="rail" aria-label="Primary">
        <button className="rail-brand" onClick={tapBrand} title={siteName} aria-label={siteName} tabIndex={-1}>
          <BrandMark size={34} />
        </button>
        <span className="rail-rule" aria-hidden="true" />
        {dock.map((id) => {
          const item = navItem(id);
          return (
            <a
              key={id}
              href={`#/${id}`}
              className={`rail-link ${active === id ? "active" : ""}`}
              title={`${item.label} — ${item.hint}`}
              aria-label={item.label}
              aria-current={active === id ? "page" : undefined}
            >
              <Icon name={item.icon} size={19} />
            </a>
          );
        })}
        <span className="rail-rule" aria-hidden="true" />
        <button
          className="rail-link has-caption"
          onClick={() => setPaletteOpen(true)}
          title="Search (Ctrl K)"
          aria-label="Search"
        >
          <Icon name="search" size={17} />
          <span className="rail-caption">Search</span>
        </button>
        <button
          className="rail-link has-caption"
          onClick={() => setNotifyOpen(true)}
          title="Notifications"
          aria-label={`Notifications${unread ? `, ${unread} unread` : ""}`}
        >
          <Icon name="bell" size={17} />
          <span className="rail-caption">Alerts</span>
          {unread > 0 ? <span className="count">{unread > 9 ? "9+" : unread}</span> : null}
        </button>
        <button
          className="rail-link has-caption"
          onClick={() => setCaptureOpen(true)}
          title="Quick Capture (Ctrl Shift K)"
          aria-label="Quick Capture"
        >
          <Icon name="plus" size={17} />
          <span className="rail-caption">Capture</span>
        </button>
        <button className="rail-avatar" onClick={() => go("settings")} title={display} aria-label={`Signed in as ${display}`}>
          {initials(display)}
        </button>
      </aside>

      <div className="workbench">
        <StatusBar navigate={navigate} />
        <main className="main">
          <header className="topbar">
            <button className="icon-btn mobile-only" onClick={() => setMobileNav(true)} aria-label="Open navigation">
              <Icon name="menu" size={18} />
            </button>
            <button
              className="searchbox"
              onClick={() => setPaletteOpen(true)}
              aria-label="Open command palette"
            >
              <Icon name="search" size={16} />
              <span className="grow truncate">Search everything…</span>
              <kbd>Ctrl K</kbd>
            </button>
            <nav className="tabs" aria-label="Sections">
              {TABS.map((id) => {
                const item = navItem(id);
                return (
                  <a
                    key={id}
                    href={`#/${id}`}
                    className={`tab ${active === id ? "active" : ""}`}
                    aria-current={active === id ? "page" : undefined}
                    title={item.hint}
                  >
                    {item.label}
                  </a>
                );
              })}
              <div className="tab-more" ref={moreMenu}>
                <button
                  className={`tab ${moreOpen ? "active" : ""}`}
                  onClick={() => setMoreOpen((open) => !open)}
                  aria-expanded={moreOpen}
                  aria-haspopup="true"
                  aria-label="More sections"
                >
                  {MORE.includes(active) ? current.label : "More"}
                  <Icon name="chevronDown" size={14} />
                </button>
                {moreOpen ? (
                  <div className="tab-menu" role="menu" aria-label="More sections">
                    {MORE.map((id) => {
                      const item = navItem(id);
                      return (
                        <a
                          key={id}
                          href={`#/${id}`}
                          role="menuitem"
                          className={active === id ? "active" : ""}
                          onClick={() => setMoreOpen(false)}
                          aria-current={active === id ? "page" : undefined}
                        >
                          <Icon name={item.icon} size={16} />
                          {item.label}
                        </a>
                      );
                    })}
                  </div>
                ) : null}
              </div>
            </nav>
            {/* Capture lives in the dock, the palette and Ctrl+Shift+K; the
                topbar only keeps it where the dock is hidden. */}
            <button
              className="icon-btn mobile-only"
              onClick={() => setCaptureOpen(true)}
              aria-label="Quick Capture"
              title="Quick Capture (Ctrl Shift K)"
            >
              <Icon name="plus" size={18} />
            </button>
            <button className="icon-btn" onClick={() => setNotifyOpen(true)} aria-label={`Notifications${unread ? `, ${unread} unread` : ""}`}>
              <Icon name="bell" size={18} />
              {unread > 0 ? <span className="count">{unread > 9 ? "9+" : unread}</span> : null}
            </button>
            <button className="account" onClick={() => go("settings")} title="Profile and settings">
              <span className="avatar" aria-hidden="true">{initials(display)}</span>
              <span className="account-text">
                <strong>{display}</strong>
                <span>{user?.display_name ? "Local administrator" : "Add your name"}</span>
              </span>
              <Icon name="chevronDown" size={14} className="chevron" />
            </button>
          </header>

          <div className="page-slot" id="main-content" ref={content} tabIndex={-1}>
            <ErrorBoundary page={active} onHome={() => navigate("home")}>{children}</ErrorBoundary>
          </div>

          <nav className="mobile-bar" aria-label="Mobile navigation">
            {(["home", "command", "projects", "tasks", "settings"] as PageId[]).map((id) => {
              const item = navItem(id);
              return (
                <a key={id} href={`#/${id}`} className={`nav-link ${active === id ? "active" : ""}`}>
                  <Icon name={item.icon} size={19} />
                  <span>{item.label}</span>
                </a>
              );
            })}
            <button className="nav-link" onClick={() => setMobileNav(true)} style={{ background: "none", border: 0 }}>
              <Icon name="menu" size={19} />
              <span>More</span>
            </button>
          </nav>
        </main>
      </div>

      {mobileNav ? (
        <div
          className="scrim"
          onMouseDown={(event) => { if (event.target === event.currentTarget) setMobileNav(false); }}
        >
          <div className="drawer nav-drawer" role="dialog" aria-modal="true" aria-label="Navigation">
            <div className="drawer-head">
              <BrandMark size={30} />
              <div className="grow">
                <h2>{siteName}</h2>
                <p className="tiny faint">Your data. Your Aurora.</p>
              </div>
              <button className="icon-btn" onClick={() => setMobileNav(false)} aria-label="Close navigation">
                <Icon name="x" size={18} />
              </button>
            </div>
            <div className="drawer-body">
              <div className="nav">
                {grouped.map(({ group, items }) => (
                  <div key={group} className="nav-group">
                    <div className="nav-group-label">{group}</div>
                    {items.map((item) => (
                      <a
                        key={item.id}
                        href={`#/${item.id}`}
                        className={`nav-link ${active === item.id ? "active" : ""}`}
                        onClick={() => setMobileNav(false)}
                        aria-current={active === item.id ? "page" : undefined}
                      >
                        <Icon name={item.icon} size={18} />
                        <span className="nav-label">{item.label}</span>
                        {item.id === "settings" && unread > 0 ? <Badge tone="accent">{unread}</Badge> : null}
                      </a>
                    ))}
                  </div>
                ))}
              </div>
              <button
                className="sidebar-search"
                onClick={() => {
                  setMobileNav(false);
                  setPaletteOpen(true);
                }}
              >
                <Icon name="search" size={15} />
                Search everything…
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {paletteOpen ? (
        <CommandPalette
          onClose={() => setPaletteOpen(false)}
          onGo={go}
          onHref={(href) => {
            setPaletteOpen(false);
            window.location.hash = href;
          }}
          onCapture={() => {
            setPaletteOpen(false);
            setCaptureOpen(true);
          }}
        />
      ) : null}

      {captureOpen ? (
        <Modal
          title="Quick Capture"
          subtitle="One box, five destinations. Written to this device immediately."
          icon="plus"
          onClose={() => setCaptureOpen(false)}
        >
          <CaptureBox compact onSaved={() => setCaptureOpen(false)} />
        </Modal>
      ) : null}

      {notifyOpen ? (
        <div className="scrim" onMouseDown={(event) => { if (event.target === event.currentTarget) setNotifyOpen(false); }}>
          <div className="drawer" role="dialog" aria-modal="true" aria-label="Notifications">
            <div className="drawer-head">
              <Icon name="bell" size={18} />
              <div className="grow">
                <h2>Notifications</h2>
                <p className="tiny faint">{unread ? `${unread} unread` : "Everything is clear"}</p>
              </div>
              <button className="btn btn-sm" onClick={() => void markAllRead()} disabled={!unread}>Mark all read</button>
              <button className="icon-btn" onClick={() => setNotifyOpen(false)} aria-label="Close notifications">
                <Icon name="x" size={18} />
              </button>
            </div>
            <div className="drawer-body">
              {!data?.items?.length ? (
                <div className="empty">
                  <div className="icon"><Icon name="check" size={20} /></div>
                  <strong>No notifications</strong>
                  <p>Drive events, backup results, reminders and service issues will appear here.</p>
                </div>
              ) : (
                data.items.map((item) => (
                  <div key={item.id} className="list-item" style={{ alignItems: "flex-start" }}>
                    <span
                      className="ico"
                      style={{
                        color:
                          item.level === "error"
                            ? "var(--danger)"
                            : item.level === "warning"
                              ? "var(--warn)"
                              : item.level === "success"
                                ? "var(--ok)"
                                : "var(--info)",
                      }}
                    >
                      <Icon
                        name={item.level === "success" ? "check" : item.level === "warning" || item.level === "error" ? "alert" : "info"}
                        size={15}
                      />
                    </span>
                    <div className="meta grow">
                      <strong style={{ fontWeight: 560, whiteSpace: "normal" }}>{item.title}</strong>
                      {item.body ? <span style={{ whiteSpace: "normal", marginTop: 2 }}>{item.body}</span> : null}
                      <span className="tiny faint" style={{ marginTop: 4 }}>
                        {item.source} · {relative(item.ts)}
                        {!item.read_at ? " · unread" : ""}
                      </span>
                    </div>
                  </div>
                ))
              )}
              <p className="tiny faint" style={{ marginTop: 10 }}>
                Aurora keeps a local history of these events. Nothing is sent to a remote service.
              </p>
            </div>
          </div>
        </div>
      ) : null}

      {constellation ? (
        <div className="constellation" aria-hidden="true">
          <svg viewBox="0 0 400 200" preserveAspectRatio="none">
            <polyline
              className="constellation-line"
              points="30,150 90,110 150,130 200,70 250,100 310,55 360,90 330,150 270,170"
            />
            {[
              [30, 150], [90, 110], [150, 130], [200, 70], [250, 100],
              [310, 55], [360, 90], [330, 150], [270, 170],
            ].map(([x, y], index) => (
              <circle
                key={`${x}-${y}`}
                className="constellation-star"
                cx={x}
                cy={y}
                r={index % 3 === 0 ? 2.4 : 1.5}
                style={{ animationDelay: `${index * 90}ms` }}
              />
            ))}
          </svg>
        </div>
      ) : null}

      <span hidden data-version={version} />
    </div>
  );
}

type PaletteEntry = {
  key: string;
  label: string;
  hint: string;
  icon?: IconName;
  group: string;
  run: () => void;
};

function CommandPalette({
  onClose,
  onGo,
  onHref,
  onCapture,
}: {
  onClose: () => void;
  onGo: (id: PageId) => void;
  onHref: (href: string) => void;
  onCapture: () => void;
}) {
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [searching, setSearching] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const text = query.trim();

  // Universal search is the server's job: it owns the project, task, idea,
  // timeline, reminder and Notebook text. The palette only asks for a page.
  useEffect(() => {
    if (text.length < 2) {
      setHits([]);
      setSearching(false);
      return;
    }
    let cancelled = false;
    setSearching(true);
    const timer = window.setTimeout(async () => {
      try {
        const found = await api<{ hits: SearchHit[] }>(`/command/search?q=${encodeURIComponent(text)}`);
        if (!cancelled) setHits(found.hits);
      } catch {
        if (!cancelled) setHits([]);
      } finally {
        if (!cancelled) setSearching(false);
      }
    }, 200);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [text]);

  const results = useMemo<PaletteEntry[]>(() => {
    const lower = text.toLowerCase();
    const matches = (haystack: string) => !lower || haystack.toLowerCase().includes(lower);
    const rows: PaletteEntry[] = [];

    const actions = [
      { key: "action-capture", label: "Quick Capture", hint: "Task, note, idea, reminder or timeline entry", icon: "plus" as IconName, run: onCapture },
      { key: "action-ambient", label: "Ambient Mode", hint: "A calm full-screen clock and readings", icon: "moon" as IconName, run: () => onGo("ambient") },
      { key: "action-diagnose", label: "Diagnose with Xander", hint: "Plain-language health check", icon: "sparkles" as IconName, run: () => onGo("xander") },
    ];
    actions
      .filter((action) => matches(`${action.label} ${action.hint}`))
      .forEach((action) => rows.push({ ...action, group: "Actions" }));

    NAV.filter((item) => matches(`${item.label} ${item.hint} ${item.group}`)).forEach((item) => {
      rows.push({
        key: item.id,
        label: item.label,
        hint: `${item.group} · ${item.hint}`,
        icon: item.icon,
        group: "Pages",
        run: () => onGo(item.id),
      });
    });

    hits.forEach((hit) => {
      rows.push({
        key: `${hit.kind}-${hit.id}`,
        label: hit.title || "Untitled",
        hint: hit.snippet ? `${hit.detail} — ${hit.snippet}` : hit.detail,
        icon: kindIcon(hit.kind),
        group: "Found",
        run: () => onHref(hit.href),
      });
    });
    return rows;
  }, [text, hits, onGo, onHref, onCapture]);

  useEffect(() => {
    input.current?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => setIndex(0), [query]);

  function onKeyDown(event: React.KeyboardEvent) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setIndex((value) => Math.min(results.length - 1, value + 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setIndex((value) => Math.max(0, value - 1));
    } else if (event.key === "Enter" && results[index]) {
      results[index].run();
    }
  }

  let lastGroup = "";

  return (
    <div className="scrim" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div className="modal palette" role="dialog" aria-modal="true" aria-label="Command palette">
        <input
          ref={input}
          type="text"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={onKeyDown}
          placeholder="Jump to a page or search notes"
          aria-label="Jump to a page or search notes"
        />
        <div className="palette-results">
          {results.length === 0 ? (
            <p className="muted small" style={{ padding: 16 }}>
              {searching ? "Searching…" : `Nothing matches “${query}”.`}
            </p>
          ) : null}
          {results.map((item, position) => {
            const header = item.group !== lastGroup ? item.group : "";
            lastGroup = item.group;
            return (
              <div key={item.key}>
                {header ? <div className="palette-group">{header}</div> : null}
                <button
                  className={`palette-item ${position === index ? "active" : ""}`}
                  onMouseEnter={() => setIndex(position)}
                  onClick={() => item.run()}
                >
                  <Icon name={item.icon ?? "book"} size={17} />
                  <span>{item.label}</span>
                  <small>{item.hint}</small>
                </button>
              </div>
            );
          })}
        </div>
        <p className="palette-foot tiny faint">
          Enter to open · Esc to close · Ctrl + Shift + K captures from anywhere
        </p>
      </div>
    </div>
  );
}
