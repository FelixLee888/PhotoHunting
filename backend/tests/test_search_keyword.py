from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.session import Base
from app.models import MediaItem
from app.schemas.search import SearchRequest
from app.services.search import SearchService


@pytest.fixture
def search():
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    service = SearchService.__new__(SearchService)
    service.settings = SimpleNamespace(natural_search_enabled=False)
    service.embedder = Mock()
    service.embedder.embed_query.return_value = None
    service.vector_store = Mock()
    service.vector_store.is_available.return_value = False
    with Session(engine) as db:
        yield service, db
    engine.dispose()


def add(db, key, caption, country='United States', year=2024):
    db.add(MediaItem(id=key, filename=key+'.jpg', source_path='/photos/'+key+'.jpg',
        checksum=key, media_type='image', caption=caption, country=country,
        date_taken=datetime(year, 1, 1)))


def test_multi_word_keyword_query_requires_every_term(search):
    service, db = search
    add(db, 'nz', 'A bottle from New Zealand', 'New Zealand')
    add(db, 'ny', 'Police marching in New York', 'United States')
    add(db, 'nz-split', 'A new bottle from somewhere named Zealand', 'Denmark')
    db.commit()

    result = service.search(db, SearchRequest(query='new zealand', limit=10))

    assert [item.id for item in result.results] == ['nz', 'nz-split']
    assert result.total_count == 2


def test_multi_word_keyword_query_chronological_uses_same_terms(search):
    service, db = search
    add(db, 'nz-old', 'New Zealand lake', 'New Zealand', year=2020)
    add(db, 'nz-new', 'New Zealand mountain', 'New Zealand', year=2024)
    add(db, 'ny', 'New York street', 'United States', year=2025)
    db.commit()

    result = service.search(db, SearchRequest(query='new zealand', sort='newest', limit=10))

    assert [item.id for item in result.results] == ['nz-new', 'nz-old']
    assert result.total_count == 2


def test_plural_expansion_is_any_variant_within_a_required_term(search):
    service, db = search
    add(db, 'singular', 'A cat on a chair')
    add(db, 'plural', 'Two cats on a chair')
    add(db, 'dog', 'A dog on a chair')
    db.commit()

    result = service.search(db, SearchRequest(query='cats', limit=10))

    assert {item.id for item in result.results} == {'singular', 'plural'}
    assert result.total_count == 2
