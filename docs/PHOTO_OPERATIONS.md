# Photo operations

The PhotosLibrary grid and photo viewer share selection and action controls. A circle selects a photo, Shift-click extends a range in the loaded grid, and a day-header check selects that day's loaded items. Operations are limited to 200 items per request. Selection remains available in an album's photo overview. Bulk favourites remain in the browser, consistent with the existing favourites view.

Single-photo controls: share protected site links, edit photos, zoom/pan, favourite, download original, show information, move to Bin/restore, select, add to an album, and browser printing. Mobile keeps secondary actions in the More menu.

The editor works locally in the browser. Tools include crop ratios/freeform crop position and size, rotate/flip/straighten, light/colour controls, suggestions, seven filters, original comparison, and pen markup with undo/clear. Tone controls are local approximations; HDR effect is tone adjustment of the existing image, not recovery of missing HDR sensor data. The current export is a JPEG copy from the TV preview, up to 1920 pixels. It downloads a separate copy, leaves original files unchanged, and does not save an edit to the library or embed original EXIF metadata. Video editing and Google's proprietary generative effects are not implemented.

User albums are stored in `photo_collections` and `photo_collection_members`. Adding a photo does not move the file or change its original trip and can associate it with several user albums. Open Albums to find these under Your albums.

Bin is a soft deletion of the index, not physical deletion from drives. Entries set `deleted_at` plus a persistent `metadata_json.photohunting_user.trashed_at` marker. Ingestion preserves this marker instead of resurrecting the item. Restore removes the marker and retains a previous missing-source tombstone if applicable. There is no automatic purge. Source bytes, checksum, source path and Florence ownership fields are unchanged. User actions refresh summaries/totals and invalidate runtime/map snapshots.

ZIP downloads stream originals in approximately 1 MiB chunks without writing a temporary archive to disk. Duplicate basenames get numeric suffixes. Missing originals fail before streaming begins; a drive failure during a download requires retrying.

Share links point to `/?photo=<id>` on the current host, using existing site access control. This does not publish the library or create anonymous public share tokens. When accessed through localhost, the copied link is likewise localhost; use the reachable site address when sharing with family.

Validation: 10 isolated backend tests across operations/map visibility/album pagination, four pixel-adjustment tests, production build/type check, and live desktop/mobile browser checks. Browser verification included range selection, confirmation cancellation, sharing controls, 1080x1080 crop, rotation, 14 adjustment sliders, colour changes, markup stroke/undo, mobile toolbar/editor, and empty Bin. No real library items were trashed or added to test albums during browser checks.
