from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import settings_dependency
from app.core.config import Settings
from app.db.session import get_db
from app.models import MediaItem
from app.services import ai_effects
from app.services.previews import ensure_preview

router = APIRouter(prefix='/effects', tags=['effects'])


class CinematicRequest(BaseModel):
    media_id: str = Field(pattern=r'^[a-f0-9]{32}$')


@router.get('/cinematic')
def capability():
    return {'available': ai_effects.available()}


@router.post('/cinematic', status_code=202)
def generate(body: CinematicRequest, db: Session = Depends(get_db),
             settings: Settings = Depends(settings_dependency)):
    item = db.get(MediaItem, body.media_id)
    if item is None or item.deleted_at is not None:
        raise HTTPException(404, 'Photo not found')
    if item.media_type != 'image':
        raise HTTPException(422, 'FLUX Cinematic supports photos only')
    if not ai_effects.available():
        raise HTTPException(503, 'FLUX Cinematic is not installed on this server.')
    cached = Path(settings.preview_cache_dir) / f'{item.id}-{(item.checksum or "preview")[:16]}-tv.jpg'
    preview = cached if cached.is_file() else ensure_preview(item, settings, variant='tv')
    if preview is None:
        raise HTTPException(409, 'Photo preview unavailable. Reconnect its photo drive and retry.')
    return ai_effects.start_job(item.id, preview, settings.database_url)


@router.get('/cinematic/{job_id}')
def status(job_id: str):
    return ai_effects.read_job(job_id)


@router.get('/cinematic/{job_id}/image')
def result(job_id: str):
    state = ai_effects.read_job(job_id)
    target = ai_effects.job_dir(job_id) / 'cinematic.png'
    if state['state'] != 'completed' or not target.is_file():
        raise HTTPException(409, 'Effect is not ready')
    return FileResponse(target, media_type='image/png', headers={'Cache-Control': 'private, no-store'})
