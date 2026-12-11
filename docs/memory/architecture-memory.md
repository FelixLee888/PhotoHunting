# Architecture Memory

Last updated: 2026-04-17

## System topology

- Backend: FastAPI + SQLAlchemy + SQLite.
- Frontend: Next.js app exported to static assets for backend hosting.
- Optional vector layer: Qdrant (with deterministic fallback mode when unavailable).
- Worker model: Florence worker runs separately (typically on Mac) and talks to backend APIs.

## Runtime composition

- App lifecycle in `backend/app/main.py`.
- Backend mounts static frontend (`STATIC_FRONTEND_DIR`) at root if configured.
- `/tv` is routed explicitly to `tv.html` when available.
- Background tasks:
- summary/map prewarm loop
- SQLite optimize/analyze loop
- startup map prewarm task

## Data model strategy

- `media_items` is the primary source of truth for media metadata.
- Materialized summary tables are used for fast timeline/trip/stats reads:
- `media_summary_years`
- `media_summary_months`
- `media_summary_trips`
- `media_summary_totals`
- Summary tables can bootstrap from scratch and refresh incrementally.

## Geo Map strategy

- Two presentation modes: marker clusters and fill overlays.
- Fill overlays rely on country/city grouping plus inferred metadata when explicit location is missing.
- Country fill responses can be persisted/cached for high reuse.
- Frontend map client applies timeout + cache fallback logic to protect UX.

## TV strategy

- TV mode consumes dedicated APIs (`/api/tv/*`) and TV-safe preview path (`/preview/tv`).
- Playback sources are prioritized for stability:
- TV preview JPEG
- default preview
- original stream fallback

## Metadata inference strategy

- Trip and location extraction are intentionally path-aware.
- Folder naming patterns (for example `YYYY-MM-DD Trip Name`) are first-class hints.
- Backfill scripts are expected to run after extraction logic changes.

## Stability constraints

- SQLite lock pressure is a real-world operational constraint on NAS hardware.
- Startup/maintenance code is defensive around transient lock errors.
- Frontend static chunk mismatch is a recurring deployment risk; restart + hard refresh are standard recovery.
