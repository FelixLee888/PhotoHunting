from datetime import datetime
from io import BytesIO
from pathlib import Path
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
from app.api.deps import settings_dependency
from app.core.config import Settings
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


def prepare_deletion(setup):
    client, engine, ids, original = setup
    client.app.dependency_overrides[settings_dependency] = lambda: Settings(
        media_roots=[str(original.parent)], source_path_mappings={},
    )
    with Session(engine) as db:
        for media_id in ids:
            item = db.get(MediaItem, media_id)
            Path(item.source_path).write_bytes(b"original")
            item.file_size = 8
            item.analysis_status = "completed"
            set_user_trash(item, True)
        db.commit()
    return client, engine, ids, original


def test_permanent_delete_requires_confirmation_and_bin_membership(setup):
    client, engine, ids, original = prepare_deletion(setup)
    for confirmation in (None, "delete"):
        assert client.post('/media/operations/permanent-delete', json={
            "ids": ids, "confirmation": confirmation,
        }).status_code == 422
    client.post('/media/operations/batch', json={"ids": [ids[0]], "action": "restore"})
    response = client.post('/media/operations/permanent-delete', json={"ids": ids, "confirmation": "DELETE"})
    assert response.status_code == 409
    assert all(Path(str(original) + media_id).exists() for media_id in ids)


def test_permanent_delete_removes_selected_original_only_and_cannot_restore(setup):
    client, engine, ids, original = prepare_deletion(setup)
    companion = Path(str(original) + ids[0] + ".json")
    companion.write_text("sidecar")
    response = client.post('/media/operations/permanent-delete', json={"ids": [ids[0]], "confirmation": "DELETE"})
    assert response.status_code == 200, response.text
    assert response.json()["ids"] == [ids[0]] and not response.json()["failures"]
    assert not Path(str(original) + ids[0]).exists()
    assert Path(str(original) + ids[1]).read_bytes() == b"original"
    assert companion.exists() and original.exists()
    assert [item["id"] for item in client.get('/media/operations/trash').json()] == [ids[1]]
    assert client.post('/media/operations/batch', json={"ids": [ids[0]], "action": "restore"}).status_code == 409
    with Session(engine) as db:
        item = db.get(MediaItem, ids[0])
        assert item.deleted_at and not user_trashed(item)
        assert item.metadata_json["photohunting_user"]["permanently_deleted_at"]
        assert item.analysis_status == "skipped"


@pytest.mark.parametrize("kind", ["outside", "symlink", "directory", "changed", "parent_symlink", "claimed", "unconfigured"])
def test_unsafe_permanent_delete_preserves_original(setup, tmp_path, kind):
    client, engine, ids, original = prepare_deletion(setup)
    source = Path(str(original) + ids[0])
    target = tmp_path / "untouched.jpg"
    target.write_bytes(b"original")
    with Session(engine) as db:
        item = db.get(MediaItem, ids[0])
        if kind == "outside":
            client.app.dependency_overrides[settings_dependency] = lambda: Settings(media_roots=[str(tmp_path / "other")])
        elif kind == "unconfigured":
            client.app.dependency_overrides[settings_dependency] = lambda: Settings(media_roots=[])
        elif kind == "claimed":
            item.analysis_status = "claimed"
        elif kind == "symlink":
            source.unlink()
            source.symlink_to(target)
        elif kind == "directory":
            source.unlink()
            source.mkdir()
        elif kind == "parent_symlink":
            link = tmp_path / "linked"
            link.symlink_to(tmp_path, target_is_directory=True)
            item.source_path = str(link / target.name)
        elif kind == "changed":
            source.write_bytes(b"new different original content")
        db.commit()
    response = client.post('/media/operations/permanent-delete', json={"ids": [ids[0]], "confirmation": "DELETE"})
    assert response.status_code == 409 if kind == "claimed" else response.status_code == 200
    if response.status_code == 200:
        assert response.json()["ids"] == [] and len(response.json()["failures"]) == 1
    assert source.exists() and target.read_bytes() == b"original"
    assert any(row["id"] == ids[0] for row in client.get('/media/operations/trash').json())


def test_permanent_delete_partial_failure_and_retry_missing_leaf(setup):
    client, engine, ids, original = prepare_deletion(setup)
    from app.services.photo_actions import unlink_original
    def unlink(item, settings):
        if item.id == ids[1]:
            raise PermissionError("Read-only drive")
        return unlink_original(item, settings)
    with patch("app.services.photo_actions.unlink_original", side_effect=unlink):
        response = client.post('/media/operations/permanent-delete', json={"ids": ids, "confirmation": "DELETE"})
    assert response.json()["ids"] == [ids[0]]
    assert response.json()["failures"][0]["id"] == ids[1]
    Path(str(original) + ids[1]).unlink()
    # Recover if a previous unlink succeeded but the DB commit did not.
    response = client.post('/media/operations/permanent-delete', json={"ids": [ids[1]], "confirmation": "DELETE"})
    assert response.json()["ids"] == [ids[1]]
    assert client.get('/media/operations/trash').json() == []


def test_permanent_delete_resolves_nas_mapping(setup):
    client, engine, ids, original = prepare_deletion(setup)
    with Session(engine) as db:
        item = db.get(MediaItem, ids[0])
        item.source_path = "/share/Photo/" + Path(item.source_path).name
        db.commit()
    client.app.dependency_overrides[settings_dependency] = lambda: Settings(
        media_roots=["/share/Photo"],
        source_path_mappings={"/share/Photo": str(original.parent)},
    )
    response = client.post('/media/operations/permanent-delete', json={"ids": [ids[0]], "confirmation": "DELETE"})
    assert response.json()["ids"] == [ids[0]], response.text
    assert not Path(str(original) + ids[0]).exists()
