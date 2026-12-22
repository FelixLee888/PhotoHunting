#!/usr/bin/env python3
"""Plan and apply evidence-based renames of importer-created day folders."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import sqlite3
from pathlib import Path

if __package__:
    from .consolidate_iphone_days import CANONICAL_ROOT, _media_path, apply_plan
else:
    from consolidate_iphone_days import CANONICAL_ROOT, _media_path, apply_plan


FOLDER_NAME = re.compile(r"^\d{4}-\d{2}-\d{2} [^/\\]+$")


def build_rename_plan(database: Path, destination: Path, ledger: Path,
                      mapping: dict[str, str], *, placeholder_title: str | None = None) -> dict:
    if not mapping:
        raise ValueError("Empty rename map")
    # Refining a previously applied generic trip title requires explicit opt-in.
    # The automated Memories-only behavior remains the default.
    if placeholder_title is not None and (not placeholder_title.strip() or any(c in placeholder_title for c in "/\\")):
        raise ValueError("Invalid placeholder title")
    for old, new in mapping.items():
        allowed_placeholder = placeholder_title is not None and old[11:] == placeholder_title
        if not FOLDER_NAME.fullmatch(old) or not (old.endswith(" Memories") or allowed_placeholder):
            raise ValueError(f"Not an importer-created Memories folder: {old!r}")
        if not FOLDER_NAME.fullmatch(new) or new[:4] != old[:4]:
            raise ValueError(f"Invalid target folder: {new!r}")
    moves = []
    reserved: set[Path] = set()
    found = set()
    with sqlite3.connect(database) as db:
        rows = db.execute(
            "select id, checksum, source_path, file_size, metadata_json, trip_name "
            "from media_items where trip_name in (" + ",".join("?" for _ in mapping) + ") "
            "order by source_path", tuple(mapping)
        )
        for media_id, checksum, canonical, size, raw_metadata, old in rows:
            metadata = json.loads(raw_metadata or "{}")
            if not isinstance(metadata, dict) or not isinstance(metadata.get("iphone_import"), dict):
                raise ValueError(f"Non-imported record in {old}: {media_id}")
            source = _media_path(destination, canonical)
            year, folder, media_dir, filename = source.relative_to(destination).parts
            if folder != old or year != old[:4] or media_dir not in {"Photo", "video"}:
                raise ValueError(f"Unexpected media path in {old}: {canonical}")
            if not source.is_file() or source.is_symlink() or (size is not None and source.stat().st_size != size):
                raise ValueError(f"Missing or changed source: {source}")
            new_folder = mapping[old]
            target_dir = destination / year / new_folder / media_dir
            target = target_dir / filename
            if target.exists() or target in reserved:
                target = target_dir / f"{Path(filename).stem[:180]}-{checksum[:10]}-{media_id[:8]}{Path(filename).suffix}"
            if target.exists() or target in reserved:
                raise FileExistsError(f"Target collision: {target}")
            reserved.add(target)
            found.add(old)
            moves.append({
                "id": media_id, "checksum": checksum, "size": size,
                "old": canonical, "new": CANONICAL_ROOT + str(target.relative_to(destination)),
                "old_folder": old, "new_folder": new_folder,
            })
    if found != set(mapping):
        raise ValueError(f"No indexed media for folders: {sorted(set(mapping) - found)}")
    return {
        "version": 1, "database": str(database.resolve()),
        "destination": str(destination.resolve()), "ledger": str(ledger.resolve()),
        "moves": moves,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    destination = args.destination.resolve()
    if destination != Path("/Volumes/Public/Photo") or not os.path.ismount(destination.parent):
        parser.error("Destination must be the mounted TS-230 /Volumes/Public/Photo share")
    if not args.database.is_file() or not args.ledger.is_file():
        parser.error("Database and importer ledger must exist")
    mapping = json.loads(args.mapping.read_text(encoding="utf-8"))
    if not isinstance(mapping, dict):
        parser.error("Mapping must be an object of old folder names to new folder names")
    args.plan.parent.mkdir(parents=True, exist_ok=True)
    with (args.plan.parent / ".iphone-import.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("Another iPhone import or migration is running")
        if args.plan.exists():
            plan = json.loads(args.plan.read_text(encoding="utf-8"))
            if (plan["database"], plan["destination"], plan["ledger"]) != (
                str(args.database.resolve()), str(destination), str(args.ledger.resolve())
            ):
                parser.error("Saved plan paths differ from requested paths")
        else:
            if args.apply:
                parser.error("Create and inspect the dry-run plan before --apply")
            plan = build_rename_plan(args.database, destination, args.ledger, mapping)
            descriptor = os.open(args.plan, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(plan, handle, ensure_ascii=False, indent=2)
        print(json.dumps({"plan": str(args.plan), "files": len(plan["moves"]),
                          "folders": sorted(set(move["new_folder"] for move in plan["moves"]))},
                         ensure_ascii=False), flush=True)
        if args.apply:
            print(json.dumps(apply_plan(plan, args.plan), ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
