#!/usr/bin/env python3
"""Plan or file iPhone media from a Mac inbox into the TS-230 photo library.

The default is a dry run. --apply copies, verifies, and indexes media before
removing successfully filed copies from the local inbox. Phone originals are untouched.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.services.gps_geocoder import reverse_geocode_coordinates
from app.services.metadata import (
    IMAGE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    compute_checksum,
    extract_image_metadata,
    extract_video_metadata,
    parse_datetime,
)

try:
    from pillow_heif import register_heif_opener
except ImportError:
    register_heif_opener = None


EVENT_FOLDER = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) [^/\\]+$")
DJI_VIDEO_NAME = re.compile(r"^DJI_(\d{8})(\d{6})_\d+_D\.(?:mp4|mov)$", re.IGNORECASE)
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS


def clean_name(value: str) -> str:
    value = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", " ", value)
    return re.sub(r"\s+", " ", value).strip(" .")[:90]


def day_folder(destination: Path, date: str, event_name: str | None,
               folder_aliases: dict[str, str] | None = None) -> str:
    alias = (folder_aliases or {}).get(date) if event_name is None else None
    if alias:
        if not EVENT_FOLDER.fullmatch(alias) or not alias.startswith(date[:4] + "-"):
            raise ValueError(f"Invalid folder alias for {date}: {alias!r}")
        return alias
    label = clean_name(event_name or "Memories")
    if not label:
        raise ValueError("Empty event name")
    default = f"{date} {label}"
    year_dir = destination / date[:4]
    existing = sorted(
        path.name for path in year_dir.glob(f"{date} *")
        if path.is_dir() and EVENT_FOLDER.fullmatch(path.name)
    )
    named = [folder for folder in existing if not folder.endswith(" Memories")]
    if event_name is None and len(named) == 1:
        return named[0]
    if default in existing:
        return default
    if len(existing) == 1:
        return existing[0]
    return default


def capture_date(metadata: dict, is_video: bool) -> datetime | None:
    if is_video:
        tags = metadata.get("format_tags") or {}
        local_date = tags.get("com.apple.quicktime.creationdate")
        if local_date:
            return parse_datetime(local_date)
    return metadata.get("date_taken")


def dji_local_capture_time(path: Path, embedded: datetime | None) -> datetime | None:
    """Trust a DJI local filename clock only when it matches embedded UTC to the minute."""
    match = DJI_VIDEO_NAME.fullmatch(path.name)
    if not match or embedded is None:
        return None
    try:
        local = datetime.strptime("".join(match.groups()), "%Y%m%d%H%M%S")
    except ValueError:
        return None
    utc = embedded.astimezone(timezone.utc).replace(tzinfo=None) if embedded.tzinfo else embedded
    offset_seconds = (local - utc).total_seconds()
    offset_hours = round(offset_seconds / 3600)
    if abs(offset_hours) > 14 or abs(offset_seconds - offset_hours * 3600) > 120:
        return None
    return local


def mac_video_metadata(path: Path) -> dict:
    """Use Spotlight metadata when ffprobe is not installed on the Mac."""
    try:
        result = subprocess.run(
            ["mdls", "-raw", "-name", "kMDItemContentCreationDate", "-name", "kMDItemLatitude",
             "-name", "kMDItemLongitude", str(path)],
            capture_output=True, text=True, timeout=15, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    values = [value.strip() for value in result.stdout.split("\x00")]
    if len(values) != 3:
        return {}
    parsed: dict = {}
    parsed["date_taken"] = parse_datetime(values[0]) if values[0] != "(null)" else None
    for key, value in (("latitude", values[1]), ("longitude", values[2])):
        try:
            parsed[key] = float(value)
        except ValueError:
            pass
    return parsed


def inspect_file(path: Path, inbox: Path) -> dict:
    video = path.suffix.lower() in VIDEO_EXTENSIONS
    metadata = extract_video_metadata(path) if video else extract_image_metadata(path)
    fallback = mac_video_metadata(path) if video and (
        not metadata.get("date_taken") or metadata.get("latitude") is None or metadata.get("longitude") is None
    ) else {}
    taken = capture_date(metadata, video) or fallback.get("date_taken")
    if video:
        taken = dji_local_capture_time(path, taken) or taken
    latitude = metadata.get("latitude") if metadata.get("latitude") is not None else fallback.get("latitude")
    longitude = metadata.get("longitude") if metadata.get("longitude") is not None else fallback.get("longitude")
    location = reverse_geocode_coordinates(latitude, longitude) if latitude is not None and longitude is not None else None
    before = path.stat()
    checksum = compute_checksum(path)
    stat = path.stat()
    if (before.st_size, before.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
        raise ValueError(f"File changed during inspection: {path}")
    return {
        "source": str(path.relative_to(inbox)),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "sha256": checksum,
        "media_type": "video" if video else "image",
        "captured_at": taken.isoformat() if taken else None,
        "country": (location or {}).get("country"),
        "city": (location or {}).get("city"),
        "latitude": latitude,
        "longitude": longitude,
        "folder": None,
        "review_reason": None,
    }


def plan_import(
    inbox: Path, destination: Path, *, event_name: str | None = None, settle_seconds: int = 15,
    completed: dict | None = None, folder_aliases: dict[str, str] | None = None,
) -> dict:
    inbox = inbox.expanduser().resolve()
    destination = destination.expanduser().resolve()
    if not inbox.is_dir():
        raise ValueError(f"Inbox does not exist: {inbox}")
    if destination == inbox or destination in inbox.parents or inbox in destination.parents:
        raise ValueError("Inbox and destination must be separate trees")
    if register_heif_opener is not None:
        register_heif_opener()

    items = []
    skipped = []
    completed = completed or {}
    seen_checksums: dict[str, str] = {}
    completed_by_checksum = {
        entry["sha256"]: source for source, entry in completed.items()
        if entry.get("sha256") and entry.get("target")
    }
    for path in sorted(inbox.rglob("*"), key=lambda candidate: (len(str(candidate.relative_to(inbox))), str(candidate))):
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in MEDIA_EXTENSIONS:
            continue
        relative = str(path.relative_to(inbox))
        first = path.stat()
        previous = completed.get(relative)
        if (previous and previous.get("size") == first.st_size
                and previous.get("mtime_ns") == first.st_mtime_ns
                and previous.get("target") and Path(previous["target"]).is_file()):
            skipped.append({"source": relative, "reason": "already filed"})
            continue
        # SMB may preserve the camera's old mtime; ctime still reflects the transfer.
        if first.st_size == 0 or time.time() - max(first.st_mtime, first.st_ctime) < settle_seconds:
            skipped.append({"source": relative, "reason": "transfer not settled"})
            continue
        item = inspect_file(path, inbox)
        duplicate_of = seen_checksums.get(item["sha256"])
        if not duplicate_of:
            filed_source = completed_by_checksum.get(item["sha256"])
            if filed_source != relative and filed_source and Path(completed[filed_source]["target"]).is_file():
                duplicate_of = filed_source
        if duplicate_of:
            skipped.append({"source": relative, "reason": f"duplicate of {duplicate_of}"})
            continue
        seen_checksums[item["sha256"]] = relative
        items.append(item)

    folders_by_date = {}
    for item in items:
        if not item["captured_at"]:
            item["review_reason"] = "missing embedded capture date"
            continue
        date = item["captured_at"][:10]
        if date not in folders_by_date:
            folders_by_date[date] = day_folder(destination, date, event_name, folder_aliases)
        item["folder"] = folders_by_date[date]

    return {
        "version": 1,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "inbox": str(inbox),
        "destination": str(destination),
        "items": items,
        "skipped": skipped,
    }


def _target_path(destination: Path, item: dict) -> Path:
    folder = item.get("folder")
    match = EVENT_FOLDER.fullmatch(folder or "")
    if not match:
        raise ValueError(f"Invalid event folder: {folder!r}")
    datetime.strptime(folder[:10], "%Y-%m-%d")
    filename = Path(item["source"]).name
    if filename in {".", ".."} or not filename:
        raise ValueError("Invalid source filename")
    media_dir = "Photo" if item["media_type"] == "image" else "video"
    return destination / match.group(1) / folder / media_dir / filename


def _verified_copy(source: Path, target: Path, expected_hash: str) -> tuple[str, Path]:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise ValueError(f"Destination is a symlink: {target}")
    if target.exists():
        if compute_checksum(target) == expected_hash:
            return "already-present", target
        target = target.with_name(f"{target.stem}-{expected_hash[:10]}{target.suffix}")
        if target.is_symlink():
            raise ValueError(f"Destination is a symlink: {target}")
        if target.exists():
            if compute_checksum(target) == expected_hash:
                return "already-present", target
            raise FileExistsError(f"Hash-named collision: {target}")

    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.partial")
    try:
        with source.open("rb") as reader, temporary.open("xb") as writer:
            while chunk := reader.read(4 * 1024 * 1024):
                writer.write(chunk)
            writer.flush()
            os.fsync(writer.fileno())
        if compute_checksum(temporary) != expected_hash:
            raise IOError(f"Copied file failed checksum verification: {source}")
        if target.exists():
            raise FileExistsError(f"Destination appeared during copy: {target}")
        temporary.rename(target)
        return "copied", target
    finally:
        temporary.unlink(missing_ok=True)


def apply_plan(plan: dict, *, index_file=None, on_success=None, completed: dict | None = None) -> dict:
    inbox = Path(plan["inbox"]).resolve()
    destination = Path(plan["destination"]).resolve()
    if destination == inbox or destination in inbox.parents or inbox in destination.parents:
        raise ValueError("Inbox and destination must be separate trees")
    counts = {"copied": 0, "already_present": 0, "indexed": 0, "review": 0, "errors": []}
    for item in plan["items"]:
        if item.get("review_reason") or not item.get("folder"):
            counts["review"] += 1
            continue
        try:
            source = (inbox / item["source"]).resolve()
            if not source.exists() and completed:
                record = completed.get(item["source"])
                if record and record.get("sha256") == item["sha256"] and record.get("target"):
                    filed_target = Path(record["target"])
                    if (not filed_target.is_symlink() and filed_target.is_file()
                            and destination in filed_target.resolve().parents
                            and compute_checksum(filed_target) == record.get("target_sha256", item["sha256"])):
                        counts["already_present"] += 1
                        continue
            if inbox not in source.parents or not source.is_file():
                raise ValueError("Source is missing or escapes inbox")
            stat = source.stat()
            if stat.st_size != item["size"] or stat.st_mtime_ns != item["mtime_ns"]:
                raise ValueError("Source changed since plan was made")
            if compute_checksum(source) != item["sha256"]:
                raise ValueError("Source checksum changed since plan was made")
            record = completed.get(item["source"]) if completed else None
            if (record and record.get("sha256") == item["sha256"]
                    and record.get("target_sha256") and record.get("target")):
                repaired_target = Path(record["target"])
                if (not repaired_target.is_symlink() and repaired_target.is_file()
                        and destination in repaired_target.resolve().parents
                        and compute_checksum(repaired_target) == record["target_sha256"]):
                    counts["already_present"] += 1
                    continue
            target = _target_path(destination, item)
            if destination not in target.parent.resolve().parents and target.parent.resolve() != destination:
                raise ValueError("Destination escapes NAS photo root")
            outcome, actual_target = _verified_copy(source, target, item["sha256"])
            counts["copied" if outcome == "copied" else "already_present"] += 1
            if index_file is not None:
                index_file(actual_target, item["sha256"], item)
                counts["indexed"] += 1
            if on_success is not None:
                on_success(item, actual_target)
        except Exception as exc:
            counts["errors"].append({"source": item["source"], "error": f"{type(exc).__name__}: {exc}"})
    return counts


def cleanup_filed_inbox(plan: dict, completed: dict) -> tuple[int, list[dict]]:
    """Remove only staged files with a verified, recorded NAS copy."""
    inbox = Path(plan["inbox"]).resolve()
    destination = Path(plan["destination"]).resolve()
    candidates = {
        item["source"]: item["source"] for item in plan["items"]
        if item.get("folder") and not item.get("review_reason")
    }
    for skipped in plan.get("skipped", []):
        reason = skipped["reason"]
        if reason == "already filed":
            candidates[skipped["source"]] = skipped["source"]
        elif reason.startswith("duplicate of "):
            candidates[skipped["source"]] = reason.removeprefix("duplicate of ")

    removed = 0
    errors = []
    for relative, filed_source in candidates.items():
        source = inbox / relative
        if not source.exists() and not source.is_symlink():
            continue
        try:
            record = completed.get(filed_source)
            if not record or not record.get("sha256") or not record.get("target"):
                continue
            if source.is_symlink() or not source.is_file() or inbox not in source.resolve().parents:
                raise ValueError("Staged source is not a regular file inside the inbox")
            target = Path(record["target"])
            if target.is_symlink() or not target.is_file() or destination not in target.resolve().parents:
                raise ValueError("Recorded NAS target is missing or outside the photo library")
            stat = source.stat()
            if relative == filed_source and (stat.st_size, stat.st_mtime_ns) != (record["size"], record["mtime_ns"]):
                raise ValueError("Staged source changed since import")
            if compute_checksum(source) != record["sha256"] or compute_checksum(target) != record.get("target_sha256", record["sha256"]):
                raise ValueError("Staged source or NAS target failed checksum verification")
            if source.stat().st_mtime_ns != stat.st_mtime_ns or source.stat().st_size != stat.st_size:
                raise ValueError("Staged source changed during verification")
            source.unlink()
            removed += 1
            parent = source.parent
            while parent != inbox:
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent
        except Exception as exc:
            errors.append({"source": relative, "error": f"{type(exc).__name__}: {exc}"})
    return removed, errors


def make_indexer(destination: Path, database: Path):
    """Index only files in this import, not an entire NAS year or library."""
    if register_heif_opener is not None:
        register_heif_opener()
    os.environ["DATABASE_URL"] = f"sqlite:///{database.resolve()}"
    os.environ["SOURCE_PATH_MAPPINGS"] = json.dumps({"/share/Public/Photo": str(destination)})
    os.environ["MEDIA_ROOTS"] = json.dumps([str(destination)])
    os.environ["QDRANT_URL"] = "disabled"
    from sqlalchemy import select

    from app.core.config import get_settings
    from app.db.session import SessionLocal
    from app.models import MediaItem
    from app.services.ingestion import IngestionService
    from app.services.source_paths import canonical_source_path
    from app.services.vector_store import VectorStore

    settings = get_settings()
    service = IngestionService(settings, VectorStore(settings))

    def index_file(path: Path, checksum: str, manifest: dict) -> None:
        with SessionLocal() as db:
            service._upsert_file(db, path, precomputed_checksum=checksum)
            stored_path = canonical_source_path(path, settings)
            item = db.scalar(select(MediaItem).where(MediaItem.source_path == stored_path))
            if item is None:
                raise RuntimeError(f"Indexed media not found: {stored_path}")
            taken = datetime.fromisoformat(manifest["captured_at"])
            item.date_taken = taken.replace(tzinfo=None)
            if not item.city and manifest.get("city"):
                item.city = manifest["city"]
                item.country = manifest.get("country")
            if item.latitude is None and manifest.get("latitude") is not None:
                item.latitude = manifest["latitude"]
                item.longitude = manifest["longitude"]
            metadata = dict(item.metadata_json or {})
            metadata["iphone_import"] = {"captured_at": manifest["captured_at"], "folder": manifest["folder"]}
            item.metadata_json = metadata
            db.commit()

    return index_file


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inbox", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True, help="Local JSON manifest; existing plans are never overwritten")
    parser.add_argument("--event-name", help="Optional human event name instead of city Visit")
    parser.add_argument("--settle-seconds", type=int, default=15)
    parser.add_argument("--apply", action="store_true", help="Copy, index, and remove verified media from the inbox")
    parser.add_argument("--no-index", action="store_true", help="Skip adding copied files to local SQLite")
    parser.add_argument("--database", type=Path, default=Path(__file__).resolve().parents[1] / "data/photohunting.db")
    args = parser.parse_args()
    if args.settle_seconds < 0:
        parser.error("--settle-seconds must be nonnegative")
    destination = args.destination.resolve()
    if not destination.is_dir() or destination != Path("/Volumes/Public/Photo") or not os.path.ismount(destination.parent):
        parser.error("Destination must be the mounted TS-230 /Volumes/Public/Photo share")
    args.plan.parent.mkdir(parents=True, exist_ok=True)
    with (args.plan.parent / ".iphone-import.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("Another iPhone import is already running")
        ledger_path = args.plan.parent / "completed.json"
        completed = json.loads(ledger_path.read_text(encoding="utf-8")) if ledger_path.exists() else {}
        if args.plan.exists():
            plan = json.loads(args.plan.read_text(encoding="utf-8"))
            if Path(plan["inbox"]).resolve() != args.inbox.resolve() or Path(plan["destination"]).resolve() != destination:
                parser.error("Saved plan paths do not match the requested inbox and destination")
        else:
            aliases_path = args.plan.parent / "day-folder-aliases.json"
            folder_aliases = json.loads(aliases_path.read_text(encoding="utf-8")) if aliases_path.exists() else {}
            if not isinstance(folder_aliases, dict):
                parser.error("day-folder-aliases.json must be an object of dates to folder names")
            plan = plan_import(args.inbox, destination, event_name=args.event_name,
                               settle_seconds=args.settle_seconds, completed=completed,
                               folder_aliases=folder_aliases)
            descriptor = os.open(args.plan, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(plan, handle, ensure_ascii=False, indent=2)
        print(json.dumps({"plan": str(args.plan), "ready": sum(bool(i["folder"]) for i in plan["items"]),
                          "review": sum(bool(i["review_reason"]) for i in plan["items"]),
                          "unsettled": sum(i["reason"] == "transfer not settled" for i in plan["skipped"]),
                          "already_filed": sum(i["reason"] == "already filed" for i in plan["skipped"]),
                          "duplicates": sum(i["reason"].startswith("duplicate of ") for i in plan["skipped"])},
                         ensure_ascii=False))
        if not args.apply:
            return 0
        if not args.no_index and not args.database.is_file():
            parser.error(f"SQLite database does not exist: {args.database}")
        index_file = None if args.no_index else make_indexer(destination, args.database)

        def record_success(item: dict, target: Path) -> None:
            completed[item["source"]] = {
                **{key: item[key] for key in ("size", "mtime_ns", "sha256")},
                "target": str(target),
            }

        result = apply_plan(plan, index_file=index_file, on_success=record_success, completed=completed)
        temporary = ledger_path.with_name(f".completed.{uuid.uuid4().hex}.tmp")
        try:
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(completed, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            temporary.replace(ledger_path)
        finally:
            temporary.unlink(missing_ok=True)
        result["cleaned"] = 0
        if not args.no_index:
            result["cleaned"], cleanup_errors = cleanup_filed_inbox(plan, completed)
            result["errors"].extend(cleanup_errors)
        print(json.dumps(result, ensure_ascii=False))
        return 1 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
