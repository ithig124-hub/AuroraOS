"""Nature Studio wallpapers: uploaded images plus cached thumbnails.

Uploads are validated by extension and by actually decoding the image. A
thumbnail is generated once and cached, so the dashboard never ships a
multi-megabyte photo to a phone.
"""

from __future__ import annotations

import io
import re
import shutil
import time
from pathlib import Path

from aurora_api.config import Settings

ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp", ".avif"}
MAX_BYTES = 12 * 1024 * 1024
THUMB_WIDTH = 720
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,80}$")


class WallpaperError(ValueError):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _thumbs(settings: Settings) -> Path:
    path = settings.wallpaper_root / ".thumbs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def list_wallpapers(settings: Settings) -> list[dict]:
    items: list[dict] = []
    if not settings.wallpaper_root.exists():
        return items
    for path in sorted(settings.wallpaper_root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not path.is_file() or path.suffix.lower() not in ALLOWED_EXT:
            continue
        thumb = _thumbs(settings) / f"{path.name}.jpg"
        items.append(
            {
                "name": path.name,
                "url": f"/api/v1/nature/wallpapers/{path.name}",
                "thumb": f"/api/v1/nature/wallpapers/{path.name}?variant=thumb" if thumb.exists() else None,
                "size": path.stat().st_size,
                "added": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(path.stat().st_mtime)),
            }
        )
    return items


def resolve(settings: Settings, name: str) -> Path:
    if not NAME_RE.match(name or "") or ".." in name:
        raise WallpaperError("invalid_name", "That wallpaper name is not valid.", 400)
    path = (settings.wallpaper_root / name).resolve()
    if not path.is_file() or path.parent != settings.wallpaper_root.resolve():
        raise WallpaperError("not_found", "That wallpaper does not exist.", 404)
    return path


def thumbnail(settings: Settings, path: Path) -> Path | None:
    thumb = _thumbs(settings) / f"{path.name}.jpg"
    if thumb.exists() and thumb.stat().st_mtime >= path.stat().st_mtime:
        return thumb
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(path) as image:
            image = image.convert("RGB")
            ratio = THUMB_WIDTH / max(1, image.width)
            if image.width > THUMB_WIDTH:
                image = image.resize((THUMB_WIDTH, max(1, int(image.height * ratio))), Image.LANCZOS)
            image.save(thumb, "JPEG", quality=82, optimize=True)
    except Exception:
        return None
    return thumb


def save(settings: Settings, filename: str, stream) -> dict:
    safe = Path(filename or "").name
    if not safe or not NAME_RE.match(safe):
        raise WallpaperError("invalid_name", "Use letters, numbers, spaces, dashes or underscores.")
    ext = Path(safe).suffix.lower()
    if ext not in ALLOWED_EXT:
        raise WallpaperError("invalid_type", "Wallpapers must be JPG, PNG, WebP or AVIF.")
    data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise WallpaperError("too_large", "Wallpapers are limited to 12 MB.", 413)
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as image:
            image.verify()
    except ImportError:
        pass
    except Exception:
        raise WallpaperError("invalid_image", "That file is not a readable image.") from None

    destination = settings.wallpaper_root / safe
    if destination.exists():
        stem = Path(safe).stem
        destination = settings.wallpaper_root / f"{stem}-{int(time.time())}{ext}"
    destination.write_bytes(data)
    thumbnail(settings, destination)
    return {
        "name": destination.name,
        "url": f"/api/v1/nature/wallpapers/{destination.name}",
        "size": len(data),
    }


def delete(settings: Settings, name: str) -> dict:
    path = resolve(settings, name)
    try:
        thumb = _thumbs(settings) / f"{path.name}.jpg"
        thumb.unlink(missing_ok=True)
        path.unlink()
    except OSError as exc:
        raise WallpaperError("delete_failed", f"Could not delete that wallpaper: {exc}", 500) from None
    return {"deleted": name}


def storage_usage(settings: Settings) -> int:
    if not settings.wallpaper_root.exists():
        return 0
    total = 0
    for path in settings.wallpaper_root.rglob("*"):
        if path.is_file():
            total += path.stat().st_size
    return total


def clear(settings: Settings) -> None:  # pragma: no cover - maintenance helper
    shutil.rmtree(settings.wallpaper_root, ignore_errors=True)
