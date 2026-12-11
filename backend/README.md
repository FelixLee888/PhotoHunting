# Photo Hunting Backend

FastAPI service for media ingestion, multimodal search, and map data APIs.

## Key modules

- `app/main.py`: app wiring, startup lifecycle, static frontend mounting, background maintenance loops.
- `app/api/`: REST endpoints (`analysis`, `ingest`, `media`, `map`, `library`, `search`, `tv`, `dlna`).
- `app/services/map_service.py`: marker/fill map response shaping, country overlays, map caching.
- `app/services/summary_store.py`: materialized summary tables, incremental refresh, runtime cache prewarm.
- `app/services/metadata.py`: trip/date/location inference from path and geo fields.
- `app/services/previews.py`: JPEG preview generation, including TV-safe variant.

## Runtime notes

- Uses SQLite by default; startup ensures schema/indexes and can bootstrap materialized summary tables.
- Runs periodic background maintenance for cache prewarm and SQLite optimization when enabled.
- Reuses a small bounded SQLite connection pool and batches analysis-driven summary updates to reduce NAS disk contention.
- Generates new standard JPEG previews after analysis and limits concurrent cold preview conversions.
- Supports placing `DATABASE_URL` and `PREVIEW_CACHE_DIR` on an SSD while originals remain on HDD storage.
- Serves static frontend when `STATIC_FRONTEND_DIR` is configured.

## More docs

- [Feature catalog](../docs/FEATURES.md)
- [API overview](../docs/API_OVERVIEW.md)
- [Operations runbook](../docs/OPERATIONS.md)
- [Memory bank](../docs/memory/README.md)
