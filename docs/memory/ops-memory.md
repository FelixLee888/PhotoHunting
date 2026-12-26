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

- Run the default Qwen4 MLX worker in a dedicated `.venv-qwen-mlx` virtualenv.
- Keep its dependency set pinned to `scripts/requirements-qwen-mlx.txt` (requires `mlx-vlm>=0.8.6` for the Qwen4 oQ4e-mtp checkpoint, MTP speculative decoding, and vision feature cache).
- Keep the legacy Florence engine in its own `.venv-florence` environment with `scripts/requirements-florence.txt`.
- If worker degrades over long runs:
- validate heartbeat/results endpoints
- check backend logs for 5xx and lock issues

## 2005 South America itinerary review (20 December 2026)

- Completed 70 folder refinements for 4,934 JPEGs under `/Volumes/Public/Photo/2005`; old `South America Trip` placeholders removed. Reviewed 493 representative photos, not every image individually.
- Source: `/Users/felixlee/Downloads/(V2.0) Travel South American(Summary).xls`, Trip Summary!A3:I33 plus public-place lists. The itinerary is planned, and actual photo landmarks override conflicting dates. Source workbook unchanged.
- Added 127 inferred approximate geotags and preserved 102 prior tags (229 total). Do not propagate one point to an entire day. Unknown Andean canyon trek (29 March–3 April), villages and coastal wetlands remain without GPS. Later photos show Lima/Paracas rather than planned Huaraz; 18 April naming uses Toronto stopover context without GPS.
- Artifacts and full verification: `import-plans/2005-itinerary-review/REPORT.md`, `renamed-folders.csv`, `verification.json`, photo-specific receipts and saved rename plan. Original edited JPEGs: `/Volumes/Public/PhotoHunting-MetadataBackups/2005-itinerary-review/media`.
- All 4,934 capture dates and AI records verified unchanged. All 127 edited original backups passed SHA256 checks and embedded date/GPS read-back. No remaining naming reservations. Florence continued completing photos; no process restart. Reviewed daily titles saved in `import-plans/confirmed-trip-titles.json`.

## Visual building/landmark recognition (20 December 2026)

- Active Qwen balanced worker now uses `qwen4-35b-a3b-4bit-balanced-landmarks-v2`: one structured image pass for caption, object labels, building types, architecture, readable signs and public-landmark candidates. Implementation: `scripts/visual_identification.py`, `scripts/florence_worker.py`.
- Candidate evidence and model-reported confidence are under `scene_json.visual_identification`, always unverified. High-confidence candidate names and architectural terms are search tags. New candidates must NOT enter `landmarks_json` or `place_hint`, because current backend promotes those into location fields. No automatic GPS, location, folder or embedded-metadata changes.
- 23 worker/backend tests passed. Three read-only photo pilots returned structured results: Machu Picchu proposed; moai described without guessing exact site; cathedral architecture described without a named-building guess. Pilot is functional validation, not a calibrated accuracy benchmark. See `logs/landmark-recognition-pilot.json` and `docs/LANDMARK_RECOGNITION.md`.
- Drained old worker at zero outstanding claims, briefly ran pilot, then resumed launch agent. Confirmed new-version completed jobs through live API/database. No backend restart. Pending/failed jobs continue; completed photos are not automatically reprocessed.

## Globe performance and zoom detail (20 December 2026)

- Live `/map/` now uses a cached base canvas and animated highlight overlay, precomputed unit-vector projection, viewport/backface culling, marker sprites, and throttled zoom UI updates. No full map redraw while stationary.
- Detail scales: world <1.8x, regional 1.8–4x, detailed >=4x; lower detail/pixel ratio during interaction, sharper render after settling. New public-domain Natural Earth 5.1.2 assets are lazy-loaded locally. Max manual zoom is 12x; tour focus remains 3.45x.
- Seven geometry/gesture tests plus production build passed; live browser checked desktop and 390x844 layouts, drag/wheel, all detail levels and stationary cache behavior. No backend/AI-worker restart. See `docs/GLOBE_PERFORMANCE.md` for limitations and data provenance.

2026-12-21: Switched Qwen4 worker to `mlx-community/Qwen4-35B-A3B-oQ4e-mtp` (mixed-precision 4-bit with bundled MTP head, trust_remote_code enabled) on `mlx-vlm>=0.8.6`. Worker auto-loads bundled MTP speculative decoding, enables `VisionFeatureCache` across repeated questions on the same prepared image, and consolidates deep landmark review from 7 sequential generations to one 2048px structured pass requesting detailed caption + OCR. External drafter supported via `--qwen-draft-model` / `PHOTOHUNTING_QWEN_DRAFT_MODEL` for optional DFlash2. Analysis version becomes `qwen4-35b-a3b-oq4e-mtp-balanced-landmarks-v2`. Pending/failed jobs continue; completed photos not reprocessed.

2026-12-20: Photos keyword results now default to newest capture date before pagination, with newest/oldest/relevance UI. Added private natural-language search using separate .venv-search-mlx and loopback Qwen3-1.7B-4bit service on 8001 (LaunchAgent com.photohunting.search-intent.studio). Structured validated filters, continent/country AND subject, contextual follow-ups and local-rule fallback. No migration; Florence/Qwen image process left running. See docs/NATURAL_SEARCH.md.

2026-12-20: Fixed natural search interpreting "cat in black color" as city "black color". Appearance normalization now retains explicit color terms even if local AI omits them, supports color/colour and grey/gray, and preserves actual location names such as Black Rock. Added eight regression cases (24 search tests pass). Reloaded only query service/backend; photo-analysis worker unchanged.

2026-12-20: Tightened cat/dog color searches to require color-to-animal relations in captions/dense descriptions rather than independent color/animal terms across metadata. Explicit appearance queries remove conflicting model color terms. Single-color requests exclude explicit mixed-color prefixes/predicates. 34 search tests pass; backend reload only, Florence remains untouched.

2026-12-20: Added lazy cached JPEG previews for video media, using packaged imageio-ffmpeg (backend dependency) when no system FFmpeg exists. Shared card thumbnail URLs now cover videos; PhotosLibrary no longer suppresses them, and player uses poster fallback. Standard 480px and TV 1920px variants, no upscaling, single CPU decode semaphore, timeout/failure cooldown, short-clip first-frame fallback. Five preview tests and TS/build pass. Real IMG_4544.MOV API verified 480x270 / 1920x1080; repeated cache read <0.01s. Browser verified loaded video tile and player poster. Backend gracefully restarted; Florence unchanged.

2026-12-20: Fixed missing New Zealand globe dots: all 995 NZ trip items remain analysis_status=pending; 215 already have GPS. TVMode globe incorrectly requested completed-only media. Removed that analysis prerequisite, moved default persisted snapshot to map-fill-cache-all-status-v15.json, and added persisted TTL expiration so metadata repairs are not permanently hidden across restarts. Explicit status filters remain respected. Four map regression tests/build pass; refreshed global API includes seven NZ cities and browser rotation shows red North Island markers. 780 NZ-trip items still have no GPS; no locations or analysis statuses were fabricated/changed.

2026-12-20: Corrected stale 2026-12-17 Wedding import folder after Takeout capture-date restoration had already repaired embedded/DB dates but left physical paths/trip names unchanged. Verified all 20 checksum-bound sidecars: 5 capture dates 2002-12-31, 15 2004-06-06. Used new scripts/reclassify_takeout_dates.py with worker-safe durable reservations/backup/ledger/companion relocation; split into corresponding 2002/2004 Wedding folders. Saved plan/backups/results in import-plans/wedding-date-reclassification-20261220.*. Eight planning/coordination tests pass. Repair finalizer now reports folder_reclassification_required to surface this separate follow-up step. No fabricated dates or upload-time substitutions.

2026-12-20 completed: Reclassified all 10,280 videos from 2026-12-15 Memories using the repaired capture dates (731 dates across 2015–2024), complementing the 20 Wedding photos corrected earlier. Final report: import-plans/dec15-date-reclassification-20261220.verified.json. All 10,280 DB records and ledger targets verified; capture dates, checksum fields and analysis fields unchanged. Three actual video SHA-256/JSON samples verified; old source folder removed; zero naming reservations remain. Six unindexed filesystem filename collisions were disambiguated without overwriting files. Adopted 557 verified same-date title refinements made by the hourly naming job between stopped runs. Added saved-plan collision/title recovery, scoped worker ledgers, bounded DB busy waits and retries. Four-way NAS moves caused measured metadata latency of 1.771s versus 0.044s with only that job paused (Florence kept running); single-mover mode used to finish. Fourteen planning/coordination/consolidation checks pass. Album summaries/totals refreshed and backend gracefully reloaded. Live API confirms P1010119 capture date 2002-12-31 and relocated Jeju video date 2017-11-09; its portrait thumbnail returns 200. Florence remains PID 25223 with successful results/heartbeats. Database and ledger backups retained.

2026-12-20: Canon EOS 2001–2013 missing-GPS audit found 10,383 photos (12,470 all-Canon including compacts). Audit/queue/deep-ID manifests under import-plans/canon-location-review-20261220. Queued 7,485 completed legacy analyses for upgrade while preserving old captions, active claims and existing GPS; another 178 completed balanced analyses queued for deep review activation. Existing pending photos continue in normal worker queue. Added opt-in per-ID deep analysis: 2048px, larger structured output, full OCR + four overlapping crops when warranted, separate dense architecture caption; model candidates remain unverified and GPS auto-apply disabled. 17 worker/identification tests pass. Worker reloaded between completed jobs; initial bootstrap raced termination, second bootstrap succeeded. Live first deep job 389777cf04fc4b10b87a02a5cd87cc8b completed with four OCR crops and deep schema in scene_json. Background deep review remains running, not all Canon photos geotagged.

User explicitly confirmed 2007-04-01 上海針灸實習=Shanghai and 2008-06-28 雲南推拿實習=Yunnan. Applied 55 + 155 JPEG geotags with original backups under /Volumes/Public/PhotoHunting-MetadataBackups/canon-confirmed-20261220. City representative point Shanghai 31.23/121.47 radius60km (UNGEGN); province point Yunnan25/101.5 radius500km (GeoNames), no guessed Kunming city/landmark. Embedded GPSProcessingMethod USER CONFIRMED LOCATION, GPSHPositioningError, XMP place/country/region/city and sidecar provenance mark approximation; existing GPS preserved. All210 receipts complete/no deferred. Global map caches expired/backend gracefully reloaded; live verification performed. Specific landmarks/OCR from remaining photos still require independent verification before precise GPS writes.

2026-12-21: Fixed unavailable April2025 Climbing album (93 photos). Indexed paths referenced /share/Public/Photo/2025/2025-03-31 Climbing, while actual NAS folder is 2025-03-31 Bouldering. Verified SHA-256 for all93 current files before changing references. Saved original database rows and repair report under import-plans/album-path-repair-20261221. Updated source paths/trip name, preserved timestamps/checksums/AI fields, refreshed old/new trip summaries and gracefully reloaded backend cache. Cover8b3735aa84f145a2a79c2a91c4a3eb63 HEIC preview returns JPEG480x360 HTTP200; second preview HTTP200. Date-filtered album API returns Bouldering count93 latest2025-04-11. No photos moved or rewritten in this repair.

2026-12-21: Fixed misleading "60 trips and moments" count. PhotosLibrary fetched only60 image albums and displayed array length as library total. Added offset paging to /api/media/trips after full normalized merge/sort/date filtering, with a shared full-list cache; no page-boundary alias duplicates. Frontend fetches pages500, reports grouped total and renders60 cards initially with Load more albums. Raw DB2830 image trip names normalize to2808 grouped albums. Production build and pagination check (>500 items, stable pages, older date filters) pass. Live browser shows2808 total and Load more grows60 to120; live API pages verified. Video-only albums remain outside the existing image-album view.

## 2026-12-21 — Shared-shell Three.js tag explorer

- `/explore/?view=word-cloud` now renders PhotosLibrary with the tags section selected, including the same desktop sidebar and mobile drawer as Photos/Albums. The old advanced dashboard remains available at `/advanced/`.
- Added lazy-loaded Three.js/OrbitControls/CSS2D tag sphere: drag rotation, pinch/wheel zoom, reset, clickable and keyboard-accessible tag labels. Render only on control/selection/resize changes; cap pixel ratio and dispose GPU/DOM resources on unmount.
- TagExplorer loads up to 300 word-cloud entries, shows top 64 spatially, supports text filtering and list mode, and fetches eight newest photo previews for a selected word. View-all returns to library search; preview photos open the existing viewer. Mobile selection scrolls the preview into view. WebGL failure leaves the tag directory available.
- Installed `three` and `@types/three`; added advanced route to static postexport copying.
- Validation: production build/types passed and exported. Live browser verified canvas, tag click, eight previews, drag changed label projection, list mode, tag filtering, view-all navigation, preview viewer, mobile drawer, 390px layout without overflow, and selected mobile preview visible at y=84. Browser console had no errors. Florence worker untouched.

## 2026-12-21 — Photo selection, editor and recoverable Bin

- Added shared single/bulk action controls in PhotosLibrary and viewer/album overview: selection/range/day/loaded (max200), favourites, share links, persistent user albums, streamed ZIP, information, zoom, Bin and restore. Mobile secondary actions use More. Shared `/?photo=id` links open a photo directly under existing auth.
- Added `PhotoEditor` crop/rotate/flip/straighten, light/colour/tone, local presets/filters, original comparison and pen markup/undo. Exports a downloaded JPEG copy from TV preview (max1920px); no original edits, no library replacement, no generative AI. See docs/PHOTO_OPERATIONS.md.
- New service `photo_actions.py`, operations routes before dynamic media ID route. `deleted_at` plus preserved `photohunting_user.trashed_at` prevents ingestion resurrecting Bin entries; restore retains prior tombstone. Worker fields/checksum/path untouched. Separate collections tables keep original trips unchanged. ZIP streams bounded chunks, no temp ZIP. Existing auth middleware covers mutations.
- Fixed empty-library materialized totals SUM -> COALESCE after tests exposed deleting all active photos. Bin changes refresh summaries/totals and invalidate generated map cache.
- Validation:10 backend tests passed (operations/map visibility/trip paging),4 pixel tests, production build and export passed. Desktop and390px browser checks passed incl selection3 viaShift, delete confirmation canceled, crop1080square,14 adjustment sliders, visible warm effect, mobileactions, markup+undo, emptyBin. Browser console no errors. No real user items deleted or test albums created. Only backend was gracefully reloaded; Florence process untouched.
- User asked about Qwen replicating AI effects. Checked official Qwen-Image-Edit docs: separate image editing model, not current Florence Qwen vision model. Machine reports Apple M5 Max,64GiB unified RAM,584GiB disk available. No image editing model downloaded/started; performance/concurrency still require benchmark. Chrome connector was listed but could not open windows (Owl limitation), used in-app browser for PhotoHunting verification.

## 2026-12-21 — Filter portability and date-group deselection fixes

- Replaced all PhotoEditor Canvas2D.filter use with direct `applyColourFilter` pixel processing for colour presets plus brightness/contrast/saturation. Preview and downloaded JPEG share the same pixels; avoids limited browser support. Warm/Cool now use explicit visible white balance. Seven adjustment tests pass, build/type check/export passed. Live browser verified warm and monochrome changes, no console errors. Original files unchanged.
- Date-group check now toggles: fully selected group removes only its members; partial/unselected group adds its members within200 limit. Accessible label and aria-pressed reflect the selected state; selected check is blue. Browser verified12selected ->26 across2dates ->14 when first date deselected ->0 after second date. Build/export passed.

## 2026-12-21 — Qwen image-edit installation and model comparison

- User explicitly requested install/try Qwen and then comparison with FLUX.2klein9B and Qwen-Image2.1. Installed isolated `.venv-image-edit` with mflux0.25.0,mlx0.32.5/Python3.12. Downloaded `mflux-community/qwen-image-edit-2511-mflux-q4` revision3c74aab7dd79e6a8148c329cbca78c00c049ec3b (~29GB) into ignored data/image-edit/models. Added pinned requirements, offline one-shot runner and monitored trial script. No web-editor integration.
- Input: copied1920preview of IMG_4543.JPG, downsampled768x432; no source mutation or upload. First simultaneous trial with Florence triggered swap-growth guard (stopped child; peak observed system swap~13.8GB). Guard now polls1s and kills own child after2s graceful timeout; previous20s grace was too slow. MLX allocation cap does not cap all CPU/unified-memory pressure.
- User explicitly approved temporary pause between photos. Controller `/private/tmp/ph-paused-image-trial.py` waited for zero claimed jobs forFelixsMacStudio-qwen4-mlx, booted out service, ran trial, and restored exact existing LaunchAgent plist in finally. Receipt saved. OriginalworkerPID32929 stopped only betweenjobs. Service restarted/running and claimedCRW_7201.jpg after model completion. Verify completion/progress as needed; worker environment/config unchanged.
- Isolated model trial:20steps,512x288,seed42,guidance2.5,32GiB MLX cap,lowRAM/cache512MiB. Completed37.61s,peakMLX27.51GiB (MFlux reports29.54GBdecimal), no guard stop. Output enhanced.png plus runJSON/inference.log/resource-monitor.json/Florencepause receipt in data/image-edit/trials/20261221-sunset. comparison.jpg side-by-side.
- IMPORTANT fidelity finding: output materially moved sun and wing/framing despite preservation prompt; do not present as a faithful enhancement or auto-apply to user photos. Original remains untouched. No broad model-quality winner inferred from this one low-resolution run.
- Official comparison sources: FLUX.2klein9B has9Bvisual+8Btextencoder,4-stepdistillation,NCL; Qwen2511 editing-focused/Apache2.0; newerQwenImage2.1 unified7Bvisual,masks/annotations/RGBA/up-to10refs,base40steps,QwenResearchlicence (notApache). Qwen2.1PE-I2I is a prompt rewriting VLM, not the image-generation checkpoint. Other model weights were not installed. MFlux0.25 runtime supports all, but no other benchmarks performed.

## 2026-12-22 — Local faces and named people

- Added local only InsightFace `buffalo_l` (SCRFD + ArcFace 512-d) on CPU in `.venv-qwen-mlx`; worker submits `faces_json` with normal analysis results and can be disabled with `PHOTOHUNTING_FACE_ANALYSIS_DISABLED=1`. Existing DB gets `people`, `face_detections`, and `media_items.faces_processed_at` via startup `ensure_face_schema()`; `FACE_MATCH_THRESHOLD` default `0.5`.
- Backend replaces faces per media transactionally, clusters by online cosine centroid with cached numpy matrix, supports merge/delete/rename, and exposes `/api/people*` plus face-only `/api/analysis/faces*` endpoints. Names are user-confirmed only; duplicate names allowed; no automatic naming.
- Search accepts `person_ids` OR facet and `person`, and recognizes named people in free-text queries (whole-word, longest-first) while stripping the name from residual keyword matching. Frontend **Photos → People** explorer supports person cards with CSS face crops, naming/rename, merge/delete, and click-to-filter photos. `frontend/out` rebuilt.
- Backfill script `scripts/backfill_faces.py` is resumable and uses the face-only API. Run explicitly after restart; do not assume completed photos were reprocessed.
- Validation: backend 98 tests, worker 15 tests, frontend 14 node tests, `tsc --noEmit`, production build/export passed. See `docs/PEOPLE.md`.

## 2026-12-22 — People preview quality and nonhuman filtering

- Replaced CSS enlargement of 480px full-photo previews (severe blur/distortion for small faces) with `/api/people/{id}/preview`: crop EXIF-oriented originals first, square padded crop, select larger reliable face from cluster, JPEG93 up to384px without source upscaling, cached on detection+source revision, exclude Bin photos. Frontend uses normal lazy images. Live browser verified detailed face crops and no console errors.
- New detections use original input independently of caption downsampling, >=0.6 detection confidence and >=32px face side at detection resolution. Qwen verifies each crop as HUMAN/NONHUMAN/UNCERTAIN; cartoons/comics/anime/toys/statues/animals and uncertain new crops do not enter People. All inference remains local; extra crop inference has runtime cost.
- Existing cleanup uses `backfill_faces.py --review-existing`: stored face crops, preserve uncertain detections, remove only explicit NONHUMAN IDs through scoped `/analysis/faces/{media_id}/review`. Surviving person IDs/names/assignments stay unchanged; no reclustering, photo edits or caption changes.
- Launched bounded existing-face cleanup with automatic worker restoration; between-job pause and face-table backup at `import-plans/face-human-review-20261222/before.json`, audit log `review.log`. Main worker is temporarily paused while the same model reviews faces, then automatically resumes with the new filter. Check completion before reporting totals. Full pending-photo backfill was NOT started.
- Backend101 tests, worker17 tests, frontend production build/type checks passed. Face-only backfill now loads Qwen for crop verification by default: do not run concurrently with normal Qwen worker.
- Cleanup completed:309 existing face photos reviewed,66 nonhuman detections removed,467 retained,zero failures. Verified all5 previously named person IDs and names unchanged against backup. Original worker LaunchAgent restored; backend reloaded for final square-crop revision.

## 2026-12-22 — Navigation history and permanent Bin deletion

- Library sections now have static-exportable paths: `/people/`, `/favourites/`, `/memories/`, `/albums/`, `/videos/`, `/trash/`, `/explore/`, `/places/`; old `/map/` remains supported. Section history stores criteria/user album for Back/Forward. Static postexport copies flat HTML to directory indexes for FastAPI direct loads/refreshes. Browser verified People → Favourites → Back → Forward, direct People/Videos loads.
- Bin selection toolbar now offers Delete permanently, separate from Restore. Dialog lists filenames/count, warns original local/NAS files are irreversibly removed, requires exact `DELETE`. No automatic purge or Empty Bin. Partial successes are removed from view; failures stay visible for retry, no Undo for permanent deletion.
- New `/media/operations/permanent-delete` requires explicit confirmation and existing user Bin membership; rejects claimed jobs. Only regular files under configured mapped media roots may be unlinked; NOFOLLOW descriptor traversal blocks symlink escapes, size/mtime guards changed originals. Missing parents/drives fail; missing leaf can safely finalize retry. Each item is committed individually; write lock protects against concurrent restore. Keeps permanent tombstones, removes face detections, refreshes counts/summaries/caches. Scanner excludes permanent tombstones from path resurrection/moved-copy matching.
- Validation: backend112 tests passed (16 photo operations), production build/type check passed. Backend restarted healthy; live dialog opened with real Bin selection, disabled submit verified, then cancelled/selection cleared. **No real library originals deleted by agent.** See `docs/PHOTO_OPERATIONS.md`.
