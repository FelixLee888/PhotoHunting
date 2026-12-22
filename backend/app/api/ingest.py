from __future__ import annotations

import hmac
from pathlib import Path

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api.deps import get_vector_store, settings_dependency
from app.core.config import Settings
from app.db.session import get_db
from app.models import MediaItem
from app.schemas.ingest import (
    AgentBatchRequest,
    AgentBatchResponse,
    AgentProbeRequest,
    AgentProbeResponse,
    ScanRequest,
    ScanResponse,
)
from app.services.ingestion import IngestionService
from app.services.source_paths import canonical_source_path
from app.services.vector_store import VectorStore

router = APIRouter(prefix="/ingest", tags=["ingest"])


def _agent_source_root(settings: Settings, source_id: str) -> Path:
    configured_root = settings.ingest_agent_sources.get(source_id)
    if not configured_root:
        raise HTTPException(status_code=404, detail="Unknown ingest source")
    root = Path(configured_root).expanduser().resolve()
    if not root.is_dir():
        raise HTTPException(status_code=503, detail="Ingest source is not mounted")
    return root


def _agent_media_path(root: Path, relative_path: str) -> Path:
    relative = Path(relative_path)
    if relative.is_absolute() or ".." in relative.parts:
        raise HTTPException(status_code=400, detail="Invalid relative media path")
    candidate = (root / relative).resolve()
    if candidate == root or root not in candidate.parents:
        raise HTTPException(status_code=400, detail="Media path escapes configured source root")
    return candidate


def _verify_agent_token(settings: Settings, token: str | None) -> None:
    expected = settings.ingest_agent_token
    if not expected:
        raise HTTPException(status_code=503, detail="Ingest agent is not configured")
    if token is None or not hmac.compare_digest(token, expected):
        raise HTTPException(status_code=401, detail="Invalid ingest agent token")


@router.post("/scan", response_model=ScanResponse)
def scan_media(
    request: ScanRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dependency),
    vector_store: VectorStore = Depends(get_vector_store),
):
    service = IngestionService(settings, vector_store)
    return service.scan(db, request.paths)


@router.post("/agent/batch", response_model=AgentBatchResponse)
def ingest_agent_batch(
    request: AgentBatchRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dependency),
    vector_store: VectorStore = Depends(get_vector_store),
    agent_token: str | None = Header(default=None, alias="X-PhotoHunting-Scanner-Token"),
):
    _verify_agent_token(settings, agent_token)
    root = _agent_source_root(settings, request.source_id)
    service = IngestionService(settings, vector_store)
    paths = [_agent_media_path(root, item.relative_path) for item in request.items]
    stored_paths = [canonical_source_path(path, settings) for path in paths]
    existing_items = {
        item.source_path: item
        for item in db.scalars(select(MediaItem).where(MediaItem.source_path.in_(stored_paths))).all()
    }
    checksum_paths: dict[str, set[str]] = {}
    checksum_rows = db.execute(
        select(MediaItem.checksum, MediaItem.source_path).where(
            MediaItem.checksum.in_(tuple(item.sha256 for item in request.items)),
            MediaItem.deleted_at.is_(None),
        )
    ).all()
    for checksum, source_path in checksum_rows:
        checksum_paths.setdefault(checksum, set()).add(source_path)

    created = updated = skipped = duplicates = 0
    errors: list[str] = []
    for manifest, path, stored_path in zip(request.items, paths, stored_paths, strict=True):
        if not path.is_file():
            errors.append(f"{manifest.relative_path}: file is not available")
            continue
        existing = existing_items.get(stored_path)
        observed_mtime = path.stat().st_mtime
        if (
            existing is not None
            and existing.deleted_at is None
            and existing.checksum == manifest.sha256
            and existing.file_size == manifest.size
            and abs(observed_mtime - manifest.modified_at.timestamp()) < 1.0
        ):
            skipped += 1
            continue
        if checksum_paths.get(manifest.sha256, set()) - {stored_path}:
            duplicates += 1
            continue
        try:
            with db.begin_nested():
                status = service._upsert_file(db, path, precomputed_checksum=manifest.sha256)
            created += status == "created"
            updated += status == "updated"
            checksum_paths.setdefault(manifest.sha256, set()).add(stored_path)
        except (OSError, ValueError) as exc:
            errors.append(f"{manifest.relative_path}: {type(exc).__name__}: {exc}")
        except OperationalError as exc:
            db.rollback()
            raise HTTPException(status_code=503, detail="Database is busy; retry this batch") from exc

    db.commit()
    return AgentBatchResponse(
        received=len(request.items),
        created=created,
        updated=updated,
        skipped=skipped,
        duplicates=duplicates,
        errors=errors,
    )


@router.post("/agent/probe", response_model=AgentProbeResponse)
def probe_agent_batch(
    request: AgentProbeRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dependency),
    agent_token: str | None = Header(default=None, alias="X-PhotoHunting-Scanner-Token"),
):
    _verify_agent_token(settings, agent_token)
    root = _agent_source_root(settings, request.source_id)
    paths = [_agent_media_path(root, item.relative_path) for item in request.items]
    stored_paths = [canonical_source_path(path, settings) for path in paths]
    existing_items = {
        item.source_path: item
        for item in db.scalars(select(MediaItem).where(MediaItem.source_path.in_(stored_paths))).all()
    }
    needed: list[str] = []
    for probe, stored_path in zip(request.items, stored_paths, strict=True):
        existing = existing_items.get(stored_path)
        if (
            existing is None
            or existing.deleted_at is not None
            or existing.file_size != probe.size
            or existing.modified_at_fs is None
            or abs(existing.modified_at_fs.timestamp() - probe.modified_at.timestamp()) >= 1.0
        ):
            needed.append(probe.relative_path)
    return AgentProbeResponse(needed=needed)

