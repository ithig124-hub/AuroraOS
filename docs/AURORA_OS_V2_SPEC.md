# AURORA OS — V2 MASTER SPECIFICATION

**Expanded Edition · supersedes the original Implementation Specification & Coding-Agent Brief**

Your home. Your data. Your OS.

| Field | Value |
| --- | --- |
| Document | Aurora OS V2 — Expanded Edition |
| Status | Master blueprint. Normative for new work; the original brief stays normative for anything it already settled. |
| Application version it describes | Aurora 0.1.0 (repository state at issue) |
| Target hardware | Orange Pi Zero 3, 2 GB RAM, Armbian/Debian base |
| Base OS changes | None. Aurora runs alongside the installed system. |
| Written for | A coding agent (or a human) continuing the build without re-litigating settled decisions |

## 1. How to read this document

This document does three things and nothing else.

1. It preserves every decision the original specification locked, unchanged. Section 3 restates them so no one has to reopen the old file to know what is settled.
2. It records what already exists in the repository, so no phase can silently rebuild a finished feature or claim a planned one is done. Section 4 is the inventory and every later section refers back to it.
3. It describes the expanded module set — fifteen modules, the three-layer runtime, module-scoped Xander access, data ownership, API namespaces, and a ten-phase order with exit conditions.

**Vocabulary used throughout.** *Built* means the code exists, is exercised by the test suite, and the UI reaches it. *Partial* means something real exists but the module's advertised surface is incomplete. *Planned* means nothing is implemented; the tables and routes named for it are a design contract, not code. A plan is never described as working.

**Rule of precedence.** Where this document and the original brief disagree, the original wins on safety, storage, security and update policy. This document may add modules and sequencing; it may not weaken a safety rule.

## 2. Product statement

Aurora is a browser-controlled personal home-server environment. It is administered from a laptop, tablet or phone over the local network; the board needs no monitor. It combines real storage management, live system metrics, file operations, backups, application management, personal knowledge, projects, focus and an assistant called Xander behind a single, calm interface.

The V2 expansion turns Aurora from a system dashboard with personal pages into a complete personal computing environment: the same shell, the same storage rules, the same visual identity, with more places to put work, memory and curiosity.

What Aurora is not: it is not a second operating system, not a replacement for Armbian, not a container platform, and not a cloud product. Everything it knows lives on the board, in SQLite and on the owner's drives.

## 3. Decisions that remain locked

Carried forward verbatim in intent from the original specification. Changing any line here requires an explicit decision entry in `docs/DECISIONS.md`, not a code change.

| Area | Locked decision |
| --- | --- |
| Hardware / base | Orange Pi Zero 3, 2 GB RAM. Armbian/Debian-based installation, developed alongside it, never overwritten. |
| Frontend | Lightweight static web application in TypeScript. No secrets in the bundle, no shell access from the browser. |
| Backend / data | Python API, FastAPI, Pydantic validation. SQLite for metadata, settings, jobs and audit. |
| Storage policy | Dynamic discovery and hotplug. Manual mounting by default. Auto-mount only for explicitly approved devices. |
| Unknown devices | Left unmounted unless a safe read-only policy is guaranteed. Never a silent fallback to writable mounting. |
| Destructive actions | Never automatic. Never in setup, hotplug, update or recovery. Formatting and repartitioning remain outside the product. |
| Privileged actions | Narrowly scoped helper, fixed operation allowlist, structured requests, no arbitrary shell. |
| Applications | Native packages and services first. Containers optional and off until benchmarked on the board. |
| Network / safety | LAN-first. Server-side authorisation for every privileged action. No public exposure by default. |
| Updates | Reviewed and confirmed. Configuration export before risky change. Rollback advertised only if tested. |
| Visual identity | Forest / cosmic / glass. Deep emerald, moss, midnight blue, mist grey, teal, restrained violet, warm stone. |
| Honesty rule | Real values, real device state, or an explicit *unavailable*. No fake production data anywhere. |
| Confirmation rule | Every consequential action is behind an explicit confirmation, and the confirmation names what will change. |

## 4. What exists today (Aurora 0.1.0)

This inventory is measured from the repository, not from ambition.

| Dimension | Current state |
| --- | --- |
| API modules | 21 route modules under `/api/v1`: `status`, `system`, `storage`, `files`, `backups`, `jobs`, `apps`, `automation`, `notifications`, `settings`, `nature`, `weather`, `notebook`, `focus`, `projects`, `tasks`, `ideas`, `timeline`, `reminders`, `command`, `xander` |
| Endpoints | 147 registered handlers |
| Database | 28 tables, including `settings`, `audit_log`, `volumes`, `jobs`, `metrics_samples`, `notifications`, `backups`, `automation_rules`, `notebook_pages`, `notebook_tags`, `notebook_revisions`, `focus_sessions`, `projects`, `project_milestones`, `project_updates`, `tasks`, `ideas`, `timeline_events`, `reminders`, `xander_messages`, `xander_actions`, `storage_snapshots`, `login_attempts`, `sessions`, `users` |
| Frontend | 22 page modules routing to 25 destinations, a fixed shell (topbar, dock, command palette, mobile drawer), 21 themes, 12 accents |
| Services | `storage`, `paths`, `files`, `backups`, `growth`, `jobs`, `metrics`, `observability`, `apps`, `automation`, `wallpapers`, `notebook`, `focus`, `push`, `selfcheck`, `platform_info`, `helper_client` |
| Privileged helper | Unix socket, peer-uid check, operation allowlist, identity revalidation |
| Tests | 18 pytest modules (backend, security, helper socket, browser smoke with axe-core and keyboard traversal) |
| Docs | `architecture`, `api` (423 lines), `security`, `install`, `recovery`, `tests`, `benchmarks`, `DECISIONS` (271 lines) |

Two facts about the access model matter for every module added later. Aurora currently runs with **no login**: one local administrator, LAN-reachable, protected by a cross-origin write check, scoped file paths, the helper allowlist and the audit log. And **Playwright browser tests assert the dock's link contract**, so the dock's order and contents are a tested interface, not a styling detail.

## 5. The module ecosystem

Fifteen modules. Each entry states its purpose, what already exists, and what remains. Module IDs are stable and are used by the API namespace, the dock layout, and Xander's capability scopes.

### 5.1 Aurora Core — `core` — *Built*

Dashboard, system controls, notifications, global search, the shell itself.

- Exists: Home with live CPU, memory, temperature, network, uptime, storage and audit activity; Command Deck summary; global search over the owner's records; notifications with read state; settings.
- Remains: a single global search that also spans files, notes and archives (today search is per-domain), and a keyboard-first quick-action surface that mutates as well as navigates.
- Dependencies: `system`, `notifications`, `status`.
- Runtime class: **Layer 1** — always loaded.

### 5.2 Xander — `xander` — *Partial*

The assistant: chat, memory, voice, planner, finder, diagnostics, briefing.

- Exists: chat with persisted messages, typed actions with an audit trail (`xander_actions`), diagnostics answers drawn from real system state.
- Remains: memory that outlives a conversation and is inspectable, planner that writes to Tasks and Projects through the same validated endpoints the UI uses, finder over Vault and Notebook with permission checks, voice as an optional and explicitly enabled surface, and a daily briefing composed from real records.
- Dependencies: every module it is granted a scope for (section 7).
- Runtime class: **Layer 3** — optional, degrades to local answers when no model is reachable.

### 5.3 Knowledge Garden — `knowledge` — *Partial*

Connected notes, knowledge graph, personal wiki, decision log.

- Exists: Notebook with nested markdown pages, tags, pinning, full-text search, `[[page links]]` with a backlinks panel, nine templates, a dated journal, tickable to-dos, revision history with restore, trash and restore, and markdown export/import. Idea Vault and Timeline provide the seed of a decision record.
- Remains: a graph view over existing links (no new data required — links are already resolveable from page bodies), a wiki entry point that reads as prose rather than pages, and a first-class decision log with date, context, options considered, choice and outcome, linked to the projects and ideas it touches.
- Proposed tables: `knowledge_edges` (from page, to page, label, created), `knowledge_decisions` (id, title, decided_at, context, options, choice, outcome, project_id, idea_id).
- Dependencies: `notebook`, `ideas`, `timeline`, `projects`.
- Runtime class: **Layer 2** — route-level code split, loaded on visit.

### 5.4 Workshop — `workshop` — *Partial*

Engineering projects, component library, blueprint vault, lab journal, build history.

- Exists: Projects with status, progress, milestones and updates; the Engineering Lab room, which is a lens over that area's projects, open tasks, ideas and recent history rather than a separate database.
- Remains: component library (part number, quantity, location, supplier, notes), blueprint vault (stored files with their own metadata, using the existing Vault storage rules — nothing is copied into SQLite), lab journal (dated entries attached to a project or standalone), and build history (what was built, from which blueprint and which components, when, and what changed).
- Proposed tables: `workshop_components`, `workshop_blueprints` (file reference + metadata, never file bytes), `workshop_journal`, `workshop_builds`, `workshop_build_parts`.
- Dependencies: `projects`, `files`, `tasks`.
- Runtime class: **Layer 2**.

### 5.5 Personal Hub — `hub` — *Partial*

School planner, sports tracker, music practice, reading room, achievements.

- Exists: Sports Centre and Music Room exist as rooms — the same lens pattern as Engineering Lab: that area's projects, tasks, ideas and history, with real task toggling. Tasks already belong to five areas. A month calendar with local events lives in Utilities.
- Remains: a school planner with assessments, due dates and study blocks; a sports tracker that records sessions (date, activity, duration, notes) instead of relying on a generic task; a music practice log (piece, minutes, tempo, notes) with a streak; a reading room (title, author, status, progress, quotes); achievements derived from real recorded activity, never awarded for nothing.
- Proposed tables: `hub_school_items`, `hub_sport_sessions`, `hub_music_practice`, `hub_reading`, `hub_achievements`.
- Dependencies: `tasks`, `projects`, `focus`.
- Runtime class: **Layer 2**.

### 5.6 Observatory — `observatory` — *Built*

Astronomy, space discoveries, universe explorer, science facts — *and* the system observatory.

- Exists: The Observatory page is the system observatory: bounded metric history, per-core CPU, processes, service state and restart for curated units, network, searchable redacted logs. Aurora Daily already selects astronomy, science, nature and engineering facts from bundled content by date, and shows the moon phase, with no internet required.
- Remains: a universe explorer that is honest about being curated local content plus optional live data, and a clear separation in navigation between *my system* and *the sky* so the two are never confused.
- Dependencies: `system`, `status`, bundled content.
- Runtime class: **Layer 2** (system metrics sampling stays in Layer 1).

### 5.7 Storage & Vault — `storage` — *Built*

Drive management, file browser, sharing, downloads, media library.

- Exists: plug-in-only discovery (USB, SD/eMMC, removable, hotplug and anything already mounted under `/media`; internal disks are never listed), stable UUID identities, explicit approval, one folder per drive under `/mnt/aurora/drives`, manual mount/unmount/eject, take-over of a desktop mount, honest unsupported states, a report of what discovery ignored, an on-demand space audit, a duplicate finder, and a daily growth history that projects the date a disk runs out. Vault: scoped listing, uploads, downloads, folders, rename, copy/move as jobs, recursive name search, search inside text files, favourites, safe previews, per-volume trash.
- Remains: file sharing links that are explicit, expiring and revocable, and a media library view over previewable types.
- Dependencies: helper, `jobs`.
- Runtime class: **Layer 1** for discovery and mounts; **Layer 2** for the file UI.

### 5.8 App Garden — `apps` — *Built*

Application management, service monitoring, integrations.

- Exists: 39 curated Debian packages and services across 17 categories, compatibility and resource checks, real systemd state, journal logs, allowlisted actions, category filters with counts, installed-only filter, sorting, and an Open action for services that serve their own page.
- Remains: an integration registry where Samba, SSH, media and smart-home each have an enable path, a permission list and a documented disable path.
- Dependencies: helper, `apps` service.
- Runtime class: **Layer 2**.

### 5.9 Command Deck — `command` — *Built*

Full-screen command centre, system overview, quick actions.

- Exists: a cross-area summary — today's projects, open tasks, ideas, timeline — with capture, plus per-area rooms.
- Remains: cross-module quick actions once the newer modules have write endpoints to call.
- Dependencies: `projects`, `tasks`, `ideas`, `timeline`, `command`.
- Runtime class: **Layer 1** (summary only; heavy panels load on demand).

### 5.10 Nature Studio — `nature` — *Built*

Themes, wallpapers, adaptive backgrounds, Living World.

- Exists: 21 full themes (palette, photography, typography, surfaces), 12 accents, glass and radius tuning, uploaded wallpapers with cached thumbnails, idle screensaver, dock layout customisation with server-side validation.
- Remains: Living World — an optional ambient layer whose state is *derived from real data* (time of day, season, weather when configured, system load) rather than a decorative animation pretending to be data.
- Dependencies: `nature`.
- Runtime class: **Layer 1** (preferences are needed by first paint).

### 5.11 Productivity — `focus` — *Built*

Focus Mode, routines, calendar, reminders, daily goals.

- Exists: focus timer with short and long breaks, saveable presets, daily goal, sessions recorded as planned versus actual, local-day grouping, streak, seven-day chart, clearable history, synthesised ambience that plays only while the timer runs; reminders; automation rules.
- Remains: routines as repeatable sequences of steps, and a calendar that unifies focus sessions, reminders and hub items instead of showing events alone.
- Dependencies: `focus`, `reminders`, `automation`.
- Runtime class: **Layer 2** (timer state survives navigation; the page is lazy).

### 5.12 Network Centre — `network` — *Planned (partial surface)*

Network map, connected devices, connection diagnostics.

- Exists: network addresses and a local round-trip check (Utilities), network throughput in Observatory, network settings in Settings.
- Remains: a device list with last-seen times and honest *unknown* labels where the OS exposes nothing, a topology view built only from data that can actually be read, and connection diagnostics that report failures with the real error instead of a generic message.
- Proposed tables: `network_devices` (identity, first_seen, last_seen, label, source), `network_probes` (target, checked_at, latency, result).
- Dependencies: `system`, helper (read-only probes).
- Runtime class: **Layer 2**.

### 5.13 Backup Centre — `backup` — *Built*

Scheduled backups, recovery, archive management.

- Exists: persistent archives, SHA-256 integrity checks, on-demand or scheduled verification, read-only browsing of archive contents, a restore *rehearsal* that extracts a sample, compares it with the manifest and discards it, retention that previews what it will delete, restore preview with a confirmation token, and selected restore into a new folder.
- Remains: nothing structural. Additional destinations are governed by the existing storage policy and must not bypass it.
- Dependencies: `backups`, `jobs`, storage roots.
- Runtime class: **Layer 1** for scheduling; **Layer 2** for the UI.

### 5.14 Automation — `auto` — *Built*

Rules, scheduled tasks, drive events, notifications.

- Exists: explicit rules (backup, archive verification, rehearsal, low space, trash cleanup, service restart, opt-in webhook) with local execution history.
- Remains: drive events as first-class triggers, and rules that can call the newer modules' allowlisted actions only.
- Dependencies: `automation`, `jobs`.
- Runtime class: **Layer 1** (the scheduler must run without a browser).

### 5.15 Memory Archive — `memory` — *Planned (partial surface)*

Photos, documents, milestones and personal timeline.

- Exists: Timeline records what happened, in order, across areas; Vault stores and previews files.
- Remains: a curated archive that collects chosen photos and documents with captions and dates, albums, and a milestone view that reads the same `timeline_events` rows rather than duplicating them.
- Proposed tables: `memory_items` (file reference, kind, caption, taken_at, added_at), `memory_albums`, `memory_album_items`.
- Dependencies: `files`, `timeline`.
- Runtime class: **Layer 2**.

## 6. The three-layer runtime on 2 GB

The board is the constraint. Layers are about *what is allowed to be resident*, not about code organisation.

| Layer | Contents | Availability | Rule |
| --- | --- | --- | --- |
| 1 — Core | Shell, auth/access check, status, metrics sampler, storage discovery and mounts, SQLite, jobs, scheduler, notifications, preferences (theme and dock) | Always running | May never depend on a module being loadable. Failure here is a product failure. |
| 2 — Modules | Knowledge, Workshop, Hub, Memory, Network, Observatory UI, App Garden UI, Vault UI, Command panels | Loaded on visit | Route-level code splitting in the frontend; one API module per namespace in the backend. A module that fails to import must not stop the shell from painting. |
| 3 — Intelligence and integrations | Xander model calls, voice, webhooks, external services, Living World ambient data | Optional, resource-aware | Must degrade to local, stored knowledge with a visible "offline" state. Never on the critical path of a page render. |

**Budget discipline.** This document deliberately does **not** invent a RAM figure per module. `docs/benchmarks.md` records measurements; budgets are set from those measurements and revised there, not here. What this document does fix is the shape of the constraint: no module may hold a resident worker thread by default, sampling intervals are chosen so idle cost is flat, histories are bounded, and every queue, log and cache has a ceiling. If a proposed feature needs a persistent process, it needs a decision entry first.

**Cold-start rule.** The shell must reach first paint from a warm SQLite connection without waiting on any module API. Panels that are slow show their own loading state; they never block the dock, the top bar, or the theme.

## 7. Xander's access model

Xander is available in every module, and is never trusted with more than one module at a time.

**Capability scopes.** Every module declares scopes it exposes, in the form `module:verb` — for example `notebook:read`, `notebook:write`, `files:read`, `storage:mount` (never granted to Xander), `backups:run` (never granted). Xander's request carries the scope it believes it needs; the server derives the effective scope from the module's declaration and the owner's grants, and refuses anything outside it.

**Reads are cheap, writes are explicit.** A question about a project reads `projects:read`. A change is proposed as a diff the owner confirms in the UI, then executed through the same validated endpoint the UI uses — same confirmation rule, same audit row. Xander never gets a write path that the interface does not also have.

**No shell, no helper.** Xander cannot reach the privileged helper, the filesystem outside Vault's scoped roots, or any endpoint that lacks server-side authorisation. There is no "give the assistant root" setting, and this document does not add one.

**Module context.** When Xander is opened from a module page, it receives that module's namespace as context (a project id, a notebook page id, a volume path already inside a scoped root). Context is a hint for retrieval; it never widens permission.

**Audit.** Every Xander action writes `xander_actions` with the scope used, the endpoint called, the actor, and the outcome. Unconfirmed proposals write nothing.

**Offline behaviour.** With no model reachable, Xander answers from stored records and bundled content and says so. It does not guess at system state: if a value is unavailable, the answer is that it is unavailable.

## 8. Data architecture

SQLite remains the only structured store. Conventions are fixed so fifteen modules do not produce fifteen dialects.

| Concern | Rule |
| --- | --- |
| Migrations | Forward-only, applied at startup, recorded in `schema_migrations`. A new module adds tables; it never rewrites another module's table. |
| Table ownership | One module owns its tables. Cross-module reads go through the owning module's service functions, not through another module's SQL. |
| Identity | Integer primary keys internally; stable string ids only where an external identity exists (a volume UUID, a page slug). |
| Timestamps | UTC ISO-8601 text, as the existing tables do. Local-day grouping happens in the service layer, never by storing local time. |
| Deletes | Trash or soft delete where the module shows a trash UI; hard deletes only for rows a module documents as disposable. |
| Files | File bytes live on drives through Vault's scoped roots. Tables store references and metadata, never blobs. |
| Audit | Any action that changes system state, storage, apps, backups, updates or a module's substantive records writes `audit_log`. |
| Bounded growth | Sampling, logs and job history have retention limits defined by the owning service, not by a global sweep that could delete another module's data. |

**Proposed tables for V2** are listed per module in section 5. None of them exist yet; each arrives with its module's migration, its tests, and its API.

## 9. API conventions

Everything stays under `/api/v1`, versioned, schema-validated, documented through OpenAPI at `/api/v1/docs`.

| Namespace | Module | State |
| --- | --- | --- |
| `/status`, `/system`, `/storage`, `/files`, `/jobs` | Core, Storage & Vault | Built |
| `/backups` | Backup Centre | Built |
| `/apps` | App Garden | Built |
| `/automation`, `/notifications`, `/weather` | Automation, Core | Built |
| `/nature` | Nature Studio | Built |
| `/notebook` | Knowledge Garden | Built (graph and decisions to add) |
| `/focus`, `/reminders` | Productivity | Built |
| `/projects`, `/tasks`, `/ideas`, `/timeline`, `/command` | Core, Workshop, Hub | Built |
| `/xander` | Xander | Built (scopes to add) |
| `/network` | Network Centre | Planned |
| `/workshop` | Workshop | Planned (extends `/projects`) |
| `/hub` | Personal Hub | Planned |
| `/memory` | Memory Archive | Planned |

**Rules that apply to every new namespace.**

- Read endpoints are safe and side-effect free. Every state change is `POST`, `PATCH`, `PUT` or `DELETE` and passes the existing cross-origin write check.
- Consequential changes (restore, delete, mount, service restart, retention apply) require a confirmation token or an equivalent explicit acknowledgement, and the preview endpoint that precedes them shows exactly what will change.
- Long work returns a `jobs` id. No endpoint blocks a browser request for the duration of a transfer, a backup or an archive scan.
- Errors are typed and specific. A module's failure returns its own error, never a generic 500 that hides which module broke.
- Pagination and search are bounded, and the bound is visible in the response rather than silently truncating.
- Nothing returns fake data. An unavailable value is a typed absence, not a zero and not a placeholder sentence.

## 10. Frontend architecture

The shell is fixed and tested; modules fill it.

| Concern | Rule |
| --- | --- |
| Routes | Hash routing with a fixed `PageId` union. A page id that is not in the union does not exist. |
| Dock | Order and contents come from the stored layout, validated server-side against the page set, minimum three, maximum eighteen. Settings → Sidebar owns it. |
| Loading | Each module page is a separate chunk. The shell, theme and status load first. |
| Reachability | Every page is reachable from the tabs, the More menu, Ctrl K and the mobile drawer, which is what makes removing a dock entry safe. |
| Design tokens | Colours, radii, blur, density and motion come from the theme plus preference variables. A module may not hardcode a colour. |
| Accessibility | Keyboard traversal and axe-core scans remain part of the browser suite. Reduced motion is respected. |
| Honesty | Empty states say what is missing and how to fill it. No module renders demo rows. |

## 11. Phases and exit conditions

Phases are ordered by dependency and by risk to the board, not by excitement. The original phases 0–8 are preserved in intent; the V2 expansion interleaves the new modules where their dependencies allow.

| Phase | Scope | State | Exit condition |
| --- | --- | --- | --- |
| 1 — Foundation | Project layout, static shell, authenticated API, SQLite migrations, logging, health check, dashboard, live metrics | **Done** | Runs alongside the base OS; real metrics verified against OS sources |
| 2 — Storage, Vault, Backups, Apps | Discovery and hotplug, approval, mounts, scoped file operations, archive verify/rehearse/restore, curated app catalogue | **Done** | Storage safety suite passes; restore rehearsal passes on disposable data |
| 3 — Knowledge Garden | Graph over existing links, wiki entry, decision log; Notebook remains the writing surface | **In progress** | Links resolve both ways; a decision links to project and idea; export round-trips |
| 4 — Memory Archive | Curated items and albums over Vault references, milestone view from `timeline_events` | **Planned** | Items reference real files; deleting a file is reported, not silently orphaned |
| 5 — Workshop | Component library, blueprint vault, lab journal, build history | **Planned** | A build lists its blueprint and parts; blueprint files obey Vault scoping |
| 6 — Personal Hub | School planner, sport sessions, practice log, reading, achievements | **Planned** | Every tracker writes real dated rows; achievements derive from them and are empty on a new install |
| 7 — Xander scopes and memory | Capability scopes, inspectable memory, planner writes through validated endpoints, briefing | **Planned** | An unpermitted scope is refused server-side and audited; offline mode is visibly offline |
| 8 — Network Centre | Device list, topology from readable data only, diagnostics | **Planned** | Unknown devices are labelled unknown; no guessed hostname or vendor |
| 9 — Living World | Ambient layer derived from real time, season, weather when configured, load | **Planned** | Each visual element traces to a real input or is absent |
| 10 — Integrations and polish | Samba, SSH, media, smart-home as individually enabled modules; performance pass | **Planned** | Each integration has permission, dependency and disable documentation; optional failure cannot stop core |

Every phase ships with its own tests, its own migration, its own API documentation and a measurement entry if it changes resident cost.

## 12. Resource constraints and performance rules

- Do not require Docker. Do not require a desktop environment. Do not add a mandatory daemon per module.
- Stream file and backup I/O; never buffer a whole file or archive in memory.
- Paginate listings and logs; bound metric history, job retries, notification growth and rule history.
- Persist job state so a refresh, a dropped connection or a service restart does not lose work.
- Debounce hotplug events and reconcile against actual state; never trust an event alone.
- Measure before promising: idle and peak RAM, CPU, first paint, API latency, transfer and backup throughput belong in `docs/benchmarks.md` with the board's real numbers, and an unrun measurement is reported as NOT RUN.
- Report out-of-memory and unavailable-resource states honestly rather than degrading silently into wrong behaviour.

## 13. Testing and acceptance

The existing suites stay the floor, not the ceiling.

| Area | Requirement for any new module |
| --- | --- |
| Backend units | Each service function tested including its failure path; validation rejects malformed input with a typed error. |
| API contract | Every endpoint covered for success, validation failure, and unauthorised/foreign-origin write where applicable. |
| Storage safety | Any module touching paths goes through `paths.py` scoping and is tested for traversal and symlink escape. |
| Browser | The dock contract, keyboard traversal and axe scan stay green; a new page is added to the route list only when it is real. |
| Confirmation | A test proves the consequential path cannot run without its confirmation, not merely that the button exists. |
| Honesty | A test proves an empty install renders empty states and an unavailable value renders as unavailable. |
| Performance | A new sampler or worker has a test proving it is bounded, or a measurement entry proving its cost. |

A module is complete when its UI, API, migration, tests and documentation agree, and every claim in the documentation is demonstrable in the repository.

## 14. Risks and how this document handles them

| Risk | Mitigation in this design |
| --- | --- |
| Fifteen modules drift into fifteen idioms | Ownership rules in section 8, fixed API conventions in section 9, one frontend contract in section 10 |
| The board is overrun by resident processes | Layer rules in section 6; persistent processes require a decision entry |
| Xander becomes a privilege escalation path | Capability scopes, no helper access, writes only through validated endpoints, full audit (section 7) |
| A planned module is mistaken for a working one | The Built / Partial / Planned vocabulary, the inventory in section 4, and phase exit conditions |
| Modules duplicate data (memory vs timeline, hub vs tasks) | Explicit "reads the same rows" rules in sections 5.5, 5.15 and 8 |
| Visual expansion erodes the safety rules | Section 3 is normative and section 1 fixes precedence |

## 15. Change control

- A change to a locked decision requires a `docs/DECISIONS.md` entry dated, with the reason and what it supersedes. Code does not start the conversation.
- A new module requires: its id, its scopes, its tables, its namespace, its layer, its phase and its exit condition added to this document before implementation.
- A phase is closed when its exit condition is demonstrated on the board, with test output, not on a laptop alone.
- This document is the master blueprint. Feature requests that do not fit it get either a decision entry or a refusal — not a quiet detour.

---

*Aurora OS V2 — Expanded Edition. Preserves the original specification's safety, storage, security and update decisions without exception; expands the module set, the runtime model, the assistant's access rules, the data conventions and the development order around them.*
