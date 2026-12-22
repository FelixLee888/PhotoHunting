from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator


class PersonSummary(BaseModel):
    id: str
    name: str | None = None
    named: bool = False
    face_count: int = 0
    media_count: int = 0
    cover_media_id: str | None = None
    cover_bbox: list[float] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None
    named_at: datetime | None = None


class PeopleListResponse(BaseModel):
    people: list[PersonSummary] = Field(default_factory=list)
    total: int = 0
    named_total: int = 0
    unnamed_total: int = 0


class PersonNameRequest(BaseModel):
    name: str | None = Field(default=None, max_length=120)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(str(value).split())
        if not cleaned:
            return None
        if len(cleaned) > 80:
            raise ValueError("Name must be 80 characters or fewer.")
        return cleaned


class PersonMergeRequest(BaseModel):
    source_id: str = Field(min_length=1, max_length=64)


class PersonDeleteResponse(BaseModel):
    deleted: bool = True
