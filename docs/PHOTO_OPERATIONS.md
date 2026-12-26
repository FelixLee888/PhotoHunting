# Photo operations

The PhotosLibrary grid and photo viewer share selection and action controls. A circle selects a photo, Shift-click extends a range in the loaded grid, and a day-header check selects that day's loaded items. Operations are limited to 200 items per request. Selection remains available in an album's photo overview. Bulk favourites remain in the browser, consistent with the existing favourites view.

Single-photo controls: share protected site links, edit photos, zoom/pan, favourite, download original, show information, move to Bin/restore, select, add to an album, and browser printing. Mobile keeps secondary actions in the More menu.

The editor works locally in the browser. Tools include crop ratios/freeform crop position and size, rotate/flip/straighten, light/colour controls, suggestions, seven filters, original comparison, and pen markup with undo/clear. Tone controls are local approximations; HDR effect is tone adjustment of the existing image, not recovery of missing HDR sensor data. The current export is a JPEG copy from the TV preview, up to 1920 pixels. It downloads a separate copy, leaves original files unchanged, and does not save an edit to the library or embed original EXIF metadata. Video editing and Google's proprietary generative effects are not implemented.

User albums are stored in `photo_collections` and `photo_collection_members`. Adding a photo does not move the file or change its original trip and can associate it with several user albums. Open Albums to find these under Your albums.

**Move to Bin** is reversible soft deletion, not physical deletion. Entries set `deleted_at` plus a persistent `metadata_json.photohunting_user.trashed_at` marker. Ingestion preserves this marker instead of resurrecting the item. Restore removes the marker and retains a previous missing-source tombstone if applicable. Moving/restoring leaves source bytes and Florence ownership unchanged. There is no automatic purge.

**Delete permanently:** open Bin, select individual photos/videos (or use Select photos for the loaded selection), choose **Delete permanently**, review filenames/count and type `DELETE` in the confirmation dialog. This unlinks the selected original files from the local/NAS photo drive and **cannot be undone**. It does not remove other copies, companion JSON files or folders. There is deliberately no one-click Empty Bin.

`POST /api/media/operations/permanent-delete` requires `{ "ids": [...], "confirmation": "DELETE" }` (1–200 IDs). Only user-trashed items qualify; claimed worker jobs block deletion. Paths must be beneath configured `MEDIA_ROOTS`, with source-path mappings applied. Directory-descriptor traversal rejects symlinks below the configured root and non-regular files; changed size/mtime, missing parent/drive and permission errors are refused. A missing leaf under an existing parent can finalize a retry. The endpoint returns successful `ids` and per-item `failures`; disk operations are not batch-atomic and failures stay in Bin. A write lock prevents concurrent restore during unlink.

Successful deletions retain a non-restorable `permanently_deleted_at` index tombstone (not the file), remove face detections, refresh person counts and library summaries, and invalidate runtime/map caches. Ingestion skips these tombstones and does not reuse them for moved duplicate files. The dialog reports partial failures without claiming that already-unlinked files can be restored.

ZIP downloads stream originals in approximately 1 MiB chunks without writing a temporary archive to disk. Duplicate basenames get numeric suffixes. Missing originals fail before streaming begins; a drive failure during a download requires retrying.

Share links point to `/?photo=<id>` on the current host, using existing site access control. This does not publish the library or create anonymous public share tokens. When accessed through localhost, the copied link is likewise localhost; use the reachable site address when sharing with family.

Validation: backend suite112 tests passed, including16 photo-operation tests covering temporary-file permanent deletion, mandatory confirmation, Bin-only eligibility, changed/outside-root sources, symlinks/folders, worker claims, NAS mappings, partial failure and retry. Production build/type check passed. Live Bin verification selected an existing item, opened the confirmation, verified deletion was disabled without `DELETE`, cancelled and cleared selection. **No real library files were deleted during verification.**
