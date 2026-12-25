"""App Garden: a curated catalogue only — never an arbitrary command runner.

Each entry names a Debian package, an optional systemd unit and honest resource
notes. Install/remove goes through the privileged helper, which has its own
copy of the package allowlist. Service state is read from systemd, and a
catalogue entry that cannot be installed on this host says so with a reason.
"""

from __future__ import annotations

from . import platform_info, proc

CATALOGUE: list[dict] = [
    {
        "id": "samba",
        "name": "Samba shares",
        "tagline": "Share Aurora folders with Windows, macOS and Linux devices on your LAN.",
        "category": "Sharing",
        "package": "samba",
        "unit": "smbd.service",
        "kind": "service",
        "min_ram_mb": 48,
        "min_disk_mb": 60,
        "weight": "light",
        "security": "Exposes chosen folders on the LAN. Set share permissions deliberately.",
        "notes": "Aurora never creates shares automatically.",
        "docs": "https://www.samba.org/samba/docs/",
    },
    {
        "id": "openssh",
        "name": "Secure Shell",
        "tagline": "Encrypted terminal access for administration and file tools.",
        "category": "Access",
        "package": "openssh-server",
        "unit": "ssh.service",
        "kind": "service",
        "min_ram_mb": 16,
        "min_disk_mb": 12,
        "weight": "light",
        "security": "Key-based login only is recommended. Aurora reports the service state, not your sshd config.",
        "notes": "Password logins should be disabled after adding a key.",
        "docs": "https://www.openssh.com/manual.html",
    },
    {
        "id": "syncthing",
        "name": "Syncthing",
        "tagline": "Continuous peer-to-peer folder sync without a cloud account.",
        "category": "Sync",
        "package": "syncthing",
        "unit": "syncthing@aurora.service",
        "kind": "service",
        "min_ram_mb": 128,
        "min_disk_mb": 40,
        "weight": "moderate",
        "security": "Creates a device identity and a local web UI on port 8384.",
        "notes": "The service unit is per-user; Aurora expects an 'aurora' user.",
        "docs": "https://docs.syncthing.net/",
        "web_ui": {"port": 8384, "path": "/", "label": "Syncthing"},
    },
    {
        "id": "jellyfin",
        "name": "Jellyfin",
        "tagline": "Self-hosted media library with browser and TV clients.",
        "category": "Media",
        "package": "jellyfin",
        "unit": "jellyfin.service",
        "kind": "service",
        "min_ram_mb": 512,
        "min_disk_mb": 1024,
        "weight": "heavy",
        "security": "Adds a second web service; keep it on the LAN unless you configure TLS.",
        "notes": "Not recommended on a 2 GB board while transcoding. Measure before enabling.",
        "docs": "https://jellyfin.org/docs/",
        "web_ui": {"port": 8096, "path": "/web/", "label": "Jellyfin"},
    },
    {
        "id": "cockpit",
        "name": "Cockpit",
        "tagline": "Browser-based system administration alongside Aurora.",
        "category": "Access",
        "package": "cockpit",
        "unit": "cockpit.service",
        "kind": "service",
        "min_ram_mb": 96,
        "min_disk_mb": 80,
        "weight": "moderate",
        "security": "Cockpit grants full administrative power. Aurora never proxies it.",
        "notes": "Overlaps with Aurora's own admin surface; enable only if you need it.",
        "docs": "https://cockpit-project.org/",
        "web_ui": {"port": 9090, "path": "/", "label": "Cockpit"},
    },
    {
        "id": "avahi",
        "name": "Local discovery (mDNS)",
        "tagline": "Reach Aurora at aurora.local from devices on the same network.",
        "category": "Network",
        "package": "avahi-daemon",
        "unit": "avahi-daemon.service",
        "kind": "service",
        "min_ram_mb": 12,
        "min_disk_mb": 8,
        "weight": "light",
        "security": "Announces services on the LAN. Disable if you do not want discovery.",
        "notes": "An IP address always works as a fallback.",
        "docs": "https://avahi.org/",
    },
    {
        "id": "fail2ban",
        "name": "Fail2ban",
        "tagline": "Temporarily blocks addresses that repeatedly fail to authenticate.",
        "category": "Security",
        "package": "fail2ban",
        "unit": "fail2ban.service",
        "kind": "service",
        "min_ram_mb": 48,
        "min_disk_mb": 20,
        "weight": "light",
        "security": "Reads service logs and edits firewall rules; review jails after install.",
        "notes": "Complements the login throttling that Aurora already applies.",
        "docs": "https://github.com/fail2ban/fail2ban",
    },
    {
        "id": "smartmontools",
        "name": "Drive health (SMART)",
        "tagline": "Reads SMART attributes from drives that expose them.",
        "category": "Storage",
        "package": "smartmontools",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 8,
        "min_disk_mb": 10,
        "weight": "light",
        "security": "Read-only disk queries; requires root for some devices.",
        "notes": "Health is only shown when a trustworthy SMART reading exists.",
        "docs": "https://www.smartmontools.org/",
    },
    {
        "id": "rsync",
        "name": "rsync",
        "tagline": "Fast incremental copies for scripts and cron jobs.",
        "category": "Storage",
        "package": "rsync",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 4,
        "min_disk_mb": 4,
        "weight": "light",
        "security": "Command-line tool; Aurora itself does not run user-supplied rsync arguments.",
        "notes": "Useful for secondary copies beyond Aurora's own backup jobs.",
        "docs": "https://rsync.samba.org/documentation.html",
    },
    {
        "id": "nfs-server",
        "name": "NFS server",
        "tagline": "Share folders with Linux and Unix clients on the LAN.",
        "category": "Sharing",
        "package": "nfs-kernel-server",
        "unit": "nfs-server.service",
        "kind": "service",
        "min_ram_mb": 32,
        "min_disk_mb": 20,
        "weight": "light",
        "security": "Exports are defined in /etc/exports; Aurora does not edit them.",
        "notes": "Prefer Samba for mixed Windows/macOS networks.",
        "docs": "https://nfs.sourceforge.net/",
    },
    {
        "id": "cifs-utils",
        "name": "SMB client tools",
        "tagline": "Mount shares hosted by another machine (NAS, router, desktop).",
        "category": "Storage",
        "package": "cifs-utils",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 4,
        "min_disk_mb": 6,
        "weight": "light",
        "security": "Credentials are stored outside Aurora; mount actions still require the helper.",
        "notes": "Aurora's Storage Manager only mounts local block devices.",
        "docs": "https://wiki.samba.org/index.php/LinuxCIFS_utils",
    },
    # Containers
    {
        "id": "podman",
        "name": "Podman containers",
        "tagline": "Run containers rootless, with no background daemon watching the socket.",
        "category": "Containers",
        "package": "podman",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 256,
        "min_disk_mb": 320,
        "weight": "moderate",
        "security": "Rootless containers still share the kernel. Run only images you would run directly.",
        "notes": "Nothing is pulled or started until you run a container yourself.",
        "docs": "https://podman.io/docs",
    },
    {
        "id": "docker",
        "name": "Docker Engine",
        "tagline": "The most widely documented container runtime, with compose support.",
        "category": "Containers",
        "package": "docker.io",
        "unit": "docker.service",
        "kind": "service",
        "min_ram_mb": 256,
        "min_disk_mb": 640,
        "weight": "moderate",
        "security": "The daemon runs as root, and membership of the docker group is effectively root access.",
        "notes": "Podman is the lighter choice on a 2 GB board; pick one, not both.",
        "docs": "https://docs.docker.com/engine/",
    },
    # Databases
    {
        "id": "postgresql",
        "name": "PostgreSQL",
        "tagline": "Reliable relational database for small applications and dashboards.",
        "category": "Database",
        "package": "postgresql",
        "unit": "postgresql.service",
        "kind": "service",
        "min_ram_mb": 256,
        "min_disk_mb": 420,
        "weight": "moderate",
        "security": "Listens on localhost by default. Never expose 5432 to the LAN without TLS and real passwords.",
        "notes": "Aurora does not create databases or users for other apps.",
        "docs": "https://www.postgresql.org/docs/",
    },
    {
        "id": "mariadb",
        "name": "MariaDB",
        "tagline": "MySQL-compatible database with socket authentication for the system user.",
        "category": "Database",
        "package": "mariadb-server",
        "unit": "mariadb.service",
        "kind": "service",
        "min_ram_mb": 256,
        "min_disk_mb": 380,
        "weight": "moderate",
        "security": "Root access is by unix socket by default; set a password before enabling TCP.",
        "notes": "Pick either MariaDB or PostgreSQL — running both wastes RAM on a small board.",
        "docs": "https://mariadb.com/kb/en/documentation/",
    },
    {
        "id": "redis",
        "name": "Redis",
        "tagline": "In-memory cache and queue broker for small self-hosted services.",
        "category": "Database",
        "package": "redis-server",
        "unit": "redis-server.service",
        "kind": "service",
        "min_ram_mb": 64,
        "min_disk_mb": 24,
        "weight": "light",
        "security": "Binds to localhost with no password. Redis has no authentication worth exposing to a network.",
        "notes": "Memory use grows with the dataset; watch the Observatory after adding data.",
        "docs": "https://redis.io/docs/latest/",
    },
    # Downloads, music, printing, web
    {
        "id": "transmission",
        "name": "Transmission",
        "tagline": "Lightweight BitTorrent daemon with a browser interface.",
        "category": "Downloads",
        "package": "transmission-daemon",
        "unit": "transmission-daemon.service",
        "kind": "service",
        "min_ram_mb": 128,
        "min_disk_mb": 80,
        "weight": "moderate",
        "security": "Its web UI ships without a password. Set rpc-authentication-required before you start it.",
        "notes": "Downloads land in the service user's home unless you change the settings file.",
        "docs": "https://transmissionbt.com/",
        "web_ui": {"port": 9091, "path": "/transmission/web/", "label": "Transmission"},
    },
    {
        "id": "minidlna",
        "name": "DLNA media server",
        "tagline": "Streams a media folder to TVs and consoles that speak DLNA.",
        "category": "Media",
        "package": "minidlna",
        "unit": "minidlna.service",
        "kind": "service",
        "min_ram_mb": 64,
        "min_disk_mb": 40,
        "weight": "light",
        "security": "Publishes a folder to the whole LAN with no authentication, by design.",
        "notes": "Point media_dir at a folder Aurora does not rewrite; the index is rebuilt on start.",
        "docs": "https://minidlna.sourceforge.net/",
    },
    {
        "id": "mpd",
        "name": "Music Player Daemon",
        "tagline": "Plays local audio reliably on a headless board.",
        "category": "Music",
        "package": "mpd",
        "unit": "mpd.service",
        "kind": "service",
        "min_ram_mb": 48,
        "min_disk_mb": 20,
        "weight": "light",
        "security": "Control port is localhost-only until you change the config; no authentication exists.",
        "notes": "Needs an audio output device that the kernel sees; USB sound cards work.",
        "docs": "https://mpd.readthedocs.io/",
    },
    {
        "id": "cups",
        "name": "Print server",
        "tagline": "Share a USB printer with the other machines on your network.",
        "category": "Printing",
        "package": "cups",
        "unit": "cups.service",
        "kind": "service",
        "min_ram_mb": 96,
        "min_disk_mb": 70,
        "weight": "moderate",
        "security": "The admin UI on port 631 can add printers; restrict it to the LAN.",
        "notes": "Add the printer at localhost:631 after installing — Aurora does not do it for you.",
        "docs": "https://openprinting.github.io/cups/",
        "web_ui": {"port": 631, "path": "/admin", "label": "CUPS"},
    },
    {
        "id": "nginx",
        "name": "nginx",
        "tagline": "Static file serving and a reverse proxy for services on this box.",
        "category": "Web",
        "package": "nginx",
        "unit": "nginx.service",
        "kind": "service",
        "min_ram_mb": 32,
        "min_disk_mb": 24,
        "weight": "light",
        "security": "Whatever you serve is public on the LAN. Aurora's own TLS setup is separate.",
        "notes": "Shares port 80; Aurora listens on 8788 so both can coexist.",
        "docs": "https://nginx.org/en/docs/",
        "web_ui": {"port": 80, "path": "/", "label": "Default site"},
    },
    {
        "id": "mosquitto",
        "name": "MQTT broker",
        "tagline": "Message broker for sensors, ESP boards and home automation.",
        "category": "Network",
        "package": "mosquitto",
        "unit": "mosquitto.service",
        "kind": "service",
        "min_ram_mb": 24,
        "min_disk_mb": 16,
        "weight": "light",
        "security": "The packaged config allows anonymous localhost clients only; require credentials before opening 1883.",
        "notes": "Pairs well with an ESP32 publishing sensor readings.",
        "docs": "https://mosquitto.org/documentation/",
    },
    {
        "id": "wsdd",
        "name": "Windows discovery (WSD)",
        "tagline": "Makes a Samba box appear in Windows Explorer's Network view.",
        "category": "Network",
        "package": "wsdd",
        "unit": "wsdd.service",
        "kind": "service",
        "min_ram_mb": 12,
        "min_disk_mb": 8,
        "weight": "light",
        "security": "Announces this host on the LAN over multicast; it grants no access by itself.",
        "notes": "Only useful alongside Samba shares.",
        "docs": "https://github.com/christgau/wsdd",
    },
    {
        "id": "wireguard",
        "name": "WireGuard tools",
        "tagline": "Fast modern VPN client and server tooling for remote access.",
        "category": "Network",
        "package": "wireguard-tools",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 8,
        "min_disk_mb": 8,
        "weight": "light",
        "security": "Brings up interfaces that reach beyond your LAN; keep private keys root-only.",
        "notes": "Aurora does not manage keys or interfaces — this installs the tools only.",
        "docs": "https://www.wireguard.com/quickstart/",
    },
    # Monitoring
    {
        "id": "node-exporter",
        "name": "Prometheus node exporter",
        "tagline": "Exposes CPU, memory, disk and network metrics for scraping.",
        "category": "Monitoring",
        "package": "prometheus-node-exporter",
        "unit": "prometheus-node-exporter.service",
        "kind": "service",
        "min_ram_mb": 24,
        "min_disk_mb": 24,
        "weight": "light",
        "security": "Publishes host statistics on 9100 with no authentication.",
        "notes": "Aurora's Observatory already covers the basics; this is for Grafana setups.",
        "docs": "https://github.com/prometheus/node_exporter",
        "web_ui": {"port": 9100, "path": "/metrics", "label": "Metrics"},
    },
    {
        "id": "vnstat",
        "name": "Network traffic log",
        "tagline": "Keeps a per-interface history of bytes transferred.",
        "category": "Monitoring",
        "package": "vnstat",
        "unit": "vnstat.service",
        "kind": "service",
        "min_ram_mb": 16,
        "min_disk_mb": 12,
        "weight": "light",
        "security": "Records traffic volumes only; no packet contents are stored.",
        "notes": "Read the totals with `vnstat` over SSH once it has an hour of data.",
        "docs": "https://humdi.net/vnstat/",
    },
    # Backup tools
    {
        "id": "rclone",
        "name": "rclone",
        "tagline": "Copy folders to dozens of storage providers, or between local drives.",
        "category": "Backup",
        "package": "rclone",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 32,
        "min_disk_mb": 60,
        "weight": "light",
        "security": "Stores provider credentials in its own config file, outside Aurora.",
        "notes": "Useful for a second copy that is not on the same shelf as the Pi.",
        "docs": "https://rclone.org/docs/",
    },
    {
        "id": "borgbackup",
        "name": "BorgBackup",
        "tagline": "Deduplicating, encrypted archives for scheduled off-box copies.",
        "category": "Backup",
        "package": "borgbackup",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 48,
        "min_disk_mb": 60,
        "weight": "moderate",
        "security": "Encryption keys are yours; lose the passphrase and the archive is gone.",
        "notes": "Complements Aurora's tar backups, which favour plain readability.",
        "docs": "https://borgbackup.readthedocs.io/",
    },
    {
        "id": "restic",
        "name": "restic",
        "tagline": "Encrypted snapshots to a local disk, SFTP or object storage.",
        "category": "Backup",
        "package": "restic",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 40,
        "min_disk_mb": 40,
        "weight": "light",
        "security": "Repository passwords live outside Aurora; snapshots are encrypted client-side.",
        "notes": "A good target for a USB drive that Aurora already mounts.",
        "docs": "https://restic.readthedocs.io/",
    },
    # Hardware
    {
        "id": "usbutils",
        "name": "USB tools (lsusb)",
        "tagline": "List attached USB devices and their power draw.",
        "category": "Hardware",
        "package": "usbutils",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 8,
        "min_disk_mb": 6,
        "weight": "light",
        "security": "Reads device descriptors only; no writes.",
        "notes": "Handy when Aurora reports a plugged drive as unsupported.",
        "docs": "https://github.com/gregkh/usbutils",
    },
    {
        "id": "lm-sensors",
        "name": "Temperature sensors",
        "tagline": "Read board and SoC temperatures from the kernel.",
        "category": "Hardware",
        "package": "lm-sensors",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 8,
        "min_disk_mb": 6,
        "weight": "light",
        "security": "Read-only sensor access; run `sensors-detect` yourself if nothing is found.",
        "notes": "The Observatory shows the thermal zone whether or not this is installed.",
        "docs": "https://hwmon.wiki.kernel.org/",
    },
    {
        "id": "i2c-tools",
        "name": "I2C tools",
        "tagline": "Probe I2C buses for displays, sensors and expanders.",
        "category": "Hardware",
        "package": "i2c-tools",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 6,
        "min_disk_mb": 4,
        "weight": "light",
        "security": "Bus access requires the i2c group; a wrong address can disturb a device.",
        "notes": "Enable the bus in the firmware config first.",
        "docs": "https://i2c.wiki.kernel.org/index.php/I2C_Tools",
    },
    {
        "id": "ntfs-3g",
        "name": "NTFS support (ntfs-3g)",
        "tagline": "Userspace NTFS driver for boards whose kernel lacks ntfs3.",
        "category": "Storage",
        "package": "ntfs-3g",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 8,
        "min_disk_mb": 12,
        "weight": "light",
        "security": "Writes to an NTFS volume from Linux carry the usual risk; mount read-only for archives.",
        "notes": "Aurora prefers ntfs3 and only falls back to this driver.",
        "docs": "https://github.com/tuxera/ntfs-3g",
    },
    {
        "id": "exfatprogs",
        "name": "exFAT support (exfatprogs)",
        "tagline": "Repair and inspect exFAT volumes such as SD cards and large USB sticks.",
        "category": "Storage",
        "package": "exfatprogs",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 6,
        "min_disk_mb": 6,
        "weight": "light",
        "security": "Volume repair rewrites the filesystem; copy anything irreplaceable off first.",
        "notes": "Mounting exFAT needs only the kernel driver; these tools are for checking a card.",
        "docs": "https://github.com/exfatprogs/exfatprogs",
    },
    {
        "id": "hdparm",
        "name": "Drive power tools (hdparm)",
        "tagline": "Query and change drive spin-down and acoustic settings.",
        "category": "Storage",
        "package": "hdparm",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 6,
        "min_disk_mb": 4,
        "weight": "light",
        "security": "Can change drive firmware settings; wrong flags on the wrong disk are destructive.",
        "notes": "Aurora never calls hdparm. Run it yourself, on a named drive.",
        "docs": "https://linux.die.net/man/8/hdparm",
    },
    # Security and utilities
    {
        "id": "clamav",
        "name": "ClamAV scanner",
        "tagline": "On-demand malware scanning for files you receive or share.",
        "category": "Security",
        "package": "clamav",
        "unit": "clamav-daemon.service",
        "kind": "service",
        "min_ram_mb": 1024,
        "min_disk_mb": 1200,
        "weight": "heavy",
        "security": "The daemon holds the signature database in RAM; a 2 GB board will feel it.",
        "notes": "Signature updates download regularly, so leave headroom on the SD card.",
        "docs": "https://docs.clamav.net/",
    },
    {
        "id": "p7zip",
        "name": "7-Zip tools",
        "tagline": "Create and extract 7z, zip and other archives from the terminal.",
        "category": "Utilities",
        "package": "p7zip-full",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 8,
        "min_disk_mb": 24,
        "weight": "light",
        "security": "Archive paths can escape a folder when extracted carelessly; check before unzipping.",
        "notes": "Aurora's own backups use tar, which needs no extra packages.",
        "docs": "https://sourceforge.net/projects/p7zip/",
    },
    {
        "id": "ffmpeg",
        "name": "ffmpeg",
        "tagline": "Convert and inspect audio and video without a desktop.",
        "category": "Media",
        "package": "ffmpeg",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 64,
        "min_disk_mb": 200,
        "weight": "moderate",
        "security": "A tool only; Aurora never runs conversions for you.",
        "notes": "Software transcoding on a Pi is slow but works for short clips.",
        "docs": "https://ffmpeg.org/documentation.html",
    },
    {
        "id": "git",
        "name": "git",
        "tagline": "Version control for notes, scripts and small repositories.",
        "category": "Utilities",
        "package": "git",
        "unit": "",
        "kind": "tool",
        "min_ram_mb": 32,
        "min_disk_mb": 120,
        "weight": "light",
        "security": "Cloning runs no code, but hooks and submodules can; review what you clone.",
        "notes": "Useful for keeping the Notebook's exported pages under version control.",
        "docs": "https://git-scm.com/doc",
    },
]


def _package_installed(package: str) -> tuple[bool, str]:
    if not platform_info.command_available("dpkg-query"):
        return False, "dpkg-query unavailable"
    result = proc.run(["dpkg-query", "-W", "-f=${Status}", package], timeout=8)
    if result.ok and "install ok installed" in result.stdout:
        return True, "installed"
    return False, "not installed"


def _unit_state(unit: str) -> str:
    if not unit:
        return "n/a"
    result = proc.run(["systemctl", "is-active", unit], timeout=6)
    state = (result.stdout or "").strip()
    return state or ("unknown" if not result.stderr else result.stderr.strip()[:80])


def _checks(item: dict, ram_mb: float, disk_free_mb: float) -> list[dict]:
    report = platform_info.report()
    checks = [
        {
            "name": "Linux host with apt",
            "ok": report["linux"] and platform_info.command_available("apt-get"),
            "detail": "Package installation requires Debian/Ubuntu with apt."
            if not report["linux"]
            else ("apt-get available" if platform_info.command_available("apt-get") else "apt-get missing"),
        },
        {
            "name": "Privileged helper",
            "ok": report["helper_present"] and report["helper_enabled"],
            "detail": "Aurora's helper applies installs; without it the action is disabled."
            if not report["helper_present"]
            else ("enabled" if report["helper_enabled"] else "helper installed but disabled"),
        },
        {
            "name": "RAM",
            "ok": ram_mb >= item["min_ram_mb"],
            "detail": f"needs {item['min_ram_mb']} MB, {ram_mb:.0f} MB total",
        },
        {
            "name": "Disk",
            "ok": disk_free_mb >= item["min_disk_mb"],
            "detail": f"needs {item['min_disk_mb']} MB, {disk_free_mb:.0f} MB free",
        },
    ]
    return checks


def catalogue(settings) -> dict:
    import shutil

    try:
        usage = shutil.disk_usage(settings.library_root)
        free_mb = usage.free / 1024**2
    except OSError:
        free_mb = 0.0
    ram_mb = platform_info.report()["memory_total"] / 1024**2
    items = []
    for item in CATALOGUE:
        installed, installed_detail = _package_installed(item["package"])
        unit_state = _unit_state(item["unit"])
        checks = _checks(item, ram_mb, free_mb)
        installable = installed or all(c["ok"] for c in checks)
        items.append(
            {
                **item,
                "installed": installed,
                "installed_detail": installed_detail,
                "unit_state": unit_state,
                "running": unit_state == "active",
                "installed_version": _version(item["package"]),
                "checks": checks,
                "installable": installable,
                "blocked_reason": ""
                if installable
                else next(c["detail"] for c in checks if not c["ok"]),
                "actions": {
                    "install": not installed and installable,
                    "remove": installed,
                    "start": installed and bool(item["unit"]) and unit_state != "active",
                    "stop": installed and bool(item["unit"]) and unit_state == "active",
                    "restart": installed and bool(item["unit"]) and unit_state == "active",
                },
            }
        )
    return {
        "items": items,
        "platform": platform_info.report(),
        "categories": sorted({item["category"] for item in CATALOGUE}),
    }


def _version(package: str) -> str:
    result = proc.run(["dpkg-query", "-W", "-f=${Version}", package], timeout=6)
    return (result.stdout or "").strip() if result.ok else ""


def get_item(app_id: str) -> dict:
    for item in CATALOGUE:
        if item["id"] == app_id:
            return item
    raise KeyError(app_id)


def action(settings, manager, app_id: str, action_name: str, actor: str) -> dict:
    from . import helper_client

    item = get_item(app_id)
    if action_name not in {"install", "remove", "start", "stop", "restart"}:
        raise ValueError("Unsupported app action.")
    if action_name in {"install", "remove"}:
        if not platform_info.report()["linux"]:
            return {
                "ok": False,
                "code": "not_supported",
                "message": "Package installation is only available on the Linux host.",
            }
        if not platform_info.report()["helper_enabled"]:
            return {
                "ok": False,
                "code": "helper_unavailable",
                "message": "The privileged helper is disabled, so Aurora cannot install packages.",
            }
        reply = helper_client.call(
            settings,
            {
                "action": "package.change",
                "params": {
                    "package": item["package"],
                    "action": "install" if action_name == "install" else "remove",
                },
            },
            timeout=900,
        )
        return reply
    if not item["unit"]:
        return {"ok": False, "code": "no_service", "message": "This catalogue item has no service to control."}
    reply = helper_client.call(
        settings,
        {"action": "service.action", "params": {"unit": item["unit"], "action": action_name}},
        timeout=120,
    )
    return reply


def logs(settings, app_id: str, lines: int = 120) -> dict:
    item = get_item(app_id)
    if not item["unit"]:
        return {"available": False, "reason": "This item has no service unit.", "lines": []}
    if not platform_info.command_available("journalctl"):
        return {"available": False, "reason": "journalctl is not available.", "lines": []}
    result = proc.run(
        ["journalctl", "-u", item["unit"], "-n", str(max(10, min(500, lines))), "--no-pager", "--output=short-iso"],
        timeout=12,
    )
    if not result.ok:
        return {"available": False, "reason": (result.stderr or "journal unavailable").strip()[:200], "lines": []}
    from .observability import redact

    return {
        "available": True,
        "unit": item["unit"],
        "lines": [redact(line) for line in result.stdout.splitlines()],
    }
