from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.session import Base
from app.models import MediaItem
from app.schemas.analysis import AnalysisClaimRequest
from app.services.analysis_queue import AnalysisQueueService
from app.services.ingestion import IngestionService


@pytest.fixture
def queue():
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    service = AnalysisQueueService.__new__(AnalysisQueueService)
    service.settings = SimpleNamespace(analysis_claim_stale_minutes=30)
    request = Mock()
    request.url_for.side_effect = lambda name, media_id: f'http://localhost/api/media/{media_id}/stream'
    with Session(engine) as db:
        yield service, db, request
    engine.dispose()


def add(db, filename, status='pending', attempts=0, age=0, model=None):
    item = MediaItem(filename=filename, source_path=f'/photos/{filename}',
                     checksum=filename, media_type='image', analysis_status=status,
                     analysis_attempts=attempts, analysis_model=model,
                     indexed_at=datetime.utcnow() - timedelta(days=age))
    db.add(item)
    db.commit()
    return item.id


def test_sidecar_and_exhausted_failure_do_not_starve_real_images(queue):
    service, db, request = queue
    add(db, '._sidecar.jpg', age=10)
    add(db, 'corrupt.jpg', status='failed', attempts=54011, age=9)
    real = add(db, 'real.jpg')
    jobs = service.list_jobs(db, request, status='pending', limit=1)
    assert [job.id for job in jobs.jobs] == [real]


def test_transient_failure_can_retry_but_stops_at_limit(queue):
    service, db, request = queue
    retry = add(db, 'retry.jpg', status='failed', attempts=2)
    assert [j.id for j in service.list_jobs(db, request, status='pending', limit=10).jobs] == [retry]
    claimed = service.claim_job(db, request, media_id=retry, body=AnalysisClaimRequest(worker_id='test'))
    assert claimed.analysis_attempts == 3
    item = db.get(MediaItem, retry)
    item.analysis_status = 'failed'
    db.commit()
    assert not service.list_jobs(db, request, status='pending', limit=10).jobs
    with pytest.raises(HTTPException) as caught:
        service.claim_job(db, request, media_id=retry, body=AnalysisClaimRequest(worker_id='test'))
    assert caught.value.status_code == 409


def test_sidecar_cannot_be_claimed_directly(queue):
    service, db, request = queue
    sidecar = add(db, '._photo.jpg')
    with pytest.raises(HTTPException) as caught:
        service.claim_job(db, request, media_id=sidecar, body=AnalysisClaimRequest(worker_id='test'))
    assert caught.value.status_code == 409


def test_version_refresh_excludes_sidecars_without_hiding_dot_prefixed_photos(queue):
    service, db, request = queue
    add(db, '._old.jpg', status='completed', model='old')
    real = add(db, '.portrait.jpg', status='completed', model='old')
    jobs = service.list_jobs(db, request, status='pending', limit=10, analysis_model='new')
    assert [job.id for job in jobs.jobs] == [real]


def test_ingestion_skips_sidecar_before_opening_or_hashing():
    service = IngestionService.__new__(IngestionService)
    assert service._upsert_file(None, Path('/not-mounted/._photo.jpg')) == 'skipped'


@pytest.mark.parametrize('existing', [False, True])
def test_visual_candidates_are_searchable_without_becoming_confirmed_locations(queue, existing):
    from app.schemas.analysis import AnalysisResultRequest
    from app.services.analysis_queue import build_embedding_source
    service, db, request = queue
    service.embedder = Mock()
    service.embedder.embed_document.return_value = [0.0, 1.0]
    service._schedule_post_result_maintenance = Mock()
    media_id = add(db, 'building.jpg')
    item = db.get(MediaItem, media_id)
    if existing:
        item.place = 'Reviewed place'
        item.landmark = 'Reviewed landmark'
        item.latitude, item.longitude = -13.16, -72.54
        db.commit()
    before = (item.place, item.landmark, item.latitude, item.longitude)
    body = AnalysisResultRequest(worker_id='test', caption_ai='Stone terraces surround buildings.',
        tags_json=['stone terraces', 'machu picchu'], objects_json=['ruins'], landmarks_json=[],
        scene_json={'visual_identification': {'schema': 'photohunting.visual-identification.v1',
            'status': 'unverified', 'gps_update_allowed': False,
            'candidates': [{'name': 'Machu Picchu', 'confidence': 'high', 'status': 'unverified',
                            'evidence': ['Distinctive peak behind ruins', 'Stepped stone terraces']}]}})
    service.submit_result(db, media_id=media_id, body=body)
    db.refresh(item)
    assert (item.place, item.landmark, item.latitude, item.longitude) == before
    assert 'machu picchu' in build_embedding_source(item)
    assert item.scene_json['visual_identification']['candidates'][0]['status'] == 'unverified'
    assert item.metadata_json['ai_analysis']['scene_json'] == item.scene_json
