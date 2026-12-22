from datetime import datetime, timedelta, date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError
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
    service.settings = SimpleNamespace()
    service.embedder = Mock()
    service.vector_store = Mock()
    with Session(engine) as db:
        yield service, db
    engine.dispose()


def add(db, key, taken, **kwargs):
    db.add(MediaItem(id=key, filename=key+'.jpg', source_path='/photos/'+key+'.jpg',
        checksum=key, media_type='image', caption='Bolivia trip', date_taken=taken, **kwargs))


def test_newest_sorts_all_matches_before_paging_and_keeps_unknown_dates_last(search):
    service, db = search
    # The old row has much stronger text relevance, but date must win.
    add(db, 'old', datetime(2005,1,1), caption_ai='Bolivia Bolivia', country='Bolivia')
    add(db, 'unknown', None, indexed_at=datetime(2030,1,1))
    add(db, 'latest', datetime(2026,12,20))
    add(db, 'middle', datetime(2024,12,25))
    db.commit()
    first = service.search(db, SearchRequest(query='bolivia', sort='newest', limit=2))
    second = service.search(db, SearchRequest(query='bolivia', sort='newest', offset=2, limit=2))
    assert first.total_count == second.total_count == 4
    assert [v.id for v in first.results + second.results] == ['latest','middle','old','unknown']
    service.embedder.embed_query.assert_not_called()
    service.vector_store.search_media.assert_not_called()


def test_oldest_and_ties_are_stable_across_pages(search):
    service, db = search
    for key in ['z','b','a']:
        add(db,key,datetime(2024,12,11))
    add(db,'latest',datetime(2024,12,25));add(db,'unknown',None)
    db.commit()
    result=[]
    for offset in range(0,5,2):
        result.extend(service.search(db,SearchRequest(query='bolivia',sort='oldest',offset=offset,limit=2)).results)
    assert [v.id for v in result] == ['a','b','z','latest','unknown']


def test_chronological_pages_continue_beyond_relevance_candidate_limit(search):
    service, db = search
    for n in range(750):add(db,f'{n:04}',datetime(2020,1,1)+timedelta(days=n))
    db.commit()
    last = service.search(db,SearchRequest(query='bolivia',sort='newest',offset=720,limit=40))
    assert last.total_count == 750 and len(last.results) == 30
    assert last.results[0].id == '0029' and last.results[-1].id == '0000'


def test_date_filters_and_exact_radius_filter_precede_pagination(search):
    service, db = search
    add(db,'far',datetime(2024,12,31),latitude=45,longitude=20)
    add(db,'near-new',datetime(2024,12,25),latitude=-16.5,longitude=-68.15)
    add(db,'near-old',datetime(2024,12,11),latitude=-16.51,longitude=-68.15)
    add(db,'outside-dates',datetime(2005,1,1),latitude=-16.5,longitude=-68.15)
    db.commit()
    request=SearchRequest(query='bolivia',sort='newest',date_from=date(2024,1,1),
        near_latitude=-16.5,near_longitude=-68.15,near_radius_km=10,offset=1,limit=1)
    result=service.search(db,request)
    assert result.total_count == 2 and [v.id for v in result.results] == ['near-old']


def test_sort_validation_and_default_keep_existing_relevance_contract():
    assert SearchRequest().sort == 'relevance'
    with pytest.raises(ValidationError):SearchRequest(sort='invalid')
