import pytest
from scripts.apply_visual_geolocation import gps_tags


def test_visual_location_requires_review_and_valid_coordinates():
    location={'confidence':'high','reference':'https://en.wikipedia.org/wiki/Ahu_Tongariki',
              'latitude':-27.12583,'longitude':-109.27694,'radius_m':500}
    tags=gps_tags(location)
    assert '-EXIF:GPSLatitudeRef=S' in tags and '-EXIF:GPSLongitudeRef=W' in tags
    assert '-EXIF:GPSHPositioningError=500' in tags
    assert not any('Date' in tag or 'Altitude' in tag for tag in tags)
    with pytest.raises(ValueError):gps_tags(dict(location,confidence='low'))
    with pytest.raises(ValueError):gps_tags(dict(location,longitude=190))
    with pytest.raises(ValueError):gps_tags(dict(location,radius_m=0))


def test_itinerary_source_is_not_labelled_visual_only():
    location={'confidence':'high','reference':'Plan.xlsx NZ-2!F5', 'latitude':-37.7955936,
              'longitude':175.73869, 'radius_m':1000, 'basis':'user_itinerary'}
    tags=gps_tags(location)
    assert '-EXIF:GPSProcessingMethod=USER ITINERARY INFERENCE' in tags
    assert '-EXIF:GPSLatitudeRef=S' in tags and '-EXIF:GPSLongitudeRef=E' in tags
