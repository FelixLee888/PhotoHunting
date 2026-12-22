from __future__ import annotations

import json
from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


DEFAULT_GEMINI_ANALYSIS_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GEMINI_EMBEDDING_MODEL = "gemini-embedding-2"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    auth_enabled: bool = False
    auth_public_origin: str = ""
    auth_allowed_emails: list[str] = Field(default_factory=list)
    auth_database_path: str = "./data/auth.db"
    auth_session_seconds: int = Field(default=3600, ge=300, le=28800)
    apple_client_id: str = ""
    apple_team_id: str = ""
    apple_key_id: str = ""
    apple_private_key_path: str = ""

    app_name: str = "Photo Hunting API"
    api_prefix: str = "/api"
    database_url: str = "sqlite:///./data/photohunting.db"
    backend_cors_origins: list[str] = Field(default_factory=lambda: ["*"])
    media_roots: list[str] = Field(default_factory=list)
    source_path_mappings: dict[str, str] = Field(default_factory=dict)
    ingest_agent_token: str | None = None
    ingest_agent_sources: dict[str, str] = Field(default_factory=dict)
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection_prefix: str = "photohunting"
    embedding_provider: str = "deterministic"
    natural_search_enabled: bool = True
    search_intent_endpoint: str = "http://127.0.0.1:8001/interpret"
    search_intent_timeout_seconds: float = 6.0
    static_frontend_dir: str | None = None
    gemini_api_key: str | None = None
    gemini_embedding_model: str = DEFAULT_GEMINI_EMBEDDING_MODEL
    gemini_embedding_endpoint_template: str = (
        "https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent"
    )
    gemini_analysis_enabled: bool = False
    gemini_analysis_model: str = DEFAULT_GEMINI_ANALYSIS_MODEL
    gemini_analysis_endpoint_template: str = (
        "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    )
    gemini_analysis_max_dimension: int = 1600
    gemini_analysis_max_inline_bytes: int = 4_000_000
    gemini_analysis_timeout_seconds: float = 45.0
    embedding_dimensions: int = 256
    analysis_claim_stale_minutes: int = 20
    analysis_result_maintenance_interval_seconds: int = 60
    face_match_threshold: float = Field(default=0.5, ge=0.0, le=1.0)
    preview_cache_dir: str = "./data/previews"
    preview_generation_concurrency: int = 2
    preview_max_dimension: int = 480
    preview_jpeg_quality: int = 72
    tv_preview_max_dimension: int = 1920
    tv_preview_jpeg_quality: int = 84
    materialized_summary_enabled: bool = True
    summary_prewarm_enabled: bool = True
    summary_prewarm_interval_seconds: int = 300
    map_fill_cache_ttl_seconds: int = 1800
    map_detail_cache_ttl_seconds: int = 90
    sqlite_optimize_interval_seconds: int = 1800
    sqlite_analyze_interval_seconds: int = 21600
    sqlite_busy_timeout_seconds: int = 30
    sqlite_pool_size: int = 4
    sqlite_max_overflow: int = 2
    sqlite_cache_kib: int = 16384
    sqlite_mmap_size_bytes: int = 134217728
    sqlite_wal_autocheckpoint_pages: int = 1000
    sqlite_journal_size_limit_bytes: int = 67108864
    seed_demo_data: bool = True
    dlna_enabled: bool = True
    dlna_advertise_host: str | None = None
    dlna_port: int = 8000
    dlna_friendly_name: str = "Photo Hunting"
    dlna_ssdp_port: int = 1900
    dlna_notify_interval_seconds: int = 900
    dlna_cache_max_age_seconds: int = 1800
    dlna_content_limit: int = 200
    dlna_recent_window_size: int = 300

    @field_validator("backend_cors_origins", "media_roots", mode="before")
    @classmethod
    def split_list_settings(cls, value):
        if value is None or value == "":
            return []
        if isinstance(value, list):
            return value
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                try:
                    parsed = json.loads(stripped)
                    if isinstance(parsed, list):
                        return parsed
                except json.JSONDecodeError:
                    pass
            return [item.strip() for item in stripped.split(",") if item.strip()]
        return value

    @field_validator("ingest_agent_sources", mode="before")
    @classmethod
    def parse_ingest_agent_sources(cls, value):
        if value is None or value == "":
            return {}
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError as exc:
                raise ValueError("INGEST_AGENT_SOURCES must be a JSON object") from exc
            if isinstance(parsed, dict) and all(
                isinstance(key, str) and isinstance(path, str) for key, path in parsed.items()
            ):
                return parsed
        raise ValueError("INGEST_AGENT_SOURCES must map source IDs to mounted media roots")

    @field_validator("source_path_mappings", mode="before")
    @classmethod
    def parse_source_path_mappings(cls, value):
        if value is None or value == "":
            return {}
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError as exc:
                raise ValueError("SOURCE_PATH_MAPPINGS must be a JSON object") from exc
        if isinstance(value, dict) and all(
            isinstance(source, str) and isinstance(target, str)
            for source, target in value.items()
        ):
            return value
        raise ValueError("SOURCE_PATH_MAPPINGS must map source prefixes to mounted paths")

    @field_validator("gemini_analysis_model", mode="before")
    @classmethod
    def replace_legacy_gemini_analysis_model(cls, value):
        model = str(value or "").strip() or DEFAULT_GEMINI_ANALYSIS_MODEL
        if model.startswith(("gemini-1.", "gemini-2.")) or "preview" in model:
            return DEFAULT_GEMINI_ANALYSIS_MODEL
        return model

    @field_validator("gemini_embedding_model", mode="before")
    @classmethod
    def replace_legacy_gemini_embedding_model(cls, value):
        model = str(value or "").strip() or DEFAULT_GEMINI_EMBEDDING_MODEL
        if model in {"gemini-embedding-001", "text-embedding-004"} or "preview" in model:
            return DEFAULT_GEMINI_EMBEDDING_MODEL
        return model


@lru_cache
def get_settings() -> Settings:
    return Settings()
