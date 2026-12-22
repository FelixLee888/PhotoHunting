# iPhone travel import

The iPhone AirDrops selected media to Mac Studio. Review the received files in **Downloads**, then move only the intended photos and videos into the **local Mac Studio inbox**. The Mac Studio reads embedded capture dates and GPS, groups each capture day into one `YYYY-MM-DD Memories` folder (or reuses that day's sole existing folder), copies media to TS-230, verifies SHA-256 checksums, and indexes only the imported files in its local SQLite database. Florence then processes new images through the existing queue. After a successful import, `--apply` re-verifies the NAS copy and removes that file and identical staged duplicates from the Mac inbox. Files without a reliable capture date or with failed imports stay for review; missing GPS alone does not split a day. Nothing deletes the originals on the iPhone.

## One-time setup

1. Keep `/Users/felixlee/PhotoHunting-Inbox` on Mac Studio. The `PhotoHunting-Inbox` link in Downloads is a convenient drop target for reviewed AirDrop files. The importer does **not** watch Downloads or touch unrelated downloads.
2. Turn on AirDrop on iPhone and Mac Studio; use **Contacts Only** rather than Everyone where possible. Both devices need Wi-Fi and Bluetooth and should be nearby. Transfers between devices on the same Apple Account are accepted automatically. See [Apple's AirDrop guide](https://support.apple.com/guide/iphone/use-airdrop-to-send-items-to-nearby-devices-iphcd8b9f0af/27/ios/27).
3. Confirm that `/Volumes/Public/Photo` is mounted on the Mac Studio. The importer refuses to write if the TS-230 share is missing.

## iPhone transfer

Use **Photos > Select > Share > AirDrop > Mac Studio** directly. This is preferable to the `Send to Photo Hunting` Shortcut because the Shortcut's AirDrop action can be blocked by iOS's large-data sharing permission before a transfer begins. The native Photos path does not need that Shortcut permission. For a large trip, send manageable batches and confirm each arrives before sending the next. Apple describes AirDrop as best for a small selection; for a very large library or large videos, use a USB import to Mac Studio instead. See [Apple's AirDrop guide](https://support.apple.com/guide/iphone/use-airdrop-to-send-items-to-nearby-devices-iphcd8b9f0af/27/ios/27).

In Photos sharing options, choose **Current** and keep **Location** enabled to preserve capture data. For complete originals and edit history, **All Photos Data** is available with AirDrop. Confirm with a one-photo/one-video pilot before deleting anything from the iPhone. See [Apple's sharing options](https://support.apple.com/guide/iphone/share-photos-and-videos-iphf28f17237/ios).

If you prefer the existing Shortcut, iOS may require **Settings > Shortcuts > Advanced > Allow Sharing Large Amounts of Data** (on some versions, find Shortcuts under **Settings > Apps**). This grants Shortcuts broader permission to share large selections; it does not improve AirDrop speed. [Apple documents the setting](https://support.apple.com/en-jo/guide/shortcuts/apd961a4fc65/ios).

When AirDrop finishes, review the files in Mac Studio Downloads and move the intended items into the `PhotoHunting-Inbox` link there. Moving within the Mac is local; the scheduled importer then picks them up. Other AirDropped media stays in Downloads until you choose to file it.

## Automatic import on Mac Studio

Install `scripts/com.photohunting.iphone-import.studio.plist` as a user LaunchAgent. It runs `scripts/iphone_import_auto.py` at login and every 120 seconds. The watcher creates a new plan only when the inbox changes, skips unchanged review files, and retries unsettled transfers. Check `logs/iphone-import-studio.log` for the `ready`, `review`, `unsettled`, `cleaned`, and `errors` counts. An unmounted NAS or failed import leaves the inbox copies in place.

For a manual run or to review a planned batch, use:

```sh
cd /Users/felixlee/workspace/PhotoHunting &&
backend/.venv/bin/python scripts/iphone_import.py \
  --inbox /Users/felixlee/PhotoHunting-Inbox \
  --destination /Volumes/Public/Photo \
  --plan "/Users/felixlee/workspace/PhotoHunting/import-plans/$(date +%Y%m%d-%H%M%S)-$$.json" \
  --apply
```

For a manual first run, use the same command **without** `--apply` from the Mac Studio terminal. It prints the manifest path, ready count, review count, and unsettled count. Inspect the JSON; rerun the command with the **same** `--plan` path and `--apply` to copy and index approved groups. Each manual run needs a new plan path. If it reports unsettled files, wait and run it again with a new plan.

The program uses a neutral day label, not AI-invented event names. To use a real event name for a batch, add `--event-name "Italy Holiday"` when generating its plan. Without an explicit event name, it reuses the sole existing named folder for that capture date, even if an old `Memories` folder is also present. If multiple named folders exist, it stages in `Memories` rather than guessing. An alias can route later dates into a multi-day trip. Alternatively, edit a reviewed item's `folder` in the saved JSON to an appropriate `YYYY-MM-DD Event Name` and set `review_reason` to `null` before applying. Never change `source`, `size`, `mtime_ns`, or `sha256`; the importer rejects changed source files. Video clips lacking a reliable embedded date remain for review. For DJI videos, a filename's local clock is used only if it aligns with embedded time to within two minutes of a whole-hour timezone offset. Installing `ffprobe` later improves QuickTime video extraction; the importer also tries macOS Spotlight metadata. The private `import-plans/completed.json` ledger records verified copies and supports safe cleanup on a retry; it does not replace a separate backup. `--no-index` leaves the inbox untouched.

## Consolidating older city folders

`scripts/consolidate_iphone_days.py` creates a dry-run JSON plan of importer-marked `YYYY-MM-DD <City> Visit` media. With `--apply` and the same plan, it moves those files into `YYYY-MM-DD Memories` without overwriting filename collisions, updates the local media IDs' paths and the importer ledger, and keeps database and ledger backups next to the plan. It does not touch manually named trips. The scheduled importer should be paused while applying the plan; it is safe to rerun the same plan if interrupted.

## Naming reviewed days and multi-day trips

New days initially stage under a neutral `YYYY-MM-DD Memories` name. The hourly Mac Studio `com.photohunting.iphone-auto-title.studio` job waits at least 24 hours after the latest import for that day, then gives it a conservative location-based title if the GPS/location evidence is strong. It leaves ambiguous days in `Memories` for review. It does not infer activities such as hiking or sailing. The job keeps the seven newest auto-title SQLite backups and leaves manual migration backups untouched.

Once photos have been reviewed, `scripts/rename_iphone_days.py` accepts a JSON map from those folder names to descriptive, date-prefixed titles. Generate and inspect a plan before rerunning with `--apply`; the migration updates media paths, trip names, importer metadata, and the completed-copy ledger, with backups beside the plan. `scripts/2026_import_title_map.json` and `scripts/2026_december_import_title_map.json` record the reviewed 2026 names, including the merged 25-26 November Wakayama hike. Only importer-marked folders are eligible; manually named trips are not changed.

For a multi-day folder, put later capture dates in `import-plans/day-folder-aliases.json` on Mac Studio. The file maps a date to its shared folder, for example `{"2026-11-26": "2026-11-25 Wakayama Multi-Day Hiking"}`. The automatic importer reads this file when creating a new plan, so later arrivals from that date join the existing trip. Keep the alias file with the importer ledger and include it in Mac Studio backups. The importer does not infer activity names from unanalysed photos; review new days before assigning a descriptive title.

AirDrop transfers copies, not a verified backup of the entire phone library. After the NAS copy and index succeed, retain the iPhone originals until you have checked the album and a separate NAS backup. A failed copy or database write leaves its staged file in the local inbox; rerun with the same plan to resume. Keep the Mac Studio and NAS on the private LAN, and do not expose SMB or SSH to the public internet.
