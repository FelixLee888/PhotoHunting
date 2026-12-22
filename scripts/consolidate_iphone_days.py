#!/usr/bin/env python3
"""Consolidate importer-created Visit folders into one Memories folder per day.

Create a JSON plan first. --apply uses that saved plan and resumes partial runs.
Only rows marked with iphone_import are eligible; manually named trips are untouched.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import sqlite3
import unicodedata
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path


CANONICAL_ROOT = "/share/Public/Photo/"


def _media_path(destination: Path, canonical: str) -> Path:
    if not canonical.startswith(CANONICAL_ROOT):
        raise ValueError(f"Unexpected source path: {canonical}")
    parts = Path(canonical.removeprefix(CANONICAL_ROOT)).parts
    if len(parts) != 4 or ".." in parts or parts[2] not in {"Photo", "video"}:
        raise ValueError(f"Unexpected media layout: {canonical}")
    path = destination.joinpath(*parts)
    if path.exists():
        return path
    # macOS SMB can expose NAS names in NFD even when SQLite stores NFC.
    normalized = destination.joinpath(*(unicodedata.normalize("NFD", part) for part in parts))
    return normalized


def _path_key(path: Path) -> str:
    return unicodedata.normalize("NFC", os.path.abspath(os.fspath(path)))


def build_plan(database: Path, destination: Path, ledger: Path) -> dict:
    moves = []
    reserved: set[Path] = set()
    with sqlite3.connect(database) as db:
        rows = db.execute(
            "select id, checksum, source_path, file_size, metadata_json "
            "from media_items where source_path like ? order by source_path",
            (f"{CANONICAL_ROOT}%",),
        )
        for media_id, checksum, canonical, file_size, raw_metadata in rows:
            metadata = json.loads(raw_metadata or "{}")
            if not isinstance(metadata, dict) or not isinstance(metadata.get("iphone_import"), dict):
                continue
            source = _media_path(destination, canonical)
            year, folder, media_dir, filename = source.relative_to(destination).parts
            date = folder[:10]
            if not folder.endswith(" Visit") or not folder.startswith(f"{year}-"):
                continue
            try:
                datetime.strptime(date, "%Y-%m-%d")
            except ValueError:
                continue
            if not source.is_file() or source.is_symlink():
                raise FileNotFoundError(f"Indexed import missing or symlinked: {source}")
            if file_size is not None and source.stat().st_size != file_size:
                raise ValueError(f"Indexed import size changed: {source}")
            target_dir = destination / year / f"{date} Memories" / media_dir
            target = target_dir / filename
            if target.exists() or target in reserved:
                stem = Path(filename).stem[:180]
                suffix = Path(filename).suffix
                target = target_dir / f"{stem}-{checksum[:10]}-{media_id[:8]}{suffix}"
            if target.exists() or target in reserved:
                raise FileExistsError(f"Target collision: {target}")
            reserved.add(target)
            new_canonical = CANONICAL_ROOT + str(target.relative_to(destination))
            moves.append({
                "id": media_id, "checksum": checksum, "size": file_size,
                "old": canonical, "new": new_canonical,
                "old_folder": folder, "new_folder": f"{date} Memories",
            })
    return {
        "version": 1, "created_at": datetime.now().isoformat(timespec="seconds"),
        "database": str(database.resolve()), "destination": str(destination.resolve()),
        "ledger": str(ledger.resolve()), "moves": moves,
    }


def _atomic_json(path: Path, data: dict) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _backup_database(database: Path, backup: Path) -> None:
    if backup.exists():
        return
    temporary = backup.with_name(f".{backup.name}.{uuid.uuid4().hex}.tmp")
    try:
        with sqlite3.connect(database) as source, sqlite3.connect(temporary) as target:
            source.backup(target)
        temporary.rename(backup)
    finally:
        temporary.unlink(missing_ok=True)


def _checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(4 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _remove_empty_old_folders(destination: Path, moves: list[dict]) -> list[str]:
    remaining = []
    folders = {_media_path(destination, move["old"]).parent.parent for move in moves}
    for folder in sorted(folders):
        if not folder.is_dir():
            continue
        for directory, _subdirs, filenames in os.walk(folder, topdown=False):
            current = Path(directory)
            if all(name == ".DS_Store" or name.startswith("._") for name in filenames):
                for name in filenames:
                    (current / name).unlink()
            try:
                current.rmdir()
            except OSError:
                pass
        if folder.exists():
            remaining.append(str(folder))
    return remaining


NAMING_STATUS = "naming_reserved"


def _reserve_for_naming(db: sqlite3.Connection, move: dict):
    """Reserve an unclaimed item without holding a DB lock during NAS I/O.

    Florence's atomic claim accepts pending/failed/completed only, so it cannot
    claim a reserved item. The reservation survives a crash and a saved-plan retry.
    """
    db.execute("BEGIN IMMEDIATE")
    row = db.execute(
        "select source_path, analysis_status, analysis_claimed_at from media_items where id=?",
        (move["id"],),
    ).fetchone()
    if row is None or row[0] not in {move["old"], move["new"]}:
        db.rollback()
        raise ValueError(f"Media record changed for {move['id']}")
    if row[1] == "claimed" or row[2] is not None:
        db.rollback()
        return None
    existing = db.execute(
        "select old_path,new_path,old_status from photo_naming_reservations where media_id=?",
        (move["id"],),
    ).fetchone()
    if existing:
        if tuple(existing[:2]) != (move["old"], move["new"]) or row[1] != NAMING_STATUS:
            db.rollback()
            raise ValueError(f"Conflicting naming reservation: {move['id']}")
        old_status = existing[2]
    else:
        if row[1] == NAMING_STATUS:
            db.rollback()
            raise ValueError(f"Missing naming reservation: {move['id']}")
        old_status = row[1]
        db.execute("insert into photo_naming_reservations values (?,?,?,?)",
                   (move["id"], move["old"], move["new"], old_status))
        db.execute("update media_items set analysis_status=? where id=?",
                   (NAMING_STATUS, move["id"]))
    db.commit()
    return row[0], old_status


def _finish_naming(db: sqlite3.Connection, move: dict, filename: str, old_status: str):
    try:
        db.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as error:
        db.rollback()
        if "locked" not in str(error).lower():
            raise
        # The durable reservation keeps this file out of the worker queue
        # until the saved plan can finish its path update.
        return False
    # Only modify naming metadata. Keep captions, AI results, attempts and claims.
    changed = db.execute(
        "update media_items set source_path=?,filename=?,trip_name=?, "
        "metadata_json=json_set(metadata_json,'$.iphone_import.folder',?),analysis_status=? "
        "where id=? and analysis_status=? and source_path in (?,?)",
        (move["new"], filename, move["new_folder"], move["new_folder"], old_status,
         move["id"], NAMING_STATUS, move["old"], move["new"]),
    ).rowcount
    if changed != 1:
        db.rollback()
        raise ValueError(f"Reserved media changed: {move['id']}")
    db.execute("delete from photo_naming_reservations where media_id=?", (move["id"],))
    db.commit()
    return True


def _move_takeout_companion(source: Path, target: Path, checksum: str) -> None:
    for suffix, schema in ((".takeout.json", "photohunting.takeout.v1"),
                           (".location.json", "photohunting.location.v1")):
        old = Path(str(source) + suffix)
        new = Path(str(target) + suffix)
        if not old.exists():
            continue
        data = json.loads(old.read_text())
        if data.get("schema") != schema or data.get("media_sha256") != checksum:
            raise ValueError(f"Unverified metadata companion: {old}")
        if new.exists():
            if new.read_bytes() != old.read_bytes():
                raise ValueError(f"Metadata companion collision: {new}")
            old.unlink()
        else:
            old.rename(new)


def apply_plan(plan: dict, plan_path: Path, *, db_timeout: float = 0.25) -> dict:
    destination = Path(plan["destination"]).resolve()
    database = Path(plan["database"]).resolve()
    ledger_path = Path(plan["ledger"]).resolve()
    if not ledger_path.is_file():
        raise FileNotFoundError(f"Importer ledger missing: {ledger_path}")
    backup_db = plan_path.with_suffix(".sqlite.backup")
    backup_ledger = plan_path.with_suffix(".ledger.backup.json")
    _backup_database(database, backup_db)
    if not backup_ledger.exists():
        shutil.copy2(ledger_path, backup_ledger)
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger_by_target = {
        _path_key(Path(entry["target"])): entry
        for entry in ledger.values() if entry.get("target")
    }
    moved = 0
    resumed = 0
    deferred = 0
    with sqlite3.connect(database, timeout=max(0.25, min(db_timeout, 5.0))) as db:
        db.execute("""create table if not exists photo_naming_reservations (
            media_id text primary key, old_path text not null,
            new_path text not null, old_status text not null)""")
        db.commit()
        for index, move in enumerate(plan["moves"], 1):
            finalized = db.execute("select source_path from media_items where id=? and not exists "
                "(select 1 from photo_naming_reservations where media_id=media_items.id)",
                (move["id"],)).fetchone()
            if finalized and finalized[0] == move["new"]:
                # A pending plan can contain thousands of already committed moves.
                # Reconcile its ledger without reserving files or re-reading NAS media.
                source = destination / move["old"].removeprefix(CANONICAL_ROOT)
                target = destination / move["new"].removeprefix(CANONICAL_ROOT)
                _move_takeout_companion(source, target, move["checksum"])
                entry = ledger_by_target.pop(_path_key(source), None)
                if entry is not None:
                    entry["target"] = str(target)
                    ledger_by_target[_path_key(target)] = entry
                continue
            try:
                reservation = _reserve_for_naming(db, move)
            except sqlite3.OperationalError as error:
                db.rollback()
                if "locked" not in str(error).lower():
                    raise
                deferred += 1
                continue
            if reservation is None:
                deferred += 1
                continue
            current_path, old_status = reservation
            source = _media_path(destination, move["old"])
            target = _media_path(destination, move["new"])
            if current_path == move["old"]:
                if source.is_file() and not target.exists():
                    if source.is_symlink() or (move["size"] is not None and source.stat().st_size != move["size"]):
                        raise ValueError(f"Source changed: {source}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    source.rename(target)
                    moved += 1
                elif not source.exists() and target.is_file():
                    if _checksum(target) != move["checksum"]:
                        raise ValueError(f"Resumed target checksum mismatch: {target}")
                    resumed += 1
                else:
                    raise ValueError(f"Ambiguous source/target state: {source} -> {target}")
                if move["size"] is not None and target.stat().st_size != move["size"]:
                    raise ValueError(f"Target size mismatch: {target}")
            elif not target.is_file():
                raise FileNotFoundError(f"Moved media missing: {target}")
            _move_takeout_companion(source, target, move["checksum"])
            if not _finish_naming(db, move, target.name, old_status):
                deferred += 1
                continue
            entry = ledger_by_target.pop(_path_key(source), None)
            if entry is not None:
                entry["target"] = str(target)
                ledger_by_target[_path_key(target)] = entry
            if index % 100 == 0:
                _atomic_json(ledger_path, ledger)
                print(json.dumps({"processed": index, "total": len(plan["moves"])}), flush=True)
    _atomic_json(ledger_path, ledger)
    remaining = _remove_empty_old_folders(destination, plan["moves"])
    return {"planned": len(plan["moves"]), "moved": moved, "resumed": resumed, "deferred": deferred,
            "remaining_old_folders": remaining, "database_backup": str(backup_db),
            "ledger_backup": str(backup_ledger)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    destination = args.destination.resolve()
    if not destination.is_dir() or destination != Path("/Volumes/Public/Photo") or not os.path.ismount(destination.parent):
        parser.error("Destination must be the mounted TS-230 /Volumes/Public/Photo share")
    if not args.database.is_file() or not args.ledger.is_file():
        parser.error("Database and importer ledger must exist")
    args.plan.parent.mkdir(parents=True, exist_ok=True)
    with (args.plan.parent / ".iphone-import.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("Another iPhone import or consolidation is running")
        if args.plan.exists():
            plan = json.loads(args.plan.read_text(encoding="utf-8"))
            if (plan["database"], plan["destination"], plan["ledger"]) != (
                str(args.database.resolve()), str(destination), str(args.ledger.resolve())
            ):
                parser.error("Saved plan paths differ from requested paths")
        else:
            if args.apply:
                parser.error("Create and inspect the dry-run plan before --apply")
            plan = build_plan(args.database, destination, args.ledger)
            descriptor = os.open(args.plan, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(plan, handle, ensure_ascii=False, indent=2)
        print(json.dumps({"plan": str(args.plan), "files": len(plan["moves"]),
                          "days": dict(sorted(Counter(move["new_folder"] for move in plan["moves"]).items()))}), flush=True)
        if args.apply:
            print(json.dumps(apply_plan(plan, args.plan), ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
