# PhotoHunting Feature Catalog

This document reflects the current implementation in this repository as of April 2026.

## Product surfaces

- Web app home (`/`): timeline-first browsing, AI search, map, trips, and word cloud modes.
- TV mode (`/tv`): remote-friendly trip browsing and full-screen playback experience.
- Backend API (`/api/*`): ingestion, media browse/search, map, TV playlists, analysis queue, and health/stats.

## Frontend features

### Timeline and browse

- Year and month timeline browsing with grouped preview cards.
- Media filtering by type, analysis status, location, tag, date range, and trip.
- Year rail/scrubber behavior for quick jump navigation.

### AI search and metadata-aware filtering

- Natural-language search request pipeline via `/api/search/query`.
- Metadata-driven filtering integrated into browse and map calls.
- Result grid plus inspector/detail drawer for item-level metadata.

### Trips and summaries

- Trip list mode with cover media, count, and latest/earliest date handling.
- Trip playback entry points in both web and TV surfaces.
- Trip ordering and date handling tuned around inferred/normalized trip metadata.

### Word cloud

- Dedicated Word Cloud mode in the left rail.
- Built from AI tags, objects, and landmark tokens.
- Click-to-filter behavior into the active browse/search context.
- Server-side TTL cache for repeated cloud requests.

### Geo Map

- Dual map modes: `markers` (clustered marker map) and `fills` (atlas-style photo-filled regions).
- Day/night visual theme toggle for atlas mode.
- Country and city overlays with tooltip + sidebar gallery.
- Randomized overlay rotation windows with preload and transition cross-fade.
- Per-visit random, trip-diverse country photo deck selection to reduce repeated visuals on refresh.
- Map request timeout + sessionStorage cache fallback behavior in the frontend API client.

### TV mode

- TV home with trip strip pagination (`next/previous` style paging support through API offset).
- Playlist playback for recent photos and trip-specific photos.
- Full-screen viewer with control overlay, transparent info bar, and keyboard/remote-oriented controls.
- Random playback toggle (sticky on/off behavior).
- Album browser mode with incremental paging (`Show next 20`).
- Background music playlist from `frontend/public/mp3`, randomized track selection.
- TV-safe preview source selection with fallback (`/preview/tv` -> default preview -> stream).
- Auto-hide UI chrome mode for cleaner fullscreen playback.

## Backend capabilities

### Media, library, and indexing

- Scan endpoint for ingestion kickoff.
- Media list/detail APIs with compact and detailed payload paths.
- Preview generation and serving, including TV-optimized JPEG variant.
- Stream endpoint for original source delivery.

### Analysis queue and worker integration

- Job queue lifecycle: pending, claim, result submit, heartbeat, stats.
- Intended Florence worker loop in `scripts/florence_worker.py` with retry handling and host fallback.
- Metadata payload support for captions, OCR, objects, tags, and landmarks.

### Map and geo inference

- `/api/map/points` supports marker and fill outputs with common filters and date range support.
- Country overlay aliasing and inferred location support from path and trip context.
- Country fill response path supports overlay photo pools and map stats.
- Map response caching and persisted fill cache for repeated default atlas requests.

### Summary and performance pipeline

- Materialized summary tables: `media_summary_years`, `media_summary_months`, `media_summary_trips`, `media_summary_totals`.
- Incremental summary refresh hooks plus runtime cache invalidation/prewarm.
- Startup and background prewarm paths for TV home, media summaries, library stats, and map.
- Periodic SQLite maintenance (`PRAGMA optimize`, `ANALYZE`).

### Operations and platform support

- Static frontend hosting through backend when `STATIC_FRONTEND_DIR` is set.
- DLNA endpoint set for device/service description and control routes.
- Hostname override support in frontend API client for NAS host scenarios.

### Scripts in this repository

- `scripts/florence_worker.py`: external worker loop for image AI analysis.
- `scripts/backfill_trip_names.py`: backfill trip names from folder/date naming conventions.
- `scripts/backfill_location_metadata.py`: path+reverse-geocode metadata completion.

For deployment and restart runbooks, see [OPERATIONS.md](OPERATIONS.md).
