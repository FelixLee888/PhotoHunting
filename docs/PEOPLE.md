# Local faces and named people

PhotoHunting detects and clusters faces locally on the Mac Studio. It uses InsightFace `buffalo_l` (SCRFD detection and ArcFace 512-dimensional embeddings) through `onnxruntime` on CPU, inside the existing `.venv-qwen-mlx` worker environment. Photos and face embeddings are not sent to a cloud model.

## How it works

- The Qwen4 worker runs face detection independently of caption-image downsampling (up to 2048 pixels), then locally verifies each face crop as a photographic human using Qwen. Comics, anime, toys, statues, animals and uncertain crops are excluded. Detection requires score >=0.6 and a minimum 32-pixel face side at detection resolution. This reduces false positives, but is not a perfect classifier. The backend stores `faces_json` in `face_detections` and clusters them into anonymous `people` using cosine similarity (default threshold `0.5`, configurable with `FACE_MATCH_THRESHOLD`).
- Re-analyzing an image replaces that image's face detections transactionally. Empty clusters are removed; existing clusters keep their centroid and any user-assigned name.
- People are **never named automatically**. In **Photos → People**, select a face cluster and assign a name (max 80 characters), rename it, clear the name, merge a duplicate cluster into another, or delete a cluster. Deleting a cluster removes its face detections but never deletes photos.
- Selecting a person opens that person's photos through `POST /api/search/query` with `person_ids`. Typing a named person in the normal search box also filters by that person (whole-word, case-insensitive, longest names first) and removes the name from the remaining keyword text. Names can be combined with keywords and filters.
- Person cards use `/api/people/{id}/preview`: an EXIF-oriented square crop taken from the original photo **before** resizing, cached up to 384px at JPEG quality 93. It selects a larger high-confidence face rather than magnifying the 480px full-photo preview. Missing originals fall back to another photo in the cluster; Bin photos are excluded. No stretching of normalized axes or synthetic detail. Truly tiny/out-of-focus original faces can still lack detail.

## Backfill existing photos

Images analyzed before face detection was enabled have `faces_processed_at = NULL` and are exposed through `GET /api/analysis/faces/pending`. Run the face-only backfill explicitly when ready. It does not regenerate captions, but now loads Qwen for human/nonhuman crop verification by default. **Pause the main Qwen worker between jobs first**, and resume it afterward; do not load two copies concurrently.

```bash
cd /Users/felixlee/workspace/PhotoHunting
.venv-qwen-mlx/bin/python scripts/backfill_faces.py \
  --api-base-url http://127.0.0.1:8000/api \
  --source-path-map /share/TS228_Multimedia/Photo=/Volumes/Multimedia/Photo \
  --source-path-map /share/Public/Photo=/Volumes/Public/Photo \
  --dry-run --max-items 5
```

Remove `--dry-run`/`--max-items` for a full run, or pass `--sleep-seconds` to limit load. The script is resumable: completed rows get `faces_processed_at` and are skipped; failed images remain pending for retry. Without `--source-path-map`, it downloads image streams from the API.

Set `PHOTOHUNTING_FACE_ANALYSIS_DISABLED=1` for the worker to skip local face analysis entirely. Failures leave the image pending so backfill can retry.

### Review older false positives

`scripts/backfill_faces.py --review-existing` lists only images already containing face detections and verifies their stored crops. It removes only explicitly NONHUMAN detections using `/api/analysis/faces/{media_id}/review`, retaining uncertain existing faces for manual review. It does not reassign remaining faces, names, or person IDs, regenerate captions, or modify originals. Back up face metadata first and pause the main Qwen worker. Review is bounded to existing face photos, not the whole library.

## APIs

- `GET /api/people` — list clusters (`named_only`, `min_faces`, `q`, `limit`, `offset`); response includes `people`, `total`, `named_total`, `unnamed_total`.
- `GET /api/people/{id}` — cluster detail.
- `PATCH /api/people/{id}` — `{ "name": "Alice" }` or `{ "name": null }` to remove the name.
- `POST /api/people/{id}/merge` — `{ "source_id": "..." }` merges source into target and keeps target's name.
- `DELETE /api/people/{id}` — delete cluster and its face detections; photos stay.

The People page supports selecting multiple cards, selecting all currently loaded cards, clearing the selection, and **Delete selected** with confirmation. Selection clears when search, scope, or sort changes. Bulk deletion uses serial requests; if a request fails, deletion stops and the remaining people stay selected for retry. Original photos are never deleted by this action.
- `GET /api/analysis/faces/pending` — pending backfill jobs (`after_id`, `limit`).
- `GET /api/analysis/faces/pending?with_faces=true` — existing face jobs with stored detections for review.
- `POST /api/analysis/faces/{media_id}/review` — `{ "rejected_face_ids": [...] }` removes only those detections belonging to this media; preserves surviving identities.
- `GET /api/people/{id}/preview` — original-resolution cached face crop.
- `POST /api/analysis/faces/{media_id}` — replace an image's face detections without re-running VLM analysis.

## People tags on individual photos

The photo viewer shows detected people's saved names below the photo. Select that
label or **Photo information** to open **People in this photo**. **Remove tag**
asks for confirmation and removes only that person's face detections from the
current photo. Other people, other photos, originals, and saved names are
unchanged. Counts, cover photos, and person search update immediately. Unnamed
people are shown as **Unnamed person**. Re-running face analysis can detect and
tag faces again.

**Show tags** overlays face boxes and names directly on the photo; **Hide tags**
turns them off. Boxes follow the displayed image through resizing, letterboxing,
and zoom. Select **×** beside a name and confirm to remove just that face tag,
including when the same person was detected more than once. Showing tags pauses
the slideshow. Unprocessed photos display **Face analysis pending** rather than
inventing face locations or identities.

- `GET /api/media/{media_id}` includes `tagged_people` (`id`, `name`, `face_count`),
  separate from the legacy AI-generated `people` descriptions.
- `DELETE /api/media/{media_id}/people/{person_id}` removes that photo's tag and
  returns the remaining tags. Repeating the removal is safe. Bin photos must be
  restored before editing their tags.
- Each `tagged_people` entry also includes `faces` (`id`, normalized `bbox` in
  `[left, top, width, height]` format). No face embeddings are exposed.
- `DELETE /api/media/{media_id}/faces/{face_id}` removes only that face detection
  on that photo and returns the remaining person tags and face boxes.
