# API reference

Base path: `/api/v1`. Interactive OpenAPI is served at `/api/v1/docs` and the
machine schema at `/api/v1/openapi.json` when the API is running.

All responses are JSON unless noted. Errors use:

```json
{ "error": { "code": "invalid_path", "message": "That path is not available." } }
```

## Access model

There is no authentication in this build. Every request is handled as the
single local administrator, so no cookie, token or header is needed. There are
no `/auth/*` routes left.

Origin checks still reject cross-origin writes and `sec-fetch-site:
cross-site`, so another website cannot drive the API through your browser.
Anything that can reach the port directly is trusted; keep Aurora on a private
network.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/status` | App name/version, local user, demo mode, bind and HTTPS flags |
| GET | `/status/bar` | Top status bar poll: server time, Wi-Fi (`connected`, `interface`, `address`, `ssid`, `label`), battery (`present`, `percent`, `charging`, `label`) and Chronicle (`connected`, `status`, `message`, `label`, `attempts`) |

## System

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/system/summary` | Host, live metrics, storage summary, active jobs, recent audit, capabilities |
| GET | `/system/history?range=1h\|6h\|24h` | Bounded metric history (max 180 points) |
| GET | `/system/processes?limit=25` | Top processes by CPU |
| GET | `/system/services` | systemd units with state and curated app id |
| POST | `/system/services/{unit}/restart` | Restart a curated service only |
| GET | `/system/network` | Addresses and interface counters |
| GET | `/system/info` | Platform, uptime, data paths |
| GET | `/system/health` | Small unauthenticated probe for scripts: database, sampler, helper |
| GET | `/system/self-check` | Fuller read-only verdict list (paths, space, migrations, workers, push) shown in Settings |
| GET | `/system/logs?level=&q=&page=&per_page=` | Redacted, paginated Aurora log |

## Weather (opt-in)

Off by default. Nothing is fetched until the owner enables the Home weather
widget and picks a place; the forecast comes from Open-Meteo, which needs no
account or key, and a reading is cached for ten minutes.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/weather` | Cached current conditions and three daily highs/lows, or why it is unavailable |
| GET | `/weather/search?q=` | Resolve a place name to coordinates (runs only when asked) |

`GET /weather` answers `{ "enabled": false, "reason": … }` when the widget is
off, and `{ "available": false, "error": … }` with HTTP 200 when it is
configured but the service cannot be reached — a forecast that is missing is a
state to show, not a failed page.

## Xander (assistant)

The briefing is assembled from live metrics, storage state, notifications and
the audit log, and needs no model. The conversation requires an
OpenAI-compatible endpoint configured on the server (`AURORA_XANDER_KEY`,
`AURORA_XANDER_BASE_URL`, `AURORA_XANDER_MODEL`). A loopback base URL — Ollama,
llama.cpp, LM Studio — needs no key and is reported as `"local": true`; a
remote endpoint without a key is refused with `409 not_configured` instead of
pretending. Xander has no route
that executes anything — it reads a snapshot and answers.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/xander` | Setup state, stored conversation, briefing and limits |
| GET | `/xander/briefing` | Rebuild the briefing from current data (no model) |
| POST | `/xander/messages` | Ask one question; stores the turn and returns the history |
| DELETE | `/xander/messages` | Clear the local transcript |

The key is read from the server environment only, is never returned by any
route, and is excluded from configuration exports and audit details.
| GET | `/system/journal?unit=&lines=` | journalctl for an allowlisted unit |
| GET | `/system/audit?page=&per_page=` | Audit history |

Fields that a sensor does not expose are `null` and listed in
`metrics.sample.unavailable`; they are never reported as zero.

## Storage

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/storage` | Volumes, totals, mount support, platform, policy, ignored-device report (`?fresh=1` bypasses the discovery cache) |
| GET | `/storage/devices` | Discovery only |
| GET | `/storage/policy` | Stored device records and auto-mount candidates |
| POST | `/storage/devices/{stable_id}/approve` | Kept for older clients; 1.0.7 has no approval step (read-only, label and role are still stored) |
| POST | `/storage/volumes/{stable_id}/mount` | Validated mount; helper re-reads identity. No approval record is needed; a drive already mounted by the system is used where it is |
| POST | `/storage/volumes/{stable_id}/library` | One tap: make this connected drive the Aurora Library and the Vault. Uses a desktop mount where it is when Aurora can read and write it; otherwise releases the desktop mount and mounts the drive under Aurora's mount root, then repairs ownership. Refuses internal disks and a busy desktop mount |
| POST | `/storage/volumes/{stable_id}/adopt` | Internal recovery used by `/library`: release a mount under `/media`, `/run/media` or `/mnt`, then mount under Aurora's mount root. Never called by the watcher on its own |
| POST | `/storage/volumes/{stable_id}/unmount` | Graceful unmount; busy is refused |
| POST | `/storage/volumes/{stable_id}/eject` | Only when supported and unmounted |
| POST | `/storage/volumes/{stable_id}/access` | `{"read_only": false}` — change the mode, remounting the drive to match |
| POST | `/storage/volumes/{stable_id}/grant-access` | `{"recursive": false}` — give the service user ownership of a mounted drive (ext4/xfs/btrfs/f2fs) |
| GET | `/storage/events?limit=50` | Storage event log, newest first (`connected`, `disconnected`, `mount_lost`, `access_changed`, `space_low`, `settings`, `auto_mount`, `check`) |
| GET | `/storage/settings` | `automount_enabled`, `auto_repair_enabled`, `allow_local_writes` |
| POST | `/storage/settings` | Save one or more of those booleans; backs up the previous configuration first |
| POST | `/storage/volumes/{stable_id}/auto-mount` | `{"auto_mount": false}` — per-drive choice saved by stable id |
| POST | `/storage/config/backup` | Save the drive configuration (volumes, settings, readable `/etc/fstab`) under `backups/storage-config/` |
| GET | `/storage/diagnostics` | Read-only checks, clear recommendations, kernel log lines, filesystem drivers, health, configuration backups |
| POST | `/storage/check` | Run the lightweight storage check now and return the report |

`GET /storage` also returns `library_drive` (the stable id chosen with `/library`, empty when none) and `is_library` on each volume. A detected plug-in drive (removable, hotplug, USB or SD transport) is mounted read/write automatically by a background watcher, with no approval or take-over step; a mounted drive keeps its row in SQLite because the helper re-reads it before every mount. A drive the system already mounted is used where it is and listed as `mounted`; the watcher leaves such a mount alone. An ownership repair runs by itself when the service user cannot write to a drive under Aurora's mount root. `unmount` and `eject` are offered only for mounts under Aurora's mount root and tell the watcher to leave that drive alone until it is unplugged or mounted again. Internal disks and system devices are never mounted.

1.0.10 keeps the mount path saved for each drive identity (`mount_path`), so the same UUID mounts at the same place after a reboot or a label edit. `GET /storage` adds `settings`, `support` (ext4, FAT32, exFAT, NTFS driver availability), `expected_drive`, `monitor`, and `health` on each volume (`supported`, `passed`, `summary`, temperature, power-on hours, faults; USB bridges without SMART answer `supported: false` with the reason). Health is read through the helper's read-only `storage.health` action (SMART) and cached; recent kernel lines come from the read-only `storage.kernel_logs` action. A background monitor records connect/disconnect/low-space events and runs a check every five minutes. Every Vault write verifies the kernel mount table through `/proc/self/mountinfo`; a missing drive returns `409 drive_not_mounted`, and writes to the local system library while an external drive is configured or was last mounted return `409 system_storage_blocked` unless `allow_local_writes` is true. The older policy body is still accepted:

```json
{ "approved": true, "auto_mount": true, "read_only": false, "label": "Studio SSD", "role": "media" }
```

Stable ids look like `fs:<uuid>`, `part:<partuuid>`, `disk:<serial>` or, on the
Windows development host, `win:<hash>`. They are never `/dev/sdX` paths.
There is no format, partition, erase or repair endpoint.

Each mounted volume also carries an `access` object: whether Aurora's own process
can read and write it, and the reason when it cannot. `mounted` is a state, not
a promise — the Vault writes as the unprivileged service user, and a drive
formatted on another machine can arrive owned by a uid that is not Aurora's.

```json
{
  "access": {
    "checked": true, "read": true, "write": false,
    "owner": "pi (1000) : pi (1000)", "mode": "0755",
    "service_user": "aurora (998)", "path": "/mnt/aurora/drives/SERIOUSDRIV",
    "reason": "Aurora can read this drive but not write to its top folder: ... This drive is read-only for Aurora. Use for Aurora Library lets Aurora manage it and give Aurora ownership of the drive's folders."
  }
}
```

`write: false` with `read: true` on an otherwise healthy mount is almost always
ownership, and `grant-access` is the repair: the helper changes only the owner
(and adds the owner bits) of the mount point — or of the whole tree with
`"recursive": true` — and never follows a symlink out of the drive.

`/storage` reports `scope` (always `media`: plug-in mass storage is the only
rule there is) and each volume's `capabilities`. A volume the system already
mounted is listed as `mounted` (or `read-only`) and counts in `mounted`;
`mounted_external` counts how many of those are outside Aurora's mount root:

```json
{
  "scope": "media",
  "mounted": 1,
  "mounted_external": 1,
  "volumes": [
    { "display_name": "STICK", "state": "mounted", "mountpoint": "/media/pi/STICK",
      "capabilities": { "mount": false, "unmount": true, "adopt": false, "eject": true } }
  ]
}
```

Discovery is plug-in mass storage only, and that is not configurable: there is
no setting that widens it. Both listing endpoints carry a `discovery` object
that states the rules and reports what the last scan ignored or left out, so a
drive missing from the list is explainable rather than mysterious:

```json
{
  "count": 10,
  "mass_storage_only": true,
  "filtered_count": 1,
  "filtered": [
    { "kind": "internal disk, not a plug-in drive", "count": 1, "examples": ["nvme0n1"] }
  ],
  "groups": [
    { "kind": "loop device (disk image)", "count": 8, "examples": ["loop0", "loop1", "loop2", "loop3"] }
  ],
  "policy": "Mass storage only, and only the kind you plug in: USB drives, SD/eMMC cards ...",
  "scope_policy": "Only plug-in mass storage is listed: USB drives, SD/eMMC cards ... Internal disks are never listed ..."
}
```

Loop devices, RAM and zram, device-mapper layers (LVM/encryption), software RAID
arrays, network block devices and optical drives are excluded, along with every
partition below them. An unknown device class is excluded rather than guessed at,
so a new kernel device type can never appear as a mountable volume. An internal
disk that is not removable and not mounted under a media root is left out as
well and reported under `filtered`: a fixed disk is not something you plug in.
A partition stays with its disk, and a partition of a removable disk is treated
as removable even when the kernel reports it as fixed.

### Growth and space

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/storage/growth?days=30` | Daily fullness per location, with a slope and a projected full date |
| POST | `/storage/growth/record` | Take today's reading now instead of waiting for the hourly tick |

One reading per location per day is kept for 180 days. The projection is a
least-squares line over the readings that exist: fewer than two days of
readings yields `days_until_full: null` and a `basis` that says why, and a flat
or falling line is reported as `growing: false` rather than a negative date.

```json
{
  "days": 30,
  "recorded_today": true,
  "roots": [
    { "root_id": "library", "name": "Aurora Library",
      "points": [{ "day": "2026-10-30", "total": 255000000000, "used": 222000000000, "free": 32000000000 }],
      "latest": { "day": "2026-10-30", "used": 222000000000, "free": 32000000000 },
      "growing": true, "per_day": 900000000, "days_until_full": 35, "full_on": "2026-12-04",
      "basis": "2 readings over 2 day(s)" }
  ]
}
```

## Focus Mode

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/focus?days=14` | Today, a per-day history, the last 40 sessions, the streak and totals |
| POST | `/focus/sessions` | Record one finished session |
| POST | `/focus/clear` | Delete the whole focus history (the owner's own record) |

`kind` is `focus`, `short-break` or `long-break`; `minutes` and `planned_min`
are whole minutes up to 300. The two numbers are stored as reported, so a
session that was stopped early reads "12 of 25" instead of being rounded into
something it was not; only a completed session counts towards the streak. Days
are grouped by the device's local calendar rather than UTC, so a session that
ends at 00:30 belongs to the day the person was working.

```json
{ "kind": "focus", "minutes": 25, "planned_min": 25, "completed": true,
  "task": "Wiring the drives", "started_at": "2026-10-31T05:20:00Z" }
```

The preset lengths and the daily goal are ordinary settings —
`focus.focus_min`, `focus.short_min`, `focus.long_min`, `focus.daily_goal` and
`focus.ambient` — so they are validated by `PATCH /settings` like every other
value.

## Notebook

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/notebook` | Tree, flat page list, tags, trash, word count and limits in one response |
| GET | `/notebook/search?q=` | Title, body and tag search with a match excerpt (minimum two characters) |
| GET | `/notebook/pages/{id}` | One page with its ancestor breadcrumb, its `[[links]]`, unresolved references and backlinks |
| POST | `/notebook/pages` | Create a page, optionally under `parent_id` and/or from a `template` id |
| POST | `/notebook/daily` | Today's journal page (or `{"day": "YYYY-MM-DD"}`), created under Journal if it is new |
| PATCH | `/notebook/pages/{id}` | Update any of title, body, icon, pinned, tags; `rev` is required for a safe write |
| POST | `/notebook/pages/{id}/move` | Reparent and/or reorder; a page cannot move inside itself |
| POST | `/notebook/pages/{id}/duplicate` | Copy a page and its tags |
| GET | `/notebook/pages/{id}/revisions` | The kept versions of a page, newest first, with a preview of each |
| GET | `/notebook/pages/{id}/revisions/{rev}` | One kept version in full |
| POST | `/notebook/pages/{id}/revisions/{rev}/restore` | Write an older version back, as a new version |
| POST | `/notebook/pages/{id}/export` | Write the page as a `.md` file into the library's Notes folder |
| POST | `/notebook/import` | Add a page per markdown file in one library folder, skipping what was already imported |
| DELETE | `/notebook/pages/{id}` | Move a page and its subpages to the Notebook trash |
| POST | `/notebook/pages/{id}/restore` | Restore that subtree; a page whose parent is still trashed returns at the top level |
| POST | `/notebook/pages/{id}/purge` | Delete permanently; requires `{"confirm": true}` |

Content is markdown stored verbatim: the server never renders or sanitises it,
the browser does that with a sanitiser. Writes are optimistic — send the `rev`
you loaded and a stale one is refused rather than overwriting:

```json
{ "rev": 4, "title": "Home network plan", "body": "## Router\n", "tags": ["home"] }
```

```json
{ "error": { "code": "stale_revision", "message": "This page changed in another tab or device. Reload it before saving." } }
```

Limits are explicit and explained in the error: title 200 characters, body
512 kB, 20 tags of 32 characters, 5000 pages. `PATCH` refuses an empty update,
`purge` refuses without the confirmation flag, and a malformed or unknown page
id is a `400`/`404` rather than a lookup.

Export lands in `Notes/` inside the library and records the path on the page,
so re-exporting updates the same file; a title clash with another page gets a
`-2` suffix instead of overwriting a note. Editing a page afterwards clears
that record, which is how the interface knows the file on disk is behind.

## Jobs

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/jobs?limit=&kind=` | Persistent job list |
| GET | `/jobs/{id}` | State, progress, result, error |
| POST | `/jobs/{id}/cancel` | Cooperative cancel; may refuse a critical stage |

## Chronicle (Android companion)

Mounted at `/api/chronicle/v1` (its own prefix, not under `/api/v1`). These
routes let the Chronicle Android app back up photos and files, verify them, and
browse the archive. Access matches the rest of Aurora: one local administrator
on the trusted LAN, no login. The app sends its device token as
`Authorization: Bearer ...`; Aurora records the device at pairing. Set
`AURORA_CHRONICLE_PAIR_CODE` in the server environment to require a specific
pairing code; when it is unset, any non-empty invite code pairs a device.

Aurora finds Chronicle by itself: a paired phone counts as connected while it
calls the API, and a background loop probes localhost, remembered peer
addresses, ARP neighbours and mDNS-advertised `_chronicle._tcp` services for
`/api/chronicle/v1/health` with a different `serverId`. No peer address is
typed into Aurora. While Chronicle is absent the state says so and the loop
keeps trying (every 8 seconds).

Same-Wi-Fi pairing (1.0.9): the unpaired Chronicle app finds Aurora by mDNS
(`_aurora._tcp`, `_chronicle._tcp`, announced by the API as the ordinary
service user, or by Avahi when its service file is active) or by a typed
address such as `http://homecloud.local:8788` or `http://<pi-ip>:8788`. Its
poll of `GET /pair-request` creates a short-lived (10 minute) one-time request
with `source: "phone"` and `approved: false` when no paired phone is online
and the last request was not declined in the past 45 seconds. The Aurora
Chronicle page polls `GET /pair-request/incoming`, shows the phone request with
**Accept phone** / **Decline**, and Accept calls `POST /pair-request/accept`.
Until accepted, `POST /devices/pair` with the request token returns
`409 pair_request_pending` with a clear message; after Accept it issues the
device token with no invite code. `POST /pair-request` sends a fresh
preapproved (`source: "dashboard"`) offer from the page. Manual pairing with a
typed invite code still works. Accepted phones are remembered in
`chronicle_devices`: each API call with `Authorization: Bearer <deviceToken>`
marks the phone online, so it reconnects with no new request and no second
Accept. If `AURORA_CHRONICLE_PAIR_CODE` is set, its code is still required
(`codeRequired: true`).

1.0.11 makes one-tap LAN pairing work again: when `AURORA_CHRONICLE_PAIR_CODE` is not set, a phone's `GET /pair-request` request is preapproved (`approved: true`, `requiresApproval: false`) and `POST /devices/pair` with its token succeeds at once. When a pairing code is set, the request waits for owner Accept and the code. An unapproved phone request left from an earlier version is auto-approved on its next valid pair attempt when no code is set. `GET /health` now returns a stable discovery block: `apiBase`, `port`, `urls` (raw LAN IP first, then `<hostname>.local` and `homecloud.local`), `hostnames`, and `pairing` (`required`, `mode` = `lan` or `code`, `inviteHint`). `/status` also lists `homecloud.local`. Every pair attempt writes a `chronicle.pair` log line (`attempt`, then `ok` or `rejected`) with caller IP, label, platform, app version, whether a request token or invite was sent, and the error code/message; invite codes, pair tokens and device tokens are never logged. Malformed pair bodies (422) are logged too.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Service identity plus the stable discovery block (`apiBase`, `port`, `urls`, `hostnames`, `pairing`) for the pairing check (no auth) |
| GET | `/status` | Auto-connect state: `connected`, `status`, `mode`, `device`, `message`, `attempts`, `checkedAt`, `urls`, `pairing`, `discovery` (mDNS hostnames, service types, port, whether the responder is advertising) (no auth) |
| POST | `/status/check` | Run a discovery and presence check now; returns the same shape |
| GET | `/devices` | Paired devices with `online`, `lastSeenAt` and `lastIp` |
| POST | `/devices/{id}/revoke` | Forget a paired device |
| GET | `/capabilities` | Server ID/name, features, chunk limit (4 MiB), disk totals (of the preferred drive when one is connected) |
| GET | `/drives` | Connected drives that can take uploads, preferred drive first: `{drives: [{id, label, preferred, readOnly, writable, totalBytes, freeBytes}], preferred, configuredNames}` |
| GET | `/pair-request` | Phone polls for an open pair request; creates a `source: "phone"` request when needed (no auth). Optional query: `deviceLabel`, `platform`, `appVersion`. Returns `pending`, `requestId`, `pairToken`, `state`, `reason`, `source`, `deviceLabel`, `platform`, `appVersion`, `requesterIp`, `approved`, `approvedAt`, `requiresApproval`, `expiresAt`, `codeRequired`, `paired`, `connected` |
| GET | `/pair-request/incoming` | Latest open request for the Aurora page; never creates one |
| POST | `/pair-request` | Send a fresh preapproved request from the Aurora page (`source: "dashboard"`) |
| POST | `/pair-request/accept` | Aurora owner accepts a request `{requestId}`; returns `{ok, approved, ...request}`. Only needed when a pairing code is set; pairing an unapproved `phone` request with a code configured is `409 pair_request_pending` |
| POST | `/pair-request/decline` | Decline `{requestId}`; `pending` stays false for 45 seconds |
| POST | `/devices/pair` | Body `{inviteCode, deviceLabel, platform, appVersion, requestId?, pairToken?}`; the request token replaces the invite code for same-Wi-Fi pairing. With no pairing code the phone request is already accepted; with a code it needs owner Accept and the code. Returns `deviceId`, `deviceToken`, `requestId` |
| GET | `/items?parentId=&cursor=&query=&filter=&limit=` | Items; `filter` is `image`, `video`, `folder` or `file`. Photo/video and search requests cover the whole archive; a plain listing covers one folder |
| GET | `/items/{id}/content` | Original bytes (files only) |
| GET | `/items/{id}/thumbnail` | JPEG thumbnail for an image item |
| PATCH | `/items/{id}` | Rename, move or set tags; `revision` guards against stale writes |
| POST | `/folders` | Create folder `{name, parentId}` |
| POST | `/uploads` | Start a chunked upload `{name, parentId, sizeBytes, mimeType, sha256, idempotencyKey, driveId?}`. `driveId` picks a connected drive (from `/drives`); omitted means the preferred drive. Returns `uploadId`, `acknowledgedOffset`, `expiresAt`, `driveId`, `driveLabel` |
| PUT | `/uploads/{id}/chunk?offset=N` | Append raw bytes at the acknowledged offset (4 MiB max per chunk) |
| GET | `/uploads/{id}` | Upload state and acknowledged offset (resume) |
| POST | `/uploads/{id}/commit` | Re-hash the stored bytes and commit; `verified: true` only when the SHA-256 matches. Returns `itemId`, `verified`, `sizeBytes`, `sha256`, `driveId`, `driveLabel` |
| POST | `/trash` / `/restore` | Soft delete / restore one item `{itemId}` |
| DELETE | `/items/{id}` | Soft delete one item (REST alias), 1.0.18 |
| POST | `/trash/empty` | Delete Aurora's own copies of trashed items |
| DELETE | `/trash` | Delete Aurora's own copies of trashed items (REST alias), 1.0.18 |
| GET `/albums`, POST `/albums`, POST `/albums/{id}/items` | Album list, create `{name}`, add an existing item `{itemId, order}` |

Uploads go to a connected drive only. At start, Aurora chooses the drive named
by `driveId`, or the preferred drive when it is omitted (the first connected
drive whose label matches `storage.preferred_drives`, `CHILLDRIVE` by default).
It switches into that drive first: the part file is written to
`<drive mount>/Chronicle/.aurora-<upload id>.part`, and after the full SHA-256
matches the digest the phone sent, the file is moved to `<drive mount>/Chronicle/`
under the phone's file name (a free name such as `photo (2).jpg` when it is taken).
No upload is written to the Aurora data folder or to another drive. With no drive
connected, `POST /uploads` is refused with `409 no_drive`; an unknown drive is
`409 drive_not_connected`, a read-only or unwritable drive is `403 drive_read_only`,
and a drive removed mid-upload is `409 drive_disconnected`. Items carry `driveId`
and `driveLabel`; items uploaded before 1.0.5 keep their old location under
`<data_dir>/chronicle/files/<item_id>` and stay readable. The phone never sends
a filesystem path. The server never deletes or edits the phone's originals, and
it creates no public links. Errors use Aurora's usual `{"error": {"code", "message"}}`
shape; a checksum mismatch is `409 checksum_mismatch`, a wrong chunk offset is
`409 offset_mismatch`, and an incomplete commit is `409 incomplete_upload`.

## Vault

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/files/roots` | While a USB drive is detected: the connected plug-in drives only, each with capacity; the system library is not listed. With no drive: the library. `preferred` names the root the Vault opens on: the first drive whose label matches `storage.preferred_drives` (default `CHILLDRIVE`), else the first connected drive, else `library`. While a drive is connected, Vault routes called with `root_id=library` act on the preferred drive |
| GET | `/files/list?root_id=&path=&page=&sort=&order=&q=` | Paginated listing; `q` filters the folder it is given |
| GET | `/files/search?root_id=&path=&q=&limit=` | Recursive name search under a location, newest caps reported as `truncated` |
| GET | `/files/content-search?root_id=&path=&q=&limit=` | Read inside text files and return the matching lines |
| GET | `/files/duplicates?root_id=&path=&min_bytes=&limit=` | Identical files, proven by full hash, with the space they waste |
| GET | `/files/inventory?root_id=&path=&largest=&folders=` | On-demand space audit: biggest files and heaviest folders |
| GET | `/files/stat` | One entry |
| GET | `/files/preview` | UTF-8 text preview, bounded |
| GET | `/files/download` | Streamed attachment |
| GET | `/files/raw` | Inline safe media/document preview with sandbox CSP |
| POST | `/files/upload` | Multipart, streamed to a temp file then renamed |
| POST | `/files/mkdir` | New folder |
| POST | `/files/rename` | Rename within a folder |
| POST | `/files/delete` | Trash by default; permanent requires explicit flag |
| POST | `/files/transfer` | Queue copy/move job across roots |
| GET | `/files/trash` | Per-volume recycle entries |
| POST | `/files/trash/restore` / `/files/trash/empty` | Recovery / empty |
| GET/POST | `/files/favourites` | Per-user-style shortcuts (single-admin prototype) |
| GET | `/files/capacity` | Free space for a root |

All paths are resolved server-side against a known root. Absolute paths,
traversal, NUL bytes and symlinks escaping the root are rejected. The recursive
search, the content search, the duplicate scan and the space audit stay inside
the location they are given: they never enter the trash, never follow a
symlinked directory, and stop at a documented cap (`truncated: true`) rather
than walking a volume indefinitely.

The three offline readers are bounded separately, because each one costs
something different:

- **Names** stop at 40,000 entries visited and 500 results.
- **Contents** read at most 400 files, 32 MiB in total and 512 kB of any one
  file, skip anything holding NUL bytes, and report `skipped_binary`,
  `skipped_large`, `read` and `bytes_read` beside the hits.
- **Duplicates** look at 40,000 files, head-hash 4,000 candidates and fully
  hash 400 before they stop; a group is only reported once whole-file SHA-256
  digests match, so two files that merely start the same are never called
  copies.

```json
{
  "query": "attic",
  "count": 2,
  "read": 8,
  "bytes_read": 5010,
  "skipped_binary": 1,
  "truncated": false,
  "entries": [
    { "path": "Checks/notes.txt", "folder": "Checks", "name": "notes.txt",
      "matches": [{ "line": 3, "text": "The attic server hums quietly." }] }
  ]
}
```

## Backups

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/backups` | Archives and destinations |
| POST | `/backups` | Queue an archive job |
| GET | `/backups/{id}` | Metadata |
| POST | `/backups/{id}/verify` | SHA-256 + archive readability |
| GET | `/backups/{id}/contents?limit=&q=` | Read-only listing of what the archive holds |
| POST | `/backups/{id}/rehearse` | Extract a sample into a scratch folder, compare it with the manifest, discard it |
| GET | `/backups/retention` | What the retention policy would remove, before anything is removed |
| POST | `/backups/retention` | Apply that policy now and delete the listed archives |
| POST | `/backups/{id}/restore-preview` | List entries and issue confirmation token |
| POST | `/backups/{id}/restore` | Confirm with token; extract into a new folder |
| DELETE | `/backups/{id}` | Remove the archive file and row |

## Apps

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/apps` | Curated catalogue with checks, real install/unit state |
| GET | `/apps/{id}` | One catalogue entry |
| POST | `/apps/{id}/{install\|remove\|start\|stop\|restart}` | Fixed actions only |
| GET | `/apps/{id}/logs` | Journal lines for its unit |

Entries that serve their own page carry a `web_ui` block; the dashboard builds
the address from the host you are reading it on, so `aurora.local` stays
`aurora.local` and a `127.0.0.1` session stays local:

```json
{
  "id": "jellyfin",
  "category": "Media",
  "unit": "jellyfin.service",
  "web_ui": { "port": 8096, "path": "/web/", "label": "Jellyfin" }
}
```

The same response carries `categories` for the filter chips. The catalogue
covers sharing, access, sync, media, network, security, storage, containers,
databases, downloads, music, printing, web, monitoring, backup, hardware and
utility entries. Every `package` is in the helper's `PACKAGE_ALLOWLIST` and
every `unit` in its `SERVICE_ALLOWLIST`; `tests/test_apps_catalogue.py` fails
if either list drifts, in both directions, so an entry can never look
installable and then be refused at the last step.

## Notifications, settings, automation, nature

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/notifications?unread=&limit=` | Local history |
| POST | `/notifications/read` | Mark ids or all read |
| DELETE | `/notifications/{id}` | Delete one |
| GET | `/settings` | Non-secret values, schema, runtime paths |
| PATCH | `/settings` | Validated allowlisted keys only (a `url` key must be http(s); `storage.discovery_scope` is no longer a setting) |
| GET | `/settings/network` | Network detail and exposure notes |
| GET | `/settings/export` | Config JSON, no secrets |
| GET | `/settings/compatibility` | Host compatibility checks |
| POST | `/settings/push/test` | Send one test message to the configured push topic |
| GET | `/automation` | Rules, kinds, context |
| POST | `/automation` | Create/update a validated rule |
| DELETE | `/automation/{id}` | Delete a rule |
| POST | `/automation/{id}/run` | Run now |
| GET | `/nature` | Appearance prefs, presets, wallpapers |
| POST | `/nature/preferences` | Validated appearance updates |
| POST | `/nature/wallpapers` | Validated image upload |
| GET | `/nature/wallpapers/{name}?variant=full\|thumb` | Image / cached thumbnail |
| DELETE | `/nature/wallpapers/{name}` | Remove image and thumbnail |

## Example calls

```bash
curl http://127.0.0.1:8788/api/v1/system/summary

curl -X POST http://127.0.0.1:8788/api/v1/files/mkdir \
  -H 'Content-Type: application/json' \
  -d '{"root_id":"library","path":"","name":"Photos"}'
```

## Status codes

- `400` invalid input or path
- `403` cross-origin write, read-only location, unsafe state
- `404` unknown job/backup/volume/app
- `409` conflict (busy, exists, mount refused)
- `413` upload exceeds the configured limit
- `503` discovery or helper unavailable

## Sports tracker (Personal Hub)

Real dated rows in `hub_sport_sessions`, local dates and start times, no account.
A manual session has no route, so it has no map and no splits and says so.
Point timestamps are epoch milliseconds; GPX times are converted on import.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/hub/sport/overview?today=YYYY-MM-DD` | Weekly goal ring and streak, month totals, 7-day and 12-week distance, personal records, totals, history |
| GET | `/hub/sport/sessions?limit=` | Session summaries, newest first |
| POST | `/hub/sport/sessions` | Record a manual or GPS session |
| GET | `/hub/sport/sessions/{id}` | One session with route and splits |
| GET | `/hub/sport/sessions/{id}/gpx` | GPX 1.1 export (409 `no_route` when the session has no track) |
| POST | `/hub/sport/import-gpx` | Import a GPX track as a new session |
| DELETE | `/hub/sport/sessions/{id}?confirm=true` | Delete one session (400 `confirmation_required` without confirm) |

`POST /hub/sport/sessions` accepts `activity` (`run`, `walk`, `cycle`, `gym`),
`date` (`YYYY-MM-DD`), `started_at`, `distance_m`, `duration_s`, `moving_s`,
`elevation_gain_m`, `notes` and `route` (`[{lat, lng, t, acc, alt}]`). A route
with at least two points is stored as a GPS session; distance, moving time
(stopped time removed), climb and splits are then read from the route.

```json
{ "activity": "run", "date": "2026-12-16", "started_at": "2026-12-16T07:30:00",
  "distance_m": 5000, "duration_s": 1500, "notes": "Evening loop" }
```

Splits are returned in `splits.km`, `splits.m400` and `splits.m100`, each row
with `distance_m`, `duration_s`, `pace_s` and `partial`. `best_1km`, `best_5km`
and `best_400m` records come only from real routes and are `null` until one exists.
Calories are an estimate from activity MET, moving time and `sport.weight_kg`
(default 70). `sport.weekly_goal_km` (default 20) sets the weekly ring.

## Wireless updates

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/updates` | Current and last good version, version on disk, pending update, history, repo, install folder, `restart` readiness, `last_error` |
| GET | `/updates/check` | Read the latest published GitHub Release of `ithig124-hub/AuroraOS` (Releases API, public, no token needed); falls back to `main/VERSION` only when the repo has no releases; changes nothing locally; failures include a `fix` command |
| GET | `/updates/diagnostics` | Running and on-disk version, service state, NoNewPrivileges, drop-ins, listeners, permissions, restart readiness, last error, history, watchdog log and a plain `text` block for the Copy diagnostics button |
| POST | `/updates/apply` | `{"confirm": true, "version": "1.0.4"}` — preflight restart + write checks, download the release ZIP asset, validate, snapshot, swap file contents, start watchdog, restart; errors carry `code`, `message` and `fix` |
| POST | `/updates/restart` | Restart `aurora-api` now through the narrow sudo rule (`sudo -n /usr/bin/systemctl --no-block restart aurora-api.service`); runs the command and returns `503 restart_unavailable` with the cause and `fix` when it is refused |
| POST | `/updates/rollback` | Restore the snapshot of the previous version now |
| POST | `/updates/token` | `{"token": "github_pat_..."}` saves an optional GitHub token (owner-only, in `<data_dir>/updates/github-token`) for a private fork; `{"token": ""}` clears it |

`GET /updates` also reports `releases_url`, `api` (the Releases API URL),
`restart_configured`, `restart` (`configured`, `command`, `sudo_present`,
`ready`, `reason`, `fix`) and `token_configured`. Error replies from the update
routes are `{"error": {"code", "message", "fix"}}`; `fix` is one command the
owner can run on the Pi.

The update asset must be a ZIP named `ODYSSEY-AuroraOS-<version>.zip` when
present (otherwise the first ZIP asset of the release is used).
`deploy/aurora-api.service` no longer sets `NoNewPrivileges=yes`, because that
blocked the sudo restart; `deploy/update.sh` writes `/etc/sudoers.d/aurora-update`
root-owned 0440 (checked with `visudo -cf` and verified as the service user)
allowing only that one restart command.

Before anything is downloaded, `/updates/apply` proves that the service can
restart itself (the sudo rule is checked with `sudo -n -l`) and that the service
user can write `backend`, `migrations`, `frontend/dist` and `VERSION`. A failure
blocks the update with nothing changed. The swap and the rollback replace the
*contents* of those folders instead of deleting the folders themselves, because
`/opt/aurora` is root-owned on the Pi and the unprivileged service cannot remove
its children. If `_request_restart` fails, the snapshot is restored at once and
`restart_failed` is returned with the cause and `fix`. The watchdog is started
from the snapshot's old backend, so it can still roll back when the new backend
cannot be imported.

## Google Drive

Mounted at `/api/v1/gdrive`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/status` | Setup/connection state, account, remembered `CHILLDRIVE` folder id, callback URLs for the web page, `chunkSize` |
| POST | `/config` | `{"clientId", "clientSecret", "mode": "auto"\|"web"\|"desktop"}` — stores an owner-only Google OAuth client (0600) |
| POST | `/connect` | `{"mode": "web"\|"desktop"}` — returns the Google sign-in URL (OAuth 2.0 + PKCE, scope `https://www.googleapis.com/auth/drive`) |
| GET | `/callback` | Google redirect target; exchanges the code, then redirects to `/#/gdrive?gdrive=connected` or `?gdrive=error&message=...`. Does not require the Aurora session so Google's redirect works |
| POST | `/complete` | Finish a Desktop-app sign-in by pasting the redirected `http://127.0.0.1:8788/...` URL |
| POST | `/folder/detect` | Search Drive again for a folder named `CHILLDRIVE` and remember its id |
| POST | `/disconnect` | Forget the Google token (keeps the OAuth client) |
| POST | `/uploads` | `{"name", "size", "mimeType"}` — start a resumable upload inside the remembered `CHILLDRIVE` folder; returns `uploadId`, `chunkSize`, `done` |
| GET | `/uploads/{id}` | Current offset, size and done state for that upload |
| PUT | `/uploads/{id}?offset=N` | Body is the next chunk (4 MB); forwards it to Google with `Content-Range` and returns the accepted `offset` or the finished file |

Zero-byte files are created with a plain metadata upload. Uploads are refused
until a folder named `CHILLDRIVE` is found. Client id/secret and the refresh
token live only in `<data_dir>/gdrive/` (`client.json`, `account.json`, mode
0600); they are never returned to the browser.

The archive must carry the expected `VERSION`, `backend/aurora_api/app.py`,
`migrations` and a frontend; unsafe paths and mismatched versions are refused
before any file changes. The snapshot covers `backend`, `migrations`,
`frontend/dist` and `VERSION`; the data folder is never touched. A pending
marker blocks a second apply. On startup the running version confirms itself as
last good; the watchdog process waits for `/api/health` to report the new
version and restores the snapshot when it does not. When the old version is
still answering at the timeout, the rollback reason says so, and the Update
Centre page polls `/api/health` until the new version answers (then reloads)
or shows the rollback cause with a fix command and refreshed diagnostics.

## Memory guard

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/system/memory-guard` | Current level (`normal`, `tight`, `critical`, `disabled`), thresholds, heavy panels and bounded action log |
| POST | `/system/memory-guard/deferred` | `{"page": "vault"}` — log that a heavy panel was held while memory is tight |

The guard rides on the existing metrics sampler (no extra worker thread).
It moves to `tight` at `memory.guard_soft_pct` (default 82) and `critical` at
`memory.guard_hard_pct` (default 92), clears below soft minus 4 points, logs
each transition and keeps at most 500 log rows for 14 days. In the interface,
heavy pages (Vault, Storage, Observatory, Notebook, Aether startpage, Backup
Centre) show a notice instead of loading while the guard is raised; `tight`
allows one explicit "Load anyway", `critical` waits for recovery.
