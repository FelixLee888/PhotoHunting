from __future__ import annotations

import gzip
from datetime import date

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import get_map_service
from app.db.session import get_db
from app.schemas.map import MapResponse
from app.services.map_service import MapService

router = APIRouter(prefix="/map", tags=["map"])


@router.get("/points", response_model=MapResponse)
def get_map_points(
    request: Request,
    bbox: str | None = Query(default=None, description="min_lat,min_lng,max_lat,max_lng"),
    zoom: int | None = Query(default=None, ge=1, le=18),
    visual_mode: str | None = Query(default=None, pattern="^(markers|fills)$"),
    media_type: str | None = None,
    analysis_status: str | None = None,
    trip_name: str | None = None,
    country: str | None = None,
    region: str | None = None,
    city: str | None = None,
    tag: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    map_service: MapService = Depends(get_map_service),
):
    response = map_service.get_points(
        db,
        bbox=bbox,
        zoom=zoom,
        visual_mode=visual_mode,
        media_type=media_type,
        analysis_status=analysis_status,
        trip_name=trip_name,
        country=country,
        region=region,
        city=city,
        tag=tag,
        date_from=date_from,
        date_to=date_to,
    )
    payload = response.model_dump_json().encode("utf-8")
    headers = {"Vary": "Accept-Encoding"}
    if len(payload) >= 65_536 and "gzip" in request.headers.get("accept-encoding", "").casefold():
        headers["Content-Encoding"] = "gzip"
        payload = gzip.compress(payload, compresslevel=4)
    return Response(content=payload, media_type="application/json", headers=headers)
