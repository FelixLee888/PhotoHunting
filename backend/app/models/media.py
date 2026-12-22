from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from uuid import uuid4

from sqlalchemy import DateTime, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class MediaType(StrEnum):
    IMAGE = "image"
    VIDEO = "video"


class SegmentType(StrEnum):
    KEYFRAME = "keyframe"
    TRANSCRIPT = "transcript"
    OCR = "ocr"


class AnalysisStatus(StrEnum):
    PENDING = "pending"
    CLAIMED = "claimed"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class MediaItem(Base):
    __tablename__ = "media_items"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    checksum: Mapped[str] = mapped_column(String(64), index=True)
    source_path: Mapped[str] = mapped_column(String(2048), unique=True, index=True)
    filename: Mapped[str] = mapped_column(String(255), index=True)
    media_type: Mapped[str] = mapped_column(String(20), index=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at_fs: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    modified_at_fs: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    date_taken: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, index=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration: Mapped[float | None] = mapped_column(Float, nullable=True)
    frame_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    codec: Mapped[str | None] = mapped_column(String(120), nullable=True)
    camera_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    lens: Mapped[str | None] = mapped_column(String(120), nullable=True)
    focal_length: Mapped[str | None] = mapped_column(String(80), nullable=True)
    orientation: Mapped[str | None] = mapped_column(String(80), nullable=True)
    caption: Mapped[str] = mapped_column(Text, default="")
    transcript: Mapped[str] = mapped_column(Text, default="")
    ocr_text: Mapped[str] = mapped_column(Text, default="")
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    objects: Mapped[list[str]] = mapped_column(JSON, default=list)
    people: Mapped[list[str]] = mapped_column(JSON, default=list)
    embedding: Mapped[list[float]] = mapped_column(JSON, default=list)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True, index=True)
    country: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    region: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    place: Mapped[str | None] = mapped_column(String(120), nullable=True)
    landmark: Mapped[str | None] = mapped_column(String(120), nullable=True)
    trip_name: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    thumbnail_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    analysis_status: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    analysis_attempts: Mapped[int] = mapped_column(Integer, default=0)
    analysis_worker_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    analysis_claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    analysis_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    analysis_model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    analysis_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    analysis_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    analysis_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    faces_processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)
    caption_ai: Mapped[str | None] = mapped_column(Text, nullable=True)
    caption_dense: Mapped[str | None] = mapped_column(Text, nullable=True)
    tags_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    objects_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    landmarks_json: Mapped[list[str]] = mapped_column(JSON, default=list)
    scene_json: Mapped[dict] = mapped_column(JSON, default=dict)
    indexed_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=datetime.utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=datetime.utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True, index=True)

    segments: Mapped[list["MediaSegment"]] = relationship(
        back_populates="media_item",
        cascade="all, delete-orphan",
        lazy="selectin",
    )


class MediaSegment(Base):
    __tablename__ = "media_segments"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    media_id: Mapped[str] = mapped_column(ForeignKey("media_items.id", ondelete="CASCADE"), index=True)
    segment_type: Mapped[str] = mapped_column(String(20), index=True)
    timestamp_start: Mapped[float | None] = mapped_column(Float, nullable=True)
    timestamp_end: Mapped[float | None] = mapped_column(Float, nullable=True)
    caption: Mapped[str] = mapped_column(Text, default="")
    content_text: Mapped[str] = mapped_column(Text, default="")
    embedding: Mapped[list[float]] = mapped_column(JSON, default=list)
    thumbnail_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)

    media_item: Mapped["MediaItem"] = relationship(back_populates="segments")


class Person(Base):
    """A locally clustered human face identity. Names are only assigned by the user."""

    __tablename__ = "people"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    name: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    # Mean of the normalized member embeddings (not re-normalized, so it can be
    # updated exactly when a face is added or replaced).
    centroid: Mapped[list[float]] = mapped_column(JSON, default=list)
    face_count: Mapped[int] = mapped_column(Integer, default=0)
    media_count: Mapped[int] = mapped_column(Integer, default=0)
    cover_media_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cover_bbox: Mapped[list[float]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=datetime.utcnow)
    named_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=False), nullable=True)


class FaceDetection(Base):
    __tablename__ = "face_detections"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid4().hex)
    media_id: Mapped[str] = mapped_column(ForeignKey("media_items.id", ondelete="CASCADE"), index=True)
    person_id: Mapped[str | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # [x, y, width, height] normalized to the image dimensions (0..1).
    bbox: Mapped[list[float]] = mapped_column(JSON, default=list)
    det_score: Mapped[float] = mapped_column(Float, default=0.0)
    embedding: Mapped[list[float]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), default=datetime.utcnow)
