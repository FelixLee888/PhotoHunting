# API Overview

Base prefix: `/api`

## Health

- `GET /health`
- basic service readiness and backend capability flags.

## Analysis queue

- `GET /analysis/jobs`
- list pending/claimed jobs for worker consumption.
- `POST /analysis/jobs/{media_id}/claim`
- claim a job for a worker.
- `POST /analysis/results/{media_id}`
- submit completed AI metadata.
- `POST /analysis/heartbeat/{worker_id}`
- worker liveness + queue coordination.
- `GET /analysis/stats`
- queue counters by status.

## Ingestion

- `POST /ingest/scan`
- trigger scan/ingest run.

## Library

- `GET /library/stats`
- global library counts and summary stats.
- `GET /library/scan-status`
- current scan progress/status.

## Media browse and detail

- `GET /media`
- list media cards with filter support.
- `GET /media/years`
- list distinct years with counts.
- `GET /media/months`
- timeline month buckets with counts.
- `GET /media/year-groups`
- grouped preview cards per year.
- `GET /media/trips`
- trip summaries with cover and counts.
- `GET /media/word-cloud`
- aggregated word counts from AI metadata.
- `GET /media/{media_id}`
- full media detail.
- `GET /media/{media_id}/preview`
- default JPEG preview.
- `GET /media/{media_id}/preview/tv`
- TV-safe JPEG preview.
- `GET /media/{media_id}/stream`
- original source file stream.

## Search

- `POST /search/query`
- natural language query endpoint.

## Map

- `GET /map/points`
- returns marker/fill map payload with `visual_mode=markers|fills` and optional `bbox`, `zoom`, `media_type`, `analysis_status`, `trip_name`, `country`, `region`, `city`, `tag`, `date_from`, `date_to`.

## TV

- `GET /tv/home`
- trip summaries for TV home; supports paging (`trip_limit`, `trip_offset`).
- `GET /tv/playlists/recent`
- recent playlist view.
- `GET /tv/playlists/trips/{trip_name}`
- trip-specific playlist.

## DLNA (non-prefixed routes)

- `GET /device.xml`
- `GET /content-directory/scpd.xml`
- `GET /connection-manager/scpd.xml`
- `POST /content-directory/control`
- `POST /connection-manager/control`

## Common filter patterns

Commonly supported query params across media/map/tv routes:

- `media_type`
- `analysis_status`
- `trip_name`
- `country`, `region`, `city`
- `tag`
- `date_from`, `date_to`

## Client integration

Frontend API helper lives in `frontend/lib/api.ts` and includes:

- hostname-based API base override for NAS host resolution.
- map request timeout handling and cache fallback.
- normalized map/media response parsing.
