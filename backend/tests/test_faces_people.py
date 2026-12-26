import math
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import people as people_api
from app.db.session import Base, get_db
from app.models import FaceDetection, MediaItem, Person
from app.schemas.search import SearchRequest
from app.services.people import (
    FACE_EMBEDDING_DIM,
    delete_person,
    invalidate_face_index,
    merge_people,
    replace_media_faces,
)
from app.services.search import SearchService


def make_embedding(*pairs: tuple[int, float]) -> list[float]:
    values = [0.0] * FACE_EMBEDDING_DIM
    for index, value in pairs:
        values[index] = value
    norm = math.sqrt(sum(value * value for value in values))
    return [value / norm for value in values]


ALICE_A = make_embedding((0, 1.0), (1, 0.12))
ALICE_B = make_embedding((0, 1.0), (2, 0.15))
BOB = make_embedding((10, 1.0), (11, 0.12))
CAROL = make_embedding((20, 1.0), (21, 0.12))


def face(embedding: list[float], *, bbox=(0.1, 0.1, 0.2, 0.25), score=0.9) -> dict:
    return {"bbox": list(bbox), "det_score": score, "embedding": embedding}


@pytest.fixture
def db_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def db(db_engine):
    with Session(db_engine) as session:
        yield session


def add_media(db: Session, key: str, caption: str = "", **kwargs) -> MediaItem:
    item = MediaItem(
        id=key,
        filename=f"{key}.jpg",
        source_path=f"/photos/{key}.jpg",
        checksum=key,
        media_type=kwargs.pop("media_type", "image"),
        caption=caption,
        date_taken=kwargs.pop("date_taken", datetime(2024, 1, 1)),
        **kwargs,
    )
    db.add(item)
    db.commit()
    return item


def test_face_detections_cluster_same_person_across_photos(db):
    add_media(db, "m1")
    add_media(db, "m2")
    first = replace_media_faces(db, "m1", [face(ALICE_A)], threshold=0.5)
    second = replace_media_faces(db, "m2", [face(ALICE_B, score=0.8)], threshold=0.5)
    db.commit()

    assert first.face_count == 1 and first.new_people == 1
    assert second.face_count == 1 and second.new_people == 0
    people = db.execute(select(Person)).scalars().all()
    assert len(people) == 1
    assert people[0].name is None  # never auto-names a cluster
    assert people[0].face_count == 2 and people[0].media_count == 2
    assert people[0].cover_media_id == "m1"
    item = db.get(MediaItem, "m1")
    assert item.faces_processed_at is not None


def test_replacing_faces_updates_clusters_and_removes_empty_people(db):
    add_media(db, "m1")
    add_media(db, "m2")
    replace_media_faces(db, "m1", [face(ALICE_A)], threshold=0.5)
    replace_media_faces(db, "m2", [face(ALICE_B)], threshold=0.5)
    db.commit()
    alice_id = db.execute(select(Person.id)).scalar_one()

    # Re-detect m2 with a different person: the old cluster must lose that face.
    result = replace_media_faces(db, "m2", [face(BOB)], threshold=0.5)
    db.commit()
    assert result.new_people == 1
    alice = db.get(Person, alice_id)
    assert alice.face_count == 1 and alice.media_count == 1
    assert len(db.execute(select(Person)).scalars().all()) == 2

    # Idempotent replacement on m1 keeps one detection and the same cluster.
    before_ids = {p.id for p in db.execute(select(Person)).scalars().all()}
    replace_media_faces(db, "m1", [face(ALICE_A)], threshold=0.5)
    db.commit()
    assert {p.id for p in db.execute(select(Person)).scalars().all()} == before_ids
    assert db.execute(select(FaceDetection).where(FaceDetection.media_id == "m1")).scalars().all().__len__() == 1
    assert db.get(Person, alice_id).face_count == 1

    # Removing all faces from a media deletes a cluster that has no faces left.
    replace_media_faces(db, "m1", [], threshold=0.3)
    db.commit()
    assert db.execute(select(FaceDetection).where(FaceDetection.media_id == "m1")).scalars().all() == []
    assert len(db.execute(select(Person)).scalars().all()) == 1


def test_payload_validation_filters_low_quality_and_bad_faces(db):
    add_media(db, "m1")
    result = replace_media_faces(
        db,
        "m1",
        [
            face(ALICE_A, score=0.2),
            {"bbox": [0.1, 0.1, 0.0, 0.2], "det_score": 0.9, "embedding": ALICE_A},
            {"bbox": [0.1, 0.1, 0.2, 0.2], "det_score": 0.9, "embedding": [0.0] * 8},
            face(ALICE_B, score=0.9),
        ],
        threshold=0.5,
    )
    db.commit()
    assert result.face_count == 1
    assert len(db.execute(select(Person)).scalars().all()) == 1


def test_merge_and_delete_people_update_index(db):
    add_media(db, "m1")
    add_media(db, "m2")
    replace_media_faces(db, "m1", [face(ALICE_A)], threshold=0.99)
    replace_media_faces(db, "m2", [face(ALICE_B)], threshold=0.99)
    db.commit()
    people = db.execute(select(Person)).scalars().all()
    assert len(people) == 2
    target, source = people
    target.name = "Alice"
    db.commit()

    merged = merge_people(db, target, source)
    db.commit()
    assert merged.name == "Alice"
    assert merged.face_count == 2 and merged.media_count == 2
    assert db.get(Person, source.id) is None
    assert db.execute(select(Person)).scalars().all().__len__() == 1

    delete_person(db, merged)
    db.commit()
    assert db.execute(select(Person)).scalars().all() == []
    assert db.execute(select(FaceDetection)).scalars().all() == []


@pytest.fixture
def people_client(db_engine):
    app = FastAPI()
    app.include_router(people_api.router)

    def override_db():
        with Session(db_engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        yield client, db_engine


def test_people_api_lists_renames_merges_and_deletes(people_client):
    client, engine = people_client
    with Session(engine) as db:
        add_media(db, "m1")
        add_media(db, "m2")
        add_media(db, "m3")
        replace_media_faces(db, "m1", [face(ALICE_A)], threshold=0.9)
        replace_media_faces(db, "m2", [face(ALICE_B)], threshold=0.9)
        replace_media_faces(db, "m3", [face(BOB)], threshold=0.9)
        db.commit()
        people = db.execute(select(Person)).scalars().all()
        assert len(people) == 2
        alice = next(p for p in people if p.cover_media_id in {"m1", "m2"})
        bob = next(p for p in people if p.id != alice.id)
    alice_id, bob_id = alice.id, bob.id

    response = client.get("/people")
    assert response.status_code == 200
    payload = response.json()
    assert payload["named_total"] == 0 and payload["unnamed_total"] == 2
    assert len(payload["people"]) == 2

    renamed = client.patch(f"/people/{alice_id}", json={"name": "  Alice  "})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Alice" and renamed.json()["named"] is True

    # Newly seen single-photo clusters can be hidden while named people remain.
    listed = client.get("/people", params={"min_faces": 2}).json()
    assert [p["id"] for p in listed["people"]] == [alice_id]

    merged = client.post(f"/people/{alice_id}/merge", json={"source_id": bob_id})
    assert merged.status_code == 200
    assert merged.json()["face_count"] == 3 and merged.json()["media_count"] == 3
    assert client.get(f"/people/{bob_id}").status_code == 404

    cleared = client.patch(f"/people/{alice_id}", json={"name": "   "})
    assert cleared.json()["name"] is None and cleared.json()["named"] is False

    deleted = client.delete(f"/people/{alice_id}")
    assert deleted.status_code == 200 and deleted.json()["deleted"] is True
    assert client.get("/people").json()["people"] == []


def make_search(db):
    service = SearchService.__new__(SearchService)
    service.settings = SimpleNamespace(natural_search_enabled=False)
    service.embedder = Mock()
    service.embedder.embed_query.return_value = None
    service.vector_store = Mock()
    service.vector_store.is_available.return_value = False
    return service


def test_search_by_named_person_and_person_name_in_query(db):
    service = make_search(db)
    add_media(db, "alice-beach", "Alice walking on a sunny beach", date_taken=datetime(2024, 1, 2))
    add_media(db, "alice-city", "Alice in a busy city street", date_taken=datetime(2024, 1, 1))
    add_media(db, "bob-beach", "Bob walking on a sunny beach", date_taken=datetime(2024, 1, 3))
    replace_media_faces(db, "alice-beach", [face(ALICE_A)], threshold=0.9)
    replace_media_faces(db, "alice-city", [face(ALICE_B)], threshold=0.9)
    replace_media_faces(db, "bob-beach", [face(BOB)], threshold=0.9)
    db.commit()
    alice_id = db.execute(
        select(FaceDetection.person_id).where(FaceDetection.media_id == "alice-beach")
    ).scalar_one()
    alice = db.get(Person, alice_id)
    alice.name = "Alice"
    bob = db.execute(
        select(Person).where(Person.id != alice_id)
    ).scalar_one()
    bob.name = "Bob"
    db.commit()

    result = service.search(db, SearchRequest(query="Alice", limit=10))
    assert {item.id for item in result.results} == {"alice-beach", "alice-city"}
    assert result.interpreted_filters["people"] == ["Alice"]
    assert "people" in result.explanation or result.total_count == 2

    # The person name is removed before keyword AND matching, so "Alice beach"
    # returns only Alice's beach photo (not Bob's beach photo).
    result = service.search(db, SearchRequest(query="Alice beach", limit=10))
    assert [item.id for item in result.results] == ["alice-beach"]
    assert result.total_count == 1

    result = service.search(db, SearchRequest(query="Alice", sort="newest", limit=10))
    assert [item.id for item in result.results] == ["alice-beach", "alice-city"]
    assert result.total_count == 2

    result = service.search(db, SearchRequest(query="", person_ids=[bob.id], limit=10))
    assert [item.id for item in result.results] == ["bob-beach"]
    assert result.interpreted_filters["people"] == ["Bob"]

    result = service.search(db, SearchRequest(query="", person="alice", limit=10))
    assert {item.id for item in result.results} == {"alice-beach", "alice-city"}

    # A named person's name does not accidentally match media that lacks them.
    result = service.search(db, SearchRequest(query="beach", limit=10))
    assert {item.id for item in result.results} == {"alice-beach", "bob-beach"}


def test_people_search_ignores_partial_name_matches(db):
    service = make_search(db)
    add_media(db, "photo1", "Portrait of a traveler")
    replace_media_faces(db, "photo1", [face(ALICE_A)], threshold=0.9)
    db.commit()
    person = db.execute(select(Person)).scalar_one()
    person.name = "Al"
    db.commit()
    # "Alice" must not match a person named "Al" (word boundary check).
    result = service.search(db, SearchRequest(query="Alice", limit=10))
    assert result.results == []
    result = service.search(db, SearchRequest(query="Al", limit=10))
    assert [item.id for item in result.results] == ["photo1"]


def test_analysis_result_payload_stores_faces(db):
    from app.schemas.analysis import AnalysisResultRequest
    from app.services.analysis_queue import AnalysisQueueService

    service = AnalysisQueueService.__new__(AnalysisQueueService)
    service.settings = SimpleNamespace(face_match_threshold=0.5)
    service.embedder = Mock()
    service.embedder.embed_document.return_value = [0.0, 1.0]
    service._schedule_post_result_maintenance = Mock()
    add_media(db, "m1")
    body = AnalysisResultRequest(
        worker_id="test",
        caption_ai="Two friends on a beach.",
        faces_json=[face(ALICE_A)],
    )
    service.submit_result(db, media_id="m1", body=body)
    assert db.execute(select(FaceDetection)).scalars().all().__len__() == 1
    assert db.get(MediaItem, "m1").faces_processed_at is not None
    invalidate_face_index(db)


def test_review_removes_only_false_face_and_preserves_names_and_other_media(db):
    from app.services.people import reject_media_faces
    add_media(db, "review1")
    add_media(db, "review2")
    replace_media_faces(db, "review1", [face(ALICE_A), face(BOB)])
    replace_media_faces(db, "review2", [face(ALICE_B)])
    db.commit()
    rows = db.execute(select(FaceDetection)).scalars().all()
    alice = db.get(Person, next(row.person_id for row in rows if row.media_id == "review2"))
    alice.name = "User-confirmed name"
    alice_id = alice.id
    rejected = next(row for row in rows if row.person_id != alice_id)
    unrelated = next(row for row in rows if row.media_id == "review2")
    assert reject_media_faces(db, "review1", [rejected.id, unrelated.id]) == 1
    db.commit()
    assert db.get(Person, alice_id).name == "User-confirmed name"
    assert db.get(Person, alice_id).face_count == 2
    assert db.get(FaceDetection, unrelated.id) is not None
    assert db.get(Person, rejected.person_id) is None


def test_face_only_analysis_endpoints_process_pending_media(db_engine):
    from app.api import analysis as analysis_api
    from app.api.deps import settings_dependency

    app = FastAPI()
    app.include_router(analysis_api.router)

    @app.get("/media/{media_id}/stream", name="stream_media")
    def stream_media(media_id: str):
        return {"id": media_id}

    def override_db():
        with Session(db_engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[settings_dependency] = lambda: SimpleNamespace(face_match_threshold=0.5)
    with Session(db_engine) as db:
        add_media(db, "m1")
        add_media(db, "m2")
        add_media(db, "video1", media_type="video")
        add_media(db, "gone", deleted_at=datetime(2024, 2, 1))
        item = db.get(MediaItem, "m2")
        item.faces_processed_at = datetime(2024, 1, 5)
        db.commit()

    with TestClient(app) as client:
        pending = client.get("/analysis/faces/pending", params={"limit": 10})
        assert pending.status_code == 200
        jobs = pending.json()["jobs"]
        assert [job["id"] for job in jobs] == ["m1"]
        assert jobs[0]["filename"] == "m1.jpg"
        assert jobs[0]["stream_url"].endswith("/media/m1/stream")

        empty = client.get("/analysis/faces/pending", params={"after_id": "m1"})
        assert empty.status_code == 200 and empty.json()["jobs"] == []

        missing = client.post("/analysis/faces/missing", json={"faces_json": [face(ALICE_A)]})
        assert missing.status_code == 404
        video = client.post("/analysis/faces/video1", json={"faces_json": [face(ALICE_A)]})
        assert video.status_code == 400

        submitted = client.post("/analysis/faces/m1", json={"faces_json": [face(ALICE_A)]})
        assert submitted.status_code == 200
        payload = submitted.json()
        assert payload["face_count"] == 1 and payload["new_people"] == 1
        assert client.get("/analysis/faces/pending").json()["jobs"] == []
        review_jobs = client.get("/analysis/faces/pending", params={"with_faces": True}).json()["jobs"]
        assert [job["id"] for job in review_jobs] == ["m1"]
        face_id = review_jobs[0]["faces_json"][0]["id"]
        reviewed = client.post("/analysis/faces/m1/review", json={"rejected_face_ids": [face_id]})
        assert reviewed.status_code == 200 and reviewed.json()["removed"] == 1
        assert client.get("/analysis/faces/pending", params={"with_faces": True}).json()["jobs"] == []

        replaced = client.post("/analysis/faces/m1", json={"faces_json": []})
        assert replaced.status_code == 200 and replaced.json()["face_count"] == 0
        with Session(db_engine) as db:
            assert db.execute(select(Person)).scalars().all() == []

    with Session(db_engine) as cleanup:
        invalidate_face_index(cleanup)


def test_named_people_sort_by_distinct_photo_count_before_pagination(people_client):
    client, engine = people_client
    with Session(engine) as db:
        db.add_all([
            Person(id="a"*32, name="Alice", face_count=100, media_count=2),
            Person(id="b"*32, name="Bob", face_count=8, media_count=8),
            Person(id="c"*32, name="Carol", face_count=8, media_count=8),
            Person(id="d"*32, name=None, face_count=50, media_count=50),
        ])
        db.commit()
    def names(**params):
        response = client.get("/people", params={"named_only":True, **params})
        assert response.status_code == 200
        return [p["name"] for p in response.json()["people"]]
    assert names(sort="popularity", limit=2) == ["Bob", "Carol"]
    assert names(sort="popularity", limit=2, offset=2) == ["Alice"]
    assert names(sort="name") == ["Alice", "Bob", "Carol"]
    assert names(sort="popularity", q="Ali") == ["Alice"]
    assert client.get("/people", params={"sort":"invalid"}).status_code == 422


def test_named_merged_person_matches_known_appearance_beyond_average(db):
    # Two appearances confirmed as one person by a manual merge. Averaging
    # hides the first appearance below the ordinary match threshold.
    a = make_embedding((0, 1.0))
    b = make_embedding((0, -0.8), (1, 0.6))
    for mid in ["pose-a", "pose-b", "new-a"]: add_media(db, mid)
    replace_media_faces(db, "pose-a", [face(a)], threshold=.99)
    replace_media_faces(db, "pose-b", [face(b)], threshold=.99)
    db.commit()
    pa = db.get(Person, db.scalar(select(FaceDetection.person_id).where(FaceDetection.media_id=="pose-a")))
    pb = db.get(Person, db.scalar(select(FaceDetection.person_id).where(FaceDetection.media_id=="pose-b")))
    pa.name="Known person";pa.named_at=datetime.utcnow()
    merge_people(db, pa, pb);db.commit()
    assert sum(x*y for x,y in zip(pa.centroid,a)) < .5
    result=replace_media_faces(db,"new-a",[face(a)],threshold=.5);db.commit()
    assert result.new_people==0
    assert db.scalar(select(FaceDetection.person_id).where(FaceDetection.media_id=="new-a"))==pa.id
    assert db.get(Person,pa.id).media_count==3


def test_named_gallery_abstains_when_different_people_are_ambiguous():
    from app.services.people import _NamedFaceGallery
    a=make_embedding((0,1.0))
    b=make_embedding((0,1.0),(1,.1))
    gallery=_NamedFaceGallery({"person-a":[a,a],"person-b":[b]})
    person_id, best, runner_up=gallery.best(a)
    assert person_id=="person-a"
    assert best-runner_up < .05


def test_naming_immediately_enables_exemplars_in_warm_index(people_client):
    client,engine=people_client
    with Session(engine) as db:
        a=make_embedding((0,1.0)); b=make_embedding((0,-.8),(1,.6))
        for mid in ["warm-a","warm-b","warm-new"]:add_media(db,mid)
        replace_media_faces(db,"warm-a",[face(a)],threshold=.99)
        replace_media_faces(db,"warm-b",[face(b)],threshold=.99);db.commit()
        pa=db.get(Person,db.scalar(select(FaceDetection.person_id).where(FaceDetection.media_id=="warm-a")))
        pb=db.get(Person,db.scalar(select(FaceDetection.person_id).where(FaceDetection.media_id=="warm-b")))
        merge_people(db,pa,pb);db.commit();pid=pa.id
        # Warm the index before assigning a name, like an active worker.
        from app.services.people import _ensure_index,_engine_key
        _ensure_index(db,_engine_key(db))
    assert client.patch(f"/people/{pid}",json={"name":"Known person"}).status_code==200
    with Session(engine) as db:
        result=replace_media_faces(db,"warm-new",[face(a)],threshold=.5);db.commit()
        assert result.new_people==0
        assert db.scalar(select(FaceDetection.person_id).where(FaceDetection.media_id=="warm-new"))==pid


def test_ambiguous_named_examples_do_not_assign_a_name(db):
    a=make_embedding((0,1.0)); b=make_embedding((0,1.0),(2,.1))
    alternate_a=make_embedding((0,-.8),(1,.6))
    alternate_b=make_embedding((0,-.8),(3,.6))
    for index,(label,first,second) in enumerate([
        ("Person A",a,alternate_a),("Person B",b,alternate_b)
    ]):
        mids=[f"ambiguous-{index}-a",f"ambiguous-{index}-b"]
        for mid in mids:add_media(db,mid)
        centroid=[(x+y)/2 for x,y in zip(first,second)]
        person=Person(name=label,centroid=centroid,face_count=2,media_count=2)
        db.add(person);db.flush()
        for mid,embedding in zip(mids,[first,second]):
            db.add(FaceDetection(media_id=mid,person_id=person.id,bbox=[.1,.1,.2,.25],det_score=.9,embedding=embedding))
        db.commit()
    add_media(db,"ambiguous-new")
    invalidate_face_index(db)
    result=replace_media_faces(db,"ambiguous-new",[face(a)],threshold=.5);db.commit()
    assert result.new_people==1
    matched=db.scalar(select(FaceDetection.person_id).where(FaceDetection.media_id=="ambiguous-new"))
    assert db.get(Person,matched).name is None
