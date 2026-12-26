# Installation and administration

Aurora is installed **alongside** the existing Armbian/Debian system. It does
not reflash the board, replace the OS, change boot configuration, repartition
or erase anything.

## Fast path: one script

This build ships a single setup script that installs the OS packages, uses the
prebuilt frontend (building it only if `frontend/dist` is missing), runs the
installer and waits for the API to answer:

```bash
sudo bash deploy/setup.sh
```

That is the whole setup. It installs `avahi-daemon`, sets the machine name to
`homecloud` so the board answers at **http://homecloud.local:8788/**, and is
safe to re-run: it never touches `/var/lib/aurora`.

Open `http://homecloud.local:8788/` (or `http://<device-ip>:8788/`) when it
finishes — there is **no login, no password and no setup code**. Choose a
different name with `sudo AURORA_HOSTNAME=attic bash deploy/setup.sh`, or skip
the rename with `AURORA_NO_HOSTNAME=1`. The chosen name is saved in
`/etc/aurora/hostname`, so later plain `sudo bash deploy/setup.sh` runs keep
`attic.local` instead of reverting to `homecloud`; pass `AURORA_HOSTNAME` again
to change it.

Because anyone who can reach port 8788 has full administrator access, keep
Aurora on a trusted LAN and do not expose it to the internet. The manual steps
below describe the same install in detail.

Optional HTTPS afterwards: `sudo bash deploy/https.sh` puts nginx on port 443
with a local certificate authority; `--revert` returns to plain HTTP on 8788.

## Supported target

- Orange Pi Zero 3, 2 GB RAM (or a similar arm64/armhf SBC).
- Armbian/Debian with systemd and Python 3.11+.
- A laptop, tablet or phone on the same LAN.

Windows/macOS are supported for **development only**. Storage discovery there is
real but mount actions are always reported as unavailable.

## Prerequisites on the Pi

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip util-linux \
                    curl ca-certificates
```

Optional, for specific features:

```bash
sudo apt install -y smartmontools   # drive health, if the bridge exposes SMART
```

Node.js is only needed if you build the frontend **on the Pi**. Building on a
laptop and copying `frontend/dist` is lighter for a 2 GB board.

Check compatibility first (read-only, changes nothing):

```bash
bash scripts/diagnostics.sh | tee aurora-inventory.txt
```

Record the OS release, architecture, memory, `lsblk` output, filesystem
support and sensors in `aurora-inventory.txt`. If `lsblk` is missing, install
`util-linux` first.

## Build the frontend

On a development machine:

```bash
cd frontend
npm install
npm run build
```

The build output is `frontend/dist`. The installer refuses to run without it.

## Install

From the repository root on the Pi:

```bash
sudo deploy/install.sh
```

The script:

1. Creates the system user `aurora` (no login shell).
2. Installs code to `/opt/aurora`, data directories under `/var/lib/aurora`,
   and the helper to `/usr/lib/aurora`.
3. Creates a venv and installs `backend/requirements.txt`.
4. Installs `aurora-helper.service` and `aurora-api.service`.
5. Runs the helper's dry-run self-test.
6. Enables and **restarts** both the helper and the API, then waits for
   `/api/health`. Restarting matters on an update: `enable --now` leaves an
   already-running service on its old code, and the helper would keep the mount
   namespace it started with.

It never touches block devices. If any step fails, nothing is started.

### Directory layout after install

| Path | Purpose | Owner |
| --- | --- | --- |
| `/opt/aurora` | application code, venv, static frontend | root |
| `/var/lib/aurora` | SQLite DB, library, backups, wallpapers, logs | `aurora` |
| `/mnt/aurora/drives` | mount root: one folder per mounted drive | `aurora` |
| `/usr/lib/aurora` | privileged helper | root |
| `/run/aurora/helper.sock` | helper socket | root:`aurora`, 0660 |

## First run

1. From a LAN browser, open `http://<device-ip>:8788/`. The dashboard opens
   immediately; there is no account to create.
2. Plug in a USB drive or SD card. Aurora finds it and mounts it by itself
   under `/mnt/aurora/drives`; there is no approve step. Open **Storage** to
   see it. See [Storage and drives](#storage-and-drives) below for details.
3. Open **Settings → Backups** and choose a destination. Same-disk backups are
   not disaster protection; attach an external volume for a second copy.

Because there is no login, treat the network as the security boundary: see
[security.md](security.md).

## Storage and drives

Aurora treats a drive as a thing with an identity, not as `/dev/sdX`. Device
names change when a stick is replugged; the filesystem UUID, the partition UUID
or the disk serial does not. Everything else follows from that.

### Where a drive appears

| Path | What it is |
| --- | --- |
| `/mnt/aurora/drives` | the mount root — the only place Aurora mounts a drive |
| `/mnt/aurora/drives/CHILLDRIVE` | one folder per mounted drive, named after the drive |
| `/var/lib/aurora` | Aurora's own data, kept apart from your files |

The folder is a mount point, not storage. While the drive is unmounted the
folder is empty; when it is mounted, the drive's own contents appear inside it.
The folder name comes from the drive's approved display name (its filesystem
label by default). A drive with no label gets a short identity tag, and two
connected drives with the same name get a suffix — the UUID remains the
identity that is approved and re-checked before every mount, so the folder
name is only a label.

Both systemd units set `AURORA_MOUNT_ROOT=/mnt/aurora/drives`; they must agree,
because the helper refuses a target outside the same root the API uses. If the
variable is unset (running from a checkout), the root is `<data>/mnt` instead.

### Plug in, and Aurora mounts it

1.0.7 has no approve step and no take-over step. When a plug-in drive (USB
stick, SD/eMMC card) is connected, a background watcher records its stable
identity in SQLite and mounts it read/write under `/mnt/aurora/drives` with
the safe defaults: the drive's label as the folder name, ownership options so
the `aurora` service user can write, and an ownership repair (`chown` of the
drive's tree) when the filesystem stores ownership itself (ext4, xfs, btrfs,
f2fs). A read-only choice made with the Storage switch is kept and applied to
the next mount.

| State | Meaning |
| --- | --- |
| `unmounted` | connected and ready; Aurora mounts it by itself |
| `mounted` / `read-only` | mounted under the mount root, or by the system elsewhere; writable or not |
| `unformatted`, `unsupported`, `system` | never mounted, with the reason shown |
| `ambiguous` | no stable identity, so Aurora will not mount it |

A drive the kernel already has mounted under `/mnt/aurora/drives` is Aurora's own
mount: it is listed as `mounted` (or `read-only`), and pressing Mount adopts it
(rechecks identity, tests read/write, records the mount and notifies) instead of
refusing with "already mounted". A drive the system mounted elsewhere (for
example a desktop mount under `/media/<user>/<label>`) is listed as `mounted`
too and stays in the Vault, the Aurora Library and the Chronicle drive list
even when that folder belongs to the desktop user and is closed to Aurora's
service user. Each connected drive has a one-tap **Use for Aurora Library**
action in Storage: it saves the drive as the Vault, Library and Chronicle
upload location by stable identity. A desktop mount Aurora can read and write
is used where it is; when it is not usable there (the usual case: the desktop
mounted it owned by its own user), that tap is the consent for Aurora to
release the desktop mount and mount the drive under `/mnt/aurora/drives` with
ownership, then repair ownership if needed. A busy desktop mount is refused,
never force-unmounted. The background watcher never unmounts or takes over a
desktop mount by itself, and a mount the desktop owns has no Unmount button.
Discovery reads
`/proc/self/mountinfo` as well as `lsblk`, because a mount the kernel has can be
missing from `lsblk` (for example a FUSE exFAT mount), and the API and the
helper run in the same host mount namespace so they always agree.

The safety rules did not change: internal disks and the running system disk
are never listed, mounted or changed by Aurora, and Aurora never formats,
repartitions or erases storage.

### Mounted, and still not writable

A mount can succeed and still be useless, so the Storage page reports the
result of a real read and a real write as the `aurora` service user, next to
each mounted drive:

| Shown | What it means | What to do |
| --- | --- | --- |
| `Aurora can read and write` | nothing to do | — |
| `read-only for Aurora` | mounted read-only, so browsing works and saving does not | turn on the **Read/write** switch (Aurora unmounts the drive and mounts it again read/write) |
| `Aurora cannot read this drive` | the mount point belongs to another user and excludes `aurora` | Aurora repairs ownership by itself; if it still cannot write, the reason stays visible on the card |

A new plug-in drive mounts read/write by default. A mounted drive keeps the
flags it was mounted with, so the **Read/write** switch on the card unmounts
the drive (never forced) and mounts it again with the new mode, instead of
changing a setting that the running mount would ignore.

The third case is about ownership, not about Aurora's settings. exFAT, vfat and
NTFS take their owner from mount options and Aurora passes `uid`/`gid` in both
modes. ext4, xfs, btrfs and f2fs store ownership in the filesystem, so a drive
formatted on a laptop arrives owned by that machine's first user (often uid
1000). Aurora runs as its own service user and cannot write inside it — or, if
the mode is restrictive, cannot even read it. Aurora's background watcher asks
the helper to give the service user ownership of the drive's folders and files
by itself when a mounted drive is not writable, stops after a documented number
of entries, and reports the result.

What that repair does and does not do:

* it changes the owner (and adds the owner's read/write bits) — it never changes
  the file contents, never deletes anything, and never formats;
* it never follows a symlink out of the drive, so a shortcut on a borrowed
  drive cannot become a change to the host's files;
* it only accepts an existing mount point inside `/mnt/aurora/drives`, and the
owner is always the data directory's owner, never a uid the caller names;
* if the drive is mounted read/write but the write still fails, the reason is
  shown again rather than a success message.

A drive you intend to move between a Windows machine and the Pi is happiest as
exFAT, where this question does not come up at all.

Aurora never formats, partitions, erases or repairs a device: there is no such
operation in the helper, so there is no endpoint, button or setting for it.
Mounts go through the privileged helper, which re-reads the UUID from the kernel
before touching anything and refuses a target that is not empty. Unmounting is
never forced, so a busy volume is reported instead of pulled out from under a
running program.

### Mounting a drive by hand (first test)

Useful before approving anything, or when a drive misbehaves. Identify the
device from the kernel, never from its position:

```bash
lsblk -o NAME,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINTS,MODEL
sudo blkid /dev/sda1        # confirm UUID and TYPE for the partition you mean
sudo mkdir -p /mnt/aurora/drives/CHILLDRIVE
sudo mount -o ro /dev/sda1 /mnt/aurora/drives/CHILLDRIVE
findmnt /mnt/aurora/drives/CHILLDRIVE
ls -lah /mnt/aurora/drives/CHILLDRIVE
sudo umount /mnt/aurora/drives/CHILLDRIVE
```

Read-only (`ro`) for the first look. Mounting by hand under `/mnt/aurora/drives`
puts the drive inside Aurora's own mount root, so Aurora adopts the mount as
its own; mounting it under `/media`, `/run/media` or anywhere else also works:
Aurora lists the drive as `mounted` and uses it where it is, and does not move
it. If `umount` reports the
drive is busy, find the user with `sudo fuser -vm /mnt/aurora/drives/CHILLDRIVE`
and close it. Never run `mkfs`, `fdisk`, `parted` or a repair tool on a drive
that holds data you want.

### Auto-mount and boot

Aurora does not write `/etc/fstab`. Every connected plug-in drive with a
supported filesystem is mounted by the API watcher (every few seconds, and at
startup) through the same validated path as a manual mount. That keeps one
owner of the mount state, and a missing drive never delays boot because nothing
waits on it. Unmounting a drive from the Storage page keeps it unmounted until
it is unplugged and plugged in again, or you press Mount.

If you write your own fstab or systemd mount unit for a drive, use `nofail` and
a UUID. Aurora lists the drive as `mounted` and uses it where it is; it does
not unmount or move a mount it did not create from the Storage page.

### Storage Manager repair (1.0.10)

Read `README.md` → **Storage repair guide (1.0.10)** first. Run the read-only Phase 1 block (`scripts/pi_storage_diagnose.sh`) on the Pi and read the output before any repair. To back up and repair safely:

```bash
cd aurora-1.0.11
sudo bash deploy/storage-repair.sh check    # read-only inspection, changes nothing
sudo bash deploy/storage-repair.sh repair   # asks YES, backs up /etc/fstab + aurora.db first
```

`repair` fixes only mount-root ownership (`aurora:aurora`, mode 0750), restarts `aurora-helper`, and writes and removes one hidden test file as user `aurora`. It never formats, erases, repairs a filesystem, force-unmounts or uses `chmod 777`. In the web UI, **Storage Manager → Run diagnostics** gives the same checks with a **Fix:** line for each warning. The settings `automount_enabled`, `auto_repair_enabled` and `allow_local_writes` are in **Storage Manager → Automatic behaviour**; every change is backed up under `/var/lib/aurora/backups/storage-config/`. While `allow_local_writes` is off (default), Vault writes are refused if the expected external drive is missing, so files never silently land on the Orange Pi system disk.

## LAN exposure and firewall

The systemd unit sets `AURORA_BIND=0.0.0.0` so other devices can reach Aurora.
If you prefer loopback-only, edit `/etc/systemd/system/aurora-api.service`:

```ini
Environment="AURORA_BIND=127.0.0.1"
```

Then `sudo systemctl daemon-reload && sudo systemctl restart aurora-api`.

Restrict the port to your LAN with nftables/ufw, for example:

```bash
sudo ufw allow from 192.168.1.0/24 to any port 8788 proto tcp
sudo ufw deny 8788/tcp
```

Do **not** forward port 8788 from the internet. HTTP is unencrypted.

## Web name (mDNS)

`deploy/setup.sh` names the machine `homecloud`, so `http://homecloud.local:8788/`
works from Windows, macOS, Linux and phones without editing a hosts file.
Aurora also advertises `_aurora._tcp` and `_chronicle._tcp` for the Chronicle
phone app. `deploy/install.sh` and `deploy/update.sh` install the Avahi service
file; when it is absent (for example after a wireless Update Centre update,
which cannot write `/etc/avahi/services`) the API announces the same services
itself from a small mDNS responder on UDP 5353 as the ordinary `aurora` user.
No root and no extra package are needed. Set `AURORA_CHRONICLE_MDNS=0` to turn
it off, or `AURORA_MDNS_HOSTNAMES` to choose the advertised host names. To do
it yourself, or to change the name later:

```bash
sudo apt install -y avahi-daemon        # mDNS responder
sudo hostnamectl set-hostname homecloud # publishes homecloud.local
```

Re-running the setup is the tidier route, because it also updates `/etc/hosts`
and remembers the name:

```bash
sudo AURORA_HOSTNAME=attic bash deploy/setup.sh   # -> attic.local
```

If a device does not resolve `.local`, use the IP address or add a DNS entry on
your router. The in-app **Settings → Account → Site name** is different: it
renames the sidebar wordmark and browser tab, not the address.

## Chronicle phone pairing (1.0.11)

1. On the Pi, update to 1.0.11 from **Settings → Update Centre → Check for updates → Install** in the Aurora browser page, or run `cd /home/ithiel/auroraos && git pull && sudo bash deploy/update.sh` from your clone. That replaces `backend`, `migrations`, `frontend/dist`, `VERSION` and restarts the API. 1.0.11 does not change the helper, the systemd units or the database schema, so no extra step is needed. If Update Centre reports a problem, unzip the ZIP and run `sudo bash deploy/update.sh` from `aurora-1.0.11`.
2. Install **Chronicle 1.2.2** (`Chronicle-1.2.2-debug.apk` from the Drive folder) or 1.3.0 on the phone. Do not use the 25 Dec 2026 1.2.0 build: it has `usesCleartextTraffic=false`, so Android blocks plain `http://` to the Pi and Aurora cannot bypass that block from the server side.
3. Put the phone and the Pi on the same Wi-Fi. Open **Aurora → Chronicle** and open Chronicle on the phone. The phone finds Aurora (`_aurora._tcp`, `_chronicle._tcp`, `http://homecloud.local:8788`) and asks Aurora to pair.
4. With no pairing code, Aurora accepts the phone request at once and Chronicle connects without another tap. If `AURORA_CHRONICLE_PAIR_CODE` is set, tap **Accept phone** in Aurora and enter the code in Chronicle. The phone saves its token; next time it opens, resumes or reconnects to Wi-Fi it connects with that saved token and no second Accept.
5. If discovery does not find the Pi, type the address from Aurora's Chronicle page (`http://homecloud.local:8788` or `http://<pi-ip>:8788`). Pairing by hand needs an invite code: type `aurora` unless `AURORA_CHRONICLE_PAIR_CODE` is set. **Forget** on the phone in Aurora revokes it.

Every pair attempt appears in `/var/lib/aurora/logs/aurora.log` and `journalctl -u aurora-api` as a `chronicle.pair` line with the caller IP, app version and result. Invite codes and device tokens are never logged.

Troubleshooting from a browser or a shell on the LAN:

```bash
curl -s http://<pi-ip>:8788/api/chronicle/v1/health
curl -s http://<pi-ip>:8788/api/chronicle/v1/status   # discovery.advertised, urls, paired
```

If `discovery.advertised` is false and `discovery.reason` is `avahi-service`, Avahi is already announcing the services. If the phone still cannot connect, check that the Pi answers on port 8788 from another device and that the router does not isolate Wi-Fi clients.

## HTTPS

The one-command option installs nginx, creates a local certificate authority in
`/etc/aurora/tls`, issues a certificate for the `.local` name and the LAN IP,
puts nginx in front on port 443, and pins the API to `127.0.0.1:8788` with
`AURORA_HTTPS=1`:

```bash
sudo bash deploy/https.sh              # https://<hostname>.local/
sudo bash deploy/https.sh homecloud    # choose the name explicitly
sudo bash deploy/https.sh --revert     # back to plain HTTP on 8788
```

The CA certificate is printed at the end; install it as a trusted root on each
device to avoid the browser warning. Devices that do not trust it still work
with a click-through warning. The certificate lasts 825 days; re-running the
script reissues it while keeping the same CA.

To wire it by hand instead, use the nginx template in `deploy/nginx-aurora.conf`:

1. Obtain a certificate for a local name (for example via your router's DNS or
   a private CA). Public ACME certificates need a public name.
2. Copy the template to `/etc/nginx/sites-available/aurora` and edit the
   hostname and certificate paths.
3. Enable it, test, and reload: `sudo nginx -t && sudo systemctl reload nginx`.
4. Change the API bind to `127.0.0.1` so only nginx can reach it.
5. Set `AURORA_HTTPS=1` in the API unit, then `daemon-reload` and restart so
   Aurora reports HTTPS in the interface.

Aurora does not manage certificates or DNS. `aurora.local` requires mDNS
(Avahi); an IP address always works as a fallback.

## Configuration

Environment variables (systemd unit or shell):

| Variable | Default | Meaning |
| --- | --- | --- |
| `AURORA_DATA_DIR` | `./var` | Data root: DB, library, backups, logs |
| `AURORA_DB` | `<data>/aurora.db` | SQLite path |
| `AURORA_LIBRARY_DIR` | `<data>/library` | Vault library root |
| `AURORA_BACKUP_DIR` | `<data>/backups` | Local backup destination |
| `AURORA_MOUNT_ROOT` | `/mnt/aurora/drives` (units); `<data>/mnt` when unset | Aurora-managed mount points |
| `AURORA_BIND` | `127.0.0.1` | Listen address |
| `AURORA_PORT` | `8788` | Listen port |
| `AURORA_HTTPS` | off | Report HTTPS in the UI; set only behind TLS |
| `AURORA_MAX_UPLOAD` | 20 GiB | Per-file upload ceiling |
| `AURORA_METRICS_INTERVAL` | 5 s | Sampler interval (minimum 2) |
| `AURORA_HELPER` | `/usr/lib/aurora/aurora-helper` | Helper path |
| `AURORA_HELPER_ENABLED` | off | Must be on for mount actions |
| `AURORA_HELPER_SOCKET` | `/run/aurora/helper.sock` | Unix socket |
| `AURORA_DEMO` | off | Labelled demo volumes only; never production |

In-app settings store non-secret values in SQLite (site name, retention
guidance, thresholds, privacy switches). No credentials are stored because
this build has no login, and the config export contains no secrets.

## Service management

```bash
sudo systemctl status aurora-api aurora-helper
sudo systemctl restart aurora-api
sudo journalctl -u aurora-api -n 80 --no-pager
```

The API unit is sandboxed: no new privileges, `ProtectSystem=full`, one writable
path (`/var/lib/aurora`), read-only home. It is deliberately not `strict`:
`strict` makes the whole filesystem read-only and hands paths back with
`ReadWritePaths=`, which is a **bind mount**, and a bind does not include
subdirectories mounted later. A drive the helper mounted after the API started
would then be mounted in the kernel and an empty, unwritable folder in the
Vault. `full` leaves `/mnt` alone and the service's namespace is a slave of the
host's, so new mounts appear. `tests/test_helper_policy.py` pins this. The
helper is root but capability-bounded and reachable only over the group-owned
unix socket.

The helper unit is the one place where mount-namespace sandboxing is left off,
deliberately: `ProtectSystem=`, `ProtectHome=`, `PrivateTmp=`,
`ProtectKernelTunables=` and `ProtectControlGroups=` each give a service its own
mount namespace, and systemd attaches that namespace to the host as a slave, so
mounts made inside it never propagate out. A drive the helper mounted that way
would be mounted and invisible at the same time. Its boundary is the operation
allowlist in `policy.py` instead. Do not add those directives back.

## Updating

Prototype updates are manual and reviewed. Aurora does not update the base OS
or reboot automatically.

Copy the new Aurora folder to the device (USB stick, `scp`, `sftp`) and run the
updater **from that copy**, not from the old install:

```bash
cd /media/usbstick/aurora      # the folder you copied over
./deploy/update.sh --check     # no root: what differs, and why it might not show
sudo ./deploy/update.sh        # install, restart both services, verify
```

Copying the folder on its own changes nothing, and that is the usual reason an
update looks like it did nothing: the services read `/opt/aurora` and
`/usr/lib/aurora`, and only the installers write there. `--check` names the
other two causes before anything is replaced:

- the services started before the newest installed file, so the old process (and
  for the helper, its old mount namespace) is still the one answering;
- `frontend/dist` is older than `frontend/src`, so the interface would install
  unchanged. Rebuild with `cd frontend && npm ci && npm run build`;
- a systemd drop-in under `/etc/systemd/system/aurora-helper.service.d/` adds
  `ProtectSystem=`, `ProtectHome=`, `PrivateTmp=`, `ProtectKernelTunables=` or
  `ProtectControlGroups=`. The drop-in restores the private mount namespace the
  shipped unit avoids, and the unit file itself still looks correct.

For 1.0.11 (from 1.0.6 to 1.0.10) you can also use **Settings → Update Centre → Check for updates → Install** in the browser; it replaces the same app files (`backend`, `migrations`, `frontend/dist`, `VERSION`) as the `aurora` user and restarts the API. 1.0.11 does not change the helper or the systemd units. If the Pi is still on 1.0.8 or 1.0.9, run `sudo bash deploy/update.sh` once from the unzipped `aurora-1.0.11` folder after Update Centre so the helper gets the read-only checks added in 1.0.10. Use the manual command below when Update Centre reports a problem or the Pi is still on 1.0.5 or older.

`sudo ./deploy/update.sh` refuses to install with a stale frontend build or a
sandboxing drop-in, checks that the backend still imports before restarting
anything, then restarts the helper and the API. It ends by printing the helper's
self-test (including whether its mount namespace is shared with the host) and
each service's start time and PID, so what is running is visible rather than
assumed.

It also prints the interface bundle it just installed. The same name is served
at `/api/health`:

```bash
curl -s http://<device-ip>:8788/api/health     # {"status":"ok",...
                                               #  "build":{"bundle":"index-....js",...}}
```

Compare `build.bundle` with `assets/` in the folder you copied. Different names
mean the install did not land — usually because the copy was not installed at
all, or because the services were never restarted. `install.sh` replaces
`/opt/aurora/frontend/dist` wholesale for this reason: copying a `dist` into an
existing `dist` nests it as `dist/dist` and leaves the old interface in place
while every command still reports success.

A git checkout can still use `sudo deploy/install.sh`, which installs the same
files from the repository root and keeps an existing venv.

If HTTPS was set up with `deploy/https.sh`, an update keeps it: that script's
drop-in (`aurora-api.service.d/20-https.conf`) moves the API to `127.0.0.1` and
is left alone, `deploy/update.sh` reloads nginx instead of dropping the proxy,
and it prints the `https://` address rather than the plain-HTTP port. The same
drop-in means the API itself is not reachable from another device, so check the
site through nginx (`https://<device-ip>/`) after an update.

When a browser on another device says it cannot connect over HTTPS, run the
read-only check on the Pi instead of guessing:

```bash
bash deploy/https.sh --status
```

It reports whether the proxy drop-in, nginx, a listener on 443, the certificate's
names and the firewall are all in order, then makes a real request to each of
the device's own LAN addresses with the certificate validated. It needs no root
and changes nothing. `https.sh` covers every IPv4 address of the device in the
certificate and opens 443 in ufw/firewalld, so the remaining reason a laptop is
refused is usually its own network (guest Wi-Fi isolation, router client
isolation). The old `http://<device-ip>:8788/` address is handled: the API is
loopback-only behind the proxy, and nginx keeps a listener on that address only
to answer with a 301 to https, so a bookmark saved before HTTPS keeps working
instead of failing with a refused connection.

Before updating, export configuration from Settings → About → Export, and take
a verified backup. Test the update on a non-critical install first. There is no
automatic rollback; recovery is documented in [recovery.md](recovery.md).

## Multiple devices and mDNS

Aurora is designed for one administrator per instance. Multiple Aurora devices
on one LAN are independent; use distinct hostnames and do not point two
instances at the same data directory. mDNS is optional; install Avahi from the
App Garden if you want `http://aurora.local:8788`.

## Optional integrations

Samba, SSH, Syncthing, Jellyfin, Cockpit, Avahi, Fail2ban and smartmontools are
in the curated App Garden. Each lists its package, unit, resource guidance and
security note. Installation is explicit and audited. Aurora never creates a
share or enables SSH automatically. Disable the integration with the same App
Garden action; data in the Vault is untouched.

## Xander (optional assistant)

Xander's briefing works with no configuration. The conversation needs an
OpenAI-compatible model endpoint, named in the API service environment:

```bash
AURORA_XANDER_KEY=...                       # required for a hosted model only
AURORA_XANDER_BASE_URL=https://api.z.ai/api/paas/v4   # default; any compatible endpoint works
AURORA_XANDER_MODEL=glm-4-flash             # default
```

### A model on your own machine

A loopback endpoint needs no key: point the base URL at a local OpenAI-compatible
server and name the model you downloaded. Aurora omits the `Authorization`
header entirely in that case.

```bash
AURORA_XANDER_BASE_URL=http://127.0.0.1:11434/v1   # Ollama (llama.cpp/LM Studio similar)
AURORA_XANDER_MODEL=llama3.2:1b
```

Aurora only cares that the server answers `POST <base>/chat/completions` with an
OpenAI-shaped reply, so the model is your choice. Note the hardware: an Orange
Pi Zero 3 with 2 GB of RAM will run a 1B-parameter model at a few tokens per
second at best, with the rest of the board's memory under pressure. A laptop on
the same network is the better host — run the model there and point
`AURORA_XANDER_BASE_URL` at that machine's LAN address (the key is then optional
only for a loopback address, so a remote laptop needs `AURORA_XANDER_KEY` set to
anything or a reverse proxy that authenticates).

Put them in `/etc/systemd/system/aurora-api.service.d/xander.conf` as
`Environment=` lines (mode 0600 if a key is in the file), then
`systemctl daemon-reload && systemctl restart aurora-api`. The key is read from
the environment only: it is never written to SQLite, returned by an API route,
included in a configuration export or written to the log. Xander has no shell,
no file access and no setting-changing route — it answers from a snapshot of
Aurora's own state.
