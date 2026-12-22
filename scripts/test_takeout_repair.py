from scripts.repair_takeout_metadata import epoch,has_date,write_tags


def test_timezone_and_preserve_correct_video_metadata():
    timestamp=1491000000
    meta={'Keys:CreationDate':'2017:03:31 22:40:00+08:00'}
    # Test timestamp conversion with a known UTC equivalent.
    assert epoch(meta['Keys:CreationDate'])==epoch('2017:03:31 14:40:00+00:00')
    ts=epoch(meta['Keys:CreationDate'])
    assert has_date(meta,ts)
    assert write_tags({'timestamp':ts,'media_type':'video','gps':{},'takeout':{}},meta)==[]


def test_missing_photo_fields_request_explicit_utc_tags():
    tags=write_tags({'timestamp':1100000000,'media_type':'image',
        'gps':{'latitude':-22.2,'longitude':114.3,'altitude':-5},'takeout':{}},{})
    assert '-EXIF:OffsetTimeOriginal=+00:00' in tags
    assert '-EXIF:GPSLatitudeRef=S' in tags
    assert '-EXIF:GPSAltitudeRef=1' in tags
