from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import logging
import math
import threading
from time import monotonic
from typing import Any, Mapping
import weakref

import numpy as np
from sqlalchemy import delete, distinct, func, select, update
from sqlalchemy.orm import Session

from app.models import FaceDetection, MediaItem, Person

logger = logging.getLogger(__name__)

# ArcFace w600k_r50 (InsightFace buffalo_l) embeddings are 512-dimensional.
FACE_EMBEDDING_DIM = 512
DEFAULT_FACE_MATCH_THRESHOLD = 0.5
DEFAULT_FACE_MIN_DET_SCORE = 0.45
DEFAULT_FACE_MIN_BBOX_RATIO = 0.004


@dataclass
class FaceStoreResult:
    face_count: int = 0
    new_people: int = 0
    touched_people: list[str] | None = None


class _CentroidMatrix:
    """Growable float32 matrix for fast cosine matching against cluster centroids."""

    def __init__(self, dim: int = FACE_EMBEDDING_DIM, capacity: int = 64) -> None:
        self.dim = dim
        self._vectors = np.zeros((max(capacity, 8), dim), dtype=np.float32)
        self._ids: list[str] = []
        self._positions: dict[str, int] = {}
        self._count = 0

    def __len__(self) -> int:
        return self._count

    def _grow(self) -> None:
        capacity = len(self._vectors) * 2
        grown = np.zeros((capacity, self.dim), dtype=np.float32)
        grown[: self._count] = self._vectors[: self._count]
        self._vectors = grown

    def add(self, person_id: str, vector: list[float]) -> None:
        if person_id in self._positions:
            self.update(person_id, vector)
            return
        if self._count >= len(self._vectors):
            self._grow()
        self._vectors[self._count] = vector
        self._positions[person_id] = self._count
        self._ids.append(person_id)
        self._count += 1

    def update(self, person_id: str, vector: list[float]) -> None:
        index = self._positions.get(person_id)
        if index is None:
            self.add(person_id, vector)
            return
        self._vectors[index] = vector

    def remove(self, person_id: str) -> None:
        index = self._positions.pop(person_id, None)
        if index is None:
            return
        last = self._count - 1
        if index != last:
            self._vectors[index] = self._vectors[last]
            moved_id = self._ids[last]
            self._ids[index] = moved_id
            self._positions[moved_id] = index
        self._ids.pop()
        self._count -= 1

    def best(self, vector: list[float]) -> tuple[str | None, float]:
        if self._count == 0:
            return None, -1.0
        query = np.asarray(vector, dtype=np.float32)
        similarities = self._vectors[: self._count] @ query
        index = int(np.argmax(similarities))
        return self._ids[index], float(similarities[index])


class _NamedFaceGallery:
    """Bounded pose-diverse examples; scoring is per identity, not per sample."""

    def __init__(self, groups: dict[str, list[list[float]]]) -> None:
        self.ids = list(groups)
        vectors: list[list[float]] = []
        owners: list[int] = []
        for owner, person_id in enumerate(self.ids):
            values = np.asarray(groups[person_id], dtype=np.float32)
            if not len(values):
                continue
            # Begin at a central example, then cover distinct poses/appearances.
            chosen = int(np.argmax(values @ np.mean(values, axis=0)))
            nearest = values @ values[chosen]
            selected = [chosen]
            for _ in range(min(23, len(values) - 1)):
                chosen = int(np.argmin(nearest))
                if nearest[chosen] >= 0.995:
                    break
                selected.append(chosen)
                nearest = np.maximum(nearest, values @ values[chosen])
            vectors.extend(values[selected].tolist())
            owners.extend([owner] * len(selected))
        self.vectors = np.asarray(vectors, dtype=np.float32).reshape(-1, FACE_EMBEDDING_DIM)
        self.owners = np.asarray(owners, dtype=np.int32)

    def best(self, vector: list[float]) -> tuple[str | None, float, float]:
        if not len(self.vectors):
            return None, -1.0, -1.0
        similarities = self.vectors @ np.asarray(vector, dtype=np.float32)
        scores = np.full(len(self.ids), -1.0, dtype=np.float32)
        np.maximum.at(scores, self.owners, similarities)
        best = int(np.argmax(scores))
        score = float(scores[best])
        scores[best] = -1.0
        return self.ids[best], score, float(np.max(scores))


def _load_named_gallery(db: Session) -> _NamedFaceGallery:
    groups: dict[str, list[list[float]]] = {}
    rows = db.execute(
        select(FaceDetection.person_id, FaceDetection.embedding)
        .join(Person, Person.id == FaceDetection.person_id)
        .join(MediaItem, MediaItem.id == FaceDetection.media_id)
        .where(Person.name.is_not(None), MediaItem.deleted_at.is_(None), FaceDetection.det_score >= 0.65)
        .order_by(FaceDetection.person_id, FaceDetection.id)
    )
    for person_id, embedding in rows:
        unit = _stored_unit_vector(embedding)
        if unit is not None:
            groups.setdefault(person_id, []).append(unit)
    return _NamedFaceGallery(groups)


@dataclass
class _FaceIndexState:
    matrix: _CentroidMatrix
    gallery: _NamedFaceGallery | None = None
    gallery_loaded_at: float = 0.0


_INDEX_LOCK = threading.RLock()
_INDEXES: "weakref.WeakKeyDictionary[Any, _FaceIndexState]" = weakref.WeakKeyDictionary()


def _engine_key(db: Session) -> Any:
    bind = db.get_bind()
    return getattr(bind, "engine", bind)


def invalidate_face_index(db: Session) -> None:
    with _INDEX_LOCK:
        _INDEXES.pop(_engine_key(db), None)


def normalize_vector(values: Any, expected_dim: int = FACE_EMBEDDING_DIM) -> np.ndarray | None:
    try:
        array = np.asarray(values, dtype=np.float64)
    except (TypeError, ValueError):
        return None
    if array.ndim != 1 or array.size != expected_dim:
        return None
    if not np.all(np.isfinite(array)):
        return None
    norm = float(np.linalg.norm(array))
    if not math.isfinite(norm) or norm <= 1e-8:
        return None
    return array / norm


def _rounded_unit_vector(values: Any) -> list[float] | None:
    unit = normalize_vector(values)
    if unit is None:
        return None
    return [round(float(value), 5) for value in unit.tolist()]


def _stored_unit_vector(values: Any) -> list[float] | None:
    unit = normalize_vector(values)
    if unit is None:
        return None
    return [float(value) for value in unit.tolist()]


def _clean_bbox(value: Any) -> list[float] | None:
    if isinstance(value, (list, tuple)):
        raw = list(value)
    else:
        return None
    if len(raw) != 4:
        return None
    try:
        x, y, width, height = (float(part) for part in raw)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(part) for part in (x, y, width, height)):
        return None
    x = min(max(x, 0.0), 1.0)
    y = min(max(y, 0.0), 1.0)
    width = min(max(width, 0.0), 1.0 - x)
    height = min(max(height, 0.0), 1.0 - y)
    if width <= 0.0 or height <= 0.0:
        return None
    # Reject tiny background detections that would only add noisy clusters.
    if min(width, height) < DEFAULT_FACE_MIN_BBOX_RATIO:
        return None
    return [round(x, 6), round(y, 6), round(width, 6), round(height, 6)]


def _validate_faces(
    raw_faces: Any,
    *,
    min_det_score: float = DEFAULT_FACE_MIN_DET_SCORE,
) -> list[dict[str, Any]]:
    faces: list[dict[str, Any]] = []
    if not raw_faces:
        return faces
    for raw in raw_faces:
        if hasattr(raw, "model_dump"):
            payload: Mapping[str, Any] = raw.model_dump()
        elif isinstance(raw, Mapping):
            payload = raw
        else:
            continue
        bbox = _clean_bbox(payload.get("bbox"))
        if bbox is None:
            continue
        try:
            det_score = float(payload.get("det_score") or 0.0)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(det_score) or det_score < min_det_score:
            continue
        embedding = _rounded_unit_vector(payload.get("embedding"))
        if embedding is None:
            continue
        faces.append(
            {
                "bbox": bbox,
                "det_score": round(min(max(det_score, 0.0), 1.0), 4),
                "embedding": embedding,
            }
        )
    return faces


def _load_matrix(db: Session) -> _CentroidMatrix:
    matrix = _CentroidMatrix()
    rows = db.execute(select(Person.id, Person.centroid)).all()
    for person_id, centroid in rows:
        unit = _stored_unit_vector(centroid)
        if unit is not None:
            matrix.add(person_id, unit)
    return matrix


def _ensure_index(db: Session, engine: Any) -> _FaceIndexState:
    state = _INDEXES.get(engine)
    if state is None:
        state = _FaceIndexState(matrix=_load_matrix(db))
        _INDEXES[engine] = state
    if state.gallery is None or monotonic() - state.gallery_loaded_at > 120:
        state.gallery = _load_named_gallery(db)
        state.gallery_loaded_at = monotonic()
    return state


def _compute_centroid(db: Session, person_id: str) -> list[float] | None:
    rows = db.execute(
        select(FaceDetection.embedding).where(FaceDetection.person_id == person_id)
    ).scalars().all()
    vectors = [
        [float(value) for value in embedding]
        for embedding in rows
        if embedding and len(embedding) == FACE_EMBEDDING_DIM
    ]
    if not vectors:
        return None
    return np.mean(np.asarray(vectors, dtype=np.float64), axis=0).tolist()


def _refresh_people_stats(db: Session, person_ids: set[str], *, preserve_empty: bool = False) -> None:
    now = datetime.utcnow()
    for person_id in person_ids:
        person = db.get(Person, person_id)
        if person is None:
            continue
        row = db.execute(
            select(
                func.count(FaceDetection.id),
                func.count(distinct(FaceDetection.media_id)),
            ).where(FaceDetection.person_id == person_id)
        ).one()
        count = int(row[0] or 0)
        media_count = int(row[1] or 0)
        if count == 0:
            if preserve_empty:
                person.face_count = 0
                person.media_count = 0
                person.cover_media_id = None
                person.cover_bbox = []
                person.centroid = []
                person.updated_at = now
                continue
            db.delete(person)
            continue
        person.face_count = count
        person.media_count = media_count
        cover = db.execute(
            select(FaceDetection.media_id, FaceDetection.bbox)
            .where(FaceDetection.person_id == person_id)
            .order_by(FaceDetection.det_score.desc(), FaceDetection.id.asc())
            .limit(1)
        ).first()
        if cover is not None:
            person.cover_media_id = cover[0]
            person.cover_bbox = [float(value) for value in (cover[1] or [])]
        person.updated_at = now
    db.flush()


def replace_media_faces(
    db: Session,
    media_id: str,
    raw_faces: Any,
    *,
    threshold: float | None = None,
    min_det_score: float = DEFAULT_FACE_MIN_DET_SCORE,
) -> FaceStoreResult:
    """Replace face detections for one media item and cluster them into people.

    Clusters match by cosine similarity to their running mean. Named groups
    also supply conservative, pose-diverse exemplar matches. The caller owns
    the transaction and must commit.
    """
    match_threshold = DEFAULT_FACE_MATCH_THRESHOLD if threshold is None else float(threshold)
    faces = _validate_faces(raw_faces, min_det_score=min_det_score)
    engine = _engine_key(db)
    touched: set[str] = set()
    pending_empty: set[str] = set()
    new_people = 0

    with _INDEX_LOCK:
        try:
            state = _ensure_index(db, engine)
            matrix = state.matrix

            old_rows = db.execute(
                select(FaceDetection.person_id, FaceDetection.embedding)
                .where(FaceDetection.media_id == media_id)
            ).all()
            removed_by_person: dict[str, list[list[float]]] = {}
            for person_id, embedding in old_rows:
                if person_id:
                    removed_by_person.setdefault(person_id, []).append(
                        [float(value) for value in (embedding or [])]
                    )
            if old_rows:
                db.execute(delete(FaceDetection).where(FaceDetection.media_id == media_id))
                db.flush()

            for person_id, removed in removed_by_person.items():
                person = db.get(Person, person_id)
                if person is None:
                    matrix.remove(person_id)
                    continue
                count = int(person.face_count or 0)
                centroid = [float(value) for value in (person.centroid or [])]
                original_centroid = list(centroid)
                valid = count > 0 and len(centroid) == FACE_EMBEDDING_DIM
                if valid:
                    for embedding in removed:
                        if len(embedding) != FACE_EMBEDDING_DIM:
                            valid = False
                            break
                        if count <= 1:
                            count = 0
                            centroid = []
                            break
                        centroid = [
                            (centroid[index] * count - embedding[index]) / (count - 1)
                            for index in range(FACE_EMBEDDING_DIM)
                        ]
                        count -= 1
                remaining = int(
                    db.execute(
                        select(func.count(FaceDetection.id)).where(
                            FaceDetection.person_id == person_id
                        )
                    ).scalar()
                    or 0
                )
                if remaining == 0:
                    # Keep the previous centroid matchable while the replacement
                    # faces for this media are clustered. If the same person is
                    # detected again it reclaims this cluster (and its name);
                    # otherwise the empty cluster is removed below.
                    keep_centroid = (
                        centroid if len(centroid) == FACE_EMBEDDING_DIM else original_centroid
                    )
                    if valid and len(keep_centroid) == FACE_EMBEDDING_DIM:
                        person.centroid = keep_centroid
                        person.face_count = 0
                        unit = _stored_unit_vector(keep_centroid)
                        if unit is not None:
                            matrix.update(person_id, unit)
                        pending_empty.add(person_id)
                    else:
                        db.delete(person)
                        matrix.remove(person_id)
                    continue
                if not valid or count != remaining or len(centroid) != FACE_EMBEDDING_DIM:
                    centroid = _compute_centroid(db, person_id) or []
                person.centroid = centroid
                person.face_count = remaining
                unit = _stored_unit_vector(centroid)
                if unit is not None:
                    matrix.update(person_id, unit)
                else:
                    matrix.remove(person_id)
                touched.add(person_id)
            db.flush()

            for face in faces:
                embedding = face["embedding"]
                best_id, best_similarity = matrix.best(embedding)
                if state.gallery is not None:
                    named_id, named_similarity, runner_up = state.gallery.best(embedding)
                    # Never lower the existing threshold or prefer a name merely
                    # because it is named. Extra exemplar matches need stronger
                    # evidence and separation from competing identities/clusters.
                    if (named_id and named_similarity >= max(match_threshold, 0.60)
                            and named_similarity - runner_up >= 0.05
                            and (named_id == best_id or named_similarity - best_similarity >= 0.05)
                            and db.get(Person, named_id) is not None):
                        best_id, best_similarity = named_id, named_similarity
                person = db.get(Person, best_id) if best_id else None
                if best_id and person is None:
                    matrix.remove(best_id)
                if person is None or best_similarity < match_threshold:
                    person = Person(
                        name=None,
                        centroid=embedding,
                        face_count=1,
                        media_count=0,
                        cover_bbox=face["bbox"],
                    )
                    db.add(person)
                    db.flush()
                    unit = _stored_unit_vector(embedding)
                    matrix.add(person.id, unit if unit is not None else embedding)
                    new_people += 1
                else:
                    count = int(person.face_count or 0)
                    centroid = [float(value) for value in (person.centroid or [])]
                    if count <= 0 or len(centroid) != FACE_EMBEDDING_DIM:
                        centroid = list(embedding)
                        count = 1
                    else:
                        centroid = [
                            (centroid[index] * count + embedding[index]) / (count + 1)
                            for index in range(FACE_EMBEDDING_DIM)
                        ]
                        count += 1
                    person.centroid = centroid
                    person.face_count = count
                    unit = _stored_unit_vector(centroid)
                    matrix.update(person.id, unit if unit is not None else embedding)
                db.add(
                    FaceDetection(
                        media_id=media_id,
                        person_id=person.id,
                        bbox=face["bbox"],
                        det_score=face["det_score"],
                        embedding=embedding,
                    )
                )
                touched.add(person.id)
            db.flush()

            for person_id in pending_empty - touched:
                person = db.get(Person, person_id)
                if person is not None:
                    db.delete(person)
                matrix.remove(person_id)
            db.flush()

            _refresh_people_stats(db, touched)
            item = db.get(MediaItem, media_id)
            if item is not None:
                item.faces_processed_at = datetime.utcnow()
            db.flush()
        except Exception:
            _INDEXES.pop(engine, None)
            raise

    return FaceStoreResult(face_count=len(faces), new_people=new_people, touched_people=sorted(touched))


def merge_people(db: Session, target: Person, source: Person) -> Person:
    if target.id == source.id:
        raise ValueError("A person cannot be merged into themselves.")
    engine = _engine_key(db)
    with _INDEX_LOCK:
        try:
            db.execute(
                update(FaceDetection)
                .where(FaceDetection.person_id == source.id)
                .values(person_id=target.id)
            )
            if not target.name and source.name:
                target.name = source.name
                target.named_at = source.named_at or datetime.utcnow()
            target.updated_at = datetime.utcnow()
            source_id = source.id
            db.delete(source)
            db.flush()
            centroid = _compute_centroid(db, target.id)
            target.centroid = centroid or []
            state = _INDEXES.get(engine)
            if state is not None:
                state.matrix.remove(source_id)
                unit = _stored_unit_vector(centroid) if centroid else None
                if unit is not None:
                    state.matrix.update(target.id, unit)
                else:
                    state.matrix.remove(target.id)
            _refresh_people_stats(db, {target.id})
            db.flush()
            # Manual merges add confirmed appearance examples immediately.
            if state is not None:
                state.gallery = None
        except Exception:
            _INDEXES.pop(engine, None)
            raise
    return target


def delete_person(db: Session, person: Person) -> None:
    engine = _engine_key(db)
    with _INDEX_LOCK:
        try:
            db.execute(delete(FaceDetection).where(FaceDetection.person_id == person.id))
            person_id = person.id
            db.delete(person)
            state = _INDEXES.get(engine)
            if state is not None:
                state.matrix.remove(person_id)
            db.flush()
        except Exception:
            _INDEXES.pop(engine, None)
            raise


def reject_media_faces(
    db: Session, media_id: str, face_ids: list[str], *, preserve_empty: bool = False,
) -> int:
    """Remove only reviewed false positives; never reassign surviving identities."""
    with _INDEX_LOCK:
        rows = db.execute(select(FaceDetection).where(
            FaceDetection.media_id == media_id, FaceDetection.id.in_(face_ids),
        )).scalars().all()
        touched = {row.person_id for row in rows if row.person_id}
        for row in rows:
            db.delete(row)
        db.flush()
        for person_id in touched:
            centroid = _compute_centroid(db, person_id)
            if centroid is not None:
                db.get(Person, person_id).centroid = centroid
        _refresh_people_stats(db, touched, preserve_empty=preserve_empty)
        invalidate_face_index(db)
        return len(rows)


def clean_person_name(value: str | None, *, max_length: int = 80) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(str(value).split())
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise ValueError(f"Name must be {max_length} characters or fewer.")
    return cleaned
