from datetime import datetime
from io import BytesIO
import zipfile
from unittest.mock import patch, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import media
from app.db.session import Base, get_db
from app.models import MediaItem
from app.services.summary_store import ensure_materialized_summary_schema
from app.services.photo_actions import collection_metadata, set_user_trash, user_trashed

@pytest.fixture
def setup(tmp_path):
    engine = create_engine('sqlite://', connect_args={'check_same_thread':False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    collection_metadata.create_all(engine)
    with engine.begin() as connection: ensure_materialized_summary_schema(connection)
    original = tmp_path/'test.jpg'; original.write_bytes(b'original bytes unchanged')
    ids = ['a'*32, 'b'*32]
    with Session(engine) as db:
        for media_id in ids:
            db.add(MediaItem(id=media_id, checksum='checksum', source_path=str(original)+media_id, filename='test.jpg',media_type='image',date_taken=datetime(2020,1,1),trip_name='Trip',caption='Photo',tags=[],metadata_json={},analysis_status='claimed',analysis_worker_id='florence',analysis_claimed_at=datetime(2026,1,1)))
        db.commit()
    app=FastAPI();app.include_router(media.router)
    def session():
        with Session(engine) as db: yield db
    app.dependency_overrides[get_db]=session
    media.invalidate_media_summary_caches()
    with patch("app.api.deps.get_map_service", return_value=MagicMock()), TestClient(app) as client: yield client,engine,ids,original
    engine.dispose()


def test_trash_restore_keeps_original_and_worker_ownership(setup):
    client,engine,ids,original=setup
    before=original.read_bytes()
    response=client.post('/media/operations/batch',json={'ids':ids,'action':'trash'})
    assert response.status_code==200,response.text
    assert {row['id'] for row in client.get('/media/operations/trash').json()}==set(ids)
    with Session(engine) as db:
        item=db.get(MediaItem,ids[0])
        assert user_trashed(item) and item.deleted_at
        assert (item.analysis_status,item.analysis_worker_id,item.checksum)==('claimed','florence','checksum')
    assert client.post('/media/operations/batch',json={'ids':ids,'action':'restore'}).status_code==200
    assert client.get('/media/operations/trash').json()==[]
    with Session(engine) as db:
        assert db.get(MediaItem,ids[0]).deleted_at is None
    assert original.read_bytes()==before


def test_invalid_selection_is_atomic_and_restore_is_idempotent(setup):
    client,engine,ids,_=setup
    assert client.post('/media/operations/batch',json={'ids':[ids[0],'c'*32],'action':'trash'}).status_code==404
    with Session(engine) as db: assert db.get(MediaItem,ids[0]).deleted_at is None
    for _ in range(2): assert client.post('/media/operations/batch',json={'ids':ids,'action':'restore'}).status_code==200
    assert client.post('/media/operations/batch',json={'ids':ids,'action':'permanent_delete'}).status_code==422
    assert client.post('/media/operations/batch',json={'ids':ids*101,'action':'trash'}).status_code==422


def test_named_albums_keep_original_trip_and_deduplicate_members(setup):
    client,engine,ids,_=setup
    for _ in range(2):
        response=client.post('/media/operations/albums',json={'ids':ids,'name':' Family favourites '})
        assert response.status_code==200,response.text
    albums=client.get('/media/operations/albums').json()
    assert len(albums)==1 and albums[0]['count']==2 and albums[0]['name']=='Family favourites'
    assert len(client.get(f"/media/operations/albums/{albums[0]['id']}").json())==2
    with Session(engine) as db: assert all(item.trip_name=='Trip' for item in db.scalars(select(MediaItem)))
    client.post('/media/operations/batch',json={'ids':ids,'action':'trash'})
    assert client.get('/media/operations/albums').json()[0]['count']==0
    assert client.get(f"/media/operations/albums/{albums[0]['id']}").json()==[]


def test_zip_stream_preserves_duplicates_without_temp_archives(setup):
    client,_,ids,original=setup
    with patch.object(media,'resolve_source_path',return_value=original):
        response=client.get('/media/operations/download',params={'ids':','.join(ids)})
        assert response.status_code==200,response.text
        with zipfile.ZipFile(BytesIO(response.content)) as archive:
            assert set(archive.namelist())=={'test.jpg','test (2).jpg'}
            assert all(archive.read(name)==original.read_bytes() for name in archive.namelist())
    assert client.get('/media/operations/download',params={'ids':'bad'}).status_code==422


def test_restore_does_not_resurrect_existing_missing_source_tombstone():
    item=MediaItem(metadata_json={},deleted_at=datetime(2020,1,1))
    set_user_trash(item,True);set_user_trash(item,True)
    set_user_trash(item,False)
    assert item.deleted_at==datetime(2020,1,1)
    assert not user_trashed(item)
