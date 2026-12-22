from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, PrivateAttr

from app.services.search_intent import SearchContext

from app.schemas.common import MediaCard


class SearchRequest(BaseModel):
    query: str = ""
    sort: Literal["relevance", "newest", "oldest"] = "relevance"
    media_type: str | None = None
    analysis_status: str | None = None
    trip_name: str | None = None
    tags: list[str] = Field(default_factory=list)
    country: str | None = None
    countries: list[str] = Field(default_factory=list, max_length=500)
    search_context: SearchContext | None = None
    _subject_groups: list[list[str]] | None = PrivateAttr(default=None)
    _person_labels: list[str] | None = PrivateAttr(default=None)
    region: str | None = None
    city: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    bbox: str | None = None
    near_latitude: float | None = None
    near_longitude: float | None = None
    near_radius_km: float | None = None
    similar_to_id: str | None = None
    person_ids: list[str] = Field(default_factory=list, max_length=100)
    person: str | None = None
    offset: int = 0
    limit: int = 24


class SearchResponse(BaseModel):
    search_context: SearchContext | None = None
    interpretation: str | None = None
    query: str
    interpreted_filters: dict
    explanation: str
    total_count: int
    results: list[MediaCard]
