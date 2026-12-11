# Enhancement Backlog

Last updated: 2026-04-17

## High-priority

- Add lightweight deployment automation for NAS:
- package frontend out
- sync to NAS target path
- restart backend
- verify health and active chunk hash
- Add explicit API versioning or cache-busting strategy for static+API coupled releases.
- Add non-interactive lint configuration so CI/local validation is reliable.

## Geo Map

- Extend fill overlays to richer multi-level geography where data quality allows (country -> region -> city).
- Add configurable rotation cadence and optional user control for rotation pause per overlay.
- Add map-side telemetry counters (timeouts, cache-hit rate, fallback usage).

## TV mode

- Add optional deterministic playlist mode (no shuffle) for slideshow reproducibility.
- Add explicit "previous page" support in album browser where required by remote UX.
- Add persistent user preferences for autoplay/random/music volume.

## AI and metadata

- Evaluate an optional local query planner layer for better natural-language filter construction.
- Add metadata quality scoring and targeted backfill suggestions.
- Add scheduled periodic backfill for rows with incomplete location/trip fields.

## Backend performance

- Add structured query timing logs for slow endpoint diagnostics.
- Expand targeted indexes based on observed production query plans.
- Consider read-mostly cache layer for map/tv payloads beyond in-process memory.

## Developer experience

- Add docs validation check in CI (markdown lint + broken-link check).
- Add `docs/release-checklist.md` for repeatable deploy process.
