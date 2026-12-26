from datetime import datetime
from unittest.mock import Mock
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import media
from app.db.session import Base, get_db
from app.models import FaceDetection, MediaItem, Person
from app.schemas.search import SearchRequest
from app.services.search import SearchService
from app.services.people import FACE_EMBEDDING_DIM


@pytest.fixture
def client_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for key in ["one", "two"]:
            db.add(MediaItem(id=key, checksum=key, source_path=f"/photos/{key}.jpg",
                             filename=f"{key}.jpg", media_type="image", caption="Beach",
                             faces_processed_at=datetime(2026, 12, 25)))
        db.add_all([
            Person(id="jance", name="Jance", face_count=3, media_count=2),
            Person(id="felix", name="Felix", face_count=1, media_count=1),
            Person(id="unnamed", face_count=1, media_count=1),
        ])
        db.flush()
        for key, photo, person in [
            ("j1", "one", "jance"), ("j2", "one", "jance"), ("j3", "two", "jance"),
            ("f1", "one", "felix"), ("u1", "one", "unnamed"),
        ]:
            db.add(FaceDetection(id=key, media_id=photo, person_id=person,
                                 bbox=[0.1, 0.1, 0.2, 0.2], det_score=0.9,
                                 embedding=[1.0] + [0.0] * (FACE_EMBEDDING_DIM - 1)))
        db.commit()
    app = FastAPI()
    app.include_router(media.router)

    def session():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = session
    with TestClient(app) as client:
        yield client, engine
    engine.dispose()


def test_detail_lists_real_tags_without_embeddings(client_db):
    client, _ = client_db
    response = client.get("/media/one")
    assert response.status_code == 200
    assert response.json()["faces_processed_at"] == "2026-12-25T00:00:00"
    assert response.json()["tagged_people"] == [
        {"id": "felix", "name": "Felix", "face_count": 1, "faces": [{"id": "f1", "bbox": [0.1, 0.1, 0.2, 0.2]}]},
        {"id": "jance", "name": "Jance", "face_count": 2, "faces": [{"id": key, "bbox": [0.1, 0.1, 0.2, 0.2]} for key in ["j1", "j2"]]},
        {"id": "unnamed", "name": None, "face_count": 1, "faces": [{"id": "u1", "bbox": [0.1, 0.1, 0.2, 0.2]}]},
    ]
    assert client.get("/media/missing").status_code == 404


def test_detail_distinguishes_pending_faces_from_processed_without_tags(client_db):
    client, engine = client_db
    with Session(engine) as db:
        db.add(MediaItem(id="pending", checksum="pending", filename="pending.jpg",
                         source_path="/photos/pending.jpg", media_type="image"))
        db.add(MediaItem(id="no-faces", checksum="no-faces", filename="no-faces.jpg",
                         source_path="/photos/no-faces.jpg", media_type="image",
                         faces_processed_at=datetime(2026, 12, 25)))
        db.commit()
    pending = client.get("/media/pending").json()
    completed = client.get("/media/no-faces").json()
    assert pending["tagged_people"] == completed["tagged_people"] == []
    assert pending["faces_processed_at"] is None
    assert completed["faces_processed_at"] == "2026-12-25T00:00:00"


def test_removal_is_photo_scoped_and_updates_search_and_counts(client_db):
    client, engine = client_db
    response = client.delete("/media/one/people/jance")
    assert response.status_code == 200
    assert {p["id"] for p in response.json()} == {"felix", "unnamed"}
    assert client.get("/media/two").json()["tagged_people"] == [
        {"id": "jance", "name": "Jance", "face_count": 1, "faces": [{"id": "j3", "bbox": [0.1, 0.1, 0.2, 0.2]}]},
    ]
    with Session(engine) as db:
        person = db.get(Person, "jance")
        assert person.name == "Jance"
        assert person.face_count == 1 and person.media_count == 1
        assert person.cover_media_id == "two"
        assert len(person.centroid) == FACE_EMBEDDING_DIM
        assert db.get(FaceDetection, "f1") is not None
        assert db.get(MediaItem, "one").deleted_at is None
        assert db.get(MediaItem, "one").caption == "Beach"
        assert db.get(MediaItem, "one").faces_processed_at == datetime(2026, 12, 25)
        service = SearchService.__new__(SearchService)
        service.settings = SimpleNamespace(natural_search_enabled=False)
        service.embedder = Mock()
        service.vector_store = Mock()
        result = service.search(db, SearchRequest(query="", person_ids=["jance"]))
        assert [item.id for item in result.results] == ["two"]
    assert client.delete("/media/one/people/jance").json() == response.json()


@pytest.mark.parametrize("person_id", ["felix", "unnamed"])
def test_final_tag_preserves_identity_and_name(client_db, person_id):
    client, engine = client_db
    assert client.delete(f"/media/one/people/{person_id}").status_code == 200
    with Session(engine) as db:
        person = db.get(Person, person_id)
        assert person is not None
        assert person.name == ("Felix" if person_id == "felix" else None)
        assert person.face_count == person.media_count == 0
        assert person.cover_media_id is None and person.cover_bbox == []
        assert person.centroid == []


def test_invalid_media_cannot_remove_tags(client_db):
    client, engine = client_db
    assert client.delete("/media/missing/people/jance").status_code == 404
    with Session(engine) as db:
        db.get(MediaItem, "one").deleted_at = datetime(2026, 12, 25)
        db.commit()
    assert client.delete("/media/one/people/jance").status_code == 404
    with Session(engine) as db:
        assert len(db.execute(select(FaceDetection)).scalars().all()) == 5


def test_overlay_removes_one_face_not_other_faces_for_same_person(client_db):
    client, engine = client_db
    response = client.delete("/media/one/faces/j1")
    assert response.status_code == 200
    jance = next(p for p in response.json() if p["id"] == "jance")
    assert jance["face_count"] == 1
    assert [face["id"] for face in jance["faces"]] == ["j2"]
    with Session(engine) as db:
        assert db.get(FaceDetection, "j1") is None
        assert db.get(FaceDetection, "j2") is not None
        assert db.get(FaceDetection, "j3") is not None
        assert db.get(Person, "jance").face_count == 2
        assert db.get(Person, "jance").media_count == 2
    assert client.delete("/media/one/faces/j1").json() == response.json()


def test_overlay_face_id_from_another_photo_is_not_removed(client_db):
    client, engine = client_db
    assert client.delete("/media/one/faces/j3").status_code == 200
    assert client.delete("/media/missing/faces/j1").status_code == 404
    with Session(engine) as db:
        assert len(db.execute(select(FaceDetection)).scalars().all()) == 5


def test_overlay_final_tag_preserves_person(client_db):
    client, engine = client_db
    assert client.delete("/media/one/faces/f1").status_code == 200
    with Session(engine) as db:
        assert db.get(Person, "felix").name == "Felix"
        assert db.get(Person, "felix").face_count == 0
