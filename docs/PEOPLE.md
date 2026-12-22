# Local faces and named people

PhotoHunting detects and clusters faces locally on the Mac Studio. It uses InsightFace `buffalo_l` (SCRFD detection and ArcFace 512-dimensional embeddings) through `onnxruntime` on CPU, inside the existing `.venv-qwen-mlx` worker environment. Photos and face embeddings are not sent to a cloud model.

## How it works

- The Qwen4 worker runs face detection on the same prepared image it analyzes and submits `faces_json` with the normal analysis result. The backend stores detections in `face_detections` and clusters them into anonymous `people` using cosine similarity (default threshold `0.5`, configurable with `FACE_MATCH_THRESHOLD`).
- Re-analyzing an image replaces that image's face detections transactionally. Empty clusters are removed; existing clusters keep their centroid and any user-assigned name.
- People are **never named automatically**. In **Photos → People**, select a face cluster and assign a name (max 80 characters), rename it, clear the name, merge a duplicate cluster into another, or delete a cluster. Deleting a cluster removes its face detections but never deletes photos.
- Selecting a person opens that person's photos through `POST /api/search/query` with `person_ids`. Typing a named person in the normal search box also filters by that person (whole-word, case-insensitive, longest names first) and removes the name from the remaining keyword text. Names can be combined with keywords and filters.
- The UI renders each person card cropped around `cover_bbox` from `cover_media_id`; no separate face thumbnails are generated.

## Backfill existing photos

Images analyzed before face detection was enabled have `faces_processed_at = NULL` and are exposed through `GET /api/analysis/faces/pending`. Run the face-only backfill explicitly when ready (it does not re-run the VLM):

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

## APIs

- `GET /api/people` — list clusters (`named_only`, `min_faces`, `q`, `limit`, `offset`); response includes `people`, `total`, `named_total`, `unnamed_total`.
- `GET /api/people/{id}` — cluster detail.
- `PATCH /api/people/{id}` — `{ "name": "Alice" }` or `{ "name": null }` to remove the name.
- `POST /api/people/{id}/merge` — `{ "source_id": "..." }` merges source into target and keeps target's name.
- `DELETE /api/people/{id}` — delete cluster and its face detections; photos stay.
- `GET /api/analysis/faces/pending` — pending backfill jobs (`after_id`, `limit`).
- `POST /api/analysis/faces/{media_id}` — replace an image's face detections without re-running VLM analysis.
