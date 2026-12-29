# Chronicle v1 routes, pairing and auto-connect for AuroraOS (ODYSSEY 1.0.11)

This adds the server side of the Chronicle Android app, plus automatic discovery
of Chronicle on the local network. It is additive: no existing AuroraOS table,
route or file behaviour is changed.

## Files

| File | Status | What it does |
| --- | --- | --- |
| `backend/aurora_api/routes/chronicle.py` | new | HTTP routes under `/api/chronicle/v1` |
| `backend/aurora_services/chronicle.py` | new | storage, SHA-256 verification, items, albums, trash, paired devices |
| `backend/aurora_services/chronicle_link.py` | new | background auto-discovery and connection state |
| `backend/aurora_api/routes/status.py` | changed | `/api/v1/status/bar` for the top status bar |
| `backend/aurora_api/app.py` | changed | mounts the Chronicle router and starts the discovery loop |
| `migrations/009_chronicle.sql` | new | additive tables for items, uploads, devices, albums; `last_ip` on devices |
| `migrations/010_chronicle_pairing.sql` | new | additive table for short-lived same-Wi-Fi pair requests |
| `migrations/011_chronicle_drives.sql` | new | additive `drive_id`, `drive_label`, `drive_path` columns so uploads live on a chosen connected drive |
| `migrations/012_chronicle_incoming_pairing.sql` | new | 1.0.9: requester IP, platform, app version and approval columns for incoming phone pair requests |
| `backend/aurora_services/chronicle_mdns.py` | new | 1.0.9: mDNS responder for `_aurora._tcp` and `_chronicle._tcp` that runs as the ordinary service user |
| `backend/aurora_services/files.py` | changed | preferred drive names from Settings (default `CHILLDRIVE`); `drive_roots()` helper |
| `backend/aurora_api/routes/settings.py` | changed | `storage.preferred_drives` list setting (default `["CHILLDRIVE"]`) |
| `deploy/avahi/aurora-chronicle.service` | new | advertises `_chronicle._tcp` and `_aurora._tcp` on the LAN |
| `docs/api.md` | changed | Chronicle and status bar sections added |
| `tests/test_chronicle.py` | new | pytest coverage for every route and failure case |
| `tests/test_chronicle_link.py` | new | auto-connect, device presence, revoke and status bar tests |
| `scripts/chronicle_smoke.py` | new | live smoke test against a running AuroraOS |

The migration runs automatically at startup. `deploy/setup.sh` and
`deploy/update.sh` install the Avahi service file when Avahi is present.

## 1.0.11: one-tap LAN pairing without a second tap

- When `AURORA_CHRONICLE_PAIR_CODE` is unset, a phone's `GET /pair-request` is created with `approved: true`, `requiresApproval: false` and `approved_by: "lan"`. `POST /devices/pair` with its `requestId` and `pairToken` succeeds immediately, so the 1.2.0 one-tap flow and the 1.2.2 auto-pair flow work again.
- When `AURORA_CHRONICLE_PAIR_CODE` is set, a phone request stays unapproved until the owner taps **Accept phone**, and the phone must supply the code. Manual pairing with a typed invite code works as before.
- An unapproved `phone` request left in the database by 1.0.9 or 1.0.10 is auto-approved on its next valid pair attempt when no pairing code is set.
- `GET /api/chronicle/v1/health` now returns a stable discovery block: `apiBase`, `port`, `urls` (raw LAN IP first, then `<hostname>.local` and `homecloud.local`), `hostnames`, and `pairing` (`required`, `mode`, `inviteHint`). `/status` also lists `homecloud.local`.
- Every pair attempt is logged to the `aurora.chronicle` logger (`chronicle.pair attempt`, `chronicle.pair ok` or `chronicle.pair rejected`) with caller IP, label, platform, app version, request/token presence and outcome code/message. Invite codes, pair tokens and device tokens are never logged. Malformed pair bodies (HTTP 422) are logged by the middleware. Read them with `grep chronicle.pair /var/lib/aurora/logs/aurora.log` or `sudo journalctl -u aurora-api | grep chronicle.pair`.
- The Aurora Chronicle page shows an automatically accepted LAN request as **Accepted** and keeps **Accept phone** for a request that is waiting because a pairing code is set.

## Incoming pairing request and Accept (ODYSSEY 1.0.9, updated in 1.0.11)


1. An unpaired Chronicle phone on the home Wi-Fi polls `GET /api/chronicle/v1/pair-request` (it may send optional `deviceLabel`, `platform` and `appVersion` query values). Aurora creates a 10-minute one-time request with `source: "phone"`, the requester IP and those details. Since 1.0.11 it is auto-approved (`approved: true`, `requiresApproval: false`) when no pairing code is set; with `AURORA_CHRONICLE_PAIR_CODE` set it starts `approved: false`, `requiresApproval: true`. Polling again returns the same request while it is open.
2. The Aurora Chronicle page polls `GET /api/chronicle/v1/pair-request/incoming`. This route never creates a request; it shows the phone's request with the device name, IP and an **Accept phone** button (and **Decline**).
3. **Accept phone** calls `POST /api/chronicle/v1/pair-request/accept` with `{requestId}`. Aurora records `approvedAt` and keeps the request pending until the phone finishes. With no pairing code the request is already approved, so the phone can pair at once and the Accept button is optional. With `AURORA_CHRONICLE_PAIR_CODE` set, an unapproved `phone` request returns `409 pair_request_pending` until the owner taps Accept; the phone must also send the correct code.
4. `POST /api/chronicle/v1/pair-request` (the page's **Send pair request** button) creates a request with `source: "dashboard"` that is preapproved, so an offered request can be accepted on the phone without a second tap on Aurora. Legacy `auto` rows are treated as approved. Manual pairing with a typed invite code still works for the 1.2.0 contract.
5. Aurora remembers every paired phone in `chronicle_devices`. Its device token is stored on the phone; every call with `Authorization: Bearer <deviceToken>` updates `last_seen_at` and counts as connected within 90 seconds. A remembered phone reconnects with no new request and no second Accept. `POST /devices/{id}/revoke` (the page's **Forget**) removes it.

### Home-Wi-Fi discovery that works after an Update Centre update

`deploy/install.sh` and `deploy/update.sh` install the Avahi file `/etc/avahi/services/aurora-chronicle.service`. A wireless Update Centre update runs as the ordinary `aurora` user and only replaces `backend`, `migrations`, `frontend/dist` and `VERSION`, so it never writes `/etc/avahi/services`. Aurora 1.0.9 therefore runs its own small mDNS responder inside the API process: it binds UDP 5353 (above 1024, so no root), joins the multicast group on the LAN interfaces, and answers queries for `_aurora._tcp.local` and `_chronicle._tcp.local` with PTR, SRV (the API port), TXT (`path=/api/chronicle/v1`, `version=v1`; `path=/` for `_aurora._tcp`) and A records for `<hostname>.local` and `homecloud.local`. It re-announces every 30 seconds and when a phone asks. When `/etc/avahi/services/aurora-chronicle.service` exists and `avahi-daemon` is active, the responder leaves announcing to Avahi.
- `AURORA_CHRONICLE_MDNS=0` disables the responder; `force` runs it even when Avahi has the service file.
- `AURORA_MDNS_HOSTNAMES=attic.local,homecloud.local` overrides the advertised hosts.
- Typed addresses (`http://<pi-ip>:8788`, `http://homecloud.local:8788`, `https://...` if TLS is set) always continue to work.

## Uploads on a connected drive (ODYSSEY 1.0.5, Chronicle 1.3.0)

- `GET /api/chronicle/v1/drives` lists the connected drives that can take
  uploads, preferred drive first, with `id`, `label`, `preferred`, `readOnly`,
  `writable`, `totalBytes`, `freeBytes`, plus `preferred` and `configuredNames`.
- `POST /uploads` takes an optional `driveId` (from `/drives`). Omitted means
  the preferred drive: the first connected drive whose label matches
  `storage.preferred_drives` from Settings (default `CHILLDRIVE`), else the first
  connected drive. With no drive connected the request is refused with
  `409 no_drive`; an unknown drive is `409 drive_not_connected`; a
  read-only or unwritable drive is `403 drive_read_only`; a drive removed during
  the upload is `409 drive_disconnected`.
- Aurora switches into the drive before any byte moves: the part file is written
  to `<drive>/Chronicle/.aurora-<upload id>.part`, and commit moves the verified
  file into `<drive>/Chronicle/<name>` (a free name such as `name (2).ext` when
  taken). Nothing is written to the Aurora data folder for a drive upload.
- Upload sessions, commit replies and items carry `driveId` and `driveLabel`, so
  the phone shows which drive an upload went to. Items uploaded before 1.0.5
  stay under `<data_dir>/chronicle/files/<item_id>` and remain readable.
- In Settings, `storage.preferred_drives` is a validated list of up to 8 drive
  names (32 characters each, case-insensitive, no duplicates). The Vault and
  the Aurora Library open the first matching connected drive and mark it
  preferred; other drives stay listed after it.

## Phone app note (Chronicle 1.2.0 / 1.2.1 / 1.2.2 / 1.3.0)

- The 1.2.0 live build on `odyssey-apk.surge.sh` (25 Dec 2026, versionCode 3) has `android:usesCleartextTraffic="false"` in its manifest and no network security config. Android therefore blocks every plain `http://` call to `http://homecloud.local:8788` or `http://<pi-ip>:8788` on that APK before the request leaves the phone, so Aurora cannot connect it over home LAN HTTP. Aurora's `/health`, `/devices/pair` (invite code), `/capabilities`, `/items`, `/uploads` and `/albums` routes match that contract, but the phone needs a build with cleartext HTTP enabled for private LAN addresses. With 1.0.9 to 1.0.10 it also needed a manual **Accept phone** tap on Aurora for the request-token pair call (fixed in 1.0.11 for the no-code LAN setup).
- Chronicle 1.2.1 (versionCode 4) enables cleartext HTTP to private LAN addresses and adds auto-connect on start, resume and Wi-Fi reconnect plus a saved invite code. It works with 1.0.11; on 1.0.9 and 1.0.10 it needed the manual Accept tap or a typed invite code.
- Use **Chronicle 1.2.2** (`Chronicle-1.2.2-debug.apk` from the Drive folder) or 1.3.0: both allow cleartext HTTP to private LAN addresses, discover `_aurora._tcp` / `_chronicle._tcp`, and pair with Aurora's request token. 1.2.2 adds discovery and auto-pairing to the 1.2.1 auto-connect build (start, resume, Wi-Fi reconnect, saved invite). 1.3.0 adds upload drive choice.
- The app's own address check still refuses plain HTTP to public internet addresses; use `https://` outside the home LAN.

## Same-Wi-Fi pairing (ODYSSEY 1.0.4, updated in 1.0.9 and 1.0.11, Chronicle 1.2.0 / 1.2.2 / 1.3.0)

1. The phone's poll of `GET /pair-request` creates a short-lived pair request (10 minutes, one-time token) with `source: "phone"` when no paired phone is online. Aurora no longer creates requests just because the web page is open.
2. The unpaired Chronicle app finds Aurora on the same Wi-Fi with Android network service discovery (`_aurora._tcp` and `_chronicle._tcp` on port 8788; Avahi when its service file is installed, otherwise Aurora's own responder as the service user) and also tries `http://homecloud.local:8788`. It polls `GET /pair-request` about every 3.5 seconds while it is running and not paired.
3. On Aurora, the Chronicle page polls `GET /pair-request/incoming` and shows the phone's request. Since 1.0.11, when `AURORA_CHRONICLE_PAIR_CODE` is not set, the request is auto-approved on the home LAN: the phone calls `POST /devices/pair` with `requestId` and `pairToken` and no invite code at once, and the page shows it as **Accepted**. When a pairing code is set, the request waits and you tap **Accept phone** (`POST /pair-request/accept`), then enter the code in Chronicle; before Accept, that call returns `409 pair_request_pending` telling the phone to accept on Aurora. **Not now** calls `POST /pair-request/decline`; Aurora waits 45 seconds before offering a new request.
4. If `AURORA_CHRONICLE_PAIR_CODE` is set on Aurora, the request says `codeRequired: true` and the Connect prompt asks for that code; the default setup asks for nothing. Manual pairing with an invite code still works, and the Pairing screen lists any Aurora found on the Wi-Fi under "Found on this Wi-Fi" (in the 1.3.0 app).
5. **Send pair request** on the Aurora page calls `POST /pair-request` to create a preapproved request now, even if a phone is already connected. A paired phone is remembered in `chronicle_devices` and reconnects with its saved token; no second Accept is needed.

## Auto-connect: no address typed into Aurora

1. **Phone presence.** Every authenticated Chronicle API call (a valid
   `Authorization: Bearer <deviceToken>` from a paired phone) updates the
   device's `last_seen_at` and `last_ip`. A phone seen within 90 seconds counts
   as connected.
2. **LAN discovery.** While no phone is online, a background thread probes
   localhost ports, remembered peer addresses, ARP neighbours and mDNS
   `_chronicle._tcp` services for `GET /api/chronicle/v1/health` with a
   `serverId` that is not Aurora's own.
3. **State on screen.** The top status bar and the Chronicle page show
   `Connected` or `Not connected`, with the reason. When Chronicle is absent
   the message says so and the loop keeps trying every 8 seconds. `Check now`
   runs a check immediately.

Optional environment variables:

- `AURORA_BIND=0.0.0.0` so the phone can reach Aurora on the LAN (the systemd
  unit already sets this; a manual run defaults to `127.0.0.1`).
- `AURORA_PORT=8788` (default).
- `AURORA_CHRONICLE_PAIR_CODE=<code>` is optional. When set, pairing requires
  that code. When unset, any non-empty invite code pairs a device. The code is
  never returned by the status endpoints.
- `AURORA_CHRONICLE_PEERS=http://host:port,http://other:port` is an optional
  extra list of LAN peers to probe; normally nothing needs to be set.

## Routes

Base path: `/api/chronicle/v1`. Through the Cloudflare bridge (1.0.18) every route
below works with `https://<bridge>/api/chronicle/v1/...` and the `X-Aurora-Key`
header; browsers sign in once with the bridge key and use the `aurora_key`
session cookie. Uploads (`POST /uploads`, `PUT .../chunk` up to 4 MiB),
verification (`POST .../commit`), download (`GET /items/{id}/content`) and
delete (`POST /trash`, `DELETE /items/{id}`, `POST /trash/empty`,
`DELETE /trash`) are covered by tests through the remote key gate.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Identity check for pairing: `status`, `service`, `apiVersion`, `serverId`, `serverName` |
| GET | `/status` | Auto-connect state, server URLs, pairing hint; no auth |
| POST | `/status/check` | Run discovery and presence check now |
| GET | `/pair-request` | A phone polls for an open pair request; creates a `source: "phone"` request when none is open and no paired phone is online. Returns `pending`, `requestId`, `pairToken`, `state`, `reason`, `source`, `deviceLabel`, `platform`, `appVersion`, `requesterIp`, `approved`, `approvedAt`, `requiresApproval`, `expiresAt`, `serverId`, `serverName`, `codeRequired`, `paired`, `connected` |
| GET | `/pair-request/incoming` | Latest open request for the Aurora page; never creates one. Same fields as `GET /pair-request` |
| POST | `/pair-request` | Send a fresh preapproved request from the Aurora page (`source: "dashboard"`) |
| POST | `/pair-request/accept` | Aurora owner accepts an incoming phone request: `{requestId}`; sets `approvedAt` and returns `{ok, approved, ...request}`. Unapproved phone-request pairing is refused with `409 pair_request_pending` |
| POST | `/pair-request/decline` | Decline `{requestId}`; `pending` stays false for 45 seconds |
| POST | `/devices/pair` | Pair a device. Body: `inviteCode` (manual flow) or `requestId` + `pairToken` (same-Wi-Fi request, no code typed; a `phone` request must be accepted on Aurora first); returns `deviceId`, `deviceToken`, `serverId`, `serverName`, `requestId` |
| GET | `/devices` | Paired devices with `online`, `lastSeenAt`, `lastIp` |
| POST | `/devices/{id}/revoke` | Forget a paired device |
| GET | `/capabilities` | Server identity, features, `chunkLimitBytes` (4 MiB), disk totals, `drives`, `preferredDrive` |
| GET | `/drives` | Connected drives that can take uploads, preferred drive first: `{drives, preferred, configuredNames}` |
| GET | `/items?parentId=&cursor=&query=&filter=&limit=` | List items. `filter`: `image`, `video`, `folder`, `file`. Photo/video and search cover the archive; plain listing covers one folder. Returns `{items, nextCursor}` |
| GET | `/items/{id}/content` | Original file bytes |
| GET | `/items/{id}/thumbnail` | JPEG thumbnail for an image item (Pillow, 480 px box, cached) |
| PATCH | `/items/{id}` | Rename, move or set tags. `revision` is optional; a stale one is `409 stale_revision` |
| POST | `/folders` | Create folder `{name, parentId}` |
| POST | `/uploads` | Start upload `{name, parentId, sizeBytes, mimeType, sha256, idempotencyKey, driveId?}`. Same key returns the same session. Returns `driveId`, `driveLabel` |
| PUT | `/uploads/{id}/chunk?offset=N` | Append raw bytes at the acknowledged offset. 4 MiB max per chunk |
| GET | `/uploads/{id}` | Upload state, acknowledged offset, expiry (24 h) |
| POST | `/uploads/{id}/commit` | Re-read the part file, check size and SHA-256, store the item on its drive. Returns `{itemId, verified, sizeBytes, sha256, driveId, driveLabel}` |
| POST | `/trash` | Soft-delete one item `{itemId}` |
| DELETE | `/items/{id}` | Soft-delete one item (REST alias of `POST /trash`), 1.0.18 |
| POST | `/restore` | Restore one item `{itemId}` |
| POST | `/trash/empty` | Delete Aurora's own copies of trashed items |
| DELETE | `/trash` | Delete Aurora's own copies of trashed items (REST alias), 1.0.18 |
| GET | `/albums` | List albums with their item IDs |
| POST | `/albums` | Create album `{name}` |
| POST | `/albums/{id}/items` | Link an existing item `{itemId, order}`; no bytes are copied |

## Rules kept

- **Uploads go to a connected drive only.** The chosen drive (or the preferred
  drive from Settings, `CHILLDRIVE` by default) is resolved and made the upload
  target before the first byte is written. With no drive connected Aurora refuses
  the upload; it never falls back to the data folder or another drive.
- **"Backed up" only after verification.** `commit` hashes the whole stored
  file. `verified` is `true` only when the SHA-256 matches what the phone sent.
  A mismatch is `409 checksum_mismatch`, and no item is created.
- **Phone originals are never touched.** The phone only reads its files. Emptying
  Aurora's trash deletes Aurora's own stored copy only.
- **No public links, no face recognition.** Uploaded files are stored under
  `<drive mount>/Chronicle/<name>` (or `<data_dir>/chronicle/files/<item_id>`
  for items from before 1.0.5) and only served through the item routes.
- **No phone paths are trusted.** The app sends a name and an item parent ID, never
  a filesystem path.

## Test commands

```bash
cd aurora
PYTHONPATH=backend python -m pytest tests/test_chronicle.py tests/test_chronicle_link.py tests/test_files.py -q
# live smoke test (start Aurora first on port 8799 or your own port)
PYTHONPATH=backend python -m uvicorn aurora_api.app:app_factory --factory --host 127.0.0.1 --port 8799
python scripts/chronicle_smoke.py http://127.0.0.1:8799
```
