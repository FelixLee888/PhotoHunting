# Backend Memory

Last updated: 2026-04-17

## API surface

- `analysis`: queue lifecycle for Florence worker integration.
- `ingest`: scanner trigger endpoint.
- `library`: summary stats and scan status.
- `media`: browse/detail/preview/trips/word cloud.
- `map`: marker/fill payload endpoint.
- `search`: natural-language search endpoint.
- `tv`: TV home and playlist APIs.
- `dlna`: optional DLNA compatibility endpoints.

## Caching model

- API-level timed caches are used in `media.py`, `tv.py`, and `map_service.py`.
- Map frontend also caches in session storage with stale fallback behavior.
- Materialized summaries enable faster read-path queries and reduced repeated aggregation load.

## Summary store model

- `summary_store.py` owns summary schema, rebuild, incremental refresh, and runtime prewarm.
- Prewarm targets include media summary endpoints, TV home, library stats, and optional map calls.
- Background maintenance runs `PRAGMA optimize` and `ANALYZE` on schedule.

## Map service details

- Supports two visual modes: marker mode (point + optional route overlays) and fill mode (country/city overlays with photo pools).
- Includes aliasing/inference logic for incomplete location metadata.
- Overlay photo pools should remain sufficiently diverse for rotation behavior in frontend.

## Preview pipeline

- `previews.py` writes JPEG previews to configured cache directory.
- Variant support includes default preview (`preview_max_dimension`, `preview_jpeg_quality`) and TV preview (`tv_preview_max_dimension`, `tv_preview_jpeg_quality`).

## Worker integration assumptions

- Worker claims jobs from `/analysis/jobs`.
- Worker posts completed metadata to `/analysis/results/{media_id}`.
- Heartbeat endpoint is used to infer active workers for prewarm behavior.
- Worker must tolerate transient 5xx/network failures and retry.

## DB constraints and reliability notes

- SQLite remains primary operational bottleneck under contention.
- Startup and background tasks handle transient lock conditions defensively.
- Absolute DB paths are safer for NAS deployments than relative paths.
