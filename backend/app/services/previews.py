from __future__ import annotations

from pathlib import Path
from io import BytesIO
import shutil
import subprocess
import time
from threading import BoundedSemaphore, Lock

from PIL import Image, ImageOps

from app.core.config import Settings
from app.models import MediaItem
from app.services.source_paths import resolve_source_path

try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
except Exception:
    register_heif_opener = None  # type: ignore[assignment]

try:
    import pyheif
except Exception:
    pyheif = None

_VIDEO_DECODE_LIMIT = BoundedSemaphore(1)
_VIDEO_FAILURES: dict[tuple, float] = {}
_VIDEO_FAILURE_GUARD = Lock()

_PREVIEW_LOCK_STRIPES = tuple(Lock() for _ in range(64))
_preview_limit_guard = Lock()
_preview_generation_limit: BoundedSemaphore | None = None
_preview_generation_limit_size = 0


def preview_url_for_media(
    media_id: str,
    media_type: str | None,
    analysis_status: str | None,
    thumbnail_url: str | None = None,
    *,
    variant: str = "default",
) -> str | None:
    if thumbnail_url:
        return thumbnail_url
    if media_type in {"image", "video"}:
        if variant == "tv":
            return f"/api/media/{media_id}/preview/tv"
        return f"/api/media/{media_id}/preview"
    return None


def ensure_preview(item: MediaItem, settings: Settings, *, variant: str = "default") -> Path | None:
    if item.media_type not in {"image", "video"}:
        return None

    source_path = resolve_source_path(item.source_path, settings)
    if not source_path.exists():
        return None

    cache_dir = ensure_preview_cache_dir(settings)

    checksum = (item.checksum or "preview")[:16]
    suffix = "tv" if variant == "tv" else "preview"
    preview_path = cache_dir / f"{item.id}-{checksum}-{suffix}.jpg"
    if preview_path.exists():
        return preview_path

    preview_lock = _preview_lock_for(preview_path)
    with preview_lock:
        if preview_path.exists():
            return preview_path

        with _preview_generation_semaphore(settings):
            max_dimension, jpeg_quality = _preview_settings(settings, variant)
            image = (_load_video_frame(source_path, max_dimension, getattr(item, "duration", None))
                     if item.media_type == "video" else _load_image(source_path))
            if image is None:
                return None

            temp_path = cache_dir / f".{preview_path.name}.tmp"
            try:
                image = ImageOps.exif_transpose(image)
                image.thumbnail((max_dimension, max_dimension))
                if image.mode in {"RGBA", "LA"}:
                    background = Image.new("RGB", image.size, (255, 255, 255))
                    alpha = image.getchannel("A") if "A" in image.getbands() else None
                    background.paste(image.convert("RGB"), mask=alpha)
                    image = background
                elif image.mode != "RGB":
                    image = image.convert("RGB")
                image.save(temp_path, format="JPEG", quality=jpeg_quality)
                temp_path.replace(preview_path)
                return preview_path
            finally:
                image.close()
                if temp_path.exists():
                    temp_path.unlink(missing_ok=True)


def ensure_preview_cache_dir(settings: Settings) -> Path:
    cache_dir = Path(settings.preview_cache_dir).expanduser()
    if not cache_dir.is_absolute():
        cache_dir = Path.cwd() / cache_dir
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def warm_media_preview(media_id: str, settings: Settings, *, variant: str = "default") -> None:
    # Import lazily to avoid a session/previews import cycle during startup.
    from app.db.session import SessionLocal

    with SessionLocal() as db:
        item = db.get(MediaItem, media_id)
        if item is not None and item.deleted_at is None:
            ensure_preview(item, settings, variant=variant)


def _preview_settings(settings: Settings, variant: str) -> tuple[int, int]:
    if variant == "tv":
        return settings.tv_preview_max_dimension, settings.tv_preview_jpeg_quality
    return settings.preview_max_dimension, settings.preview_jpeg_quality


def _ffmpeg_executable() -> str | None:
    executable = shutil.which("ffmpeg")
    if executable:
        return executable
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return None


def _load_video_frame(path: Path, max_dimension: int, duration: float | None) -> Image.Image | None:
    executable = _ffmpeg_executable()
    if not executable:
        return None
    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    with _VIDEO_FAILURE_GUARD:
        if _VIDEO_FAILURES.get(key, 0) > time.monotonic():
            return None
    # One CPU decoder at a time, independently of Florence/MLX image analysis.
    with _VIDEO_DECODE_LIMIT:
        seek = min(1.0, max(0.0, duration * .1)) if duration else 1.0
        for timestamp in dict.fromkeys((seek, 0.0)):
            command = [executable, "-nostdin", "-v", "error", "-threads", "1",
                       "-protocol_whitelist", "file,pipe", "-ss", str(timestamp), "-i", str(path),
                       "-map", "0:v:0", "-an", "-sn", "-dn", "-frames:v", "1",
                       "-vf", f"scale='min({max_dimension},iw)':'min({max_dimension},ih)':force_original_aspect_ratio=decrease",
                       "-threads", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1"]
            try:
                result = subprocess.run(command, capture_output=True, timeout=12, check=False)
                if result.returncode == 0 and result.stdout:
                    with Image.open(BytesIO(result.stdout)) as frame:
                        return frame.copy()
            except (OSError, subprocess.TimeoutExpired, ValueError):
                continue
        with _VIDEO_FAILURE_GUARD:
            if len(_VIDEO_FAILURES) >= 256:
                _VIDEO_FAILURES.pop(next(iter(_VIDEO_FAILURES)))
            _VIDEO_FAILURES[key] = time.monotonic() + 300
    return None


def _load_image(path: Path) -> Image.Image | None:
    try:
        with Image.open(path) as image:
            return image.copy()
    except Exception:
        if path.suffix.lower() not in {".heic", ".heif"} or pyheif is None:
            return None
        try:
            heif_image = pyheif.read(path)
            return Image.frombytes(
                heif_image.mode,
                heif_image.size,
                heif_image.data,
                "raw",
                heif_image.mode,
                heif_image.stride,
            )
        except Exception:
            return None


def _preview_lock_for(preview_path: Path) -> Lock:
    return _PREVIEW_LOCK_STRIPES[hash(str(preview_path)) % len(_PREVIEW_LOCK_STRIPES)]


def _preview_generation_semaphore(settings: Settings) -> BoundedSemaphore:
    global _preview_generation_limit, _preview_generation_limit_size

    requested_size = max(1, settings.preview_generation_concurrency)
    with _preview_limit_guard:
        if _preview_generation_limit is None or _preview_generation_limit_size != requested_size:
            _preview_generation_limit = BoundedSemaphore(requested_size)
            _preview_generation_limit_size = requested_size
        return _preview_generation_limit
