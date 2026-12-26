# Photo Hunting

Photo Hunting is a local-first multimodal photo and video discovery system built with FastAPI, Next.js, SQLite, and Qdrant. It combines semantic search, metadata filters, transcript/OCR indexing, and an interactive geographic media map inspired by Google Photos and Apple Photos.

## Documentation index

- [Feature catalog](docs/FEATURES.md)
- [Latest updates](docs/LATEST_UPDATES.md)
- [API overview](docs/API_OVERVIEW.md)
- [Operations runbook](docs/OPERATIONS.md)
- [Engineering memory bank](docs/memory/README.md)

## Latest highlights (April 2026)

- Geo Map atlas mode now rotates photo-filled country overlays with per-visit randomized, trip-diverse photo decks.
- TV playback includes 4K-safe preview rendering (`/preview/tv`), random playback toggle, random background MP3 tracks, and album paging (`Show next 20`).
- Materialized summary tables and runtime prewarm flow speed up timeline/trips/stats and TV home queries.
- Background SQLite maintenance (`PRAGMA optimize` + `ANALYZE`) and map response caching reduce repeated query cost on NAS hardware.
- SSD-ready runtime paths, bounded SQLite pooling, batched summary maintenance, and preview warming keep browsing responsive while analysis is active.
- Trip/location backfill utilities are available in `scripts/` for repairing old metadata and improving map coverage.

The current production-oriented setup is a split architecture tuned for low-power NAS hardware:

- `Felix-TS-228` runs a lightweight scanner that walks and hashes its photo library locally
- `Felix-TS-230` validates scanner manifests, extracts EXIF/core metadata through a read-only NFS mount, owns SQLite, and serves the app
- your Mac runs the open-source Florence-2 image worker
- the Mac worker writes rich image metadata back into the NAS-hosted PhotoHunting database through the API

## What is included

- FastAPI backend with ingestion, search, map, media, and image-analysis queue APIs
- SQLite metadata store with demo seed data for immediate local testing
- Qdrant vector indexing wrapper with graceful fallback to local cosine search
- Next.js frontend with natural-language search, result grid, media drawer, and Leaflet map
- Bounding-box map API, clustering, timeline filtering, and route overlays
- Florence-2 worker script for captioning, OCR, object extraction, and AI tag generation on your Mac
- Docker Compose setup for `frontend`, `backend`, and `qdrant`

## Architecture overview

```mermaid
flowchart LR
    A["Felix-TS-228 photo folders"] --> B["Local stat + SHA-256 scanner"]
    B --> C["Authenticated manifest batches"]
    C --> D["TS-230 EXIF and GPS extraction over read-only NFS"]
    D --> E["SQLite metadata store on TS-230"]
    E --> F["FastAPI analysis queue APIs"]
    F --> G["Mac Florence-2 worker"]
    G --> H["AI captions, OCR, tags, objects"]
    H --> E
    E --> I["Embedding provider"]
    I --> J["Qdrant collections"]
    E --> K["FastAPI search + map APIs"]
    J --> K
    K --> L["Next.js search UI"]
    K --> M["Leaflet geo map"]
```

## Search flow

```mermaid
sequenceDiagram
    participant UI as Next.js UI
    participant API as FastAPI
    participant SQL as SQLite
    participant VDB as Qdrant

    UI->>API: POST /api/search/query
    API->>API: Build query embedding
    API->>SQL: Apply metadata/date/location filters
    API->>VDB: Vector similarity lookup
    API->>SQL: Fetch matching media + segments
    API-->>UI: Ranked results with explanations
```

## Project structure

```text
PhotoHunting/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── core/
│   │   ├── data/
│   │   ├── db/
│   │   ├── models/
│   │   ├── schemas/
│   │   └── services/
│   ├── Dockerfile
│   └── pyproject.toml
├── frontend/
│   ├── app/
│   ├── components/
│   ├── lib/
│   ├── Dockerfile
│   ├── package.json
│   └── tsconfig.json
├── docker-compose.yml
└── .env.example
```

## Backend capabilities

- Recursive image/video scanning across configured media roots
- File hashing to avoid duplicate indexing and detect moved files
- EXIF extraction for images and `ffprobe`-based metadata extraction for videos when available
- GPS parsing plus folder/filename location inference
- Image analysis job queue with `pending`, `claimed`, `completed`, and `failed` states
- Vector indexing into `image_items`, `video_items`, `video_keyframes`, and `text_chunks`
- Map points API with bounding box and metadata filters
- Route reconstruction grouped by trip for hike/travel playback

## Frontend capabilities

- Natural-language search with explanations panel
- Search facets for media type, country, city, and tags
- Interactive Leaflet map with client-side clustering and preview popups
- Timeline slider for narrowing results by year
- Route overlay toggle for trips such as hikes and travel days
- Result grid and detail drawer for captions, transcripts, OCR, geo context, and AI metadata status

## Local setup

1. Copy the environment file:

   ```bash
   cp .env.example .env
   ```

2. Start the full stack:

   ```bash
   docker compose up --build
   ```

3. Open:
   - Frontend: [http://localhost:3000](http://localhost:3000)
   - Backend docs: [http://localhost:8000/docs](http://localhost:8000/docs)
   - Qdrant: [http://localhost:6333/dashboard](http://localhost:6333/dashboard)

## Development without Docker

Backend:

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
uvicorn app.main:app --reload
```

Frontend:

```bash
cd frontend
npm install
npm run dev
```

## Split deployment for Felix-TS-230

1. Run the FastAPI app on the NAS and point `MEDIA_ROOTS` at the NAS-local library path, for example:

   ```bash
   MEDIA_ROOTS=["/share/Public/Photo"]
   ```

2. Start an image-only scan on the NAS. The scanner now does metadata extraction only and marks images for background AI analysis instead of calling a hosted model inline.

3. On your Mac, create a Qwen4 MLX worker environment (default engine):

   ```bash
   python3 -m venv .venv-qwen-mlx
   source .venv-qwen-mlx/bin/activate
   pip install -r scripts/requirements-qwen-mlx.txt
   ```

   The default model is `mlx-community/Qwen4-35B-A3B-oQ4e-mtp` (mixed-precision oQ4e 4-bit with bundled MTP head, about 35 GB on disk; downloaded from Hugging Face on first run). Qwen4 checkpoint and MTP support require `mlx-vlm>=0.8.6`, which is pinned by `scripts/requirements-qwen-mlx.txt`; the file also installs `tiktoken` and `xgrammar`, which the Qwen4 tokenizer's remote code imports. The Qwen4 checkpoint requires `trust_remote_code=True`, which the worker enables for this model family. Keep a separate environment for the legacy Florence engine using `scripts/requirements-florence.txt`; do not mix them.

4. Run the worker against the Mac Studio API:

   ```bash
   python scripts/florence_worker.py \
     --api-base-url http://127.0.0.1:8000/api \
     --engine qwen-mlx \
     --device auto
   ```

   The script defaults to `--engine qwen-mlx` with `mlx-community/Qwen4-35B-A3B-oQ4e-mtp`; pass `--engine florence --model-id microsoft/Florence-2-base-ft` to run the legacy Florence worker instead.

On the Mac Studio, the worker reads photos from its mounted NAS shares and submits metadata to the Studio backend, which writes to local SQLite. The TV app is at `http://192.168.50.115:8000/tv`.

For selected iPhone photos and videos, use the [Mac Studio travel importer](docs/IPHONE_IMPORT.md) to stage locally, group by capture date and GPS, file verified copies on TS-230, and index the new media without scanning the full NAS library.

For a photo library hosted on `Felix-TS-228`, use the [TS-228 scanner](agents/ts228-scanner/README.md) instead of recursively hashing the mounted library on TS-230. The scanner probes first, hashes new or changed photos locally, and resumes from a persistent checkpoint.

### Qwen4 MLX image worker (Apple Silicon, default)

The worker runs `mlx-community/Qwen4-35B-A3B-oQ4e-mtp` through `mlx-vlm` (0.8.6 or newer), a mixed-precision oQ4e 4-bit conversion that includes the MTP head. Qwen4 is a 35B-parameter mixture-of-experts model with ~3B active parameters and vision support; the oQ4e build uses about 32.8 GiB of weights and fits a 64 GB Apple Silicon Mac. The worker automatically loads the bundled MTP drafter for speculative decoding; pass `--qwen-draft-model` (or set `PHOTOHUNTING_QWEN_DRAFT_MODEL`) to use an external drafter such as DFlash2 instead. It caches projected vision features across repeated questions about the same prepared image. A local model directory can be supplied with `--model-path`.

Qwen defaults to 1024-pixel inputs, `balanced` analysis, and disabled thinking (`enable_thinking=False`). Balanced analysis returns a caption, object labels, building types, architectural features, readable sign text, and named public-landmark candidates in one structured pass. `--analysis-profile full` adds a separate OCR pass; object labels are image-level descriptions, not bounding boxes. `fast` keeps the caption-only path. Opt-in deeper review (`PHOTOHUNTING_DEEP_REVIEW_IDS`) uses one consolidated 2048-pixel structured pass whose prompt asks for a 3–4 sentence detailed caption and readable sign text directly, instead of separate OCR crops and a dense-caption pass. Invalid structured output falls back to a normal caption. Candidate names require two specific visible features and carry model-reported confidence; high-confidence names and architecture terms enter search tags. Candidates remain unverified in `scene_json.visual_identification`, separate from confirmed location fields, and never write GPS or rename folders. Recognition can be wrong or miss a landmark; it is a review aid. See [landmark recognition](docs/LANDMARK_RECOGNITION.md) for storage and validation details. Qwen processes only pending/failed jobs, so selecting it does **not** automatically re-analyze completed photos. Use `--reprocess-completed` only when deliberately ready for a large re-analysis workload. Do not run the Qwen and Florence workers concurrently against the same pending queue.

Local face detection also runs during image analysis with InsightFace `buffalo_l` on CPU (`scripts/face_analysis.py`). People are clustered automatically but are never named automatically: open **Photos → People** to assign, rename, merge or delete face clusters, then click a person or type their name in the search box to filter photos. Existing images can be backfilled without re-running the VLM using `.venv-qwen-mlx/bin/python scripts/backfill_faces.py --api-base-url http://127.0.0.1:8000/api --source-path-map /share/TS228_Multimedia/Photo=/Volumes/Multimedia/Photo --source-path-map /share/Public/Photo=/Volumes/Public/Photo` (start with `--dry-run --max-items 5`). See [docs/PEOPLE.md](docs/PEOPLE.md).

Face-only backfill now loads Qwen for human/nonhuman crop verification: pause the main image worker between jobs before running it, and resume afterward. Existing false positives can be reviewed with `--review-existing`, preserving surviving person IDs and names. People thumbnails are cropped directly from original-resolution photos rather than magnifying the full-photo preview.

For a one-job pilot:

```bash
cd /Users/felixlee/workspace/PhotoHunting
source .venv-qwen-mlx/bin/activate
python scripts/florence_worker.py \
  --api-base-url http://127.0.0.1:8000/api \
  --engine qwen-mlx \
  --analysis-profile balanced \
  --limit 1 --once
```

## Analysis queue APIs

```bash
curl "http://localhost:8000/api/analysis/jobs?status=pending&limit=5"
```

```bash
curl "http://localhost:8000/api/analysis/stats"
```

Core endpoints:

- `GET /api/analysis/jobs`
- `POST /api/analysis/jobs/{media_id}/claim`
- `POST /api/analysis/results/{media_id}`
- `POST /api/analysis/heartbeat/{worker_id}`
- `GET /api/analysis/stats`

## Example API calls

```bash
curl "http://localhost:8000/api/map/points?media_type=image&country=Scotland"
```

```bash
curl -X POST "http://localhost:8000/api/search/query" \
  -H "Content-Type: application/json" \
  -d '{"query":"Show hiking photos in Scotland","limit":12}'
```

## Example queries

- Show hiking photos in Scotland
- Find sunset photos near the sea
- Show the videos where we were sailing
- Find pictures of my black cat
- Show photos taken near Glencoe
- Find videos recorded in Japan

## Notes on embeddings and AI metadata

- The live NAS-friendly design keeps the scanner metadata-only and uses Florence-2 on your Mac for rich image metadata.
- Gemini embedding support remains available for search if you explicitly enable it, but it is no longer required for image metadata extraction.
- The default backend embedding mode is still deterministic so the stack remains runnable without external API keys.

Private conversational search setup and examples: [Natural-language search](docs/NATURAL_SEARCH.md).
