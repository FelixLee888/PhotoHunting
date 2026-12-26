"""Original-resolution, aspect-correct crops for the People directory."""
from __future__ import annotations

import hashlib
import math
import os
import tempfile
from pathlib import Path

from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import FaceDetection, MediaItem
from app.services.previews import _load_image, _preview_generation_semaphore, _preview_lock_for
from app.services.source_paths import resolve_source_path


def crop_face(image: Image.Image, bbox: list[float]) -> Image.Image:
    """Crop before resizing. Never stretch normalized axes or upscale tiny faces."""
    if len(bbox) != 4 or not all(math.isfinite(v) for v in bbox):
        raise ValueError("Invalid face bounds")
    x, y, w, h = bbox
    if w <= 0 or h <= 0:
        raise ValueError("Invalid face bounds")
    width, height = image.size
    side = min(max(w * width, h * height) * 1.8, width, height)
    cx, cy = (x + w / 2) * width, (y + h / 2) * height
    left = min(max(0, cx - side / 2), width - side)
    top = min(max(0, cy - side / 2), height - side)
    size = max(1, round(side))
    left = min(round(left), width - size)
    top = min(round(top), height - size)
    result = image.crop((left, top, left + size, top + size)).convert("RGB")
    result.thumbnail((384, 384), Image.Resampling.LANCZOS)
    return result


def ensure_person_preview(db: Session, person_id: str, settings: Settings) -> Path | None:
    # Prefer a large face over a tiny high-confidence detection. Avoid Bin photos.
    rows = db.execute(
        select(FaceDetection, MediaItem)
        .join(MediaItem, MediaItem.id == FaceDetection.media_id)
        .where(FaceDetection.person_id == person_id, MediaItem.deleted_at.is_(None))
    ).all()

    def quality(row):
        face, item = row
        bbox = face.bbox or []
        if len(bbox) != 4:
            return 0
        pixels = min(bbox[2] * (item.width or 1024), bbox[3] * (item.height or 1024))
        return min(pixels, 384) * face.det_score ** 2

    for face, item in sorted(rows, key=quality, reverse=True)[:12]:
        source = resolve_source_path(item.source_path, settings)
        try:
            stat = source.stat()
        except OSError:
            continue
        key = hashlib.sha256(
            repr(("face-v2", face.id, face.bbox, stat.st_mtime_ns, stat.st_size)).encode()
        ).hexdigest()
        target = Path(settings.preview_cache_dir).expanduser() / "faces" / f"{key}.jpg"
        if target.is_file():
            return target
        with _preview_lock_for(target), _preview_generation_semaphore(settings):
            if target.is_file():
                return target
            image = _load_image(source)
            if image is None:
                continue
            try:
                oriented = ImageOps.exif_transpose(image)
                try:
                    cropped = crop_face(oriented, face.bbox)
                    try:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".jpg", delete=False) as output:
                            temporary = output.name
                        try:
                            cropped.save(temporary, format="JPEG", quality=93)
                            os.replace(temporary, target)
                        finally:
                            Path(temporary).unlink(missing_ok=True)
                    finally:
                        cropped.close()
                finally:
                    oriented.close()
            finally:
                image.close()
            return target
    return None
