# Test plan and results

Status as of **2026-10-30**. This file is the actual result record for the
prototype, not a claim that the hardware acceptance plan has passed.

## How to run

```bash
cd aurora
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt -r backend/requirements-dev.txt
.venv/bin/python -m playwright install chromium   # browser suite
cd frontend
npm install
npm run build          # runs tsc --noEmit, then vite build
cd ..

PYTHONPATH=backend:privileged-helper .venv/bin/python -m pytest tests -q
```

The backend suites use the isolated fixtures in `tests/conftest.py`; the browser
and helper-socket suites create their own temporary server/data directories.
Tests never touch a real block device, mount point, systemd unit or the
developer's files.

## Development-machine result

Environment: Windows 11 (10.0.26200), AMD64, 8 logical CPUs, 15.7 GB RAM,
Python 3.14.7, Node 24.22.1, FastAPI 0.161.1, Uvicorn 0.54.0, psutil 7.2.2.

| Check | Result |
| --- | --- |
| `pytest tests --ignore=tests/test_browser.py` | **150 passed, 22 skipped** on Windows (exit 0) |
| `pytest tests/test_browser.py` | **5 passed** (exit 0, ~71 s) |
| Skipped tests | 1 symlink test (Windows elevation) + 6 helper-socket tests + 10 path-semantics tests + mount-dependent and POSIX-permission tests (all Linux-only) |
| Total collected | 177 tests (172 backend/security + 5 browser); the Linux CI run executes all of them |
| `tsc --noEmit` | **Pass** |
| `vite build` | **Pass** — 65 modules, ~170 KB gzipped JS, ~16 KB gzipped CSS |
| Python import/startup | **Pass** — health endpoint answered after 3.7 s cold start |
| Browser suite | **Pass** — opens straight to the dashboard with no login, command palette, all routes, upload, reload, keyboard-only traversal, the framed startpage, and the recursive search, content search, duplicate finder, growth panel and self-check driven against the real API |
| Browser console | No errors during the route walk |
| 390 × 844 viewport | Automated assertion: no horizontal page overflow on any page |
| axe-core accessibility | **Pass** — WCAG 2 A/AA scans on all 13 desktop destinations and all 14 mobile destinations (home included), with zero violations |
| `scripts/acceptance.py` | **Pass (dev scope)** — 19 PASS, 0 FAIL, 1 SKIP, 5 NOT RUN with `--backup`, including the focus-session round trip and the create/verify/restore cycle. Hardware checks correctly left NOT RUN |

`httpx`/Starlette emits one deprecation warning about `TestClient`; it does not
affect results.

### Storage access

- A read-only mount reports `read: true, write: false` and says to switch the
  drive to read/write, instead of claiming it is writable.
- A mount the service user cannot write to reports the owner, the mode and the
  repair, instead of surfacing a bare permission error from an upload.
- Switching a mounted read-only drive to read/write unmounts and mounts it
  again (asserted on the helper calls: `storage.unmount` then `storage.mount`
  with `read_only: false`), and stores the choice.
- Access cannot be changed before a drive is approved; a repair needs a mount
  inside Aurora's own root; the helper is asked with the exact target and mode.
- The helper only accepts a mount point inside its mount root, refuses a path
  that is not a mount point, never follows a symlink out of the drive, stops at
  the entry limit and reports `truncated: true`.
- A read-only exFAT/vfat/NTFS mount still carries `uid`, `gid` and `umask`, so
  the first cautious look at a drive is readable by the service user.
- The API unit stays `ProtectSystem=full` with the mount root outside
  `ReadWritePaths`, so a drive mounted after startup is visible to it.

Checked live against the development instance on 2026-10-30, after restarting
with the new code and rebuilding the interface: the migration applied to the
existing database, discovery reported `C:\` as "internal disk, not a plug-in
drive" and offered no volume, a content search found "attic" in two files with
their line numbers, the duplicate finder proved a pair by full hash and a trash
move removed the group, an archive listed 8 files without extracting anything,
a rehearsal extracted 4 of 8 (the largest included) and deleted its scratch
copy, and the retention preview agreed with the folder (2 archives, keep 7,
nothing removable). The growth panel showed the first reading and said it needs
another day before it can project.

## Live acceptance runner

`scripts/acceptance.py` checks a running installation over its HTTP API and
writes `var/acceptance/acceptance-<timestamp>.json` and `.md`. It uses only the
Python standard library, so it runs on the target without Aurora's virtualenv.
No credentials are needed because the build has no login.

```bash
# Read-only. Nothing is mounted, deleted or installed.
python3 scripts/acceptance.py --api http://127.0.0.1:8788

# Optional: create, verify and restore one backup, then remove the archive
# and restore folder it created. Use a disposable library for this run.
python3 scripts/acceptance.py --api http://127.0.0.1:8788 --backup

# CI / non-target host: report Linux mount readiness as NOT RUN instead of
# failing because the helper or a block device is absent.
python3 scripts/acceptance.py --api http://127.0.0.1:8788 --backup --no-target-checks
```

Exit status is 0 when there are no failures and 1 when any check fails;
`--strict` also fails on `NOT RUN`.

What it checks: public health, the served frontend bundle, open local access,
security headers, absence of a session cookie, cross-origin write rejection,
configuration-export redaction, platform/helper readiness, live metrics and
`/proc` comparison, metric history, Vault listing and traversal rejection,
read-only storage discovery, mount policy, the absence of destructive API
paths, backup inventory (and optionally one full create/verify/restore/cleanup
cycle), job and notification persistence, App Garden catalogue safety,
automation rule safety, HTTPS and physical hotplug status.

It deliberately does **not** approve, mount, unmount, eject or format a
device. Those steps remain manual in the hardware procedure below. A run on a
development host ends `INCOMPLETE` because the Linux and hardware checks are
`NOT RUN`; that is expected. `--no-target-checks` is for CI and non-target
hosts: it keeps checking discovery safety and policy, but reports helper and
mount readiness as `NOT RUN` rather than failing for an absent device.

## Continuous integration

`.github/workflows/ci.yml` at the repository root runs on every push and pull
request with Python 3.11 and Node 20:

1. install backend requirements and Playwright Chromium;
2. type-check and build the frontend (the browser suite needs `dist/`);
3. run the full pytest suite, including the real-server browser tests with
   their axe-core WCAG 2 A/AA scans, the keyboard-only traversal test and (on
   Linux) the helper unix-socket tests;
4. run `aurora-helper self-test` to confirm the allowlist;
5. start Aurora on a temporary data directory and run the live acceptance
   suite with `--backup` and `--no-target-checks`;
6. upload the JSON/Markdown acceptance report as a build artifact, even when a
   check fails.

The CI run does **not** establish Orange Pi mount, hotplug or performance
results. Those remain target-hardware acceptance work.

## Automated coverage

### Open local access — 7 tests

- `/api/v1/status` reports the local administrator and `access.login: false`,
  and sets no cookie.
- Reads and writes succeed without a cookie or token, and a created folder is
  visible in the listing.
- The old `/auth/*` endpoints no longer exist.
- A cross-origin write is rejected with `403 cross_origin`.
- The bundled startpage is served with a policy of its own: `frame-ancestors
  'self'`, no `unsafe-eval`, no `unsafe-inline` for scripts, and a `sha256-`
  hash for every inline script in the document that is actually served.
- Aurora's own documents stay unframeable (`frame-ancestors 'none'`, `DENY`).
- The startpage's absent backend paths answer with an empty JSON document and
  never with Aurora's SPA HTML, which the startpage would take for data.

### Storage safety — 13 tests

- Discovery is read-only and demo volumes are labelled.
- An unapproved or system volume cannot be approved.
- A forged stable identifier is rejected.
- Mount targets outside the managed mount root, or with unsafe components,
  are rejected.
- Mount is refused when no Linux helper is available; it never falls back to a
  writable action.
- No destructive endpoint exists in the OpenAPI schema.
- Summary counts only mounted volumes and reports real capacity.
- Only kernel pseudo devices are excluded from discovery; an unknown class is
  reported rather than guessed at.
- Only plug-in mass storage is listed: removable/hotplug devices, USB and
  SD/eMMC hardware and anything mounted under a media root, together with the
  disks their partitions belong to. Internal disks are reported as filtered,
  and a leftover `storage.discovery_scope = all` from an older build changes
  nothing — the setting is no longer offered at all.
- 1.0.7: a volume the system mounted is listed `mounted` (or `read-only`) and
  counted in `mounted`; the Storage switch saves read-only without an approval
  step; an unapproved plug-in drive mounts with no approval click; a
  non plug-in device is still refused; a drive unmounted by hand is not
  remounted by the watcher until it is unplugged or mounted again.
- 1.0.8: a drive the desktop mounted under `/media` stays in the Vault list
  even when Aurora's service user cannot open it; a desktop mount has no
  Unmount or Eject action; the watcher leaves a desktop mount alone (no
  unmount, no take-over); **Use for Aurora Library** mounts a bare drive and
  saves the choice, uses a usable desktop mount where it is, releases a
  read-only desktop mount and mounts it under Aurora's root, keeps the old
  choice when the desktop mount is busy, and refuses an internal disk; the
  chosen drive comes first in the Vault, the Library id and Chronicle uploads.
- The helper releases only paths strictly inside its own mount root or the
  media roots: `/`, `/etc`, `/media` and `/var/lib/aurora` are refused.
- 1.0.9: the Aurora page shows an incoming phone request without creating one;
  pairing an unapproved `phone` request is refused with `pair_request_pending`;
  accepting it lets the phone pair with no typed code; a remembered phone
  reconnects with its saved token and needs no second Accept; a dashboard offer
  is preapproved; manual invite pairing still works; the mDNS responder builds
  PTR/SRV/TXT/A records for `_aurora._tcp` and `_chronicle._tcp`, answers a real
  UDP query on loopback as an unprivileged process, and can be disabled.
- 1.0.10: storage settings changes write a JSON configuration backup and a
  `storage_events` row; diagnostics returns every check with a recommendation
  for each warning; writes to the local library are refused with
  `system_storage_blocked` while an external drive is expected, and allowed only
  with the explicit setting; a volume write is refused with
  `drive_not_mounted` when the kernel mount check fails; the monitor logs
  connect, disconnect and low-space events once; per-drive and global
  auto-mount switches are respected; drive health is read through the helper
  and cached; the helper health/kernel-log actions are read-only and reject a
  non-device path.
- 1.0.11: a phone pair request with no pairing code configured is auto-approved
  and pairs at once with its request token; an unapproved request left from an
  older version is auto-approved on the next valid pair attempt on the LAN; with
  `AURORA_CHRONICLE_PAIR_CODE` set the request still waits for owner Accept and
  the code; every pair attempt logs `chronicle.pair attempt`, `ok` or `rejected`
  with the caller IP and result, and never logs the invite code or device token;
  `/health` reports the stable LAN URLs (raw IP and `homecloud.local`) and the
  pairing mode. Chronicle 1.2.2 unit tests cover the discovery candidate list,
  auto-pair only when approved or a saved code exists, and the pair-request and
  pair-with-token HTTP bodies.
- NTFS resolves to `ntfs3`, `ntfs-3g` or the kernel driver as available, and an
  unreadable `/proc/filesystems` is never used to guess a driver name.

### Vault and path security — 16 tests

- Upload, list, text preview, streamed download, folders, rename, copy/move
  jobs and trash restore/permanent delete.
- Upload filenames are sanitised.
- Traversal attempts (`../`, `..\`, `/etc`, `%2e%2e/`, `a/../../b`) are
  rejected server-side.
- Unknown roots are rejected.
- Symlink escape is blocked (skipped on Windows; must run on Linux).
- Absolute paths, NUL bytes and empty paths are rejected.
- The recursive search finds a name two folders below the one on screen,
  reports the folder holding each hit, refuses a one-character query, never
  returns a trashed file, and admits a partial result as truncated.
- The space audit names the biggest file, totals each folder and reports the
  files sitting directly in the audited folder.
- The content search returns a file for a phrase that is not in its name, with
  the line number and folder of each hit, refuses a one-character query, and
  skips a `.txt` file holding NUL bytes instead of showing binary as text.
- The duplicate scan reports only files whose full SHA-256 matches: two
  look-alikes with the same size and the same first 64 kB stay apart, and
  trashing one copy removes the group on the next scan.

### Backups — 11 tests

- Create a streamed archive, verify SHA-256/readability/manifest, preview a
  filtered restore, then restore after a confirmation token into a new folder.
- The archive contents can be listed and filtered without extracting anything.
- A rehearsal extracts a spread of files plus the largest, compares each size
  with the manifest, deletes its scratch folder, and records the result on the
  backup row; a tampered archive fails it and extracts nothing.
- Retention previews exactly the archives it would delete and agrees with what
  it then does: the file goes, the row stops being listed, and its detail is a
  404. Automatic pruning after a backup follows the same rule.
- Archive damage is noticed by the scheduled verification rule.

### Storage growth — 4 tests

- Recording is idempotent per day; a second reading replaces the first.
- One day of readings yields no projection and says why.
- Two days of readings produce a slope in bytes per day and a real full date.
- A location that is emptying is reported as not filling, never as a negative
  number of days, and readings older than the retention window are pruned.
- Restore without a valid confirmation is refused.
- Unknown destinations are refused.
- Deleting a backup removes its archive and record.
- The verification rule passes on a good archive, fails on a damaged one with
  the mismatch in its detail, raises a notification, and says so when there is
  nothing to verify yet.

### Notebook — 23 tests

- Pages nest into a tree, and a page cannot be moved inside itself.
- Bodies are stored verbatim; title, body and tag limits are explained rather
  than silently applied.
- A stale revision is refused instead of overwriting a newer one.
- Tags are normalised and validated; the summary counts pages, tags and words.
- Search reaches titles, bodies and tags.
- `[[Page title]]` references resolve case-insensitively, report the titles that
  do not exist yet, and report backlinks at the other end. References inside
  fenced and inline code are not links, and a page never links to itself.
- Templates seed a page's title, body, icon and tags; an unknown template id is
  refused.
- The daily page is created once under Journal, reuses the same page on a second
  open, accepts any calendar day, and rejects a malformed one.
- Trash, restore and purge cover a whole subtree, and the audit log records the
  writes.
- History keeps a version each time the text changes, does not add one when a
  save changes nothing, restores an older version as a new one, and drops both
  its oldest versions and its rows when the page is purged.
- Export writes markdown into one library folder, and import skips what it has
  already brought in.

### Focus Mode — 14 tests

- A recorded session appears in today's totals, in the history and in the
  session list, and the kinds offered are exactly the three supported ones.
- A stopped session keeps both numbers — "12 of 25" — and does not count as a
  completed minute or towards the streak.
- The plan and the actual minutes are stored as reported, never rounded into
  one another.
- Malformed kinds, out-of-range minutes and malformed start timestamps are
  refused with the matching error code, not silently accepted.
- Breaks are counted apart from focus, so a five-minute break never inflates
  the focus total.
- Sessions are grouped by the device's local calendar day, and a streak counts
  consecutive days with a completed session and stops at the first gap.
- One session can be removed without clearing the history; a malformed id is
  `400` and an already-removed one is `404`.
- Clearing removes the whole history, the window is bounded (1–60 days), and
  the preset settings are validated like any other setting.

### Phone push — 7 tests

- Nothing is sent while push is off, and the cursor still advances, so turning
  it on delivers new alerts rather than the whole history.
- An enabled topic receives the title, body and level of a new alert, over a
  local HTTP server; the configured URL is the one used.
- A refused endpoint keeps the alert and reports the error instead of losing it.
- The topic URL must be http(s); the test button says `not_configured` rather
  than pretending to send.
- A non-ASCII title travels in the body, because HTTP headers are ASCII.
- The worker thread delivers a real POST without the alert code knowing it exists.

### System self-check — 3 tests

- The running pieces (data, library, database, metrics, automation) pass, the
  opt-in push channel reports `off`, and the privileged helper reports
  `unavailable` rather than passing on a host that cannot have it.
- A migration on disk that has not been applied is a warning, not a failure.
- The check writes no files into the library.

### Backup Centre, settings, automation and notifications — 6 tests

- Settings validation and non-secret export (no hashes, cookies or tokens).
- Nature preferences are validated.
- Automation rules reject unsafe payloads and run locally.
- App Garden rejects unknown package/service identifiers and actions.
- Notifications remain local and can be marked read.
- The settings export contains no hashes, cookie names or API keys.

### App Garden catalogue — 6 tests (`tests/test_apps_catalogue.py`)

The API accepts only catalogue ids and the helper accepts only allowlisted
packages and units, so the two hand-maintained lists have to agree. These tests
make any drift a failure rather than a runtime surprise:

- Every entry is well formed: unique slug id, the required fields, a known
  kind and weight, https docs, positive resource guidance, and a unit if and
  only if it is a service.
- Web UI metadata is usable: a real port, an absolute path, a label, and only
  on services.
- Every catalogue package is in the helper's `PACKAGE_ALLOWLIST`.
- Every catalogue unit is in the helper's `SERVICE_ALLOWLIST` and matches its
  unit-name pattern.
- Every allowlisted package is reachable from the catalogue, so no package is
  installable through a path nobody can see.
- `/apps` returns the whole catalogue with its categories, pass-through
  `web_ui` and no service actions on tools.

### Privileged helper — 21 policy tests + 6 socket tests

Policy tests:

- `run`, `exec`, `shell`, `rm -rf /`, `storage.format`, `system.reboot` and
  other unknown actions are rejected by the allowlist.
- Protocol version mismatch is rejected.
- Shell metacharacters in parameters cannot execute a command.
- Service and package allowlists are enforced.
- Mount targets must stay inside the managed mount root.
- Mount state comes from `/proc/self/mountinfo` split at its ` - ` separator,
  so a device is read from after the filesystem type rather than from a fixed
  offset (which returns the mount's root, and makes every device look
  unmounted); escaped mount points such as `/media/pi/MY\040DRIVE` are
  unescaped, and unusable lines are ignored.
- A device the kernel already has mounted somewhere outside Aurora's mount root
  is refused with `already_mounted` and the mount point named; a device already
  mounted under Aurora's own mount root is adopted (identity and approval are
  re-checked, the mount is read, success is reported and no `mount` runs). The
  running system's own device is recognised as mounted at `/`.
- Discovery trusts the kernel's `/proc/self/mountinfo` when `lsblk`'s
  MOUNTPOINTS misses a mount (FUSE exFAT, an older lsblk): the drive is shown
  as `mounted`, counted in `mounted`, and a mount outside the root is shown as
  `mounted` (or `read-only`). An existing mount under the root is adopted by a
  mount request, and an `already_mounted` reply from an older helper is adopted
  when the mount is visible.
- The installed `deploy/aurora-helper.service` and `deploy/aurora-api.service`
  contain none of the directives that put a service in its own mount namespace
  (`ProtectSystem=`, `ProtectHome=`, `PrivateTmp=`, `PrivateMounts=`,
  `ProtectKernelTunables=`, `ProtectKernelModules=`, `ProtectControlGroups=`,
  `ReadWritePaths=`, `ReadOnlyPaths=`, `BindPaths=`, `BindReadOnlyPaths=`,
  `InaccessiblePaths=`, `TemporaryFileSystem=`, `PrivateDevices=`, `MountFlags=`),
  while the helper still carries its capability bounding set (including
  `CAP_SYS_PTRACE` for the PID 1 namespace check) and address-family restriction. This guards a class of failure no unit test can
  see at runtime: a helper in a private mount namespace mounts a drive that
  nothing else can see, then refuses it forever after.
- Mounting is refused with `private_mount_namespace` *before* the mount point is
  created when the helper's mount namespace differs from PID 1's, so a
  namespaced helper cannot mount a drive that only it can see.
- A `mount` that exits 0 but is not present in the helper's own mountinfo is
  rolled back with `umount` and reported as the same error, instead of leaving a
  stranded mount that makes the next attempt claim the target "contains data".
- Namespace detection fails open: with no procfs, or with both sides reading the
  same namespace, mounting is not blocked on a guess.
- The helper policy contains no destructive operation.

Unix-socket integration tests (Linux only):

- A real helper process starts on a private socket with `0660` permissions.
- Unknown and destructive actions are rejected over the wire.
- Malformed JSON and a protocol mismatch return structured errors.
- A dry-run allowlisted service action returns the expected result.
- A mount target outside the managed root is rejected.
- A peer whose uid is not the configured Aurora uid is rejected.

### Browser — 4 end-to-end tests

Playwright starts a fresh Aurora server with a temporary data directory for
each test, so the tests cannot affect each other. The startpage loads fonts,
wallpapers and bookmark icons from the internet, so the browser fixture answers
every request that leaves the app's own origin locally; a policy mistake still
fails the run, because the browser refuses a CSP-blocked request before it is
made and reports it as a console error. One test drives the startpage tab and
asserts the framed Aether build really rendered its widgets instead of loading
blank, that the host hid the extension-only music widget and its rail button
while leaving the frame's other rail buttons alone, and that the full-screen
control asks for the frame's own stage and finds its way back out (the request
itself is stubbed: a headless browser has no display to take). One more test
creates a file two folders deep through the API, finds it with the Vault's
“Everywhere” search, checks that the result navigates into its folder, and then
opens the System check section and asserts the verdicts really came from the
running server rather than an empty shell. The first test exercises
the built SPA:

- the dashboard opens with no login screen and no sign-out control;
- a full reload returns to the dashboard;
- Ctrl+K command palette navigation;
- every desktop destination renders its expected heading;
- a real file upload completes and remains in the Vault listing after reload;
- every page at a 390 × 844 viewport has no horizontal page overflow;
- Home and every destination are scanned with axe-core's WCAG 2 A/AA rules at
  both desktop (1440 × 900) and mobile (390 × 844) sizes — 18 scans in total;
- entrance animations are allowed to finish before each scan, so contrast
  results do not depend on timing;
- no console errors or uncaught page errors during the run.

The second test uses only the keyboard:

- the first Tab exposes a "Skip to content" link, and Enter moves focus into
  the page content without changing the hash route;
- Tab reaches all nine sidebar destinations in document order;
- each focused link has a visible focus outline;
- Enter on the focused Storage link navigates, and the link gains
  `aria-current="page"` while keeping focus;
- Tab reaches the sidebar search button, and Enter opens the command palette
  with its search field focused;
- Escape closes the palette;
- Tab reaches the notification button, and Enter opens the notification drawer.

## Acceptance matrix from the brief

| Acceptance item | State | Evidence |
| --- | --- | --- |
| Empty storage state; no mount or format attempt | **PASS** | storage tests, live Windows host |
| Multiple devices/filesystems without single-drive assumptions | **PASS (logic)** | discovery model + tests; multi-device hardware **NOT RUN** |
| Unsupported/ambiguous device stays unmounted | **PASS (logic)** | approval/identity tests; USB hardware **NOT RUN** |
| Busy unmount fails safely, no force | **PASS (code path)** | helper policy uses non-forced unmount; busy hardware **NOT RUN** |
| Disconnect during transfer preserves failure state | **PASS (job model)** | jobs persist state; physical unplug **NOT RUN** |
| Traversal, symlink escape, forged IDs, unauthorised calls rejected | **PASS** | Vault/storage/helper tests; symlink test skipped on Windows |
| Identity revalidation before an action | **PASS (logic)** | helper policy; hardware **NOT RUN** |
| No setup/update/recovery path formats or repartitions | **PASS** | no destructive operations or endpoints |
| Real metrics, unavailable sensors reported honestly | **PASS** | live comparison on this host; temperature absent and shown as `—` |
| No-login access; origin checks; scoped paths | **PASS** | access suite, cross-origin rejection test, path tests |
| Responsive layout, keyboard reachability and accessibility | **PARTIAL** | 18 automated axe-core WCAG 2 A/AA scans at 1440 and 390 px; keyboard-only test reaches the skip link, every nav destination, the palette and the notification drawer; no manual screen-reader pass |
| Large transfer without buffering whole file in RAM | **PASS (design + 32 MiB run)** | streamed upload/download; sustained 2 GB test **NOT RUN** |
| Backup integrity and selected-file restore | **PASS** | backup suite with disposable data |
| Update requires review; OS untouched | **PASS (prototype)** | no updater is implemented; Update Centre is review-only |
| Optional integration failure does not stop core services | **PASS (design)** | App Garden reports unavailable host services without blocking other pages |
| Restart, network interruption, refresh recovery | **PARTIAL** | job records survive refresh; service restart/network loss **NOT RUN** |
| RAM/CPU on the Orange Pi | **NOT RUN** | see [benchmarks.md](benchmarks.md) |
| HTTPS reverse proxy with a real certificate | **NOT RUN** | template only |
| Real USB hotplug and mount/unmount/eject | **NOT RUN** | requires Linux + helper |
| Package install/remove and service control | **NOT RUN** | requires a systemd host |

These **NOT RUN** rows are hardware acceptance work. They must pass on the
target before this build is called production-ready.

## Hardware acceptance procedure (Orange Pi)

Run on a disposable USB stick and a disposable data directory. Do not run
these against a drive that contains the only copy of anything.

1. **Baseline inventory.** Record `uname -a`, `cat /etc/os-release`,
   `lsblk -o NAME,SIZE,FSTYPE,UUID,PARTUUID,MOUNTPOINTS`, `free -m`, and the
   installed `util-linux`, `psutil` and kernel filesystem modules.
2. **Helper health.** `systemctl status aurora-api aurora-helper`, then
   `sudo -u aurora /usr/lib/aurora/aurora-helper status --json`. Confirm the
   socket is `0660 root:aurora` and that a non-aurora user is rejected.
3. **Empty state.** Open Storage with no USB attached; confirm zero devices,
   no mount attempt, and an honest empty state.
4. **Unapproved hotplug.** Insert the stick; confirm it appears unmounted and
   cannot be mounted until approved. Reboot and confirm it stays unmounted.
5. **Approved mount.** Approve read-only, mount, read a file in Vault, then
   unmount. Confirm the mountpoint is removed and no data was written to the
   device.
6. **Busy unmount.** Hold a file open and try to unmount; confirm a clear
   failure without `--force`.
7. **Changed identity.** Approve a device, swap in a different USB stick, and
   confirm the old approval does not mount the new device.
8. **Disconnect during copy.** Start a large copy, pull the stick, and confirm
   the job fails/partial with no unrelated volume affected.
9. **Metrics.** Compare CPU, memory, network and uptime with `top`, `free`,
   `/proc/net/dev` and `uptime`. If a sensor is absent, confirm the UI says
   unavailable rather than zero.
10. **Backup/restore.** Back up a small folder, verify checksum, restore a
    filtered file into a new folder, compare bytes, then delete the archive.
11. **Services.** Install one allowlisted package from App Garden, inspect its
    journal, restart it from Observatory, then remove it.
12. **Recovery.** Follow [recovery.md](recovery.md) on a spare install or VM;
    record the actual time to restore service and data.
13. **Benchmarks.** Repeat the measurements in [benchmarks.md](benchmarks.md)
    on the board and replace the development numbers with measured ones.

Record each result as PASS / FAIL / NOT RUN with the command output and the
date. Do not infer a pass from a UI state alone.

## Known gaps

- Automated axe-core scans cover WCAG 2 A/AA contrast, names, landmarks and
  semantics. The keyboard test covers nav order, palette access and the
  notification drawer, but neither replaces manual screen-reader testing or a
  control-by-control keyboard audit of every page.
- The browser suite and accessibility scans run headless Chromium only; Firefox
  and WebKit are not covered.
- The helper socket suite is skipped on Windows and has not yet executed on
  this development machine. Linux CI is configured to run it.
- There is no authentication, so there is nothing to rate limit; access
  control depends entirely on the network the Pi is connected to.
- The helper and mount paths have only been unit-tested on Windows. Linux
  execution is unverified.
- Hardware hotplug, systemd package operations and HTTPS are unverified.
- Performance on a 2 GB board is unmeasured. Development numbers are in
  [benchmarks.md](benchmarks.md) and must not be presented as target numbers.
