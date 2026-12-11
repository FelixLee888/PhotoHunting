from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class MapPoint(BaseModel):
    media_id: str
    latitude: float
    longitude: float
    cluster_size: int = 1
    thumbnail: str | None = None
    caption: str | None = None
    date: datetime | None = None
    media_type: str
    tags: list[str] = Field(default_factory=list)
    location: str | None = None
    trip_name: str | None = None


class MapRoute(BaseModel):
    trip_name: str
    media_ids: list[str]
    coordinates: list[list[float]]


class MapOverlayPhoto(BaseModel):
    media_id: str
    thumbnail: str | None = None
    caption: str | None = None
    date: datetime | None = None
    trip_name: str | None = None
    city: str | None = None
    country: str | None = None


class MapStats(BaseModel):
    countries: int = 0
    cities: int = 0
    photos: int = 0


class MapOverlay(BaseModel):
    id: str
    kind: str
    label: str
    subtitle: str | None = None
    count: int
    latitude: float
    longitude: float
    polygon: list[list[float]] = Field(default_factory=list)
    bounds: list[list[float]] = Field(default_factory=list)
    thumbnails: list[str] = Field(default_factory=list)
    sample_media_id: str | None = None
    sample_caption: str | None = None
    sample_date: datetime | None = None
    sample_trip_name: str | None = None
    sample_city: str | None = None
    sample_country: str | None = None
    photos: list[MapOverlayPhoto] = Field(default_factory=list)


class MapResponse(BaseModel):
    points: list[MapPoint]
    routes: list[MapRoute] = Field(default_factory=list)
    overlays: list[MapOverlay] = Field(default_factory=list)
    stats: MapStats = Field(default_factory=MapStats)
