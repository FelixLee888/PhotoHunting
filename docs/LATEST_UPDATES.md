# Latest Updates

This changelog-style summary captures major project updates across the recent enhancement cycle.

## 2026-04-17

- Geo Map country fill photo selection updated to use per-visit randomization and trip-diverse interleaving.
- Geo Map rotation state now consumes the randomized deck consistently for preload, active selection, and sidebar fallback.
- Frontend build + deployment verification performed with new static chunk references.

## 2026-04 (map and TV expansion cycle)

- Added atlas-style Geo Map fill mode using country/city shape overlays and photo collage clipping.
- Added mode toggles for markers vs fills and day vs night map themes.
- Added automatic photo rotation with preload and transition effects in fill mode.
- Added Word Cloud page to replace the left-side Search button behavior in browse navigation.
- Added TV-safe preview endpoint path and playback source fallback strategy.
- Added TV fullscreen UX refinements: transparent control overlays, random playback toggle, auto-hide controls/cursor, album paging (`Show next 20`), and random MP3 background playback.

## 2026-04 (performance and reliability cycle)

- Implemented materialized summary tables for years/months/trips/totals in SQLite.
- Added summary bootstrap/rebuild and incremental refresh flows.
- Added runtime cache prewarm for high-traffic endpoints (TV home, media summaries, library stats, and map prewarm).
- Added scheduled SQLite maintenance (`PRAGMA optimize`, `ANALYZE`) during app runtime.
- Improved map API behavior with scoped caching and frontend timeout/fallback handling.
- Added backfill scripts for trip names and location metadata.

## 2026-04 (metadata and taxonomy quality)

- Improved trip name extraction from folder patterns (`YYYY-MM-DD Trip Name`, `YYYY-MM Trip Name`) with better parent-folder fallback handling.
- Added/expanded location inference for countries and city/place labels.
- Improved handling for multi-country trip attribution in map overlays.

## Operational notes from this cycle

- Static bundle mismatch can present as `ChunkLoadError` until frontend out directory is refreshed and backend restarted.
- NAS deployments should verify both static files under `frontend/out` and backend process health at `/api/health`.

For deeper implementation context, see [docs/memory](memory/README.md).
