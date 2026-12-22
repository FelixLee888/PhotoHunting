import os
import time
from datetime import datetime
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.session import Base
from app.models import MediaItem
from app.schemas.map import MapResponse, MapStats
from app.services.map_service import MapService


@pytest.fixture
def mapped(tmp_path):
    engine=create_engine('sqlite:///:memory:');Base.metadata.create_all(engine)
    settings=Settings(database_url=f'sqlite:///{tmp_path}/library.db')
    with patch('app.services.map_service.get_settings',return_value=settings):
        service=MapService()
    with Session(engine) as db:
        for key,status in [('pending','pending'),('done','completed'),('failed','failed')]:
            db.add(MediaItem(id=key,filename=key+'.jpg',checksum=key,source_path='/photos/'+key+'.jpg',
                media_type='image',analysis_status=status,latitude=-37.79559,longitude=175.73869,
                country='New Zealand',city='Matamata',date_taken=datetime(2010,12,30)))
        db.commit()
        yield service,db
    engine.dispose()


def points(service,db,**overrides):
    args=dict(bbox=None,zoom=2,visual_mode='fills',media_type=None,analysis_status=None,
        trip_name=None,country=None,region=None,city=None,tag=None,date_from=None,date_to=None)
    args.update(overrides)
    return service.get_points(db,**args)


def test_default_globe_shows_pending_geotagged_trip_photos(mapped):
    service,db=mapped
    result=points(service,db)
    city=next(x for x in result.overlays if x.label=='Matamata')
    assert city.count==3 and city.latitude==pytest.approx(-37.79559)
    assert {p.media_id for p in city.photos}=={'pending','done','failed'}


def test_marker_mode_includes_pending_gps_but_respects_explicit_status(mapped):
    service,db=mapped
    result=points(service,db,zoom=12,visual_mode='markers')
    assert {p.media_id for p in result.points}=={'pending','done','failed'}
    filtered=points(service,db,zoom=12,visual_mode='markers',analysis_status='completed')
    assert [p.media_id for p in filtered.points]==['done']


def test_completed_filter_does_not_reuse_all_status_snapshot(mapped):
    service,db=mapped
    points(service,db)
    service.invalidate_cache()
    result=points(service,db,analysis_status='completed')
    assert next(x for x in result.overlays if x.label=='Matamata').count==1


def test_expired_persisted_snapshot_is_rebuilt(mapped):
    service,db=mapped
    service._store_persisted_fill_cache(MapResponse(points=[],stats=MapStats()))
    past=time.time()-service._fill_cache_ttl_seconds-1
    os.utime(service._persisted_fill_cache_path,(past,past))
    assert service._load_persisted_fill_cache() is None
    result=points(service,db)
    assert any(x.label=='Matamata' for x in result.overlays)
