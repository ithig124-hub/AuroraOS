# Security and storage threat model

## Assets

- The user's files on internal and external storage.
- Aurora configuration, approved-device policy and automation rules.
- Integrity of the base Armbian/Debian installation.
- The privileged helper's ability to mount filesystems and manage allowlisted services.

## Adversaries and failure modes

| Adversary / failure | Mitigation |
| --- | --- |
| Anyone who can reach the port | **Accepted by design.** This build has no login, so the network is the boundary. Bind to a trusted LAN, keep the port closed at the router, use `AURORA_BIND=127.0.0.1` for local-only use, and never publish it through a tunnel or port forward. |
| Pairing a phone on the LAN | With no `AURORA_CHRONICLE_PAIR_CODE` set, a phone's pair request is auto-approved on the home LAN because the LAN is trusted (the same trust that lets any non-empty invite code pair a device); the one-time request token is random and returned only to the requesting client. When a pairing code is set, the request waits with `409 pair_request_pending` until the owner taps **Accept phone** and the phone sends the code. Accepted phones get a random 32-byte token stored in Android Keystore; **Forget** revokes it. Pair attempts are logged without invite codes, request tokens or device tokens. The mDNS responder runs as the unprivileged `aurora` user, answers only service/address queries and sends no files or state. |
| Disconnected drive or system-disk writes | 1.0.10 checks `/proc/self/mountinfo` before every write to a drive root; a missing drive returns `409 drive_not_mounted`. Vault and restore writes to the local library are blocked (`409 system_storage_blocked`) while an external drive is configured or was last mounted, unless the owner turns on **Allow writes to system storage** (off by default). Storage settings are copied to a JSON backup before any change. The helper's new `storage.health` (smartctl) and `storage.kernel_logs` (journalctl/dmesg) operations are read-only, take only a validated device path or a bounded line count, and refuse the system device. |
| Malicious web page in your browser (CSRF) | Cross-origin requests and `sec-fetch-site: cross-site` writes are rejected, so another site cannot drive the API through your browser. This does not protect against a client that talks to the API directly. |
| Malicious browser extension or page reading the dashboard | The SPA has a strict CSP, React escaping and no secrets to steal. Anyone with the URL can read the same data directly. |
| Path traversal / symlink escape in the Vault | Paths are canonicalised and must remain inside a configured root; symlinks are resolved and blocked if they point outside; `..`, absolute paths and NUL bytes are rejected. Root ids are resolved server-side to a known list. |
| Arbitrary command execution from the browser | No endpoint accepts a shell string. The helper takes structured actions from `OPERATIONS`; the client never talks to the helper. |
| Rogue local process calling the helper | Unix socket, mode 0660, group `aurora`; `SO_PEERCRED` uid must be root or the owner of the data directory. One request per connection, 64 KiB cap. |
| Malicious/ambiguous USB device | Never auto-mounted unless the exact stable identity was approved. Unformatted/unsupported devices are labelled and left alone. No format/repartition/erase/repair code exists. |
| Drive swap between approval and mount | Helper re-reads identity, device path, size and mount state immediately before acting; mismatch aborts. |
| Busy volume | Graceful unmount; `EBUSY` becomes a clear refusal. No force-unmount by default. |
| A mount that nothing else can see | Both units run in the host mount namespace: they omit every option that hands a service its own (`ProtectSystem=`, `ProtectHome=`, `PrivateTmp=`, `ProtectKernelTunables=`, `ProtectKernelModules=`, `ProtectControlGroups=`, `ReadWritePaths=`, `BindPaths=`). 1.0.5 and earlier left `ProtectKernelModules=yes` in the helper unit, which systemd implements with a private mount namespace: the helper's mount was real only inside the helper, so Storage said "unmounted" and the next attempt said "already mounted". The helper's self-check compares its namespace with PID 1 (`CAP_SYS_PTRACE` is in its bounding set only for that ptrace-checked read) and refuses to mount when they differ. The API also re-reads the kernel after every mount, reconciles `lsblk` with `/proc/self/mountinfo`, adopts a device already mounted under `/mnt/aurora/drives`, and refuses any mount outside its own root. |
| Interrupted upload / transfer | Uploads write to a hidden partial file and are atomically renamed; failures clean up the partial file. Jobs persist and report partial/failed state. |
| Backup restore destroying newer files | Restore preview lists intended paths, issues a short-lived confirmation token, verifies SHA-256 and extracts to a new timestamped folder. |
| Malicious archive | Restore validates member paths and refuses traversal/absolute links. |
| Malicious image upload | Extension allowlist plus actual image decode; 12 MiB cap; thumbnails cached. No SVG uploads. |
| A search that reads files it should not | Name search never opens a file. The content search opens only a text-extension allowlist inside one root, skips anything containing a NUL byte, reads at most 512 kB of any file, and stops at a documented number of files and bytes — it never writes, never leaves the location, and reports its own caps when it stops early. |
| A duplicate scan that reads a whole drive | It is read-only and bounded: 40,000 files examined, 4,000 head-hashed, 400 fully hashed. Nothing is called a duplicate unless whole-file SHA-256 digests match, and removal is an ordinary trash move. |
| A backup deleted by accident through retention | Retention only considers files whose names carry Aurora's own archive prefix, never anything else in the folder. It runs after a successful backup, the Backup Centre previews every name and size before a manual cleanup, the matching row is marked `deleted` rather than left pointing at a missing file, and each removal is written to the audit log. |
| A rehearsal writing into the user's files | It extracts into a scratch folder under Aurora's data directory, checks every member path stays inside it, compares each extracted size with the manifest, and removes the folder in a `finally` block whatever the outcome. The library is never touched. |
| Secret leakage in logs/exports | Logs redact token-like values; the config export contains no credentials or keys; `/api/v1/status` returns no secrets. |
| Public exposure by accident | Default bind is loopback; the systemd unit binds `0.0.0.0` for LAN use. HTTPS is opt-in and documented. Public exposure is not supported without TLS and a firewall. |
| Optional integration failing | App Garden, Samba/SSH modules, webhooks and phone push are isolated; a failure does not stop the dashboard, Storage Manager or Vault. |
| Alerts leaving the device | Two outbound paths exist and both are off by default: an automation webhook, and phone push. Push stores one http(s) topic URL, refuses any other scheme, posts only the notification text, retries without dropping the alert, and never logs the URL. With both off, Aurora makes no outbound request of its own. |
| The bundled startpage, and the internet it talks to | Aether is served at `/aether/` as its own document with its own policy: scripts stay `'self'`, its one inline script is allowed by hash, and only the font, image, weather and AI hosts it uses may be reached. It may be framed by Aurora and nothing else, while Aurora's own documents stay unframeable. It is the owner's own application served from Aurora's origin, so it is trusted: replace that folder only with a build you trust. Its sync and finance backend paths answer with an empty JSON document, so nothing it sends is stored. |## Access model: no login

- There are no accounts, passwords, sessions, cookies or CSRF tokens in this
  build. `/api/v1/status` reports the single local administrator.
- Every request is handled as that administrator. The UI is the only client,
  but nothing stops another client on the same network from using the API.
- Reads and writes are separated in code (`require_user` / `require_write`),
  which keeps the audit trail and route intent clear; it is not an access
  control.
- If you need a password before exposing Aurora, that has to be added back in
  code (or placed in front of Aurora by a reverse proxy that enforces auth).

## Authorisation and scoping

- Storage actions re-check policy on the server: approved, supported
  filesystem, not a system device, stable identity, inside the mount root.
- Taking over a desktop mount happens only on the owner's tap: the
  `/storage/volumes/{stable_id}/library` action (Use for Aurora Library) lets
  the helper unmount a path under `/media`, `/run/media` or `/mnt` (never a
  root itself, never a system path) so the volume can then be mounted under
  Aurora's own mount root. The background watcher never unmounts or takes over
  a mount the desktop owns. Aurora never mounts into those roots, and the
  release is never forced: a busy volume is left exactly as it was.
- App Garden accepts only catalogue ids and five fixed action names. The helper
  has its own package/unit allowlists, and `tests/test_apps_catalogue.py` fails
  if the catalogue and those lists drift apart in either direction — so a
  package cannot be offered that the helper would refuse, and a package cannot
  be allowlisted without a catalogue entry to reach it.
- Automation accepts only five rule kinds and validates config against the
  same services used by the UI.
- File operations are scoped to roots derived from the library plus mounted
  volumes. No caller can pass an arbitrary filesystem path.

## Storage safety checklist

Use this when testing a new board or drive:

- [ ] No external drive: empty state, no mount or format attempt.
- [ ] Mass storage only: loop devices, zram, device-mapper layers, software
      RAID, network block devices and optical drives appear under
      `discovery.groups` and never as volumes.
- [ ] Plug-in rule: internal disks that are not removable and not under a
      media root appear under `discovery.filtered`, not as volumes, and no
      setting widens that.
- [ ] Connect a supported USB drive: Aurora records its stable identity and
      mounts it read/write under its mount root by itself (no approval step).
- [ ] Drive the desktop already mounted under `/media/<user>/<label>`: listed
      in Storage, the Vault and the Chronicle drive list even when the folder
      is closed to the `aurora` user, with **Use for Aurora Library** on its
      card. Tapping it uses the mount where it is when Aurora can read and
      write it; otherwise Aurora releases the desktop mount (a busy volume is
      refused, never force-unmounted), mounts the drive under its own mount
      root, repairs ownership, and the Vault and Chronicle use it at once. A
      desktop mount has no Unmount button and the watcher leaves it alone.
- [ ] NTFS drive: mounts with `ntfs3` or `ntfs-3g` when the in-kernel `ntfs`
      driver is absent, instead of failing with an unknown-filesystem error.
- [ ] Mount the exact drive (by hand, or let the watcher do it); verify the
      mountpoint is under Aurora's mount root and capacity matches the OS.
- [ ] A drive that already contains data: it mounts, reports the capacity the
      OS reports, and its contents are listed in the Vault afterwards. Nothing
      is written into the mount point and nothing is deleted.
- [ ] A mounted drive is usable, not just mounted: the Storage card reads
      `Aurora can read and write`. Read-only mounts are browsable, and a drive
      owned by another uid shows the owner and a repair instead of failing an
      upload with a bare permission error. Pressing **Allow writes** remounts;
      **Fix write access** chowns the mount point (and, optionally, its tree).
      After a repair, an upload into two or three existing folders succeeds.
- [ ] The API and the helper share the host mount namespace:
      `systemctl show -p ProtectSystem -p PrivateTmp -p ProtectKernelModules --value aurora-api aurora-helper`
      reports `off`, and `systemctl show -p DropInPaths --value aurora-api aurora-helper`
      names no mount-namespacing drop-in. A namespaced helper mounts a drive
      nothing else can see; a namespaced API (or a `ReadWritePaths` bind) does
      not see a drive mounted after it started.
- [ ] `sudo /usr/lib/aurora/aurora-helper self-test` prints
      `mount namespace: host (shared with PID 1)`.
- [ ] The helper has no mount namespace of its own:
      `systemctl cat aurora-helper | grep -E '^[[:space:]]*(Protect(System|Home|KernelTunables|ControlGroups)|Private(Mounts|Tmp))='`
      prints nothing (comments that name those directives do not count). If it
      prints a line, every mount Aurora makes stays private to the helper and
      the drive will look unmounted while the kernel has it mounted.
- [ ] Reboot/disconnect: no auto-mount unless that exact identity was approved
      with auto-mount and revalidated.
- [ ] Unsupported filesystem: reported, left unmounted, no destructive action.
- [ ] Two drives with different sizes/filesystems: both enumerated independently.
- [ ] Busy unmount: clear failure, volume stays mounted, no force flag.
- [ ] Disconnect during a copy: job reports failure; unrelated volumes work.
- [ ] Path traversal (`../`, absolute, encoded) and symlink escape: rejected 4xx.
- [ ] Forged stable id / unknown volume: 400/404, no device opened.
- [ ] Change identity between approval and mount (simulated): action aborts.
- [ ] Grep the source for `mkfs`, `parted`, `wipefs`, `dd`, `fsck`: no call paths.
- [ ] Confirm the helper's `self-test` rejects unknown actions.

## Privileged helper

- Runs as root with a capability bounding set limited to mount, ownership and
  service management.
- It is **not** given its own mount namespace, on purpose. `ProtectSystem=`,
  `ProtectHome=`, `PrivateTmp=`, `ProtectKernelTunables=` and
  `ProtectControlGroups=` each create one, and systemd attaches it to the host
  as a slave: mounts created inside never propagate out. The drive would be
  mounted and unreachable at once, so those directives are absent and must stay
  absent. For a root process with `CAP_SYS_ADMIN` they were thin protection in
  any case (a privileged service can remount its own read-only binds), whereas
  the allowlist below is the real boundary. `ProtectKernelModules=yes`,
  `RestrictAddressFamilies=`, `RestrictNamespaces=`, `LockPersonality=` and
  `SystemCallArchitectures=native` remain, none of which need a namespace.
- Socket `/run/aurora/helper.sock`, owned `root:aurora`, mode 0660, runtime dir
  recreated by systemd.
- Operations: mount, unmount, eject, ownership repair, service action, package
  change, SMART read. Each validates its own inputs and re-reads device/unit
  identity. The ownership repair (`storage.grant_access`) accepts only an
  existing mount point inside Aurora's mount root, always chowns to the data
  directory's owner rather than a uid from the request, never follows a
  symlink, adds only owner permission bits, and stops at a fixed entry count.
- Busy/missing/unsupported results are explicit. There is no generic "run".
- Audit records are appended to the Aurora SQLite audit log.
- Package changes run trusted Debian maintainer scripts, so
  `NoNewPrivileges` is deliberately disabled for the helper. This is the
  broadest power Aurora exposes; only catalogue ids reach it, and install is
  audited.

## Known limitations

- HTTP does not encrypt traffic. Use the nginx TLS template or a trusted
  reverse proxy before using Aurora outside a trusted LAN.
- There is no authentication at all. Anyone who can reach the port is the
  administrator; this is the largest limitation of the build.
- No two-factor authentication, no per-user file ACLs and no multi-tenant
  roles.
- Audit rows are append-only by convention, not cryptographically chained.
  A root attacker can modify the database.
- Browser inline previews of user files are served with a restrictive CSP and
  `X-Content-Type-Options: nosniff`, but a browser bug in a media decoder is
  outside Aurora's control.
- The startpage (Aether) is the only *screen* that loads anything from the
  internet, and it is the only document in Aurora that another document may
  frame. The server itself reaches the network only for the two opt-in alert
  paths (webhook, phone push), the opt-in Home weather widget, and — only once
  the owner names a model and a key — the endpoint Xander calls, and only to
  the address involved. Weather is off until the owner enables it and picks a
  place; the place search and the forecast both go to Open-Meteo, which needs no
  key, and the reading is cached for ten minutes. It is the owner's own code, served from this origin and therefore as
  trusted as Aurora itself; the sandbox attribute on its frame states which
  capabilities it uses rather than acting as a boundary. Its widgets that read
  another browser tab's media need the original extension, so they stay idle
  inside Aurora.
- Windows development hosts force mount actions off and label them as such.
- The App Garden's compatibility checks are guidance; they cannot guarantee
  that a 2 GB board will run a heavy service well.
