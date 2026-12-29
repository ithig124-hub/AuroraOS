# AURORA

**Your home. Your data. Your OS.**

Aurora is a browser-first, local-first home server for single-board computers such as the Orange Pi Zero 3 (2 GB) and the Raspberry Pi 5. It runs alongside an existing Armbian/Debian (Raspberry Pi OS 64-bit) installation, needs no desktop environment, and never formats, repartitions or erases storage.

**Current release: ODYSSEY 1.0.18.** 1.0.18 makes the Cloudflare remote bridge live from the Terminal page: a **Remote access** card in System -> Terminal saves the bridge address and bridge key and runs the one-time setup (install cloudflared, save the key, enable `aurora-tunnel.service` at boot, check the https link). `sudo aurora-remote-setup` does the same from the terminal with no arguments. The Worker `aurora-home` is now a closed front door: it needs the bridge key as `X-Aurora-Key`, as the `aurora_key` cookie set by its sign-in page, or as `?aurora_key=` once (then redirected to a clean address with the cookie), forwards only Aurora paths and methods, allows WebSocket upgrades only on `/api/v1/terminal/ws`, caps bodies at 16 MiB, and only proxies to the https tunnel origin registered with the key. The tunnel runner re-registers the quick tunnel URL every minute, so the stable workers.dev address keeps working after a reboot. `POST /api/v1/remote-access/verify` waits for the https link and reports the real result. Chronicle v1 gains `DELETE /api/chronicle/v1/items/{id}` and `DELETE /api/chronicle/v1/trash` aliases, and tests cover upload, SHA-256 verification, download and delete through the remote key gate. The LAN address stays unchanged. 1.0.17 fixes the Terminal page one-time setup that failed with "the Pi administrator username or password was not correct" on a correct password. The helper now drives su and sudo on the PTY with broader prompt matching (including `[sudo] password for ithiel:` with or without a trailing space, and a prompt inside a larger chunk of output), waits a moment before typing the password so a terminal flush cannot discard it, masks any echoed password, writes each step and the last terminal output to the state, and no longer reports a sudoers or prompt problem as a wrong password. The Terminal page loads the saved setup output when it opens (no more empty "No output was recorded" after a reload), shows the failing step and output in the failure card, and adds a password-free **Check setup (no password)** button that checks the no-new-privileges flag, `su`/`sudo` presence, the Pi account's sudo group, PAM su limits, the helper and the updater script. When the one-time setup still cannot run, the page shows the two commands to run over SSH. 1.0.16 adds a **Remote Access** page (`#/remote-access`, System -> Remote Access) so remote access is part of Aurora itself: it shows whether remote access is on or off, the Cloudflare Worker address, the remote key with Show/Copy, and links to the Chronicle pairing card and the remote sign-in page. It lets you connect this Pi to an existing Cloudflare Worker with only the Worker URL and remote key, turn remote access on or off (which also starts or stops `aurora-tunnel.service` through the narrow root script `/usr/local/sbin/aurora-remote`), and see when the tunnel is active. The Cloudflare API token is used only once to create the Worker `aurora-home` and KV store `aurora-home-kv`; Aurora does not store it and the Pi does not need it after setup. Only the URL and remote key are saved in `/var/lib/aurora/remote-access.json` (owner-only), and remote traffic can be switched off at once. The Worker forwards the Aurora WebSocket terminal upgrade and passes the client IP in `x-aurora-client-ip`, as the Terminal page expects. `deploy/cloudflare-tunnel.sh --worker-only` creates just the Worker and its KV store (one key: `target`), separate from any update bucket, bucket Worker or update files. 1.0.15 adds the browser Terminal so you can run commands on the Pi from a laptop or phone without a keyboard, monitor or SSH. Open it from **System -> Terminal** or **More -> Terminal** (`#/terminal`). It connects through the existing Aurora service (an authenticated WebSocket with a PTY), runs a real bash shell as the `aurora` service user and never as root, and uses the same access as the rest of Aurora: LAN trust on the home network, or the remote key (header or `aurora_key` cookie) plus a same-origin check when it comes through the Cloudflare Worker. The Worker now forwards WebSocket upgrades and passes the client IP. Only three privileged forms are allowed: `sudo aurora-update` (with `--check`, `--dry-run` or `--allow-downgrade`), `sudo bash /tmp/aurora-update` (the one-time setup), and the installed update script check; all other sudo, `su`, `pkexec`, `doas` and hidden shell tricks are refused, and dangerous shell commands ask for confirmation first. Sessions end after 10 minutes idle or 2 hours, output is capped per command and per session, commands time out, and every session, command, refusal and setup result is written to the audit log with the caller address (Aurora never logs passwords). A Pi still on 1.0.13 can do the one-time setup in Terminal: enter the normal Pi login account and password once (not saved; a detached helper answers the real `su` and `sudo` prompts on a private PTY with echo off, rate-limited to 5 tries per 10 minutes) and it downloads and runs only the fixed Aurora updater script. After that, `sudo aurora-update`, the Terminal update buttons and Update Centre all do passwordless full updates. The previous one-time command (`curl` the updater script, then `sudo bash /tmp/aurora-update`) also runs inside Terminal, and SSH is unchanged. 1.0.14 makes updates complete without manual steps. Update Centre now installs the privileged helper, both systemd units, the deploy scripts, the narrow sudo rules and the new update commands as well as the app files: it asks the helper to do that, the helper checks the release and its own self-test first, backs up the old files under `/var/lib/aurora-privileged`, reloads systemd, restarts the helper and rolls the app, helper and units back together if anything fails or the new version does not answer. It also adds the terminal one-shot updater `aurora-update` (`sudo aurora-update`): it reads the latest GitHub release, verifies the SHA-256 digest, unpacks it and runs the full `deploy/update.sh` without manual copy or unzip. A Pi still on 1.0.13 or older must install 1.0.14 once with the terminal command in "Start on the Raspberry Pi 5" below, because the old helper does not know the new privileged update operation; after that, Update Centre and `sudo aurora-update` can both do full updates. 1.0.13 fixed the drive check used by Chronicle backups and the Storage Mount action: the backup path reads the real kernel mount table (and the host and helper mount tables) so a drive mounted under `/mnt/aurora/drives/` such as `CHILLDRIVE` is always listed as connected; a Mount request for a drive that is already mounted under `/mnt/aurora/drives/` is adopted and reported as **already mounted and ready** instead of failing with "already mounted"; a mount the service cannot see is marked honestly and never written through the system disk. Near-black panels with crimson, teal and gold accents (ODYSSEY Dark is the default look), a top status bar (time, Wi-Fi, battery, Chronicle connected or not), a Chronicle page with LAN auto-discovery that always loads even when Chronicle is off or the status probe fails, the Chronicle phone API at `/api/chronicle/v1`, Google Drive uploads into the `CHILLDRIVE` folder, wireless updates from GitHub Releases of `ithig124-hub/AuroraOS`, plus the 2 GB memory guard. 1.0.2 makes updates work on a real Raspberry Pi: the updater replaces file contents inside the folders the service user owns (so `/opt/aurora` can stay root-owned), checks restart permission with sudo before changing anything, restores the files and shows the exact cause and fix command when a restart fails, verifies the running version after a manual update, and adds a Diagnostics panel with Copy diagnostics to Update Centre. 1.0.3 fixes the Vault on a real Pi: a plugged-in USB drive is approved read/write and mounted automatically (or taken over from a desktop mount under /media, /run/media or /mnt), ownership is repaired so Aurora's service user can read and write it, the Vault opens on the detected drive instead of the system library, and the local library works even though it lives under /var/lib/aurora. It also ships with Chronicle 1.1.1, whose Android app allows plain http:// to the Pi on the home LAN again (Android had blocked cleartext traffic, so the app could never reach the server). 1.0.4 keeps the Vault on the connected drive at all times: while a USB drive is detected the Vault lists only drives, never the system library, and a call that asks for the old library location is moved to the drive. 1.0.4 also adds same-Wi-Fi pairing: Aurora offers a short-lived pair request at `/api/chronicle/v1/pair-request`, and the Chronicle 1.2.0 app finds Aurora on the Wi-Fi by itself (`_aurora._tcp` / `_chronicle._tcp`), shows a notification and a Connect prompt, and pairs with one tap and no typed code. The Chronicle page has a Send pair request button. 1.0.5 lets you name the drives Aurora should use in Settings → Storage policy (default `CHILLDRIVE`): when a USB drive with a matching label is plugged in, the Vault and the Aurora Library open that drive automatically, other connected drives stay selectable, and any call that asks for the old library location switches into the chosen drive before it reads or writes. Chronicle 1.3.0 adds drive choice to phone uploads: the app lists the drives attached to Aurora, lets you pick one or keep Automatic (the preferred drive from Settings), shows the drive each upload went to, and Aurora saves every verified file in a `Chronicle` folder on that drive only — never on another path, and a phone upload waits when no drive is connected. 1.0.6 fixes USB storage on the Pi: the privileged helper and the API now share the host mount namespace (1.0.5 gave the helper a private one through `ProtectKernelModules=`, so its mount was real only inside the helper and every attempt was refused with “The device is already mounted at /mnt/aurora/drives/CHILLDRIVE”), discovery reconciles `lsblk` with `/proc/self/mountinfo` so a mount the kernel has is never shown as “unmounted”, and a mount request that finds the drive already mounted under `/mnt/aurora/drives` adopts it (checks identity and approval, tests read/write, records the mount and notifies) instead of failing. 1.0.7 simplifies Storage: plug in a drive and Aurora finds it and mounts it by itself — the approve step, the take-over step and their buttons are gone. A drive the system already mounted (for example under `/media`) is used where it is and shown as mounted. Each drive card shows mounted or not, free space, one read-only / read-write switch, Mount, and Unmount or Eject for safe removal. Vault, Library and the Chronicle drives endpoint use a plugged-in drive at once. All of 1.0.6 stays (shared mount namespace, already-mounted adoption, mountinfo discovery), and the safety rules stay: internal disks and the running system disk are never touched, and Aurora never formats or repartitions. 1.0.8 fixes the USB stick the desktop mounted: a drive mounted by the computer desktop under `/media` (or `/run/media`) now appears in Storage, the Vault and the Chronicle drive list even when the desktop user's folder is closed to Aurora's service user, and each connected drive has a one-tap **Use for Aurora Library** button. That tap makes the drive the Vault, the Aurora Library and the Chronicle upload destination at once: a desktop mount Aurora can read and write is used where it is, and otherwise the tap releases the desktop mount and mounts the drive under `/mnt/aurora/drives` with ownership so Aurora can save files. The background watcher no longer unmounts or takes over a desktop mount by itself, and a mount the desktop owns no longer shows Unmount on its card. No Chronicle phone app change is needed. 1.0.9 fixes Chronicle pairing: the phone asks Aurora to pair, the request appears on the Aurora Chronicle page with a clear **Accept phone** button, and the phone can connect with no typed code only after that tap. Aurora remembers each accepted phone and reconnects it with its saved token without another Accept. Aurora also advertises `_aurora._tcp` and `_chronicle._tcp` itself on UDP 5353 as the ordinary `aurora` service user, so home-Wi-Fi discovery works after an Update Centre update that cannot write `/etc/avahi/services`. Typed addresses still work. All 1.0.8 storage behaviour stays. 1.0.10 repairs the Storage Manager: the saved drive configuration is keyed by the drive UUID and keeps one mount path across reboots, the Storage Manager page shows drive health (SMART where the USB bridge supports it), auto-mount settings, read-only diagnostics with repair recommendations and a storage event log. Every write checks the kernel mount table first, and Vault writes to the Orange Pi system disk are blocked while the expected external drive is missing. `deploy/storage-repair.sh` backs up configuration before any change; the repair guide below has the Phase 1 read-only command block and the safe repair steps. 1.0.11 fixes Chronicle pairing on the home LAN: without a pairing code, the phone's pair request is accepted at once so one-tap Connect works again; when `AURORA_CHRONICLE_PAIR_CODE` is set, the request still waits for **Accept phone** and the code. `GET /api/chronicle/v1/health` now returns the stable LAN addresses (raw IP first, then `homecloud.local`) plus the pairing mode; every pair attempt is logged as `chronicle.pair` lines with the caller IP, app version and result (never an invite code or token); and the Chronicle page copy matches the automatic LAN accept. Chronicle 1.2.3 adds Wi-Fi discovery and auto-pairing to the 1.2.1 auto-connect build. All 1.0.10 Storage Manager behaviour stays. 1.0.12 fixes the three status faults seen on the Pi and adds remote access. The service units now allow AF_NETLINK and a netlink-free fallback reads /sys/class/net and SIOCGIFADDR, so the top bar shows Wi-Fi online (or Ethernet) instead of Offline. The top bar reads live Chronicle device presence, so CHRONICLE shows Connected right after a phone connects instead of waiting for the background loop. Storage now asks the helper for its mount table and adopts saved mount paths, so a drive mounted under /mnt/aurora/drives can never show as unmounted; if a stale service unit hides a mount, the card says so and gives the exact update command instead of wrong free space. The helper reports its version and mount namespace, and Storage diagnostics compare them with Aurora. Chronicle's library now indexes photos and videos already on the Aurora drives (files uploaded through the Aurora Vault or web UI) with origin "aurora", so them appear in the phone app, and emptying Chronicle's trash never deletes those originals. Remote access: deploy/cloudflare-tunnel.sh deploys a Worker in the same Cloudflare account (aurora-home.<subdomain>.workers.dev, no domain needed) or uses a named tunnel with your own domain, installs cloudflared as aurora-tunnel.service, creates a random remote key and makes Aurora require that key on every tunnel request (X-Aurora-Key header or browser login cookie); LAN requests stay unchanged. The pairing reply now includes the remote URL and key, so Chronicle 1.2.3 sets itself up on mobile data and shows Local (home network) or Remote (internet). A Pi updating from 1.0.11 or older must use sudo bash deploy/update.sh (Update Centre does not replace the helper or systemd units).

![Aurora dashboard](docs/screenshots/home.png)

## What is here

| Area | Implemented |
| --- | --- |
| **Dashboard** | Live CPU, memory, temperature, network, uptime, storage and audit activity |
| **Storage Manager** | Plug-in drives only — USB, SD/eMMC, removable and hotplug hardware and anything already mounted under `/media`; internal disks are never listed and no setting widens it. Stable UUID identities, automatic read/write mount of a plugged-in drive (a drive the system already mounted is used where it is), one folder per drive under `/mnt/aurora/drives` named after the drive, one read-only / read-write switch, Mount, Unmount and Eject, no approve or take-over step, honest unsupported states, a report of what discovery ignored or left out, an on-demand space audit (biggest files, heaviest folders), a duplicate finder and a daily growth history that projects the date this disk runs out. 1.0.10 adds a saved stable mount path per UUID, drive health through the helper (SMART where supported), global and per-drive auto-mount settings, read-only diagnostics with clear repair recommendations, an event log with notifications, periodic checks and a write guard that blocks system-disk writes while the external drive is missing |
| **Vault** | Uses your chosen USB drive (CHILLDRIVE by default, set in Settings → Storage policy) as the Vault and the Aurora Library as soon as it is plugged in: while a drive is detected the only Vault locations are drives, the matching drive is listed first and marked default, other connected drives stay selectable, and no Vault route can reach the system library; the library is used only when no drive is connected. With scoped file management: upload, download, folders, rename, copy/move jobs, filtering of the folder on screen, a recursive name search over a whole location, a search *inside* text files that returns the matching lines, both with bounds they admit to, favourites, safe previews, per-volume trash |
| **Backup Centre** | Persistent archives, SHA-256 integrity checks, on-demand or scheduled verification of the newest archive, read-only browsing of an archive's contents, a restore *rehearsal* that extracts a sample, compares it with the manifest and discards it, retention that previews what it will delete (and then runs on purpose), restore preview with confirmation token, selected restore into a new folder |
| **App Garden** | 39 curated Debian packages and services across 17 categories — sharing, access, sync, media, network, security, storage, containers, databases, downloads, music, printing, web, monitoring, backup, hardware, utilities — with compatibility/resource checks, real systemd state, journal logs, allowlisted actions, category filters with counts, an installed-only filter, sorting by lightness or name, and an Open button for services that serve their own web page |
| **Observatory** | Bounded metric history, per-core CPU, processes, service state and restart for curated units, network, searchable redacted logs |
| **Automation** | Explicit rules (backup, archive verification, archive rehearsal, low space, trash cleanup, service restart, opt-in webhook) with local execution history |
| **Notebook** | A Notion-style notebook: nested markdown pages with tags, pinning and icons, full search over title/body/tag, `[[page links]]` with a backlinks panel and a link picker, nine page templates, a dated journal page, tickable to-dos, a contents panel, focus mode, page history with restore, a rich-text editor that still saves markdown, autosave with revision conflicts, trash and restore, and export/import as `.md` files in the library |
| **Focus Mode** | A focus timer with short and long breaks, saveable presets and a daily goal; sessions recorded with what was planned and what actually happened, grouped by local day, with a streak, a seven-day chart and a history you can clear. Synthesised ambience (rain, forest, ocean, wind, night) plays only while the timer runs |
| **Utilities** | Calculator with keyboard input, history and a live preview; stopwatch and countdown with notifications; a month calendar with local events; distance, mass, volume, temperature and storage conversion; offline QR codes you can download; clipboard history; network addresses and a local round-trip check |
| **Aurora Daily** | A photograph, an astronomy, science, nature and engineering fact, and the moon's phase — all chosen from bundled content by the date, so it works with no internet at all |
| **Chronicle** | Phone auto-connect without typing an address into Aurora: a paired phone counts as connected while it calls the API, and a background loop probes localhost, remembered peer addresses, ARP neighbours and mDNS `_chronicle._tcp` for `/api/chronicle/v1/health`. The top bar and Chronicle page show connected or not, and keep trying every 8 s while Chronicle is absent. The Chronicle page shows an incoming phone pair request with **Accept phone** / **Decline**; accepted phones are remembered and reconnect with their saved token without another Accept. Aurora advertises `_aurora._tcp` and `_chronicle._tcp` on UDP 5353 by itself as the service user (or leaves it to Avahi when its service file is installed). API: `/api/chronicle/v1` (health, status, pair, pair-request, pair-request/incoming, pair-request/accept, devices, items, uploads, albums, trash). Uploads go to a connected drive only: `/drives` lists attached drives (preferred drive first), an upload names its `driveId` (or uses the preferred drive), and the verified file lands in a `Chronicle` folder on that drive. |
| **Nature Studio** | 22 full themes (palette, photography, typography and surfaces; default ODYSSEY Dark), 13 accents (default crimson/teal/gold), glass and radius tuning, uploaded wallpapers with thumbnails, idle screensaver |
| **Aether** | The owner's startpage, bundled and served at `/aether/` as a tab in the shell: clock and lunar date, search, bookmarks, notes, to-dos, timer, calendar, quote and AI mini-apps, plus a full-screen control that hands it the whole display. Its now-playing music widget is hidden in there, because only its browser extension can feed it. It is a separate document with its own Content-Security-Policy, framed by Aurora, and the one screen in Aurora that loads anything from the internet (web fonts, wallpapers, bookmark icons, weather, and an AI key you enter yourself) |
| **Settings** | Local access, storage policy with preferred drive names (default `CHILLDRIVE`), backup defaults, notifications with optional phone push to an ntfy topic, network, a read-only system self-check, compatibility, config export, recovery |
| **Remote Access** | Page `#/remote-access` (System -> Remote Access): shows On/Off/Not set up, the Cloudflare Worker address, remote key (Show/Copy), tunnel status, and buttons to connect this Pi with a Worker URL and key, turn remote access on or off, open the Chronicle pairing card and open the remote sign-in page. The tunnel helper `/usr/local/sbin/aurora-remote` runs through a single narrow sudo rule and needs no Cloudflare API token; it reads `/var/lib/aurora/remote-access.json`, writes the cloudflared quick-tunnel runner and starts or stops `aurora-tunnel.service`. Turning remote access off blocks remote requests at once with `503 remote_disabled` while the home network keeps working. |
| **Terminal** | Page `#/terminal` (System -> Terminal, or More -> Terminal): a real bash shell on the Pi as the `aurora` service user through an authenticated WebSocket + PTY. Separate WebSocket auth (remote key + same-origin check for tunnel traffic), strict command policy (only `sudo aurora-update`, the one-time `sudo bash /tmp/aurora-update`, and the update-script check are privileged; other sudo and root tools are refused), confirmation for dangerous shell actions, idle/absolute session limits, command timeout, per-command and per-session output limits, and audit rows for session open/close, every command, refusal and setup result. One-time 1.0.13 setup card with a password-gated detached helper (password never in argv, files, logs or audit; 5 attempts per 10 minutes per IP). |
| **Access model** | No login or passcode: one local administrator, open to the LAN, cross-origin write rejection, scoped file paths, helper allowlist, audit log |
| **Privileged helper** | Unix socket, peer-uid check, fixed operation allowlist, identity revalidation, no shell interface |
| **Sports tracker** | Personal Hub: run, walk, cycle and gym sessions in `hub_sport_sessions`; phone-GPS recording with a live distance, moving time, current pace and pause/stop; manual entry; per-session map, 1 km / 400 m / 100 m splits, elevation, calories estimate; weekly goal ring and streak, monthly totals, 7-day and 12-week charts, personal records, history with delete; GPX export and import. Opens from the Sports Centre room (not added to the default dock, so the dock contract stays as tested) |
| **Google Drive** | Page `#/gdrive` (nav: Google Drive). One-time Google OAuth client setup in the page, then **Connect Google Drive** signs in at Google's own page, searches Drive for the folder named `CHILLDRIVE`, remembers its id on the Pi and uploads files from the browser straight into it in 4 MB resumable pieces with progress and plain-word errors. No Google password ever touches Aurora; client id, client secret and token stay owner-only in `/var/lib/aurora/gdrive/` |
| **Wireless updates & memory guard** | Settings → Update Centre reads the latest published release from GitHub (`ithig124-hub/AuroraOS` via the public Releases API), shows the release name, notes and asset size, downloads the release ZIP asset when you press **Update now**, snapshots the previous version, restarts `aurora-api` through a narrow sudo rule and rolls back by itself when the new version does not start. Public repo: no token needed; an optional GitHub token can be saved in Update Centre for a private fork. Update Centre and Settings → Memory guard keep the 2 GB board protected and log what they did |
| **Tests & docs** | Pytest backend/security suites, Playwright browser smoke tests with axe-core accessibility scans and keyboard-only traversal, helper unix-socket tests, install/recovery/threat-model docs |

Aurora is a **working prototype**, not a finished operating system. See [Status and limits](#status-and-limits).

## Start on the Raspberry Pi 5 (from the ODYSSEY ZIP)

This ZIP contains the prebuilt frontend (`frontend/dist`), so the Pi does not need Node. It needs Python 3.11+ and `python3-venv` (both on Raspberry Pi OS 64-bit).

```bash
unzip ODYSSEY-AuroraOS-1.0.18.zip
cd aurora-1.0.18
sudo bash deploy/setup.sh
```

`setup.sh` installs the OS packages and Avahi, sets the LAN name (`homecloud.local`), builds a venv in `/opt/aurora`, installs and starts the `aurora-api` and `aurora-helper` services, and prints the address. Open `http://homecloud.local:8788/` (or `http://<pi-ip>:8788/`) from any browser on the same Wi-Fi. The service listens on `0.0.0.0:8788`, so the phone can reach it.

Already have Aurora installed on the Pi? On 1.0.13 or older, install 1.0.18 once. You do not need a keyboard, monitor or SSH on the Pi:

1. In the old Aurora page on the Pi, open **Settings -> Update Centre -> Check for updates -> Update now**. This installs the 1.0.18 app files and Aurora restarts. The old helper from 1.0.13 cannot replace itself, so this first hop is app files only.
2. Open **Terminal** (System -> Terminal, or More -> Terminal) in the browser. Reload with Ctrl+Shift+R if the menu does not show it yet.
3. In the **One-time setup** card, type your normal Pi login name and password, then press **Download and run one-time setup**. Aurora uses them once, does not save them, and runs only the fixed updater script. Aurora restarts and the page reconnects by itself. On a LAN Pi the local terminal is open already; through Cloudflare remote access, enter the remote key first as usual.
4. When it says **Setup finished**, use the **Install latest update** button or type `sudo aurora-update` in Terminal. From then on, Terminal and Update Centre both do full passwordless updates; SSH still works as before.

The same one-time setup also runs from the terminal below (Aurora accepts only the official `ithig124-hub/AuroraOS` script URL and only `sudo bash /tmp/aurora-update` after confirmation and the Pi login prompt):

```bash
curl -fsSL https://raw.githubusercontent.com/ithig124-hub/AuroraOS/v1.0.18/deploy/aurora-update.sh -o /tmp/aurora-update
sudo bash /tmp/aurora-update
```

That script reads the latest GitHub release, checks its SHA-256 digest, installs the app files, helper, both systemd units, the deploy scripts and `/usr/local/bin/aurora-update`, then verifies the running version. After it finishes, update in either way without a manual copy or unzip:

- **Terminal page or SSH:** `sudo aurora-update`. Add `--check` to see the installed and latest versions only, or `--dry-run` to download and verify only. The Terminal page also has buttons for Check for updates, Download and verify only, and Install latest update.
- **Browser:** Settings -> Update Centre -> Check for updates -> Update now. Update Centre replaces the app files, helper, systemd units, deploy scripts and update commands. It keeps a root-only backup of the old helper and units and rolls them back with the app files if the new version does not start.
- **ZIP once (optional):** unzip `ODYSSEY-AuroraOS-1.0.18.zip`, `cd aurora-1.0.18` and run `sudo bash deploy/update.sh` (use `bash deploy/update.sh --check` first to see what differs).

Remote access is built into Aurora 1.0.18. The Cloudflare Worker `aurora-home` and its KV store `aurora-home-kv` are created once with `deploy/cloudflare-tunnel.sh` (`--worker-only` works from any Linux machine; `--api-token` or `CF_API_TOKEN` is used only for that step; `--kv-id` reuses an existing namespace and `--url` sets the workers.dev address). After that the Cloudflare API token is not stored by Aurora and is not needed on the Pi. On the Pi open **Terminal** (System -> Terminal, `#/terminal`) for the one-time bridge setup: in the **Remote access** card type the bridge address (for example `https://aurora-home.dualcore-connect.workers.dev`) and the bridge key, then press **Save key and set up**. It installs cloudflared, saves the key, enables `aurora-tunnel.service` at boot, waits for the https link through Cloudflare and shows it. After the key is saved, `sudo aurora-remote-setup` in the terminal does the same check and prints the link. The same bridge address and key can also be saved on **Remote Access** (System -> Remote Access, `#/remote-access`), which has the full on/off switch:
- If the Worker address and remote key are not saved yet, type them in the form and press **Save and turn on**.
- The page shows the remote address, the remote key (Show/Copy), whether remote access is on or off, and whether `aurora-tunnel.service` is active.
- **Turn off remote access** refuses remote requests at once and stops the tunnel; **Turn on remote access** starts it again with the saved URL and key, with no new Cloudflare API token.
- **Open Chronicle pairing** goes to the Chronicle page; **Remote sign-in page** opens `/remote-login` where Chrome or any browser enters the remote key once. Chronicle pairs on the home Wi-Fi and receives the remote address and key automatically, or you type them once in Chronicle -> Settings -> Remote access.

Only the remote address and remote key are stored on the Pi, in `/var/lib/aurora/remote-access.json` (mode 0600/0640, readable only by root and `aurora`). The Cloudflare API token is never written to that file, the repo or Aurora. See `docs/remote-access.md`.

The updater scripts print each step in plain words and are safe to run twice. At the end they ask `/api/health` which version is answering and stop with an error if it is not the new version. If the version on screen still looks old, reload the page once with Ctrl+Shift+R. To see why an update failed, open Settings -> Update Centre -> Diagnostics and press **Copy diagnostics**; also run `sudo journalctl -u aurora-api -n 60 --no-pager` on the Pi.

Manual run without installing (useful for a first look):

```bash
cd aurora
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
AURORA_BIND=0.0.0.0 PYTHONPATH=backend .venv/bin/python -m uvicorn \
  --factory aurora_api.app:app_factory --host 0.0.0.0 --port 8788
```

### Storage repair guide (1.0.10)

Run this read-only block on the Pi over SSH and keep the output. It changes nothing and writes no file (the script `scripts/pi_storage_diagnose.sh` contains the same commands):

```bash
lsblk -f
findmnt -t ext2,ext3,ext4,vfat,exfat,ntfs,ntfs3,xfs,btrfs,f2fs -o TARGET,SOURCE,FSTYPE,OPTIONS
findmnt --target /mnt/aurora/drives/CHILLDRIVE -o TARGET,SOURCE,FSTYPE,OPTIONS
df -hT
sudo journalctl -k -b --no-pager | grep -Ei 'usb|mmc|ext4|vfat|exfat|ntfs|i/o error|read-only|remount|over-current|under-voltage|disconnect' | tail -n 60
id aurora; systemctl show -p User,Group,ExecStart,ActiveState,SubState aurora-api.service aurora-helper.service
stat -c '%U %G %a %n' /opt/aurora /opt/aurora/backend /var/lib/aurora /mnt/aurora /mnt/aurora/drives /mnt/aurora/drives/CHILLDRIVE 2>&1
sudo /usr/lib/aurora/aurora-helper self-test
sudo journalctl -u aurora-api.service -n 200 --no-pager | grep -Ei 'storage|mount|permission|error|denied' | tail -n 30
```

What to look for in the output:

- **`lsblk -f` / `findmnt`**: is `CHILLDRIVE` mounted, on which device, and does the `OPTIONS` column contain `ro`?
- **`OPTIONS` has `ro`**: the filesystem or the kernel mounted it read-only. Switch it to read/write in Storage. If it comes back read-only, the filesystem may have an error; do **not** run repair tools without a backup.
- **No `ro`, but `stat` shows the mount folder owned by `root` or `pi`, or the `aurora-api` user is not `aurora`**: this is a permissions issue. `deploy/storage-repair.sh repair` fixes folder ownership without `chmod 777`.
- **`journalctl -k` lines**: `I/O error`, `EXT4-fs error`, repeated `disconnect` or `over-current` / `under-voltage` mean the drive, cable or power supply needs attention. Copy the lines back before any repair.
- **Helper self-test**: `mount namespace: host` is correct. `PRIVATE` means the helper's systemd unit is sandboxed; run `sudo bash deploy/update.sh` from `aurora-1.0.11`, then check again.

Safe repair order (nothing here formats, erases, repairs a filesystem, force-unmounts or uses `chmod 777`):

1. Update to 1.0.11: **Settings → Update Centre → Check for updates → Install**, or run `cd /home/ithiel/auroraos && git pull && sudo bash deploy/update.sh`. If the Pi was on 1.0.8 or 1.0.9, the update script installs the read-only health and kernel-log helper checks added in 1.0.10.
2. Back up first, then let the script check: `cd aurora-1.0.12 && sudo bash deploy/storage-repair.sh check`.
3. If the output shows an ownership or mount-root problem, run `sudo bash deploy/storage-repair.sh repair`. It asks for `YES`, saves `/etc/fstab` and `/var/lib/aurora/aurora.db` under `/var/lib/aurora/backups/storage-config/manual-<time>/`, fixes ownership of `/mnt/aurora/drives` to `aurora:aurora` mode 0750, restarts `aurora-helper`, and writes and removes one hidden test file as user `aurora`. It never fixes or reformats the filesystem itself.
4. In Aurora → **Storage Manager**, press **Run diagnostics** and read the checks and **Fix:** lines. Use **Use for Aurora Library** or **Repair access** when a drive is mounted but Aurora cannot write to it. **Allow writes to system storage** stays off: while it is off, the Vault refuses writes if the external drive is missing instead of saving to the Orange Pi.
5. Test: upload and delete a temporary file in the Vault, unplug and plug the drive back in (auto-mount must return it to the same path), then reboot and check that it is mounted again and that **Storage → Event log** shows the connect, disconnect and check events.

### Chronicle pairing on the phone (1.0.11)

Use **Chronicle 1.2.4** (`Chronicle-1.2.4-debug.apk` from the Drive folder) or a newer build. A photo job that Aurora answers with "No drive connected" stays queued and retries every minute instead of failing. Builds 1.1.1 and newer allow plain `http://` to private home-network addresses. The 1.2.0 design build from 25 Dec 2026 set `usesCleartextTraffic=false` in the Android manifest, so Android blocked every call to the Pi before it left the phone; Aurora cannot bypass that block from the server side. If the phone still has that build, install 1.2.2 first.

On the same Wi-Fi, open Aurora → Chronicle and open Chronicle on the phone. The phone finds Aurora (`_aurora._tcp`, `_chronicle._tcp`, plus `http://homecloud.local:8788`) and asks Aurora to pair. With no pairing code set, Aurora accepts the LAN request at once, so the phone connects without a second tap and with no typed code. If `AURORA_CHRONICLE_PAIR_CODE` is set, the request waits; tap **Accept phone**, then enter that code in Chronicle. The phone stores its device token; Aurora lists it under Paired phones and the top bar shows **Chronicle connected**. Next time the phone opens, resumes or reconnects to Wi-Fi it uses its saved token and connects without another Accept. To disconnect, press **Forget** on the phone in Aurora or clear the server on the phone.

If automatic discovery fails, use the address shown on Aurora's Chronicle page (`http://homecloud.local:8788` or `http://<pi-ip>:8788`). Pairing by hand needs an invite code: type any code (for example `aurora`) unless `AURORA_CHRONICLE_PAIR_CODE` is set. Every pair attempt is logged in `/var/lib/aurora/logs/aurora.log` and `journalctl -u aurora-api` as `chronicle.pair` lines with the caller IP, app version and result; invite codes and device tokens are never logged.

### Upload drive on the phone (Chronicle 1.3.0)

1. Plug the USB drive into the Pi (CHILLDRIVE by default). Aurora mounts it automatically.
2. In Aurora, open Settings → Storage policy → **Drive names Aurora should use** if you want other names. List them in order, separated by commas. The first connected drive with a matching label is the one the Vault, the Library and Chronicle use automatically.
3. In Chronicle → Settings → **Upload drive**, pick **Automatic (preferred drive)** or one of the connected drives shown there. Tap **Refresh** after you plug in or remove a drive.
4. Upload photos or files. Each job shows the drive it goes to in Activity & queue, and the photo info panel shows where it was backed up. Aurora saves the file in `Chronicle/` on that drive only. If the chosen drive is not connected, the job waits in the queue and says so — it does not upload anywhere else.

If the Chronicle page opens while Chronicle is off, on another network or while the status probe is failing, it still loads: the page shows **Chronicle is not running** (or **Chronicle status unavailable**), the status bar shows **Not connected** / **Unavailable**, and an error boundary catches any render error instead of blanking the screen.

### Google Drive: the CHILLDRIVE folder

Aurora cannot ship a Google OAuth client for your account, so you create one free OAuth client once in Google Cloud and paste its two values into Aurora's Google Drive page:

1. Open `console.cloud.google.com`, pick or create a project, then **APIs & Services → Library → Google Drive API → Enable**.
2. **APIs & Services → OAuth consent screen**: External, add your own Gmail as a test user, add scope `https://www.googleapis.com/auth/drive`, then set Publishing status to **In production** so the sign-in token does not expire after 7 days. For your own account, click **Advanced → Go to app** past the "unverified app" warning.
3. **APIs & Services → Credentials → Create credentials → OAuth client ID**. Choose **Web application** and add the Authorized redirect URI shown on Aurora's Google Drive page (`http://homecloud.local:8788/api/v1/gdrive/callback`, or the address you use + `/api/v1/gdrive/callback`). A **Desktop app** client also works: Aurora then uses the loopback URL `http://127.0.0.1:8788/api/v1/gdrive/callback` and you paste the link you land on after signing in.
4. On the Google Drive page in Aurora paste the Client ID and Client Secret, press **Save OAuth client**, then press **Connect Google Drive** and sign in with Google. On the first connect Aurora searches your Drive for a folder named `CHILLDRIVE`, remembers its id on the Pi, and from then on every upload from the page goes into that folder. If the folder is missing, Aurora shows **CHILLDRIVE not found** and does not upload anywhere else until you create the folder and press **Find CHILLDRIVE again**.
5. Pick one or more files. Large files are sent in 4 MB resumable pieces; each row shows progress, **Uploaded** and an **Open in Google Drive** link, or a plain-word error you can retry.

Client ID, client secret and the sign-in token are stored only on the Pi in `/var/lib/aurora/gdrive/` with owner-only permissions (0600). **Disconnect Google Drive** removes the token.

## Quick start (development)

Requirements: Python 3.11+, Node 20+. No Docker, no root.

```bash
cd aurora

# 1. Backend
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt -r backend/requirements-dev.txt

# 2. Frontend
cd frontend && npm install && npm run build && cd ..

# 3. Run
PYTHONPATH=backend .venv/bin/python -m uvicorn \
  --factory aurora_api.app:app_factory --host 127.0.0.1 --port 8788
```

Open <http://127.0.0.1:8788/>. There is no login, passcode or first-run setup: the dashboard opens straight away.

For UI development, run the API and `npm run dev` in `frontend/`; Vite proxies `/api` to port 8788.

On Windows this repository was developed with a portable Node build and a Python venv; the privileged helper and mount actions are honestly reported as unavailable there.

## Install on the Orange Pi

```bash
# On the Pi, from the repository checkout:
sudo bash deploy/setup.sh
```

`deploy/setup.sh` installs the OS packages, names the machine `homecloud` and installs Avahi so it answers at **<http://homecloud.local:8788/>**, uses the prebuilt frontend (or builds it if missing), runs the installer and waits until the API answers. Browse to that address (or `http://<device-ip>:8788/`) — that is the whole setup. There is no login, no password and no setup code. It is safe to re-run and leaves `/var/lib/aurora` alone. Use `sudo AURORA_HOSTNAME=attic bash deploy/setup.sh` for another name — the choice is remembered on later runs — or `AURORA_NO_HOSTNAME=1` / `AURORA_NO_AVAHI=1` to skip the rename or mDNS.

Copying a newer Aurora folder onto the Pi does not change the running install by itself: the services read `/opt/aurora` and `/usr/lib/aurora`. In the folder you copied, run `./deploy/update.sh --check` (no root: what differs, whether the frontend build is stale, whether a systemd drop-in is sandboxing the helper) and then `sudo ./deploy/update.sh`, which installs, restarts both services and prints what is now running. See [docs/install.md](docs/install.md#updating).

Want HTTPS? `sudo bash deploy/https.sh` adds nginx on port 443 with a local certificate authority; `--revert` puts Aurora back on plain HTTP, and `bash deploy/https.sh --status` says why a device cannot reach it (needs no root, changes nothing).

Because there is no login, every device that can reach the interface has full administrator access. Keep Aurora on a trusted LAN, do not forward the port, and use `AURORA_BIND=127.0.0.1` if it should only be reachable from the Pi itself.

The install creates an `aurora` service user, a venv in `/opt/aurora`, data in `/var/lib/aurora`, installs the helper in `/usr/lib/aurora`, and enables two systemd units. It **does not** touch block devices, partitions, boot configuration or the base OS. See [docs/install.md](docs/install.md) for details, HTTPS and firewall guidance.

## Safety guarantees

- No code path calls `mkfs`, `parted`, `wipefs`, `fsck -y`, `dd`, or a destructive equivalent. Formatting endpoints do not exist.
- A plug-in drive mounts by itself, but only after its stable identity (UUID, PARTUUID or serial) is checked again just before the mount. Internal disks and the running system disk are never mounted or changed by Aurora.
- Unknown or unreadable devices stay unmounted. A failed read-only mount never falls back to writable.
- The browser never sends a shell command. The helper accepts structured operations from a fixed allowlist over a unix socket and checks the caller's uid.
- Busy unmounts fail with an explanation instead of forcing.
- Every Vault write checks the kernel mount table and refuses when the drive is not really mounted. Local system-disk writes are blocked while an external drive is the configured or last-used Vault (`409 system_storage_blocked`, `409 drive_not_mounted`); the only way around is the explicit **Allow writes to system storage** setting, which is off by default. Storage settings are saved to a JSON backup before any change.
- Restores are previewed, require a short-lived confirmation token, verify the archive checksum, and write into a new folder rather than overwriting data.
- Telemetry does not exist and webhooks are off until explicitly enabled. The
  bundled Aether startpage is the only screen that loads anything from the
  internet; it is trusted same-origin code, options of it are opt-in, and the
  rest of Aurora makes no outbound request on its own.

## Repository layout

```
aurora/
  backend/aurora_api/          FastAPI routes, config, DB migrations
  backend/aurora_services/     storage, metrics, files, backups, apps, jobs...
  privileged-helper/           allowlisted root operations over a unix socket
  frontend/                    React + TypeScript static UI (Vite)
  frontend/public/aether/      bundled Aether startpage, served at /aether/
  migrations/                  forward-only SQLite schema
  deploy/                      systemd units, installer, nginx TLS template
  scripts/                     read-only diagnostics, dev runner, acceptance runner
  tests/                       pytest safety/integration suites
  docs/                        architecture, security, install, recovery, API...
  var/                         local development data (ignored)
```

## Documentation

- [Architecture](docs/architecture.md)
- [Security and storage threat model](docs/security.md)
- [Installation and administration](docs/install.md)
- [Recovery and uninstall](docs/recovery.md)
- [API reference](docs/api.md)
- [Decisions and assumptions](docs/DECISIONS.md)
- [Test plan, live acceptance runner and results](docs/tests.md)
- [Benchmarks](docs/benchmarks.md)

## Status and limits

Verified on this development machine (Windows 11, 8 threads, 16 GB):

- Open local access: no login screen, no session cookie, no passcode.
- Cross-origin writes rejected; path traversal and symlink escapes rejected.
- Live metrics against OS readings; unavailable sensors reported as `—`.
- Storage discovery with the plug-in rule applied (an internal disk is
  reported as filtered, never offered), no approval step, mount gating.
- Vault upload/list/preview/rename/folder/copy job/trash/restore, plus name
  search, content search, the duplicate finder (full-hash proof) and the
  on-demand space audit, each including its caps.
- Backup create, SHA-256 verify, contents browsing, restore rehearsal,
  retention preview/apply, restore preview and confirmed restore.
- Storage growth: daily readings recorded and a projection from two days of
  history (verified in tests; the live instance has one day so far).
- Settings, Nature preferences, automation rule creation and manual run
  (including the archive-verification rule).
- Focus Mode: sessions recorded, grouped by local day, streak and totals, one
  session removed without clearing the rest, and a live record/read/remove round
  trip in the acceptance runner.
- The Daily, Focus and Utilities pages render in the browser suite: every
  destination is walked at desktop and mobile size, with an axe-core WCAG scan
  on each and no horizontal overflow.
- A generated QR code decoded back to exactly the text that produced it.
- The read-only system self-check, and phone push delivery over loopback.
- Frontend type-check and production build.
- Live acceptance runner: 19 PASS, 1 SKIP and 5 NOT RUN on this development
  host (including one real backup/verify/restore/cleanup cycle).

**Not verified here and labelled NOT RUN:**

- Real USB hotplug, mount/unmount/eject on the Orange Pi.
- The privileged helper on Linux hardware (unit files and policy are present; hardware acceptance is required).
- Package install/remove and service control on a real systemd host.
- HTTPS reverse proxy with a real certificate.
- Sustained transfer, backup and restore performance on 2 GB hardware.

The Orange Pi zero-copy/2 GB memory budget has not been measured. The observatory reports real samples; it does not invent a budget. Do not call this build production-ready until [docs/tests.md](docs/tests.md) hardware acceptance passes.

## Licence and dependencies

Aurora source is provided for this prototype under the MIT licence (see `LICENSE` if present; otherwise treat as unlicensed prototype code pending a decision). Python: FastAPI, Uvicorn, psutil, Pillow, python-multipart; tests add pytest, httpx and Playwright. Frontend: React, Vite, TypeScript, marked, DOMPurify, Turndown and `qrcode-generator` (MIT, Kazuhiko Arase) for the QR tool. Exact versions are recorded in `backend/requirements.txt`, `backend/requirements-dev.txt` and `frontend/package.json`.
