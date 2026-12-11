from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class ScanRequest(BaseModel):
    paths: list[str] = Field(default_factory=list)


class ScanResponse(BaseModel):
    scanned: int
    created: int
    updated: int
    deleted: int
    skipped: int
    warnings: list[str] = Field(default_factory=list)


class AgentManifestItem(BaseModel):
    relative_path: str = Field(min_length=1, max_length=2048)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size: int = Field(ge=0)
    modified_at: datetime


class AgentProbeItem(BaseModel):
    relative_path: str = Field(min_length=1, max_length=2048)
    size: int = Field(ge=0)
    modified_at: datetime


class AgentProbeRequest(BaseModel):
    source_id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")
    items: list[AgentProbeItem] = Field(min_length=1, max_length=250)


class AgentProbeResponse(BaseModel):
    needed: list[str] = Field(default_factory=list)


class AgentBatchRequest(BaseModel):
    source_id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._-]+$")
    items: list[AgentManifestItem] = Field(min_length=1, max_length=100)


class AgentBatchResponse(BaseModel):
    received: int
    created: int
    updated: int
    skipped: int
    duplicates: int
    errors: list[str] = Field(default_factory=list)

