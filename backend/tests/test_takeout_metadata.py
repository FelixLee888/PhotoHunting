import json
from datetime import datetime
from pathlib import Path
from app.services.takeout_metadata import apply_takeout_companion


def test_verified_sidecar_overrides_import_date(tmp_path):
    path=tmp_path/'photo.jpg'
    Path(str(path)+'.takeout.json').write_text(json.dumps({
        'schema':'photohunting.takeout.v1','media_sha256':'verified',
        'metadata':{'date_taken':'2004-11-13T15:30:00+00:00','latitude':22.2,'longitude':114.1}
    }))
    out=apply_takeout_companion(path,{'date_taken':datetime(2026,12,17),'width':200},'verified')
    assert out['date_taken']==datetime(2004,11,13,15,30)
    assert out['latitude']==22.2 and out['width']==200
    assert apply_takeout_companion(path,{'date_taken':'original'},'changed')=={'date_taken':'original'}


def test_corrupt_missing_and_invalid_sidecars_are_ignored(tmp_path):
    path=tmp_path/'v.mov';original={'media_type':'video'}
    assert apply_takeout_companion(path,original,'x') is original
    Path(str(path)+'.takeout.json').write_text('not json')
    assert apply_takeout_companion(path,original,'x') is original


def test_visual_location_companion_preserves_capture_date_and_source(tmp_path):
    path=tmp_path/'landmark.jpg'
    date=datetime(2005,3,5)
    metadata={'date_taken':date,'width':3000}
    location={'confidence':'high','reference':'https://en.wikipedia.org/wiki/Ahu_Tongariki',
              'coordinate_type':'approximate_landmark_site','radius_m':500}
    Path(str(path)+'.location.json').write_text(json.dumps({
        'schema':'photohunting.location.v1','media_sha256':'new-verified-hash',
        'metadata':{'latitude':-27.12583,'longitude':-109.27694,'visual_geolocation':location}}))
    out=apply_takeout_companion(path,metadata,'new-verified-hash')
    assert out['date_taken']==date and out['width']==3000
    assert out['visual_geolocation']['coordinate_type']=='approximate_landmark_site'
    assert out['latitude']==-27.12583
    assert apply_takeout_companion(path,metadata,'different') is metadata
