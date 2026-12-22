# Building and landmark recognition

The `com.photohunting.florence.studio` worker currently runs Qwen MLX. Its balanced/full profiles now identify visible buildings, monuments, bridges, religious sites, archaeological sites and natural landmarks. No additional service or cloud photo upload is involved. The legacy Florence engine continues to provide captions/OCR/object descriptions; its metadata-name matching is not new visual landmark discovery.

## Results

- `objects_json`: image-level object labels, without detection boxes.
- `tags_json`: objects/building types, architectural features and high-confidence candidate names, indexed by existing search/embeddings.
- `ocr_text`: readable image text. Full mode also performs dedicated OCR.
- `scene_json.visual_identification`: schema, building types, architectural features and at most two named public-landmark candidates with two visible supporting features, model-reported confidence and `status: unverified`. Confidence is not externally calibrated or verified.

New candidates deliberately do not enter `landmarks_json` or `place_hint`: existing backend versions promote those fields into location metadata. The worker does not change GPS, confirmed place/landmark names, capture dates, original image files or folder names. Medium/low-confidence names remain in review metadata rather than search tags. No location hints or filenames are included in the recognition prompt.

Balanced mode uses one structured generation pass. Malformed/truncated JSON triggers a caption-only fallback; missing evidence or invalid candidate fields are discarded. `fast` remains caption-only. Captions and generic building descriptions can still contain model errors. Named candidates require review before any geotagging or folder rename.

## Rollout and checks

The Qwen analysis version now ends in `landmarks-v2`. The live balanced worker was drained at an idle boundary with zero claims, checked on three read-only library photos, and resumed. Completed photos are not automatically requeued: normal pending/failed processing continues. An intentional historical backfill should be separately scoped; do not enable a library-wide reprocess just to test a prompt.

The live model pilot proposed Machu Picchu with supporting features, described a moai without guessing its exact site, and returned cathedral/building architecture without inventing a name. This small pilot is a functional check, not a recognition accuracy benchmark. Local results: `logs/landmark-recognition-pilot.json`. Deployment log: `logs/landmark-worker-deploy.log`.

Validation: `scripts/test_visual_identification.py`, `scripts/test_florence_worker.py`, and `backend/tests/test_analysis_queue.py` cover unseen names, confidence/evidence validation, malformed output fallback, fast-mode compatibility, storage/search, and preservation of missing or reviewed locations.

Canon 2001–2013 deeper review is opt-in via PHOTOHUNTING_DEEP_REVIEW_IDS (JSON list of media IDs). Selected Qwen jobs use a 2048px image and one consolidated 1024-token structured generation that asks for a 3–4 sentence detailed factual caption plus readable image text directly, replacing the earlier separate full-image OCR, four overlapping OCR crops, and dense-caption generations. Output records deep_review schema, `ocr_crops: 0` and `gps_auto_apply=false`; vision features are cached if a job needs another pass. Model candidates remain unverified. Other photos retain their existing profile. Batch audit and queue manifests live under import-plans/canon-location-review-20261220. User-confirmed city/province assignments include representative coordinates and large positioning-error radii; province assignments do not imply a known city or camera position.
