# Architecture

Aurora separates the static browser application, the local API, the service
layer and privileged OS operations. The browser never talks to the
kernel, never sees root credentials and never sends a shell command.

```
┌────────────────────────────  LAN browser  ─────────────────────────────┐
│  React + TypeScript static bundle (no secrets, no shell access)         │
│  hash routing · command palette · glass UI · accessible, responsive     │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │ HTTPS or HTTP (LAN), no login
┌───────────────────────────────▼─────────────────────────────────────────┐
│  FastAPI  (unprivileged service user "aurora")                          │
│  /api/v1 routes · Pydantic validation · origin checks                   │
│  one local administrator · scoped paths · server-side policy            │
│  audit log · notifications · OpenAPI docs at /api/v1/docs               │
└───────┬───────────────────┬───────────────────┬─────────────────────────┘
        │                   │                   │
┌───────▼────────┐  ┌───────▼────────┐  ┌───────▼─────────────────────────┐
│ SQLite         │  │ Service layer  │  │ Persistent job runner           │
│ settings       │  │ storage        │  │ SQLite-backed IDs, progress,    │
│ volumes/jobs   │  │ files          │  │ cancellation, restart recovery  │
│ jobs/audit     │  │ backups        │  └───────┬─────────────────────────┘
│ notifications  │  │ metrics        │          │
│ volumes/backups│  │ apps           │          │
└────────────────┘  │ observability  │          │
                    │ automation     │          │
                    └───────┬────────┘          │
                            │ structured JSON over /run/aurora/helper.sock
                    ┌───────▼─────────────────────────────────────────────┐
                    │ aurora-helper (root, narrowly scoped)               │
                    │ peer uid check · operation allowlist                │
                    │ device identity revalidation · no shell             │
                    │ mount/unmount/eject · service actions · packages    │
                    └───────┬─────────────────────────────────────────────┘
                            │ kernel / systemd / dpkg
                    ┌───────▼─────────────────────────────────────────────┐
                    │ Armbian/Debian on the Orange Pi (unchanged base OS) │
                    └─────────────────────────────────────────────────────┘
```

## Processes

| Process | User | Responsibility |
| --- | --- | --- |
| `aurora-api.service` | `aurora` | HTTP API, static frontend, SQLite, metrics sampler, job worker, automation scheduler |
| `aurora-helper.service` | `root` (group `aurora`) | Fixed set of structured OS operations; validates caller uid and operation allowlist |
| Browser | your device | UI only. No credentials are held because there is no login |

The API does not need root. It reaches the kernel only through the helper.
If the helper is absent, Aurora still starts, discovers devices read-only and
serves the dashboard/Vault; mount actions report why they are unavailable.

## Backend modules

| Module | Purpose |
| --- | --- |
| `aurora_api/app.py` | App factory, origin middleware, lifespan, SPA serving |
| `aurora_api/config.py` | Environment-driven settings and directory creation |
| `aurora_api/db.py` | SQLite connections, forward-only migrations, audit/notifications |
| `aurora_api/deps.py` | Local identity, write guard, client address |
| `aurora_api/routes/status.py` | App status for the interface |
| `aurora_api/routes/*` | Versioned API surface (`/api/v1`) |
| `aurora_services/storage.py` | Linux `lsblk` discovery, Windows dev inventory, approval policy, mount orchestration |
| `aurora_services/paths.py` | Path canonicalisation, root scoping, traversal/symlink defence |
| `aurora_services/files.py` | Streamed uploads, listings, previews, trash, transfer jobs, name/content search, duplicate scan, space audit |
| `aurora_services/backups.py` | tar.gz archives, manifest, SHA-256, verify, rehearsal, contents, retention, preview/restore |
| `aurora_services/growth.py` | Daily fullness per location, slope and projected full date |
| `aurora_services/jobs.py` | SQLite-persisted worker threads, progress, cancel, recovery |
| `aurora_services/metrics.py` | psutil sampler, bounded history, low-space/high-memory alerts |
| `aurora_services/observability.py` | Processes, services, logs, redaction |
| `aurora_services/apps.py` | Curated catalogue, compatibility checks, allowlisted actions |
| `aurora_services/automation.py` | Rule validation, scheduler, local notifications/webhooks |
| `aurora_services/wallpapers.py` | Validated image uploads and cached thumbnails |
| `aurora_services/notebook.py` | Markdown pages, page tree, tags, search, trash, export/import to the library |
| `aurora_services/focus.py` | Focus sessions, local-day grouping, streak and totals |
| `aurora_services/push.py` | Opt-in phone notification worker for an ntfy topic |
| `aurora_services/selfcheck.py` | Read-only health verdicts for the Settings page |
| `aurora_services/helper_client.py` | Unix-socket JSON client for the helper |

## Startpage flow (Aether)

Aether is the owner's startpage, shipped as a prebuilt web application in
`frontend/public/aether/` and served at `/aether/`.

1. It is a second document, not Aurora markup, so it is framed by the Aether
   page in the shell instead of being reimplemented in React. Aurora mounts the
   folder as static files and leaves the build untouched.
2. It carries its own Content-Security-Policy instead of Aurora's, because it
   legitimately loads web fonts, https images and the Open-Meteo weather APIs
   and can be pointed at an AI key the owner enters. The policy is built from
   the file that will be served at startup, which is how the hash of its one
   inline script stays correct across a new build; scripts otherwise stay at
   `'self'` with no `unsafe-eval`.
3. `frame-ancestors 'self'` and `X-Frame-Options: SAMEORIGIN` let Aurora frame
   it and nothing else; Aurora's own documents keep `frame-ancestors 'none'`
   and `DENY`. Its documents are `no-store`, because a cached response keeps
   the headers it was stored with, and the policy must be able to change.
4. Aether expects a small JSON API at the base its build computes and will not
   find one here, so those paths answer with an empty JSON document. Aether
   then stays on the state it keeps in the browser, and its finance mini-apps
   show an empty state rather than parsing Aurora's HTML as data.
5. Running it inside the dashboard needs no backend work beyond that: the
   startpage detects its own browser-extension context and hides the pieces
   that only an extension can provide (reading another tab's media).
6. One widget cannot work here at all, so the host removes it rather than
   leaving a dead control: the now-playing music card is fed by a content
   script in the startpage's browser extension, and inside Aurora there is no
   other tab for it to read. The Aether page writes a small style into the
   framed document before that document's bundle boots — the frame's load
   event is too late for that — hiding the music widget and the rail button
   that toggles it, and leaving every other widget, and the startpage's own
   settings, untouched. It is the frame that is adjusted, not the build.
7. The stage around the frame can take the whole display: the page's
   full-screen control calls `requestFullscreen` on the stage, so only the
   startpage goes full screen and Aurora's shell does not. The page head is
   outside that element, so the stage carries an exit control of its own next
   to the browser's Esc, and the control's label follows
   `fullscreenchange` rather than assuming the request succeeded.

## Alerts, push and the self-check

1. Alerts are rows in `notifications`. Every producer — the metrics sampler,
   backup jobs, restores, automation failures, the welcome message — writes one
   and nothing else knows whether a phone is listening.
2. `push.py` follows that table by row id. It remembers the last delivered id in
   the `notifications.push_cursor` setting so a restart re-sends nothing, and it
   moves the cursor even while push is off, so switching it on delivers what
   happens next rather than the whole history. A refused endpoint leaves the
   cursor where it was, which keeps the alert for the next attempt instead of
   losing it, and the worker backs off to five minutes so a sleeping phone does
   not become a request every five seconds.
3. Delivery is one HTTP POST to the topic URL with a plain-text body, an ASCII
   `Title` header where the title allows one (a non-ASCII title simply travels in
   the body), and `Priority`/`Tags` headers. The URL is http(s) only; it is a
   setting, never a shell command, and it is not written to the log.
4. `selfcheck.py` answers "is this server healthy?" without changing anything:
   it writes a probe file to each directory it cares about, reads the applied
   migrations against the files on disk, reports the free space it can measure,
   and looks at the workers already running (metrics, automation, push). It
   reports `unavailable` where a check cannot be answered on the host — the
   privileged helper on a non-Linux machine — rather than inventing a pass.
5. The recursive search and the space audit live in `files.py` with explicit
   caps (40,000 entries visited, 500 results, 100 biggest files). When a cap is
   reached the answer says `truncated`, because a partial result that pretends to
   be complete is worse than a slow one.

## Data model (SQLite)

Forward-only migrations in `migrations/` are applied in a transaction at startup.

- `settings` — JSON values, non-secret only.
- The original `users`, `sessions` and `login_attempts` tables remain in the
  schema for compatibility with existing databases; nothing reads or writes
  them in this build.
- `volumes` — approval policy keyed by stable identity (UUID/PARTUUID/serial),
  plus label, role, auto-mount and read-only policy. Never a `/dev/sdX` identity.
- `jobs` — persistent kind/title/state/progress/payload/result/error.
- `backups` — archive path, roots, checksum, size, state, verified timestamp.
- `audit_log` — actor, action, target, outcome, detail, IP, timestamp.
- `notifications` — local alert history with dedupe keys.
- `metrics_samples` — 24-hour bounded history at the configured interval.
- `storage_snapshots` — one row per location per day (total/used/free), kept for
  180 days: the only way "93% full" becomes "full in eleven days".
- `automation_rules` — validated kind, interval, config, last run/outcome.
- `notebook_pages` — markdown body, title, parent, position, revision counter,
  soft-delete timestamp, and the library file a page was exported to.
- `notebook_tags` — one row per page tag; cascade-deleted with the page.
- `notebook_revisions` — the markdown a page held before a save changed it,
  bounded to the newest 25 per page; cascade-deleted with the page.
- `focus_sessions` — one row per finished focus session or break: kind, planned
  minutes, actual minutes, start/end timestamps, whether it completed, and an
  optional task label. UTC on disk, grouped into local days when read.

## Notebook flow

1. A page is markdown text plus a title, an optional parent and a position, so
   the page tree is derived rather than stored twice.
2. Writes carry the revision the editor loaded. A mismatch is a `409` instead
   of a silent overwrite, which is what keeps two open tabs from eating each
   other's text.
3. Tags are normalised (lower-case, de-duplicated) into their own table so the
   tag list and filtering are a query, not a scan of every page body.
4. Search is `LIKE` over title, body and tag. It is not FTS5: full-text search
   is not compiled into every SQLite build, and quietly degrading would be worse
   than a slower honest search on a home server's worth of notes.
5. Trash is a timestamp on the page and its subtree; restore clears the subtree
   and lifts the page to the top level when its parent is still trashed; purge
   deletes the subtree for real, which is why `parent_id` cascades.
6. Export writes the page as markdown with a small front-matter header into
   `Notes/` in the library and records the path on the page; import reads one
   library folder and skips files whose recorded path is already known. Nothing
   outside the library is read or written by either direction.
7. `[[Page title]]` references are resolved when a page is read, not stored:
   there is no link table to drift out of step, and a renamed page keeps its
   references pointing at whatever now carries that title. Resolution skips
   fenced and inline code, so a reference inside a code sample is not a link.
8. History is a snapshot written *before* a save that changes the text, trimmed
   to the newest 25 versions per page. Restoring is an ordinary save, so the
   version being replaced becomes history too and a restore is itself undoable.
9. The browser renders markdown with `marked` and sanitises it with DOMPurify.
   To-do boxes and heading anchors are added by the browser *after* sanitising,
   so page text can never introduce a control; a ticked box edits the markdown
   line it came from, which the marker carries as a line number.
   Remote images are dropped rather than fetched, because Aurora makes no
   outbound requests.

## Storage flow

1. Discovery reads the OS (`lsblk -J` on Linux) and the kernel mount table.
   Only mass-storage devices are kept: real hardware (internal disks, USB
   drives, SD/eMMC cards). Loop, RAM/zram, device-mapper, software RAID,
   network and optical devices are dropped, children included, and reported as
   ignored. On Windows development hosts discovery reads
   `psutil.disk_partitions` for real mounted volumes; mount actions stay
   disabled and say why.
2. The list is then narrowed to plug-in storage, and that rule is fixed, not a
   setting: removable and hotplug devices, USB and SD/eMMC hardware, anything
   mounted under `/media`, `/run/media` or `/mnt`, and the disks those
   partitions belong to. An internal disk is left out and reported under
   `discovery.filtered` — a fixed disk is not something you plug in, and no
   configuration widens the list.
3. A stable identity is derived (filesystem UUID, partition UUID, disk serial).
   Device paths are current locations, never permanent identities.
4. Approval policy is merged from SQLite. Unknown drives are `detected` and
   cannot be mounted.
5. Mount validates: not system, supported filesystem, explicit approval,
   stable identity, target inside Aurora's mount root, target empty, helper
   available. The helper re-reads the device immediately before mounting and
   picks a filesystem driver the kernel actually has (NTFS resolves to
   `ntfs3`, `ntfs-3g` or the in-kernel driver).
6. A volume a desktop already mounted under a media root is listed
   `mounted-external` and can be taken over: the helper releases that mount
   first (a busy volume is refused, never forced) and the volume is then
   mounted under Aurora's own root. Aurora never mounts into the media roots.
7. Resulting state is read back from the kernel. A success message is only
   shown when the mount is actually present.
8. Unmount is graceful. A busy volume stays mounted and the API explains why.

Fullness is recorded separately from mounts: `growth.py` writes one row per
location per day, and the API fits a line through those rows. It is deliberately
tiny — four integers a day, 180 days — because the question it answers ("when
will this be full?") needs history, and a small board cannot afford much of it.
9. Devices approved with auto-mount are mounted at startup and when they
   reappear, but only while `storage.auto_mount_approved` is switched on.
10. Destructive operations (format/repartition/erase/repair) do not exist.

## Jobs and recovery

Jobs are rows, not in-memory promises. A worker thread registers per kind:
`files.transfer`, `backup.create`, `backup.restore`. Progress is written
periodically; results and errors persist. On startup, jobs left `running` by a
crash are reconciled to a failed state with an explanation rather than silently
resumed. Cancellation is cooperative and refuses stages that cannot be safely
interrupted.

## Frontend

The static bundle is served by FastAPI (`frontend/dist`) with a strict CSP.
Routing is hash-based, so a refresh always lands on a page the API can serve.
Appearance preferences (theme, accent, glass, font scale, wallpaper, motion)
are applied as CSS custom properties; reduced-motion overrides them. The theme
catalogue itself lives in `frontend/src/lib/themes.ts`: each theme owns its
surfaces, ink, borders, hero scrim, photography and type pairing, and
`applyTheme` writes that token set onto `<html>`. A theme therefore reaches
every component without per-theme stylesheet rules. Accents are a separate
layer so any accent can sit on any theme.

Fetching uses one typed client with:
- relative `/api/v1` URLs and `credentials: same-origin`;
- no token handling, because the API has no login;
- typed errors surfaced as toasts or inline callouts;
- polling that never aborts a slow first request.

## Deployment

Two systemd units, an installer, a TLS reverse-proxy template and a read-only
diagnostics script live in `deploy/` and `scripts/`. The API unit is sandboxed
with `ProtectSystem=strict`, `NoNewPrivileges` and a single writable data path.
The helper unit is root but capability-bounded and only reachable over a unix
socket owned by group `aurora`.
