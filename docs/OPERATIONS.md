# Operations Runbook

This guide covers common local and NAS operations for PhotoHunting.

## TS-228 remote photo indexing

Use the lightweight agent in `agents/ts228-scanner` for the TS-228 library. Do not run `scripts/index_missing_images.py` across the complete NFS mount: that transfers every file to TS-230 for hashing and repeatedly traverses a 281,000+ photo tree.

Required invariants:

- TS-228 exports Multimedia read-only and only to `192.168.50.118`.
- TS-230 mounts it at `/share/TS228_Multimedia` with NFS v3 and `nolock`.
- `INGEST_AGENT_SOURCES` maps `ts228` to `/share/TS228_Multimedia/Photo`.
- Exactly one scanner process runs on TS-228.
- Scanner state, token, and logs live under `/share/Multimedia/.photohunting-scanner`, never `/tmp`.

Check progress:

```bash
cat /share/Multimedia/.photohunting-scanner/state.json
tail -n 50 /share/Multimedia/.photohunting-scanner/scanner.log
```

The scanner can be restarted without `--reset`; it resumes after the last batch accepted by TS-230.

## Local development

### Backend

```bash
cd /Users/felixlee/Documents/PhotoHunting/backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### Frontend

```bash
cd /Users/felixlee/Documents/PhotoHunting/frontend
npm install
npm run dev
```

### Production-style frontend export

```bash
cd /Users/felixlee/Documents/PhotoHunting/frontend
npm run build
```

Output is generated in `frontend/out`.

### Florence worker (Mac side)

```bash
cd /Users/felixlee/Documents/PhotoHunting
source .venv-florence/bin/activate
python scripts/florence_worker.py --api-base-url http://felix-ts-230:8000/api --device auto
```

## NAS deployment pattern

Typical NAS project root:

- `/share/CACHEDEV1_DATA/homes/felixlee/PhotoHunting`

Typical static frontend directory:

- `/share/CACHEDEV1_DATA/homes/felixlee/PhotoHunting/frontend/out`

Typical backend start command:

```bash
../env/bin/python3.11 -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### SSD runtime layout

Keep original photos on the HDD volume and place only latency-sensitive runtime data on SSD:

```text
<ssd-volume>/PhotoHunting/runtime/photohunting.db
<ssd-volume>/PhotoHunting/runtime/previews/
```

Configure the NAS service environment with absolute paths, replacing `<ssd-volume>` with the mounted QNAP volume path:

```bash
DATABASE_URL=sqlite:////<ssd-volume>/PhotoHunting/runtime/photohunting.db
PREVIEW_CACHE_DIR=/<ssd-volume>/PhotoHunting/runtime/previews
```

Migration procedure:

1. Stop the backend and Florence/Qwen workers so SQLite has no active writer.
2. Back up `photohunting.db`, `photohunting.db-wal`, and `photohunting.db-shm` when present.
3. Copy the database and preview directory to the SSD runtime directory while preserving ownership.
4. Update `DATABASE_URL` and `PREVIEW_CACHE_DIR`; confirm the service account can write both locations.
5. Start one backend process and verify `/api/health`, `/api/library/stats`, `/api/tv/home`, and `/api/map/points`.
6. Keep the original database untouched until the new service passes verification and a fresh backup completes.

Use the SSD as a storage pool rather than only as transparent cache. PhotoHunting's SQLite database, search indexes, and many small JPEG previews benefit from predictable direct placement. The application creates missing database/cache parent directories, uses a bounded SQLite connection pool, limits simultaneous preview conversion, and caps WAL growth.

Recommended low-power NAS defaults are included in `.env.example`. Increase `SQLITE_POOL_SIZE` or `PREVIEW_GENERATION_CONCURRENCY` only after moving to the new NAS and measuring memory, database lock rate, and API latency.

If available on NAS, helper scripts are commonly used:

- `scripts/restart_backend.sh`
- `scripts/backend_status.sh`

## Safe deploy checklist

1. Build frontend locally (`npm run build`).
2. Copy `frontend/out` to NAS target path.
3. Restart backend process.
4. Verify `GET /api/health`.
5. Verify root page serves the expected new chunk hash.
6. Hard refresh browser (`Cmd+Shift+R`) to avoid stale cached chunks.

## Missing-photo backfill

The NAS image-only indexer at `scripts/index_missing_images.py` skips already indexed paths and never scans videos. Run it from the NAS backend directory, in bounded batches:

```bash
cd /share/CACHEDEV1_DATA/homes/felixlee/PhotoHunting/backend
PYTHONPATH=. ../env/bin/python3.11 ../scripts/index_missing_images.py \
  --root /share/Public/Photo/2026 --limit 25 --dry-run
PYTHONPATH=. ../env/bin/python3.11 ../scripts/index_missing_images.py \
  --root /share/Public/Photo/2026 --limit 25 --sleep-seconds 0.5
```

Repeat after checking `/api/health` and `/api/analysis/stats`. Each newly indexed image enters the pending AI-analysis queue, so pause the Florence/Qwen worker before a large backfill if concurrent processing would overload the NAS. Use `/share/Public/Photo` as the root after 2026 to pick up older missing images. Do not use the general `/api/ingest/scan` endpoint for a photo-only backfill: it also scans videos.

## Troubleshooting

### `ChunkLoadError` / 404 on `_next/static/chunks/...`

Cause:

- frontend static bundle mismatch between browser cache and server files.

Actions:

1. redeploy `frontend/out`.
2. restart backend.
3. hard refresh browser.

### `Application startup failed` with `unable to open database file`

Cause:

- invalid `DATABASE_URL` path, missing directory, or permission issue.

Actions:

1. verify absolute SQLite path in `.env`.
2. ensure containing folder exists and writable by service user.
3. restart backend after correction.

### Map request timeout / very slow Geo Map load

Actions:

1. verify backend health.
2. verify materialized summaries are present and prewarm is enabled.
3. verify old backend process is fully stopped before restart.
4. check DB lock pressure and SQLite maintenance settings.

### Worker receives repeated HTTP 500 from analysis endpoints

Actions:

1. check backend logs around `/api/analysis/*`.
2. verify database lock state and process health.
3. restart backend and worker.
4. if needed, run metadata backfill scripts to normalize stale rows.

## Data maintenance scripts

Run from project root with environment pointing at the target DB:

- `scripts/backfill_trip_names.py`
- `scripts/backfill_location_metadata.py`

These scripts help recover older rows after extraction-logic improvements.
