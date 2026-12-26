from __future__ import annotations

from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import AnalysisStatus, MediaItem, MediaSegment
from app.schemas.ingest import ScanResponse
from app.services.analysis_queue import build_embedding_source, merge_unique
from app.services.embeddings import build_embedding_provider
from app.services.gps_geocoder import reverse_geocode_coordinates
from app.services.metadata import (
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    caption_and_tags_from_path,
    compute_checksum,
    extract_image_metadata,
    extract_video_metadata,
    infer_trip_from_path,
    metadata_to_json_safe,
)
from app.services.takeout_metadata import apply_takeout_companion
from app.services.source_paths import canonical_source_path, resolve_source_path
from app.services.vector_store import VectorStore


class IngestionService:
    def __init__(self, settings: Settings, vector_store: VectorStore) -> None:
        self.settings = settings
        self.vector_store = vector_store
        self.embedder = build_embedding_provider(settings)

    def scan(self, db: Session, paths: list[str]) -> ScanResponse:
        created = 0
        updated = 0
        skipped = 0
        deleted = 0
        warnings: list[str] = []
        scanned = 0
        seen_paths: set[str] = set()

        roots = [Path(path).expanduser() for path in (paths or self.settings.media_roots)]
        if not roots:
            return ScanResponse(
                scanned=0,
                created=0,
                updated=0,
                deleted=0,
                skipped=0,
                warnings=["No media roots configured."],
            )

        for root in roots:
            if not root.exists():
                warnings.append(f"Path not found: {root}")
                continue
            for file_path in root.rglob("*"):
                if not file_path.is_file():
                    continue
                extension = file_path.suffix.lower()
                if extension not in IMAGE_EXTENSIONS | VIDEO_EXTENSIONS:
                    continue
                scanned += 1
                seen_paths.add(canonical_source_path(file_path, self.settings))
                status = self._upsert_file(db, file_path)
                if status == "created":
                    created += 1
                elif status == "updated":
                    updated += 1
                else:
                    skipped += 1

        if seen_paths:
            for item in db.scalars(select(MediaItem).where(MediaItem.deleted_at.is_(None))).all():
                root_match = any(
                    item.source_path.startswith(canonical_source_path(root, self.settings))
                    for root in roots
                )
                if root_match and item.source_path not in seen_paths:
                    item.deleted_at = datetime.utcnow()
                    deleted += 1

        db.commit()
        return ScanResponse(
            scanned=scanned,
            created=created,
            updated=updated,
            deleted=deleted,
            skipped=skipped,
            warnings=warnings,
        )

    def _upsert_file(
        self,
        db: Session,
        file_path: Path,
        *,
        precomputed_checksum: str | None = None,
    ) -> str:
        if file_path.name.startswith("._"):
            return "skipped"
        checksum = precomputed_checksum or compute_checksum(file_path)
        stored_path = canonical_source_path(file_path, self.settings)
        existing_by_path = db.scalar(select(MediaItem).where(MediaItem.source_path == stored_path))
        if existing_by_path and (existing_by_path.metadata_json or {}).get("photohunting_user", {}).get("permanently_deleted_at"):
            return "skipped"
        moved_item = None
        if existing_by_path is None:
            checksum_matches = db.scalars(select(MediaItem).where(MediaItem.checksum == checksum)).all()
            moved_item = next(
                (
                    candidate
                    for candidate in checksum_matches
                    if not (candidate.metadata_json or {}).get("photohunting_user", {}).get("permanently_deleted_at")
                    and not resolve_source_path(candidate.source_path, self.settings).is_file()
                ),
                None,
            )

        metadata = (
            extract_image_metadata(file_path)
            if file_path.suffix.lower() in IMAGE_EXTENSIONS
            else extract_video_metadata(file_path)
        )
        metadata = apply_takeout_companion(file_path, metadata, checksum)
        media_type = metadata.get("media_type", "image")
        base_caption, base_tags, base_objects = caption_and_tags_from_path(file_path, media_type)
        location = reverse_geocode_coordinates(metadata.get("latitude"), metadata.get("longitude")) or {}
        visual_location = metadata.get("visual_geolocation")
        if isinstance(visual_location, dict) and visual_location.get("confidence") == "high":
            location.update({key: visual_location.get(key) for key in ("country", "region", "city", "place")})
        trip_info = infer_trip_from_path(file_path)
        stat = file_path.stat()

        item = existing_by_path or moved_item
        created = item is None
        previous_checksum = item.checksum if item else None
        previous_status = item.analysis_status if item else None
        checksum_changed = created or previous_checksum != checksum

        if item is None:
            item = MediaItem(
                checksum=checksum,
                source_path=stored_path,
                filename=file_path.name,
                media_type=media_type,
            )
            db.add(item)

        existing_metadata_json = dict(item.metadata_json or {})
        has_existing_ai_payload = bool(
            item.caption_ai
            or item.caption_dense
            or item.tags_json
            or item.objects_json
            or item.landmarks_json
            or item.scene_json
        )
        preserve_ai_content = bool(item.id and not checksum_changed and has_existing_ai_payload)

        item.checksum = checksum
        item.source_path = stored_path
        item.filename = file_path.name
        item.media_type = media_type
        item.file_size = stat.st_size
        item.created_at_fs = datetime.fromtimestamp(stat.st_ctime)
        item.modified_at_fs = datetime.fromtimestamp(stat.st_mtime)
        item.date_taken = metadata.get("date_taken") or item.modified_at_fs
        item.width = metadata.get("width")
        item.height = metadata.get("height")
        item.duration = metadata.get("duration")
        item.frame_rate = metadata.get("frame_rate")
        item.codec = metadata.get("codec")
        item.camera_model = metadata.get("camera_model")
        item.lens = metadata.get("lens")
        item.focal_length = metadata.get("focal_length")
        item.orientation = metadata.get("orientation")
        item.latitude = metadata.get("latitude")
        item.longitude = metadata.get("longitude")
        item.country = location.get("country")
        item.region = location.get("region")
        item.city = location.get("city")
        item.place = location.get("place")
        item.landmark = visual_location.get("place") if isinstance(visual_location, dict) else None
        item.trip_name = trip_info.get("trip_name")

        metadata_json = dict(existing_metadata_json)
        metadata_json.update(metadata_to_json_safe(metadata))
        metadata_json.pop("path_location", None)
        if location:
            metadata_json["gps_location"] = location
        else:
            metadata_json.pop("gps_location", None)
        if trip_info:
            metadata_json["trip_folder"] = trip_info
        else:
            metadata_json.pop("trip_folder", None)

        if media_type == "image":
            if preserve_ai_content:
                item.caption = item.caption_ai or item.caption or base_caption
                item.tags = merge_unique(item.tags or [], item.tags_json or [], base_tags)
                item.objects = merge_unique(item.objects or [], item.objects_json or [], base_objects)
                item.people = list(item.people or [])
                item.ocr_text = item.ocr_text or ""
            else:
                item.caption = base_caption
                item.tags = merge_unique(base_tags)
                item.objects = merge_unique(base_objects)
                item.people = []
                item.ocr_text = ""

            if created or checksum_changed:
                item.analysis_status = AnalysisStatus.PENDING.value
                item.analysis_worker_id = None
                item.analysis_claimed_at = None
                item.analysis_heartbeat_at = None
                item.analysis_model = None
                item.analysis_version = None
                item.analysis_error = None
                item.analysis_completed_at = None
                item.caption_ai = None
                item.caption_dense = None
                item.tags_json = []
                item.objects_json = []
                item.landmarks_json = []
                item.scene_json = {}
                metadata_json.pop("analysis_pipeline", None)
                metadata_json.pop("ai_analysis", None)
            elif previous_status in {None, AnalysisStatus.SKIPPED.value}:
                item.analysis_status = AnalysisStatus.PENDING.value
                item.analysis_worker_id = None
                item.analysis_claimed_at = None
                item.analysis_heartbeat_at = None
                item.analysis_error = None
            elif previous_status == AnalysisStatus.FAILED.value and not preserve_ai_content:
                item.analysis_status = AnalysisStatus.PENDING.value
                item.analysis_worker_id = None
                item.analysis_claimed_at = None
                item.analysis_heartbeat_at = None
                item.analysis_error = None
        else:
            item.caption = base_caption
            item.tags = merge_unique(base_tags)
            item.objects = merge_unique(base_objects)
            item.people = []
            item.analysis_status = AnalysisStatus.SKIPPED.value
            item.analysis_worker_id = None
            item.analysis_claimed_at = None
            item.analysis_heartbeat_at = None
            item.analysis_error = None

        item.metadata_json = metadata_json
        item.embedding = self.embedder.embed_document(build_embedding_source(item))
        item.last_seen_at = datetime.utcnow()
        user_state = metadata_json.get("photohunting_user") or {}
        if not user_state.get("trashed_at") and not user_state.get("permanently_deleted_at"):
            item.deleted_at = None

        db.flush()
        item.segments.clear()
        if item.media_type == "video":
            self._build_video_segments(item)

        self.vector_store.upsert_media(item)
        self.vector_store.upsert_segments(item)
        return "created" if created else "updated"

    def _build_video_segments(self, item: MediaItem) -> None:
        if not item.duration:
            return
        checkpoints = [round(item.duration * ratio, 1) for ratio in (0.15, 0.5, 0.85)]
        for checkpoint in checkpoints:
            caption = f"Keyframe around {checkpoint:.1f}s for {item.filename}."
            item.segments.append(
                MediaSegment(
                    segment_type="keyframe",
                    timestamp_start=checkpoint,
                    timestamp_end=checkpoint,
                    caption=caption,
                    content_text=" ".join(item.tags),
                    embedding=self.embedder.embed_document(" ".join([caption, item.caption, item.place or ""])),
                )
            )
