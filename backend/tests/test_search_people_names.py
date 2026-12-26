from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.session import Base
from app.models import FaceDetection, MediaItem, Person
from app.schemas.search import SearchRequest
from app.services.search import SearchService


@pytest.fixture
def search():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    service = SearchService.__new__(SearchService)
    service.settings = SimpleNamespace(natural_search_enabled=False)
    service.embedder = Mock()
    service.embedder.embed_query.return_value = None
    service.vector_store = Mock()
    service.vector_store.is_available.return_value = False
    with Session(engine) as db:
        for key, name in [("felix", "Felix"), ("felix2", "Felix"), ("mom", "Felix Mom")]:
            db.add(Person(id=key, name=name))
            db.add(MediaItem(
                id=key, filename=f"{key}.jpg", source_path=f"/photos/{key}.jpg",
                checksum=key, media_type="image", caption="A sunny beach",
            ))
        db.flush()
        for key in ["felix", "felix2", "mom"]:
            db.add(FaceDetection(
                id=key, media_id=key, person_id=key,
                bbox=[0.1, 0.1, 0.2, 0.2], embedding=[1.0], det_score=0.9,
            ))
        db.commit()
        yield service, db
    engine.dispose()


@pytest.mark.parametrize("natural", [False, True])
@pytest.mark.parametrize("query", [
    "All photos of Felix's Mom",
    "All photos of Felix’s Mom",
    "All photos of Felix Mom",
    "felix's mom",
    "Felix   Mom",
])
def test_possessive_full_name_does_not_include_shorter_person(search, query, natural):
    service, db = search
    service.settings = SimpleNamespace(natural_search_enabled=natural, search_intent_endpoint="")
    result = service.search(db, SearchRequest(query=query))
    assert [item.id for item in result.results] == ["mom"]
    assert result.total_count == 1
    assert result.interpreted_filters["people"] == ["Felix Mom"]


def test_person_with_additional_keywords(search):
    service, db = search
    result = service.search(db, SearchRequest(query="All photos of Felix's Mom at the beach"))
    assert [item.id for item in result.results] == ["mom"]
    result = service.search(db, SearchRequest(query="Felix's Mom snow"))
    assert result.total_count == 0


def test_separate_short_name_and_duplicate_clusters_are_preserved(search):
    service, db = search
    assert {key for key, _ in service._detect_named_people(db, "Felix Mom and Felix")} == {
        "mom", "felix", "felix2",
    }
    result = service.search(db, SearchRequest(query="Felix"))
    assert {item.id for item in result.results} == {"felix", "felix2"}
    assert service._detect_named_people(db, "Felixian Mommy") == []


def test_saved_possessive_name_matches_both_spellings(search):
    service, db = search
    db.get(Person, "mom").name = "Felix’s Mom"
    db.commit()
    for query in ["Felix Mom", "Felix's Mom", "Felix’s Mom"]:
        result = service.search(db, SearchRequest(query=query))
        assert [item.id for item in result.results] == ["mom"]


@pytest.mark.parametrize("sort", ["relevance", "newest"])
@pytest.mark.parametrize("scene", ["sea", "ocean"])
def test_named_person_in_sea_requires_person_and_scene_not_city(search, sort, scene):
    service, db = search
    service.settings = SimpleNamespace(natural_search_enabled=True, search_intent_endpoint="")
    db.get(Person, "mom").name = "Jance"
    db.get(Person, "felix").name = "Ocean"
    db.get(MediaItem, "mom").caption = "A woman swimming in the ocean"
    db.get(MediaItem, "mom").city = "Havana"
    db.get(MediaItem, "felix").caption = "A man swimming in the sea"
    db.commit()
    query = f"photo of Jance in the {scene}"
    result = service.search(db, SearchRequest(query=query, sort=sort))
    assert [item.id for item in result.results] == ["mom"]
    assert result.total_count == 1
    assert result.interpreted_filters["people"] == ["Jance"]
    assert result.interpreted_filters["city"] is None
    assert result.search_context.location is None
    db.get(MediaItem, "mom").caption = "A woman at home"
    db.commit()
    assert service.search(db, SearchRequest(query=query, sort=sort)).total_count == 0
    assert service._detect_named_people(db, "photos of Ocean") == [("felix", "Ocean")]
