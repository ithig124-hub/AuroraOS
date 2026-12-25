# Decisions and assumptions

## Locked by the brief

1. **No destructive storage operations.** Format, repartition, erase and
   destructive repair are not implemented. There is no hidden CLI path either.
2. **Dynamic discovery only.** No `/dev/sda`, capacity, filesystem or drive
   count is assumed. Stable identities (UUID/PARTUUID/serial) drive approval;
   current kernel paths are display data.
3. **Mass-storage devices only.** Discovery lists real storage hardware:
   internal disks, USB drives and SD/eMMC cards. Loop devices, RAM and zram,
   device-mapper layers (LVM/encryption), software RAID, network block devices
   and optical drives are excluded, and every partition below an excluded
   device is excluded with it. An unknown device class is excluded too rather
   than guessed at. The API reports what was ignored so nothing silently
   vanishes from the list.
4. **Manual mount by default.** Approval is explicit, revalidated before each
   action. A failed read-only mount never falls back to writable. Auto-mount
   exists only for devices approved with it, and only while the owner has
   switched `storage.auto_mount_approved` on.
5. **Plug-in drives only, and not as a choice.** The listing is narrower than
   the hardware: only removable and hotplug devices, USB and SD/eMMC hardware
   and anything already mounted under a media root are listed. Internal disks
   are left out and counted in `discovery.filtered` rather than hidden. An
   earlier build offered `storage.discovery_scope: "all"` to widen this; it was
   removed. A fixed disk is not something you plug in, the two cases need
   different treatment (one holds the running system), and a setting whose only
   effect is to offer the system disk for mounting earns nothing.
6. **The browser never gets root.** No endpoint accepts a command. The helper
   takes structured requests over a unix socket and has its own allowlist.
7. **LAN-first.** Defaults bind loopback in code; the installed unit exposes
   the LAN port. Public exposure is opt-in and requires TLS, which Aurora does
   not configure for you.
8. **Local-first.** No telemetry, no analytics, no outbound request except an
   explicitly configured webhook, an App Garden package download you request,
   or the bundled startpage described below. The Notebook keeps this promise in
   the browser too: markdown images pointing at another host are dropped
   instead of fetched, and links open with `noopener noreferrer`.
9. **Notes are markdown, in the database and in a file.** Pages are stored as
   markdown text in SQLite so they are indexed, searchable and covered by
   Aurora's own backups, and any page can be exported to a `.md` file in the
   library where it is a plain file like any other. Markdown is the single
   format either way, which is why the rich editor converts its HTML back to
   markdown on save instead of storing markup.

## Technology choices

| Choice | Reason | Trade-off |
| --- | --- | --- |
| Python 3.11+ / FastAPI | Small dependency footprint, typed request validation, automatic OpenAPI, runs on arm64 | Python RSS is larger than a compiled Go/Rust daemon; measured idle use is still pending on hardware |
| SQLite (WAL) | Single-file, transactional, no server process, easy backup | Single writer; fine for one home server, not multi-node |
| React 18 + Vite + TypeScript | Fast to build a consistent, accessible multi-page UI; type checking catches API drift | 88 KB gzipped JS; acceptable for a modern browser, heavier than hand-written DOM code |
| Hash routing | Static SPA always works after refresh with one server fallback | URLs contain `#/` |
| Threaded job runner | Simple, works with SQLite, survives browser refresh | Not a distributed queue; a crash interrupts a job (reconciled on restart) |
| Unix socket helper | No network listener, peer uid check, tiny attack surface | Linux-only; Windows development cannot mount |
| tar.gz + JSON manifest | Standard, inspectable, streaming, checksum-friendly | No incremental/deduplicated backups; archives duplicate data |
| No container requirement | 2 GB board; Docker not mandatory | Some third-party services are only packaged as containers and are absent |

## Product decisions

- **No login, by request.** The first build shipped a password and session
  flow; for this version it was removed entirely so the appliance opens
  straight to the dashboard. The trade-off is explicit: the network is the
  access boundary. The old `users`/`sessions` tables stay in the schema for
  existing databases but nothing uses them.
- **Restore never overwrites.** Extraction goes to a new timestamped folder.
  This is safer but requires the user to move files afterwards.
- **Trash is per volume** and best-effort. It lives on the same disk, so the UI
  explicitly says it is not a backup.
- **Retention is guidance, not automatic deletion.** No background process
  deletes archives; silently removing backups is worse than disk pressure.
- **Updates are review-only in this prototype.** The Update Centre explains the
  intended flow and refuses to pretend an updater exists. No OS update, no
  reboot, no boot-media rewrite.
- **Service restart in Observatory** is limited to units in the curated
  catalogue. The helper re-validates the unit. There is no generic systemd API.
- **Notebook writes are optimistic, not locked.** The editor sends the revision
  it loaded and a stale one is refused with a clear message. Locking a page in a
  single-user app would only create stuck locks after a browser crash, and
  last-write-wins would silently discard text.
- **The rich editor normalises markdown.** Opening a page in Rich mode and
  typing round-trips the source through HTML, so list markers and emphasis can
  be rewritten to an equivalent form (`- item` becomes `-   item`). The content
  renders identically; the bytes may differ. Write mode leaves the source alone.
- **Search is not FTS5.** Full-text search is not compiled into every SQLite
  build, and a silent fallback would be worse than a stated `LIKE` search.
- **Windows discovery uses psutil partitions**, not PowerShell, because the
  dashboard must stay responsive. Mount actions remain disabled and labelled.
- **Taking over a desktop mount is asymmetric on purpose.** The helper may
  unmount a path strictly inside `/media`, `/run/media` or `/mnt` so the volume
  can be adopted; it never mounts into those roots, never unmounts a root
  itself, and never forces a busy volume. The alternative — telling the owner
  to eject the drive in a file manager first — was rejected because it fails
  silently on a headless board with no desktop session.
- **The privileged helper runs in the host mount namespace.** Its unit omits
  `ProtectSystem=`, `ProtectHome=`, `PrivateTmp=`, `ProtectKernelTunables=` and
  `ProtectControlGroups=` on purpose. Each of those puts a service in its own
  mount namespace, and systemd joins that namespace to the host as a slave, so
  mounts created inside it never propagate out: Aurora would mount a drive that
  neither the API nor the Vault could see, its post-mount verification would
  fail, and every later attempt on that drive would be refused with "Mount
  target contains data" — the drive's own contents, seen through the helper's
  private mount. A read-only bind sandbox around a root process holding
  `CAP_SYS_ADMIN` was thin protection to begin with; the operation allowlist is
  the boundary. A test asserts the unit keeps none of those directives.
- **A mount is only reported when the kernel agrees.** After `mount` succeeds,
  Aurora re-reads the mount state and fails the action if the mount point is not
  there, instead of trusting the exit code.
- **The startpage is bundled and framed, not reimplemented.** Aether is the
  owner's own product, removed from the extension store, so it ships inside
  Aurora as a prebuilt web application at `/aether/` and appears as a tab in
  the shell. Framing it keeps it exactly as published — its own styles, state
  and widgets — where reimplementing a 550 KB startpage in React would have
  meant rebuilding nine mini-apps and losing the original. The cost is
  explicit: it gets a Content-Security-Policy of its own (fonts, https images,
  weather, opt-in AI keys; scripts still `'self'`, inline script hashed from the
  build that is served), it may be framed by Aurora and nothing else, and it is
  the one screen in the appliance that loads anything from the internet. Its
  sync and finance API paths answer with an empty JSON document: Aurora has no
  such backend and will not fake one, and the empty answer keeps Aether on its
  local state instead of feeding it Aurora's HTML.
- **Inside the frame, the host adjusts what a frame cannot support; the build
  stays untouched.** A style written into the framed document before its bundle
  boots hides the now-playing music widget and the rail button that toggles it —
  that widget is fed by the startpage's browser extension reading another tab's
  media, which a frame cannot do — and the stage around the frame offers full
  screen. Adjusting the frame rather than the bundled build keeps a newer Aether
  drop-in: replacing `frontend/public/aether/` needs nothing else.
- **Raw discovery is cached briefly** (4 s Linux, 20 s Windows) so polling
  never stacks expensive enumerations; explicit actions request `fresh=True`
  and re-read identity before acting.
- **CPU load average is hidden off Linux.** psutil emulates it on Windows in a
  way that is not a kernel load average; showing it would be fake data.
- **A verification is not a rehearsal.** `verify` reads the archive and compares
  bytes with the checksum recorded at creation; it proves nothing changed. A
  rehearsal extracts a spread of members plus the largest one into a scratch
  folder, compares sizes with the manifest and deletes the copy. On a small board
  the second is the only test that catches an archive that is intact on paper
  and broken in practice, and it costs a few files rather than a full restore.
- **Retention deletes, and says so.** The setting used to be documented as
  guidance while `prune` already ran after every backup — the UI was lying. Now
  the policy runs on purpose: it only ever removes files matching Aurora's own
  archive prefix, it marks the matching database row `deleted` instead of
  leaving a row pointing at a missing file, and the Backup Centre previews every
  name and size before a manual cleanup. Keeping history without pretending the
  archive still exists is the honest middle.
- **Searching contents is bounded like everything else.** Name search is cheap;
  reading files is not. The content search stops at a documented number of
  files and bytes and says when it stopped, because a search that silently gives
  up looks exactly like "that phrase is not here".
- **A duplicate is a full-hash claim.** Size and a 64 kB prefix only decide what
  is worth hashing; nothing is called a duplicate until whole-file digests
  match, and removal goes through the ordinary trash so a wrong choice is
  recoverable.
- **Drives appear under a path a person can read.** The mount root is
  `/mnt/aurora/drives`, outside the data directory, and each drive's folder is
  named after the drive (`CHILLDRIVE`), not after its UUID. The identity that is
  approved and re-checked is still the filesystem UUID / PARTUUID / serial; the
  folder name is only a label, with the identity tag as the fallback when a
  drive carries none and an identity suffix when two connected drives share a
  name. A UUID-named folder was functionally correct and practically opaque:
  nobody can recognise `1D6F-DA0A` in a share, a terminal or a backup path.
- **Mount state has one owner.** Auto-mount is performed by the API at startup
  for approved devices, not by an fstab line. Revoking approval then actually
  stops the mount, and a missing drive can never delay boot because nothing
  waits on a device unit. A drive mounted by something else is shown as
  `mounted-external` and left alone until the owner asks Aurora to adopt it.
- **Aurora Daily ships its content.** The photograph, the facts and the moon
  phase are bundled and chosen by the date rather than fetched. A daily panel
  that goes blank without an internet connection is not daily, and Aurora's own
  screens do not make outbound requests; only the Aether startpage does, and it
  says so. The cost is a fixed, curated set of facts instead of an endless feed,
  which is the trade this project makes everywhere else too.
- **Xander is an assistant with a snapshot, not a shell.** It is a page in the
  shell, not a chat box bolted onto every screen, and it can read only what
  Aurora already publishes: host, live metrics, storage state, notifications,
  recent audit rows and running jobs. There is no tool interface, so "ask before
  deleting" is answered by having nothing to delete with. Its briefing is built
  from real data with no model at all, which keeps the page useful before a key
  exists; the conversation needs an OpenAI-compatible endpoint named in the
  server environment (`AURORA_XANDER_KEY`, `AURORA_XANDER_BASE_URL`,
  `AURORA_XANDER_MODEL`), and without one the page says so instead of showing a
  spinner. The key never enters the database, the bundle, an export or a log,
  and the transcript is local, trimmed and clearable.
- **Weather is opt-in, and the only forecast is a real one.** The Home weather
  widget is off by default, and the server makes no outbound request until the
  owner switches it on and chooses a place. Both the place search and the
  forecast go to Open-Meteo, which needs no account or key, and a reading is
  cached for ten minutes so a polling dashboard is not one request per refresh.
  Bundling a fake forecast or scraping a page would have been either a lie or a
  surprise; this is the one place Aurora's own server asks the internet a
  question, it says so in the widget, and it stops when switched off. The Home
  widget board itself stores only the ids of the widgets chosen, in order, so an
  empty list leaves the dashboard exactly as it was.
- **Small personal tools live in the browser, not the database.** Calculator
  history, calendar notes and clipboard entries are `localStorage`; focus
  sessions are SQLite. The split follows the content: a focus history is worth
  keeping across browsers and devices and belongs with the rest of Aurora's
  data, while clipboard text is the most sensitive thing on the page and is
  better left in a store that a private window simply forgets. Neither is ever
  sent to the server.
- **The API's sandbox is `full`, not `strict`.** `ProtectSystem=strict` makes
  the filesystem read-only and hands selected paths back with
  `ReadWritePaths=`, implemented as a private bind mount. A bind does not
  contain subdirectories mounted later, so a drive mounted by the helper after
  the service started was mounted in the kernel, empty in the API and
  unwritable in the Vault — a failure that looks exactly like a broken upload.
  `full` leaves `/mnt` untouched and the service's namespace is a slave of the
  host's, so a late mount propagates in. The data directory stays writable
  through `ReadWritePaths=/var/lib/aurora` and is still not readable by anyone
  else.
- **"Mounted" is reported together with "usable".** A mount can succeed and
  still be useless, and the interface used to say "mounted" and then refuse
  every write with a raw permission error. Each mounted volume now carries the
  result of a real read and a real hidden-byte write as the service user, the
  owner and mode of the mount point, and a sentence naming what is wrong. The
  write test is cached for 30 s: it is two syscalls, but a drive should not see
  a flash on every poll.
- **The drive's owner may be repaired, once the user says so.** Nothing about
  mount flags can fix a filesystem that stores ownership in metadata, and
  chowning a drive the moment it is plugged in would be a surprise. So it is an
  explicit action through the helper: an existing mount point inside Aurora's
  own root only, the owner is always the data directory's owner rather than a
  uid from the request, symlinks are never followed, only owner bits are added,
  and the walk stops at a documented entry count and reports that it stopped.
- **Changing access is a remount, not a setting.** A mounted drive keeps the
  flags it was mounted with, so storing `read_only = 0` while it was mounted
  read-only changed nothing and left the Vault refusing writes. `Allow writes`
  now unmounts (never forced) and mounts again, and fails honestly if the drive
  is busy.
- **Read-only mounts get ownership options too.** exFAT, vfat and NTFS take
  `uid`/`gid`/`umask` from mount options; applying them only to read/write
  mounts left a read-only drive owned by root, which the service user cannot
  read. The cautious first mount is now readable, which is the whole point of a
  first look.

## Assumptions

- The device has one primary administrator and a trusted LAN.
- Python 3.11+ and systemd are available on the target; `lsblk` is installed.
- `/var/lib/aurora` is on a filesystem that supports atomic rename (ext4,
  btrfs, xfs). A network filesystem may weaken atomic upload guarantees.
- USB bridges expose stable filesystem UUIDs for supported filesystems.
  Devices without one are shown as ambiguous and cannot be approved.
- Time is set correctly on the board; timestamps are UTC in storage and
  rendered in the browser's local time.

## Unresolved hardware limits

- Real idle/peak RSS and CPU on a 2 GB Orange Pi are **not measured**.
- Maximum sustained USB throughput and backup throughput are not measured.
- Kernel/board temperature sensor availability varies by Armbian build; the UI
  reports `Unavailable` when absent.
- SMART health depends on the USB-SATA bridge passing SMART commands. Without
  it, drive health is unavailable, not "healthy".
- The helper's systemd hardening may need adjustment for a specific Armbian
  kernel or package manager. `deploy/aurora-helper.service` documents the
  capability choices; test package installs on the target.
- mDNS is optional; an IP address is always the fallback.

## Not built (roadmap)

- Per-user permissions and shared accounts.
- Incremental/deduplicated backups and remote destinations over SSH/S3.
- In-app update application with signed metadata and rollback.
- Container catalogue (deliberately disabled until benchmarked on 2 GB).
- Two-factor authentication.
- Automatic drive health polling (SMART reading is installed as a tool, not
  surfaced as a dashboard claim).
- Selected-file (rather than whole-archive or filtered) restore UI beyond the
  filter preview.
