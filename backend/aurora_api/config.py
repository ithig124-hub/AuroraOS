"""Runtime configuration for Aurora.

Everything is environment driven so the same code runs on a developer laptop
(with honest "unsupported" capability reporting) and on the Orange Pi.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "Aurora"
API_PREFIX = "/api/v1"

AURORA_ROOT = Path(__file__).resolve().parents[2]


def _read_version() -> str:
    """The installed version lives in VERSION so an update changes one file."""
    try:
        text = (AURORA_ROOT / "VERSION").read_text(encoding="utf-8").strip()
        if text and all(part.isdigit() for part in text.lstrip("vV").split(".")):
            return text
    except OSError:
        pass
    return "0.1.0"


APP_VERSION = _read_version()


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    library_root: Path
    backup_root: Path
    mount_root: Path
    wallpaper_root: Path
    log_path: Path
    helper_path: str
    helper_enabled: bool
    demo_mode: bool
    https: bool
    bind_host: str
    bind_port: int
    max_upload_bytes: int
    metrics_interval: int
    xander_key: str
    xander_base_url: str
    xander_model: str

    @property
    def migrations_dir(self) -> Path:
        return AURORA_ROOT / "migrations"

    @property
    def frontend_dist(self) -> Path:
        return AURORA_ROOT / "frontend" / "dist"

    @property
    def is_linux(self) -> bool:
        return os.name == "posix" and Path("/proc").exists()


def load_settings() -> Settings:
    data_dir = Path(os.environ.get("AURORA_DATA_DIR") or (AURORA_ROOT / "var")).expanduser()
    data_dir = data_dir.resolve()
    library = Path(os.environ.get("AURORA_LIBRARY_DIR") or (data_dir / "library")).expanduser().resolve()
    backups = Path(os.environ.get("AURORA_BACKUP_DIR") or (data_dir / "backups")).expanduser().resolve()
    mount_root = Path(os.environ.get("AURORA_MOUNT_ROOT") or (data_dir / "mnt")).expanduser().resolve()
    wallpapers = data_dir / "wallpapers"
    log_path = data_dir / "logs" / "aurora.log"

    return Settings(
        data_dir=data_dir,
        db_path=Path(os.environ.get("AURORA_DB") or (data_dir / "aurora.db")).expanduser().resolve(),
        library_root=library,
        backup_root=backups,
        mount_root=mount_root,
        wallpaper_root=wallpapers,
        log_path=log_path,
        helper_path=os.environ.get("AURORA_HELPER", "/usr/lib/aurora/aurora-helper"),
        helper_enabled=_env_bool("AURORA_HELPER_ENABLED", False),
        demo_mode=_env_bool("AURORA_DEMO", False),
        https=_env_bool("AURORA_HTTPS", False),
        bind_host=os.environ.get("AURORA_BIND", "127.0.0.1"),
        bind_port=_env_int("AURORA_PORT", 8788),
        max_upload_bytes=_env_int("AURORA_MAX_UPLOAD", 20 * 1024**3),
        metrics_interval=max(2, _env_int("AURORA_METRICS_INTERVAL", 5)),
        # Xander is optional. The key is read here and nowhere else, so it can
        # never reach the database, an export, a log line or the browser.
        xander_key=(os.environ.get("AURORA_XANDER_KEY") or "").strip(),
        xander_base_url=(
            os.environ.get("AURORA_XANDER_BASE_URL") or "https://api.z.ai/api/paas/v4"
        ).strip(),
        xander_model=(os.environ.get("AURORA_XANDER_MODEL") or "glm-4-flash").strip(),
    )


def ensure_directories(settings: Settings) -> None:
    for path in (
        settings.data_dir,
        settings.library_root,
        settings.backup_root,
        settings.mount_root,
        settings.wallpaper_root,
        settings.log_path.parent,
    ):
        path.mkdir(parents=True, exist_ok=True)
