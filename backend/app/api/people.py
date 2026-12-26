from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import case, func, or_, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.api.deps import settings_dependency
from app.core.config import Settings
from app.models import Person
from app.schemas.people import (
    PeopleListResponse,
    PersonDeleteResponse,
    PersonMergeRequest,
    PersonNameRequest,
    PersonSummary,
)
from app.services.people import (
    clean_person_name,
    delete_person,
    invalidate_face_index,
    merge_people,
)

router = APIRouter(prefix="/people", tags=["people"])


@router.get("/{person_id}/preview")
def person_preview(
    person_id: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(settings_dependency),
):
    from app.services.face_previews import ensure_person_preview

    _get_person_or_404(db, person_id)
    path = ensure_person_preview(db, person_id, settings)
    if path is None:
        raise HTTPException(status_code=404, detail="No readable original photo for this person.")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, no-cache"})


def _summary(person: Person) -> PersonSummary:
    return PersonSummary(
        id=person.id,
        name=person.name,
        named=bool(person.name),
        face_count=int(person.face_count or 0),
        media_count=int(person.media_count or 0),
        cover_media_id=person.cover_media_id,
        cover_bbox=[float(value) for value in (person.cover_bbox or [])],
        created_at=person.created_at,
        updated_at=person.updated_at,
        named_at=person.named_at,
    )


def _get_person_or_404(db: Session, person_id: str) -> Person:
    person = db.get(Person, person_id)
    if person is None:
        raise HTTPException(status_code=404, detail="Person not found.")
    return person


@router.get("", response_model=PeopleListResponse)
def list_people(
    sort: Literal["name", "popularity"] = Query(default="name"),
    named_only: bool = Query(default=False),
    include_unnamed: bool = Query(default=True),
    min_faces: int = Query(default=1, ge=1, le=1000),
    q: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=120, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    base_conditions = [Person.face_count > 0]
    conditions = list(base_conditions)
    if named_only or not include_unnamed:
        conditions.append(Person.name.is_not(None))
    elif min_faces > 1:
        conditions.append(or_(Person.name.is_not(None), Person.face_count >= min_faces))
    if q and q.strip():
        conditions.append(Person.name.ilike(f"%{q.strip()}%"))

    unnamed_flag = case((Person.name.is_(None), 1), else_=0)
    order_by = (
        unnamed_flag.asc(),
        func.lower(Person.name).asc(),
        Person.face_count.desc(),
        Person.media_count.desc(),
        Person.created_at.asc(),
        Person.id.asc(),
    )
    if sort == "popularity":
        # Popularity counts distinct photos, not multiple face detections.
        order_by = (Person.media_count.desc(), func.lower(Person.name).asc(), Person.id.asc())
    total = int(
        db.execute(select(func.count(Person.id)).where(*conditions)).scalar() or 0
    )
    named_total = int(
        db.execute(
            select(func.count(Person.id)).where(*base_conditions, Person.name.is_not(None))
        ).scalar()
        or 0
    )
    unnamed_total = int(
        db.execute(
            select(func.count(Person.id)).where(*base_conditions, Person.name.is_(None))
        ).scalar()
        or 0
    )
    people = (
        db.execute(
            select(Person)
            .where(*conditions)
            .order_by(*order_by)
            .offset(offset)
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return PeopleListResponse(
        people=[_summary(person) for person in people],
        total=total,
        named_total=named_total,
        unnamed_total=unnamed_total,
    )


@router.get("/{person_id}", response_model=PersonSummary)
def get_person(person_id: str, db: Session = Depends(get_db)):
    return _summary(_get_person_or_404(db, person_id))


@router.patch("/{person_id}", response_model=PersonSummary)
def rename_person(
    person_id: str,
    body: PersonNameRequest,
    db: Session = Depends(get_db),
):
    person = _get_person_or_404(db, person_id)
    try:
        name = clean_person_name(body.name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    now = datetime.utcnow()
    person.name = name
    person.named_at = now if name else None
    person.updated_at = now
    try:
        db.commit()
    except OperationalError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail="Database is busy. Please retry shortly.") from exc
    # Naming changes which clusters supply reference face examples.
    invalidate_face_index(db)
    db.refresh(person)
    return _summary(person)


@router.post("/{person_id}/merge", response_model=PersonSummary)
def merge_person(
    person_id: str,
    body: PersonMergeRequest,
    db: Session = Depends(get_db),
):
    target = _get_person_or_404(db, person_id)
    source = _get_person_or_404(db, body.source_id)
    if target.id == source.id:
        raise HTTPException(status_code=400, detail="A person cannot be merged into themselves.")
    try:
        merged = merge_people(db, target, source)
        db.commit()
    except OperationalError as exc:
        db.rollback()
        invalidate_face_index(db)
        raise HTTPException(status_code=503, detail="Database is busy. Please retry shortly.") from exc
    except Exception:
        db.rollback()
        invalidate_face_index(db)
        raise
    db.refresh(merged)
    return _summary(merged)


@router.delete("/{person_id}", response_model=PersonDeleteResponse)
def remove_person(person_id: str, db: Session = Depends(get_db)):
    person = _get_person_or_404(db, person_id)
    try:
        delete_person(db, person)
        db.commit()
    except OperationalError as exc:
        db.rollback()
        invalidate_face_index(db)
        raise HTTPException(status_code=503, detail="Database is busy. Please retry shortly.") from exc
    except Exception:
        db.rollback()
        invalidate_face_index(db)
        raise
    return PersonDeleteResponse(deleted=True)
