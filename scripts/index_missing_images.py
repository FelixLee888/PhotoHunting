#!/usr/bin/env python3
"""Index missing photos in small, resumable batches without scanning videos."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.api.deps import get_vector_store
from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models import MediaItem
from app.services.ingestion import IngestionService
from app.services.metadata import IMAGE_EXTENSIONS


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Photo folder on the NAS to scan recursively.")
    parser.add_argument("--limit", type=int, default=25, help="Maximum missing photos to index in this run.")
    parser.add_argument("--sleep-seconds", type=float, default=0.25, help="Pause between database writes.")
    parser.add_argument("--dry-run", action="store_true", help="List missing photos without writing to the index.")
    return parser.parse_args()


def emit(**fields: object) -> None:
    print(json.dumps(fields, ensure_ascii=False), flush=True)


def main() -> int:
    args = parse_args()
    settings = get_settings()
    root = args.root.absolute()
    allowed_roots = [Path(path).expanduser().resolve() for path in settings.media_roots]
    resolved_root = root.resolve()
    if not root.is_dir() or not any(
        resolved_root == allowed or allowed in resolved_root.parents for allowed in allowed_roots
    ):
        raise SystemExit(f"Root must be an existing folder under configured media roots: {root}")
    if args.limit < 1 or args.sleep_seconds < 0:
        raise SystemExit("--limit must be positive and --sleep-seconds must be nonnegative")

    with SessionLocal() as db:
        indexed_paths = set(db.scalars(select(MediaItem.source_path).where(MediaItem.deleted_at.is_(None))))
        service = None if args.dry_run else IngestionService(settings, get_vector_store())
        created = updated = errors = missing = 0
        for file_path in root.rglob("*"):
            if not file_path.is_file() or file_path.suffix.lower() not in IMAGE_EXTENSIONS:
                continue
            path = str(file_path)
            if path in indexed_paths:
                continue
            missing += 1
            if args.dry_run:
                emit(event="missing", path=path)
            else:
                for attempt in range(1, 4):
                    try:
                        status = service._upsert_file(db, file_path)
                        db.commit()
                        indexed_paths.add(path)
                        created += status == "created"
                        updated += status == "updated"
                        emit(event="indexed", path=path, status=status)
                        time.sleep(args.sleep_seconds)
                        break
                    except OperationalError as exc:
                        db.rollback()
                        if "locked" not in str(exc).lower() or attempt == 3:
                            errors += 1
                            emit(event="error", path=path, error=str(exc))
                            break
                        time.sleep(attempt * 2)
                    except Exception as exc:
                        db.rollback()
                        errors += 1
                        emit(event="error", path=path, error=f"{type(exc).__name__}: {exc}")
                        break
            if missing >= args.limit or errors >= 5:
                break
        emit(event="complete", root=str(root), missing_seen=missing, created=created, updated=updated, errors=errors)
        return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
