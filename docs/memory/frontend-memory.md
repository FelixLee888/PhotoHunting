# Frontend Memory

Last updated: 2026-04-17

## Main navigation model

- Primary panes in `PhotoHuntingDashboard.tsx`:
- `photos` (timeline/grid)
- `map`
- `trips`
- `word-cloud`
- `details` (inspector support surface)

## Geo Map contracts

- `mapVisualMode` defaults to `fills`.
- Fill mode is atlas-first, with marker mode available as a switch.
- Day/night theme switch affects map palette and overlay styling.
- Country fill overlays should use trip-diverse photo pools to avoid obvious repeats.
- As of 2026-04-17:
- per-visit seeded randomization is applied in `LeafletMap.tsx`
- overlay rotation, preload, and fallback all use the randomized photo deck

## TV UI contracts

- Viewer chrome should hide when idle and reappear on activity.
- Random playback is sticky until toggled off.
- Album browser is page-incremental (`Show next 20`).
- Background music should play random tracks from `public/mp3`.
- TV preview source should default to `/preview/tv` with graceful fallback.

## Word cloud contracts

- Word cloud is a first-class pane, not a temporary modal.
- Clicking a word should narrow the current browse context.
- API tokens are aggregated from tags/objects/landmarks.

## UX guardrails for future changes

- Keep map interactions non-blocking even on slow backend calls.
- Avoid introducing layout regressions between timeline, trips, and map panes.
- Preserve TV readability and large-target controls.
- Favor deterministic loading fallbacks over blank states.
