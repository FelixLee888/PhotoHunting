#!/usr/bin/env python3
"""Give settled iPhone-import day folders conservative location-based titles."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

if __package__:
    from .iphone_import import clean_name
    from .rename_iphone_days import build_rename_plan
    from .consolidate_iphone_days import apply_plan, _path_key
else:
    from iphone_import import clean_name
    from rename_iphone_days import build_rename_plan
    from consolidate_iphone_days import apply_plan, _path_key


def choose_title(day: str, places: list[tuple[str | None, str | None]]) -> str | None:
    total = len(places)
    if not total:
        return None
    cities = Counter(clean_name(city) for city, _country in places if city and clean_name(city))
    countries = Counter(clean_name(country) for _city, country in places if country and clean_name(country))
    top = cities.most_common(2)
    if top and top[0][1] / total >= 0.60:
        label = top[0][0]
    elif len(top) == 2 and sum(count for _name, count in top) / total >= 0.70:
        label = f"{top[0][0]} and {top[1][0]}"
    elif countries and countries.most_common(1)[0][1] / total >= 0.75:
        label = f"{countries.most_common(1)[0][0]} Day"
    else:
        return None
    return f"{day} {label[:120]}"


def original_album_title(source: str) -> str | None:
    """Keep original album wording, removing only its redundant date prefix."""
    album = PurePosixPath(source).parent.name
    if re.fullmatch(r"Photos from \d{4}", album, re.IGNORECASE) or album in {"Google Photos", "Takeout", "."}:
        return None
    label = re.sub(r"^\d{4}(?:-\d{2})?(?:-\d{2})?[ _-]+", "", album).strip()
    label = clean_name(label)
    if not label or label.lower() in {"memories", "visit", "photo", "photos", "video", "videos"}:
        return None
    return label[:120]


def album_title(day: str, sources: list[str | None]) -> str | None:
    labels = Counter(label for source in sources if source and (label := original_album_title(source)))
    if not labels:
        return None
    label, count = labels.most_common(1)[0]
    # A title must describe the clear majority of this day's indexed media.
    if count / len(sources) < 0.60:
        return None
    return f"{day} {label}"


def caption_title(day: str, captions: list[str | None]) -> str | None:
    """Use repeated visual subjects, never infer a landmark or personal event."""
    usable = [text.lower() for text in captions if text and not text.startswith("Image captured at ")]
    if len(usable) < 2 or len(usable) / len(captions) < 0.50:
        return None
    themes = (
        ("Swimming", r"\bswimm?ing\b|\bswimming pool\b"),
        ("Rock Climbing", r"\bclimbing\b"),
        ("Hiking", r"\bhiking\b|\btrekking\b"),
        ("Beach Visit", r"\bbeach\b|\bseashore\b|\bseaside\b"),
        ("Waterfalls", r"\bwaterfalls?\b"),
        ("Boat Trip", r"\bboats?\b|\bkayaks?\b|\bcanoe\b"),
        ("Snow Scenes", r"\bsnow\b|\bskiing\b"),
        ("Pet Photos", r"\bcats?\b|\bdogs?\b"),
        ("Food and Dining", r"\bfood\b|\bmeal\b|\bdishes\b|\beat(?:ing)?\b"),
        ("Park Visit", r"\bpark\b|\bgarden\b"),
        ("Street Scenes", r"\bstreet\b|\broad\b"),
    )
    scores = [(sum(bool(re.search(pattern, text)) for text in usable), label) for label, pattern in themes]
    count, label = max(scores)
    if count < 2 or count / len(usable) < 0.60:
        return None
    return f"{day} {label}"


def eligible_mapping(database: Path, destination: Path, *, min_age_hours: int,
                     now: datetime | None = None, ledger: Path | None = None, confirmed_titles: dict[str, str] | None = None) -> dict[str, str]:
    now = now or datetime.now(timezone.utc)
    sources_by_target = {}
    if ledger is not None:
        sources_by_target = {_path_key(Path(record["target"])): source
                             for source, record in json.loads(ledger.read_text()).items() if record.get("target")}
    groups = defaultdict(list)
    with sqlite3.connect(database) as db:
        for folder, city, country, indexed_at, raw_metadata, claimed_at, source_path, caption, status in db.execute(
            "select trip_name,city,country,indexed_at,metadata_json,analysis_claimed_at,source_path,caption,analysis_status "
            "from media_items where trip_name glob '????-??-?? Memories' and deleted_at is null"
        ):
            source = sources_by_target.get(_path_key(Path(source_path.replace("/share/Public/Photo/", "/Volumes/Public/Photo/")))) if sources_by_target else None
            groups[folder].append((city, country, indexed_at, raw_metadata, claimed_at, source, caption if status == "completed" else None))
    mapping = {}
    for old, rows in groups.items():
        if any(not isinstance((metadata := json.loads(row[3] or "{}")), dict)
               or not isinstance(metadata.get("iphone_import"), dict) for row in rows):
            continue
        try:
            latest = max(datetime.fromisoformat(row[2].replace(" ", "T")) for row in rows)
        except (AttributeError, ValueError, TypeError):
            continue
        if latest.tzinfo is None:
            latest = latest.replace(tzinfo=timezone.utc)
        if now - latest < timedelta(hours=min_age_hours):
            continue
        if any(row[4] and now - datetime.fromisoformat(row[4].replace(" ", "T")).replace(tzinfo=timezone.utc)
               < timedelta(hours=1) for row in rows):
            continue
        confirmed = (confirmed_titles or {}).get(old[:10]) or (confirmed_titles or {}).get(old[:4])
        title = (f"{old[:10]} {clean_name(confirmed)}" if confirmed else None) or album_title(old[:10], [row[5] for row in rows]) or choose_title(old[:10], [(city, country) for city, country, *_rest in rows]) or caption_title(old[:10], [row[6] for row in rows])
        if title and not (destination / old[:4] / title).exists():
            mapping[old] = title
    return mapping


def _rebuild_summaries(database: Path) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    from sqlalchemy import create_engine
    from app.services.summary_store import rebuild_materialized_summaries

    engine = create_engine(f"sqlite:///{database}")
    try:
        with engine.begin() as connection:
            rebuild_materialized_summaries(connection)
    finally:
        engine.dispose()


def _refresh_when_idle(database: Path) -> bool:
    with sqlite3.connect(database) as db:
        busy = db.execute("select 1 from media_items where deleted_at is null "
                          "and analysis_status in ('pending','claimed','naming_reserved') limit 1").fetchone()
    if busy:
        return False
    _rebuild_summaries(database)
    return True


def _refresh_renamed_trips(plan: dict) -> None:
    """Refresh affected album summaries in small transactions while Florence runs."""
    import time
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    from sqlalchemy import create_engine
    from sqlalchemy.exc import OperationalError
    from app.services.summary_store import _refresh_trip_summary

    names = {move[key] for move in plan["moves"] for key in ("old_folder", "new_folder")}
    engine = create_engine(f"sqlite:///{plan['database']}", connect_args={"timeout": 0.25})
    try:
        for name in sorted(names):
            with sqlite3.connect(plan["database"]) as db:
                scopes = set(db.execute("select media_scope,status_scope from media_summary_trips where trip_name=?", (name,)))
                for media, status in db.execute("select distinct media_type,analysis_status from media_items where trip_name=? and deleted_at is null", (name,)):
                    scopes.update((m, s) for m in ("*", media) for s in ("*", status or "*"))
            for media, status in scopes:
                for attempt in range(60):
                    try:
                        with engine.begin() as connection:
                            _refresh_trip_summary(connection, media_scope=media, status_scope=status, trip_name=name)
                        break
                    except OperationalError as error:
                        if "locked" not in str(error).lower() or attempt == 59:
                            raise
                        time.sleep(1)
                time.sleep(0.01)
    finally:
        engine.dispose()


def _apply_saved_plan(plan_path: Path) -> bool:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    result = apply_plan(plan, plan_path)
    print(json.dumps({"plan": str(plan_path), **result}, ensure_ascii=False), flush=True)
    if result["deferred"]:
        # Keep the saved plan pending. Never replan partially renamed folders.
        return False
    summary_marker = plan_path.with_suffix(".summary-pending")
    summary_marker.touch()
    _refresh_renamed_trips(plan)
    summary_marker.unlink()
    plan_path.with_suffix(".done").touch()
    return True


def _prune_auto_backups(plan_dir: Path, keep: int = 7) -> None:
    backups = sorted(plan_dir.glob("auto-title-*.sqlite.backup"),
                     key=lambda path: path.stat().st_mtime, reverse=True)
    for database_backup in backups[keep:]:
        stem = database_backup.name.removesuffix(".sqlite.backup")
        database_backup.unlink()
        (plan_dir / f"{stem}.ledger.backup.json").unlink(missing_ok=True)


def pending_plans(plan_dir: Path) -> list[Path]:
    return [path for path in sorted(plan_dir.glob("auto-title-*.json"))
            if re.fullmatch(r"auto-title-\d{8}-\d{6}-\d+\.json", path.name)
            and not path.with_suffix(".done").exists()]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--plan-dir", type=Path, required=True)
    parser.add_argument("--min-age-hours", type=int, default=24)
    args = parser.parse_args()
    destination = args.destination.resolve()
    if destination != Path("/Volumes/Public/Photo") or not os.path.ismount(destination.parent):
        parser.error("TS-230 /Volumes/Public/Photo must be mounted")
    if not args.database.is_file() or not args.ledger.is_file() or args.min_age_hours < 1:
        parser.error("Database, ledger, and positive minimum age are required")
    args.plan_dir.mkdir(parents=True, exist_ok=True)
    with (args.plan_dir / ".iphone-import.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        for saved in pending_plans(args.plan_dir):
            if not _apply_saved_plan(saved):
                return 0
        for marker in args.plan_dir.glob("auto-title-*.summary-pending"):
            saved = marker.with_suffix(".json")
            _refresh_renamed_trips(json.loads(saved.read_text()))
            marker.unlink()
        _prune_auto_backups(args.plan_dir)
        confirmed_path = args.plan_dir / "confirmed-trip-titles.json"
        confirmed = json.loads(confirmed_path.read_text()) if confirmed_path.exists() else {}
        mapping = eligible_mapping(args.database, destination, min_age_hours=args.min_age_hours, ledger=args.ledger,
                                   confirmed_titles={year: value["title"] for year, value in confirmed.items()})
        if not mapping:
            return 0
        plan = build_rename_plan(args.database, destination, args.ledger, mapping)
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        plan_path = args.plan_dir / f"auto-title-{timestamp}-{os.getpid()}.json"
        descriptor = os.open(plan_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(plan, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        print(json.dumps({"mapping": mapping, "files": len(plan["moves"])}, ensure_ascii=False), flush=True)
        _apply_saved_plan(plan_path)
        _prune_auto_backups(args.plan_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
