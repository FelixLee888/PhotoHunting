"""Read a checksum-bound companion created by the Takeout repair tool."""
import json
from datetime import datetime,timezone
from pathlib import Path


def _apply_takeout_companion(path: Path, metadata: dict, checksum: str) -> dict:
    companion=Path(str(path)+'.takeout.json')
    try:
        if companion.stat().st_size > 1_048_576:
            return metadata
        data=json.loads(companion.read_text(encoding='utf-8'))
        if data.get('schema')!='photohunting.takeout.v1' or data.get('media_sha256')!=checksum:
            return metadata
        values=data['metadata'];result=dict(metadata)
        dt=datetime.fromisoformat(values['date_taken'])
        if dt.tzinfo:dt=dt.astimezone(timezone.utc).replace(tzinfo=None)
        result['date_taken']=dt
        for name in ('google_takeout','description','gps_altitude'):
            if name in values:result[name]=values[name]
        lat,lon=values.get('latitude'),values.get('longitude')
        if isinstance(lat,(int,float)) and isinstance(lon,(int,float)) and -90<=lat<=90 and -180<=lon<=180:
            result.update(latitude=lat,longitude=lon)
        return result
    except (OSError,ValueError,TypeError,KeyError,AttributeError):
        return metadata


def apply_takeout_companion(path: Path, metadata: dict, checksum: str) -> dict:
    result = _apply_takeout_companion(path, metadata, checksum)
    companion = Path(str(path) + '.location.json')
    try:
        if companion.stat().st_size > 1_048_576:
            return result
        data = json.loads(companion.read_text(encoding='utf-8'))
        if data.get('schema') != 'photohunting.location.v1' or data.get('media_sha256') != checksum:
            return result
        values = data['metadata']
        location = values['visual_geolocation']
        lat, lon = values['latitude'], values['longitude']
        if (location.get('confidence') != 'high' or not location.get('reference') or
                not isinstance(lat, (float, int)) or not isinstance(lon, (float, int)) or
                not (-90 <= lat <= 90 and -180 <= lon <= 180)):
            return result
        return dict(result, latitude=lat, longitude=lon, visual_geolocation=location)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return result
