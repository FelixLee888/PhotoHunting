# Operations Memory

Last updated: 2026-04-17

## Deployment environment pattern

- Common deployment target is NAS host `Felix-TS-230`.
- Backend runs via uvicorn from NAS project root.
- Frontend is statically exported and served by backend from `frontend/out`.

## Known operational failure patterns

- Static chunk mismatch after frontend update:
- symptom: `ChunkLoadError` / chunk 404
- fix: redeploy `frontend/out`, restart backend, hard-refresh browser
- Wrong DB path or permission issue:
- symptom: `sqlite3.OperationalError: unable to open database file`
- fix: correct absolute `DATABASE_URL`, verify writable parent directory
- Slow map or timeout under heavy load:
- symptom: map requests stall or timeout
- fix: verify summary prewarm, ensure old backend process is gone, confirm health and DB lock state

## Process hygiene

- Ensure only one backend process owns the port.
- Restart flow should explicitly kill stale process before spawn.
- Post-restart checks:
- process list
- `/api/health`
- root page static chunk hash validation

## Data hygiene workflow

- After metadata inference changes:
- run trip name backfill
- run location metadata backfill
- monitor map/trips rendering improvements and error rates

## Worker hygiene workflow

- Run Florence worker in dedicated virtualenv.
- Keep dependency set pinned to `scripts/requirements-florence.txt`.
- If worker degrades over long runs:
- validate heartbeat/results endpoints
- check backend logs for 5xx and lock issues
