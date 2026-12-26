from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api.deps import get_analysis_queue_service, settings_dependency
from app.core.config import Settings
from app.db.session import get_db
from app.models import FaceDetection, MediaItem
from app.schemas.analysis import (
    AnalysisClaimRequest,
    AnalysisHeartbeatResponse,
    AnalysisJob,
    AnalysisJobListResponse,
    AnalysisResultRequest,
    AnalysisResultResponse,
    AnalysisStatsResponse,
    FaceBackfillJob,
    FaceBackfillListResponse,
    FaceUpdateRequest,
    FaceUpdateResponse,
    FaceReviewRequest,
)
from app.services.analysis_queue import AnalysisQueueService
from app.services.ai_effects import analysis_slot
from app.services.people import invalidate_face_index, replace_media_faces, reject_media_faces

router = APIRouter(prefix="/analysis", tags=["analysis"])


@router.get("/jobs", response_model=AnalysisJobListResponse)
def list_analysis_jobs(
    request: Request,
    status: str = Query(default="pending"),
    limit: int = Query(default=10, ge=1, le=100),
    analysis_model: str | None = None,
    analysis_version: str | None = None,
    db: Session = Depends(get_db),
    service: AnalysisQueueService = Depends(get_analysis_queue_service),
):
    return service.list_jobs(
        db,
        request,
        status=status,
        limit=limit,
        analysis_model=analysis_model,
        analysis_version=analysis_version,
    )


@router.post("/jobs/{media_id}/claim", response_model=AnalysisJob)
def claim_analysis_job(
    media_id: str,
    body: AnalysisClaimRequest,
    request: Request,
    db: Session = Depends(get_db),
    service: AnalysisQueueService = Depends(get_analysis_queue_service),
):
    with analysis_slot(body.worker_id):
        return service.claim_job(db, request, media_id=media_id, body=body)


@router.post("/results/{media_id}", response_model=AnalysisResultResponse)
def submit_analysis_result(
    media_id: str,
    body: AnalysisResultRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    service: AnalysisQueueService = Depends(get_analysis_queue_service),
):
    return service.submit_result(db, media_id=media_id, body=body, background_tasks=background_tasks)


@router.get("/faces/pending", response_model=FaceBackfillListResponse)
def list_pending_face_backfill(
    request: Request,
    after_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=100, ge=1, le=200),
    with_faces: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    statement = (
        select(MediaItem)
        .where(
            MediaItem.deleted_at.is_(None),
            MediaItem.media_type == "image",
            (
                select(FaceDetection.id).where(FaceDetection.media_id == MediaItem.id).exists()
                if with_faces else MediaItem.faces_processed_at.is_(None)
            ),
        )
        .order_by(MediaItem.id)
        .limit(limit)
    )
    if after_id:
        statement = statement.where(MediaItem.id > after_id)
    items = db.execute(statement).scalars().all()
    return FaceBackfillListResponse(
        jobs=[
            FaceBackfillJob(
                id=item.id,
                filename=item.filename,
                source_path=item.source_path,
                stream_url=str(request.url_for("stream_media", media_id=item.id)),
                faces_json=[
                    {"id": face.id, "bbox": face.bbox, "det_score": face.det_score, "embedding": face.embedding}
                    for face in db.execute(select(FaceDetection).where(FaceDetection.media_id == item.id)).scalars()
                ] if with_faces else None,
            )
            for item in items
        ]
    )


@router.post("/faces/{media_id}/review")
def review_analysis_faces(
    media_id: str, body: FaceReviewRequest, db: Session = Depends(get_db),
):
    item = db.get(MediaItem, media_id)
    if item is None or item.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Media item not found.")
    try:
        removed = reject_media_faces(db, media_id, body.rejected_face_ids)
        db.commit()
    except Exception:
        db.rollback()
        invalidate_face_index(db)
        raise
    return {"media_id": media_id, "removed": removed}


@router.post("/faces/{media_id}", response_model=FaceUpdateResponse)
def update_analysis_faces(
    media_id: str,
    body: FaceUpdateRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dependency),
):
    item = db.get(MediaItem, media_id)
    if item is None or item.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Media item not found.")
    if item.media_type != "image":
        raise HTTPException(status_code=400, detail="Only image analysis jobs are supported.")
    try:
        result = replace_media_faces(
            db,
            media_id,
            body.faces_json,
            threshold=getattr(settings, "face_match_threshold", None),
        )
        db.commit()
    except OperationalError as exc:
        db.rollback()
        invalidate_face_index(db)
        raise HTTPException(status_code=503, detail="Database is busy. Please retry shortly.") from exc
    except Exception:
        db.rollback()
        invalidate_face_index(db)
        raise
    return FaceUpdateResponse(
        media_id=media_id,
        face_count=result.face_count,
        new_people=result.new_people,
    )


@router.post("/heartbeat/{worker_id}", response_model=AnalysisHeartbeatResponse)
def heartbeat(
    worker_id: str,
    db: Session = Depends(get_db),
    service: AnalysisQueueService = Depends(get_analysis_queue_service),
):
    return service.heartbeat(db, worker_id=worker_id)


@router.get("/stats", response_model=AnalysisStatsResponse)
def analysis_stats(
    db: Session = Depends(get_db),
    service: AnalysisQueueService = Depends(get_analysis_queue_service),
):
    return service.stats(db)
