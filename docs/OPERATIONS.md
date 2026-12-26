# Operations Runbook

This guide covers common local and NAS operations for PhotoHunting.

## Current Mac Studio deployment

- TV and API: `http://192.168.50.115:8000/tv` and `/api` on the wired Mac Studio.
- Live SQLite: `/Users/felixlee/workspace/PhotoHunting/data/photohunting.db` on the Studio's internal SSD. Do not open this database over SMB/NFS or restart the old TS-230 backend.
- Photos: Studio mounts TS-230 Public at `/Volumes/Public` and TS-228 Multimedia at `/Volumes/Multimedia`; stored NAS paths are translated at the media and ingest boundaries.
- Backend launch agent: `com.photohunting.backend.studio`; AI analysis launch agent: `com.photohunting.florence.studio` (Qwen4 MLX engine by default) with a 2-second pause between jobs.
- The scanner token is installed on the Studio and a read-only authenticated probe succeeds. The TS-228 scanner process has not yet been verified or switched to the Studio API; do not assume its current state.
- The Gemini API key is installed on the Studio and Gemini analysis is enabled with approval to send photo content to Gemini. Keep the key in the Studio backend's mode-600 `.env`, never in source control.
- The original TS-230 database is retained as a rollback copy, not an active writer. Mount persistence after Studio reboot still needs verification.

The NAS deployment and NFS procedures below describe the previous architecture; do not use them to restart the live backend.

## Historical TS-228 remote photo indexing (paused)

Use the lightweight agent in `agents/ts228-scanner` for the TS-228 library. Do not run `scripts/index_missing_images.py` across the complete NFS mount: that transfers every file to TS-230 for hashing and repeatedly traverses a 281,000+ photo tree.

Previous NAS-based invariants, retained for rollback reference only:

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

Do not restart this scanner against TS-230. Once its token is migrated, restart it against the Studio API without `--reset`; it should resume from its checkpoint.

## Local development

### Backend

```bash
cd /Users/felixlee/workspace/PhotoHunting/backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### Frontend

```bash
cd /Users/felixlee/workspace/PhotoHunting/frontend
npm install
npm run dev
```

### Production-style frontend export

```bash
cd /Users/felixlee/workspace/PhotoHunting/frontend
npm run build
```

Output is generated in `frontend/out`.

### AI analysis worker (Mac side)

The default worker uses Qwen4 35B A3B oQ4e-mtp (mixed-precision 4-bit with bundled MTP speculative decoding) through `mlx-vlm` in `.venv-qwen-mlx`:

```bash
cd /Users/felixlee/workspace/PhotoHunting
source .venv-qwen-mlx/bin/activate
python scripts/florence_worker.py --api-base-url http://127.0.0.1:8000/api --engine qwen-mlx --device auto
```

Install its dependencies with `pip install -r scripts/requirements-qwen-mlx.txt` (requires `mlx-vlm>=0.8.6`). The first run downloads `mlx-community/Qwen4-35B-A3B-oQ4e-mtp` (~35 GB). The legacy Florence engine remains available with `--engine florence` in a separate `.venv-florence` environment using `scripts/requirements-florence.txt`.

### Local face analysis and people backfill

Face detection uses InsightFace `buffalo_l` on CPU from `.venv-qwen-mlx` (`insightface` + `onnxruntime`, weights cached at `~/.insightface/models/buffalo_l`). The worker sets `faces_json` on normal analysis results and the backend creates `people`/`face_detections` plus `media_items.faces_processed_at` automatically at startup. No manual migration is needed. Set `PHOTOHUNTING_FACE_ANALYSIS_DISABLED=1` to skip faces in the worker.

Backfill images analyzed before face support without re-running the VLM (resumable; completed rows get `faces_processed_at`):

```bash
cd /Users/felixlee/workspace/PhotoHunting
.venv-qwen-mlx/bin/python scripts/backfill_faces.py \
  --api-base-url http://127.0.0.1:8000/api \
  --source-path-map /share/TS228_Multimedia/Photo=/Volumes/Multimedia/Photo \
  --source-path-map /share/Public/Photo=/Volumes/Public/Photo \
  --dry-run --max-items 5
```

Pause the main Qwen worker between jobs before running this command: face backfill now loads Qwen for local human/nonhuman crop verification. Resume the worker afterward. Drop `--dry-run --max-items 5` for the full run. `--review-existing` instead reviews only existing face detections without changing surviving identities/names. Do not process a huge backfill without watching logs and database size; people UI lives under **Photos → People**. Details: [PEOPLE.md](PEOPLE.md).

## Historical NAS deployment pattern (not live)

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
2. Copy `frontend/out` to the Studio's `frontend/out` without deleting its additional music assets.
3. Restart the Studio backend launch agent.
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

### Video thumbnails

Video cards now use the same `/api/media/{id}/preview` and `/preview/tv` JPEG cache as photos. On first request, FFmpeg extracts a frame near the start (with first-frame fallback for short clips), honors video rotation, and scales it without upscaling. The bundled `imageio-ffmpeg` dependency provides the decoder when system FFmpeg is absent. Existing custom thumbnail URLs retain priority. Playback uses the generated image as its poster.

Extraction uses one CPU decoder at a time, one thread per decoder, a 12-second timeout per attempt, atomic cache writes and a five-minute cooldown for unsupported/corrupt sources. Standard and TV variants are cached separately; no media-file or analysis-status updates are required. Install backend dependencies on each server before deploying. Missing/offline or unsupported videos display a preview-unavailable tile.


### Reclassify folders after Takeout date repair

Restoring embedded/DB capture dates does not itself move media folders. The repair finalizer now reports `folder_reclassification_required` instead of silently leaving that distinction unreported. Same-year title refinement intentionally cannot perform cross-year date correction.

Use `scripts/reclassify_takeout_dates.py --folder /Volumes/Public/Photo/YEAR/DATE-TITLE --plan import-plans/NAME.json` to create a scoped plan, then run the same command with `--apply`. This tool validates database capture dates against Google `photoTakenTime`, preserves the event title, groups each photo by its UTC capture date, and reuses durable naming reservations, companion relocation, importer-ledger updates and database/ledger backups. Google `creationTime` is upload time and is never used as capture time. Album summaries are refreshed after applying the plan. A deferred active worker item requires rerunning the saved plan; do not rebuild a partially applied plan. Existing target files are never overwritten.

For large date reclassification plans, `--workers 4` overlaps NAS latency using disjoint file reservations and isolated worker ledgers; the coordinator alone merges the real importer ledger. Immutable database backups are shared with hard links to avoid duplicate multi-GB backups. Interrupted or deferred work resumes from the saved plan.

On the TS-230, prefer the default single mover for large corrections while Florence is reading photos. Four concurrent movers saturated SMB metadata requests in the December 2026 repair; reducing concurrency and using scoped checkpoint ledgers improved responsiveness. Reclassification resumes adopt only verified same-date title refinements, retain collision-target history, preserve existing filesystem files with unique incoming filenames, and retry deferred SQLite writes. The saved plan, original database/ledger backups and final verification report are the recovery/audit records.
