from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    pass


settings = get_settings()

is_sqlite = settings.database_url.startswith("sqlite")
connect_args = {
    "check_same_thread": False,
    "timeout": settings.sqlite_busy_timeout_seconds,
} if is_sqlite else {}
engine_kwargs = {
    "connect_args": connect_args,
    "future": True,
}
if is_sqlite:
    # Reuse a small number of connections instead of renegotiating WAL mode on
    # every request. The tight bounds also protect the low-memory NAS profile.
    engine_kwargs.update(
        pool_size=max(1, settings.sqlite_pool_size),
        max_overflow=max(0, settings.sqlite_max_overflow),
        pool_timeout=settings.sqlite_busy_timeout_seconds,
        pool_pre_ping=True,
    )
else:
    engine_kwargs["pool_pre_ping"] = True


def _prepare_sqlite_parent() -> None:
    if not settings.database_url.startswith("sqlite:///"):
        return
    database_path = Path(settings.database_url.removeprefix("sqlite:///")).expanduser()
    if not database_path.is_absolute():
        database_path = Path.cwd() / database_path
    database_path.parent.mkdir(parents=True, exist_ok=True)


_prepare_sqlite_parent()
engine = create_engine(settings.database_url, **engine_kwargs)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, class_=Session, future=True)


if is_sqlite:
    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_connection, _):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute(f"PRAGMA busy_timeout={max(1, settings.sqlite_busy_timeout_seconds) * 1000}")
        try:
            # Keep SQLite temp work off the tiny NAS /tmp ramdisk.
            cursor.execute("PRAGMA temp_store=MEMORY")
        except Exception:
            pass
        try:
            cursor.execute(f"PRAGMA cache_size=-{max(1024, settings.sqlite_cache_kib)}")
        except Exception:
            pass
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
        except Exception:
            pass
        try:
            cursor.execute("PRAGMA synchronous=NORMAL")
        except Exception:
            pass
        try:
            cursor.execute(f"PRAGMA mmap_size={max(0, settings.sqlite_mmap_size_bytes)}")
            cursor.execute(f"PRAGMA wal_autocheckpoint={max(100, settings.sqlite_wal_autocheckpoint_pages)}")
            cursor.execute(f"PRAGMA journal_size_limit={max(0, settings.sqlite_journal_size_limit_bytes)}")
        except Exception:
            pass
        cursor.close()


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_sqlite_indexes() -> None:
    if not is_sqlite:
        return

    statements = (
        "CREATE INDEX IF NOT EXISTS idx_media_active_date ON media_items (deleted_at, date_taken DESC)",
        "CREATE INDEX IF NOT EXISTS idx_media_active_analysis_date ON media_items (deleted_at, analysis_status, date_taken DESC)",
        "CREATE INDEX IF NOT EXISTS idx_media_active_type_date ON media_items (deleted_at, media_type, date_taken DESC)",
        "CREATE INDEX IF NOT EXISTS idx_media_active_geo ON media_items (deleted_at, latitude, longitude)",
        "CREATE INDEX IF NOT EXISTS idx_media_map_country_scope ON media_items (deleted_at, analysis_status, date_taken DESC, country)",
        "CREATE INDEX IF NOT EXISTS idx_media_map_city_scope ON media_items (deleted_at, analysis_status, date_taken DESC, country, city, place)",
        "CREATE INDEX IF NOT EXISTS idx_media_trip_active_date ON media_items (deleted_at, trip_name, date_taken DESC)",
        "CREATE INDEX IF NOT EXISTS idx_media_tv_trip_summary ON media_items (deleted_at, media_type, analysis_status, trip_name, date_taken ASC, indexed_at ASC)",
        "CREATE INDEX IF NOT EXISTS idx_media_analysis_queue ON media_items (deleted_at, media_type, analysis_status, analysis_heartbeat_at)",
        "CREATE INDEX IF NOT EXISTS idx_media_analysis_worker ON media_items (analysis_status, analysis_worker_id, analysis_heartbeat_at)",
        "CREATE INDEX IF NOT EXISTS idx_media_analysis_pending_scan ON media_items (deleted_at, media_type, analysis_status, indexed_at ASC, id)",
        "CREATE INDEX IF NOT EXISTS idx_media_analysis_completed_scan ON media_items (deleted_at, media_type, analysis_status, analysis_completed_at ASC, indexed_at ASC, id)",
        "CREATE INDEX IF NOT EXISTS idx_segments_media_type ON media_segments (media_id, segment_type)",
    )

    with engine.begin() as connection:
        for statement in statements:
            connection.execute(text(statement))


def ensure_sqlite_schema() -> None:
    if not is_sqlite:
        return

    media_item_columns = {
        "analysis_status": "ALTER TABLE media_items ADD COLUMN analysis_status VARCHAR(20)",
        "analysis_attempts": "ALTER TABLE media_items ADD COLUMN analysis_attempts INTEGER DEFAULT 0",
        "analysis_worker_id": "ALTER TABLE media_items ADD COLUMN analysis_worker_id VARCHAR(120)",
        "analysis_claimed_at": "ALTER TABLE media_items ADD COLUMN analysis_claimed_at DATETIME",
        "analysis_heartbeat_at": "ALTER TABLE media_items ADD COLUMN analysis_heartbeat_at DATETIME",
        "analysis_model": "ALTER TABLE media_items ADD COLUMN analysis_model VARCHAR(160)",
        "analysis_version": "ALTER TABLE media_items ADD COLUMN analysis_version VARCHAR(80)",
        "analysis_error": "ALTER TABLE media_items ADD COLUMN analysis_error TEXT",
        "analysis_completed_at": "ALTER TABLE media_items ADD COLUMN analysis_completed_at DATETIME",
        "faces_processed_at": "ALTER TABLE media_items ADD COLUMN faces_processed_at DATETIME",
        "caption_ai": "ALTER TABLE media_items ADD COLUMN caption_ai TEXT",
        "caption_dense": "ALTER TABLE media_items ADD COLUMN caption_dense TEXT",
        "tags_json": "ALTER TABLE media_items ADD COLUMN tags_json JSON",
        "objects_json": "ALTER TABLE media_items ADD COLUMN objects_json JSON",
        "landmarks_json": "ALTER TABLE media_items ADD COLUMN landmarks_json JSON",
        "scene_json": "ALTER TABLE media_items ADD COLUMN scene_json JSON",
    }

    with engine.begin() as connection:
        existing_columns = {
            row[1]
            for row in connection.execute(text("PRAGMA table_info(media_items)")).fetchall()
        }
        for column_name, statement in media_item_columns.items():
            if column_name not in existing_columns:
                connection.execute(text(statement))

        connection.execute(
            text(
                """
                UPDATE media_items
                SET analysis_attempts = COALESCE(analysis_attempts, 0),
                    analysis_status = CASE
                        WHEN analysis_status IS NOT NULL THEN analysis_status
                        WHEN media_type = 'image' AND deleted_at IS NULL THEN 'pending'
                        WHEN media_type = 'video' THEN 'skipped'
                        ELSE analysis_status
                    END
                """
            )
        )

        fts_table_exists = connection.execute(
            text("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'media_search_fts'")
        ).first()
        if fts_table_exists:
            connection.execute(text("DROP TRIGGER IF EXISTS media_search_fts_ai"))
            connection.execute(text("DROP TRIGGER IF EXISTS media_search_fts_au"))
            connection.execute(text("DROP TRIGGER IF EXISTS media_search_fts_ad"))

            connection.execute(
                text(
                    """
                    CREATE TRIGGER media_search_fts_ai
                    AFTER INSERT ON media_items
                    BEGIN
                        INSERT INTO media_search_fts(media_id, search_text)
                        VALUES (new.id, trim(
                        coalesce(new.filename, '') || ' ' ||
                        coalesce(new.source_path, '') || ' ' ||
                        coalesce(new.caption, '') || ' ' ||
                        coalesce(new.ocr_text, '') || ' ' ||
                        coalesce(new.country, '') || ' ' ||
                        coalesce(new.region, '') || ' ' ||
                        coalesce(new.city, '') || ' ' ||
                        coalesce(new.place, '') || ' ' ||
                        coalesce(new.landmark, '') || ' ' ||
                        coalesce(new.tags, '') || ' ' ||
                        coalesce(new.trip_name, '')
                    ));
                    END
                    """
                )
            )
            connection.execute(
                text(
                    """
                    CREATE TRIGGER media_search_fts_au
                    AFTER UPDATE OF
                        filename,
                        source_path,
                        caption,
                        ocr_text,
                        country,
                        region,
                        city,
                        place,
                        landmark,
                        tags,
                        trip_name
                    ON media_items
                    BEGIN
                        DELETE FROM media_search_fts WHERE media_id = old.id;
                        INSERT INTO media_search_fts(media_id, search_text)
                        VALUES (new.id, trim(
                        coalesce(new.filename, '') || ' ' ||
                        coalesce(new.source_path, '') || ' ' ||
                        coalesce(new.caption, '') || ' ' ||
                        coalesce(new.ocr_text, '') || ' ' ||
                        coalesce(new.country, '') || ' ' ||
                        coalesce(new.region, '') || ' ' ||
                        coalesce(new.city, '') || ' ' ||
                        coalesce(new.place, '') || ' ' ||
                        coalesce(new.landmark, '') || ' ' ||
                        coalesce(new.tags, '') || ' ' ||
                        coalesce(new.trip_name, '')
                    ));
                    END
                    """
                )
            )
            connection.execute(
                text(
                    """
                    CREATE TRIGGER media_search_fts_ad
                    AFTER DELETE ON media_items
                    BEGIN
                        DELETE FROM media_search_fts WHERE media_id = old.id;
                    END
                    """
                )
            )


def ensure_face_schema() -> None:
    """Create the face/people tables and column for both new and existing databases."""
    from app.models import FaceDetection, Person

    Base.metadata.create_all(bind=engine, tables=[Person.__table__, FaceDetection.__table__])
    if not is_sqlite:
        return
    with engine.begin() as connection:
        existing_columns = {
            row[1]
            for row in connection.execute(text("PRAGMA table_info(media_items)")).fetchall()
        }
        if not existing_columns:
            return
        if "faces_processed_at" not in existing_columns:
            connection.execute(
                text("ALTER TABLE media_items ADD COLUMN faces_processed_at DATETIME")
            )
        connection.execute(
            text(
                "CREATE INDEX IF NOT EXISTS idx_media_faces_pending "
                "ON media_items (deleted_at, media_type, analysis_status, faces_processed_at, id)"
            )
        )
