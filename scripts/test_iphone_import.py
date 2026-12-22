from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from scripts.iphone_import import apply_plan, cleanup_filed_inbox, day_folder, dji_local_capture_time, mac_video_metadata, make_indexer, plan_import
from scripts.iphone_import_auto import main as auto_import_main


class IphoneImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.inbox = root / "inbox"
        self.destination = root / "nas"
        self.inbox.mkdir()
        self.destination.mkdir()

    def _item(self, filename: str, content: bytes, folder: str, *, media_type: str = "image") -> dict:
        source = self.inbox / filename
        source.write_bytes(content)
        stat = source.stat()
        return {
            "source": filename,
            "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns,
            "sha256": hashlib.sha256(content).hexdigest(),
            "media_type": media_type,
            "folder": folder,
            "review_reason": None,
        }

    def _plan(self, *items: dict) -> dict:
        return {"inbox": str(self.inbox), "destination": str(self.destination), "items": list(items)}

    def _completed(self, plan: dict, *, index_file=None) -> tuple[dict, dict]:
        completed = {}

        def record(item, target):
            completed[item["source"]] = {
                "size": item["size"], "mtime_ns": item["mtime_ns"],
                "sha256": item["sha256"], "target": str(target),
            }

        result = apply_plan(plan, index_file=index_file, on_success=record)
        return result, completed

    def test_plan_groups_by_day_and_holds_only_missing_date(self) -> None:
        for filename in ("one.jpg", "two.jpg", "unknown.mov"):
            (self.inbox / filename).write_bytes(b"media")

        def inspect(path, inbox):
            captured = "2026-12-01T12:00:00" if path.name != "unknown.mov" else "2026-12-01T23:00:00"
            return {
                "source": path.name, "size": 5, "mtime_ns": path.stat().st_mtime_ns,
                "sha256": hashlib.sha256(path.name.encode()).hexdigest(),
                "media_type": "video" if path.suffix == ".mov" else "image",
                "captured_at": captured, "country": "France" if path.name != "unknown.mov" else None,
                "city": "Paris" if path.name != "unknown.mov" else None,
                "latitude": None, "longitude": None, "folder": None, "review_reason": None,
            }

        with patch("scripts.iphone_import.inspect_file", side_effect=inspect):
            plan = plan_import(self.inbox, self.destination, settle_seconds=0)
        self.assertEqual([i["folder"] for i in plan["items"][:2]], ["2026-12-01 Memories"] * 2)
        self.assertEqual(plan["items"][2]["folder"], "2026-12-01 Memories")
        self.assertIsNone(plan["items"][2]["review_reason"])

    def test_plan_reuses_existing_day_folder_across_cities(self) -> None:
        existing = self.destination / "2026/2026-12-01 Existing Trip"
        existing.mkdir(parents=True)
        for name in ("paris.jpg", "lyon.jpg"):
            (self.inbox / name).write_bytes(name.encode())

        def inspect(path, inbox):
            return {
                "source": path.name, "size": path.stat().st_size, "mtime_ns": path.stat().st_mtime_ns,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "media_type": "image",
                "captured_at": "2026-12-01T12:00:00", "country": "France",
                "city": path.stem, "latitude": None, "longitude": None,
                "folder": None, "review_reason": None,
            }

        with patch("scripts.iphone_import.inspect_file", side_effect=inspect):
            plan = plan_import(self.inbox, self.destination, settle_seconds=0)
        self.assertEqual({item["folder"] for item in plan["items"]}, {existing.name})

    def test_day_alias_routes_later_imports_into_multiday_trip(self) -> None:
        aliases = {"2026-11-26": "2026-11-25 Wakayama Multi-Day Hiking"}
        self.assertEqual(day_folder(self.destination, "2026-11-26", None, aliases), aliases["2026-11-26"])
        with self.assertRaises(ValueError):
            day_folder(self.destination, "2026-11-26", None, {"2026-11-26": "../other"})

    def test_prefers_single_named_day_over_stale_memories_folder(self) -> None:
        year = self.destination / "2026"
        (year / "2026-11-28 Memories").mkdir(parents=True)
        (year / "2026-11-28 Nara Cycling and Deer").mkdir()
        self.assertEqual(day_folder(self.destination, "2026-11-28", None),
                         "2026-11-28 Nara Cycling and Deer")
        (year / "2026-11-28 Nara City Walk").mkdir()
        self.assertEqual(day_folder(self.destination, "2026-11-28", None),
                         "2026-11-28 Memories")

    def test_dji_video_dates_use_existing_trip_and_multiday_alias(self) -> None:
        year = self.destination / "2026"
        (year / "2026-11-25 Wakayama Multi-Day Hiking").mkdir(parents=True)
        (year / "2026-11-28 Nara Cycling and Deer").mkdir()
        for filename in ("DJI_20261125114249_0077_D.MP4", "DJI_20261126092514_0081_D.MP4",
                         "DJI_20261128143808_0083_D.MP4"):
            (self.inbox / filename).write_bytes(b"video")

        def inspect(path, inbox):
            date = path.name[4:12]
            return {
                "source": path.name, "size": 5, "mtime_ns": path.stat().st_mtime_ns,
                "sha256": hashlib.sha256(path.name.encode()).hexdigest(), "media_type": "video",
                "captured_at": f"{date[:4]}-{date[4:6]}-{date[6:]}T02:00:00+00:00",
                "country": "Japan", "city": None, "latitude": None, "longitude": None,
                "folder": None, "review_reason": None,
            }

        with patch("scripts.iphone_import.inspect_file", side_effect=inspect):
            plan = plan_import(self.inbox, self.destination, settle_seconds=0,
                               folder_aliases={"2026-11-26": "2026-11-25 Wakayama Multi-Day Hiking"})
        self.assertEqual({item["source"]: item["folder"] for item in plan["items"]}, {
            "DJI_20261125114249_0077_D.MP4": "2026-11-25 Wakayama Multi-Day Hiking",
            "DJI_20261126092514_0081_D.MP4": "2026-11-25 Wakayama Multi-Day Hiking",
            "DJI_20261128143808_0083_D.MP4": "2026-11-28 Nara Cycling and Deer",
        })

    def test_dji_local_clock_corrects_utc_day_boundary_only_when_aligned(self) -> None:
        path = Path("DJI_20261126013000_0081_D.MP4")
        embedded = datetime(2026, 11, 25, 16, 30, tzinfo=timezone.utc)
        self.assertEqual(dji_local_capture_time(path, embedded), datetime(2026, 11, 26, 1, 30))
        self.assertIsNone(dji_local_capture_time(path, datetime(2026, 11, 25, 16, 10,
                                                                 tzinfo=timezone.utc)))

    def test_recent_ctime_holds_transfer_even_with_old_camera_mtime(self) -> None:
        item = self.inbox / "old-date.jpg"
        item.write_bytes(b"media")
        old_time = time.time() - 7 * 86400
        os.utime(item, (old_time, old_time))
        with patch("scripts.iphone_import.inspect_file") as inspect:
            plan = plan_import(self.inbox, self.destination, settle_seconds=90)
        self.assertEqual(plan["skipped"][0]["reason"], "transfer not settled")
        inspect.assert_not_called()

    def test_auto_import_skips_unchanged_inbox_and_retries_unsettled(self) -> None:
        (self.inbox / "one.jpg").write_bytes(b"photo")
        plan_dir = Path(self.temporary.name) / "plans"
        argv = ["iphone_import_auto.py", "--inbox", str(self.inbox),
                "--destination", str(self.destination), "--plan-dir", str(plan_dir)]
        with patch.object(sys, "argv", argv), patch("scripts.iphone_import_auto.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stderr = ""
            run.return_value.stdout = '{"unsettled": 0}\n{"errors": [], "cleaned": 0}\n'
            self.assertEqual(auto_import_main(), 0)
            self.assertEqual(auto_import_main(), 0)
            self.assertEqual(run.call_count, 1)
            self.assertIn("one.jpg", json.loads((plan_dir / "auto-state.json").read_text()))

            (self.inbox / "two.jpg").write_bytes(b"new")
            run.return_value.stdout = '{"unsettled": 1}\n{"errors": [], "cleaned": 0}\n'
            self.assertEqual(auto_import_main(), 0)
            self.assertEqual(auto_import_main(), 0)
            self.assertEqual(run.call_count, 3)

    def test_copy_preserves_source_and_is_idempotent(self) -> None:
        item = self._item("IMG_1.HEIC", b"original", "2026-12-01 Paris Visit")
        plan = self._plan(item)
        self.assertEqual(apply_plan(plan)["copied"], 1)
        self.assertEqual(apply_plan(plan)["already_present"], 1)
        self.assertEqual((self.inbox / "IMG_1.HEIC").read_bytes(), b"original")
        target = self.destination / "2026" / item["folder"] / "Photo" / "IMG_1.HEIC"
        self.assertEqual(target.read_bytes(), b"original")

    def test_name_collision_keeps_both_files(self) -> None:
        item = self._item("IMG_1.MOV", b"new", "2026-12-01 Paris Visit", media_type="video")
        target = self.destination / "2026" / item["folder"] / "video" / item["source"]
        target.parent.mkdir(parents=True)
        target.write_bytes(b"old")
        indexed = []
        result = apply_plan(self._plan(item), index_file=lambda path, _checksum, _manifest: indexed.append(path))
        self.assertEqual(result["copied"], 1)
        self.assertEqual(result["indexed"], 1)
        self.assertEqual(target.read_bytes(), b"old")
        self.assertEqual(target.with_name(f"IMG_1-{item['sha256'][:10]}.MOV").read_bytes(), b"new")
        self.assertEqual(indexed, [target.with_name(f"IMG_1-{item['sha256'][:10]}.MOV").resolve()])

    def test_changed_source_is_not_copied(self) -> None:
        item = self._item("IMG_1.JPG", b"before", "2026-12-01 Paris Visit")
        (self.inbox / item["source"]).write_bytes(b"after")
        result = apply_plan(self._plan(item))
        self.assertEqual(result["copied"], 0)
        self.assertEqual(len(result["errors"]), 1)

    def test_completed_ledger_skips_only_while_destination_exists(self) -> None:
        source = self.inbox / "IMG_1.JPG"
        source.write_bytes(b"photo")
        target = self.destination / "2026/2026-12-01 Paris Visit/Photo/IMG_1.JPG"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"photo")
        stat = source.stat()
        completed = {source.name: {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "target": str(target)}}
        with patch("scripts.iphone_import.inspect_file") as inspect:
            plan = plan_import(self.inbox, self.destination, settle_seconds=0, completed=completed)
            self.assertEqual(plan["items"], [])
            inspect.assert_not_called()
        target.unlink()
        with patch("scripts.iphone_import.inspect_file", return_value={"source": source.name, "sha256": "0" * 64,
                "captured_at": None,
                "city": None, "folder": None, "review_reason": None}) as inspect:
            plan_import(self.inbox, self.destination, settle_seconds=0, completed=completed)
            inspect.assert_called_once()

    def test_identical_staged_files_are_planned_only_once(self) -> None:
        first = self.inbox / "one.jpg"
        second = self.inbox / "two.jpg"
        first.write_bytes(b"same photo")
        second.write_bytes(b"same photo")

        def inspect(path, inbox):
            return {
                "source": path.name, "size": path.stat().st_size, "mtime_ns": path.stat().st_mtime_ns,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "media_type": "image",
                "captured_at": "2026-12-06T18:24:43", "country": "Hong Kong", "city": "Hong Kong",
                "latitude": 22.2797, "longitude": 114.1914, "folder": None, "review_reason": None,
            }

        with patch("scripts.iphone_import.inspect_file", side_effect=inspect):
            plan = plan_import(self.inbox, self.destination, settle_seconds=0)
        self.assertEqual(len(plan["items"]), 1)
        self.assertEqual(len(plan["skipped"]), 1)
        self.assertIn("duplicate of", plan["skipped"][0]["reason"])

    def test_cleanup_removes_verified_file_and_staged_duplicate(self) -> None:
        item = self._item("one.jpg", b"same", "2026-12-01 Paris Visit")
        duplicate = self.inbox / "nested/two.jpg"
        duplicate.parent.mkdir()
        duplicate.write_bytes(b"same")
        plan = self._plan(item)
        plan["skipped"] = [{"source": "nested/two.jpg", "reason": "duplicate of one.jpg"}]
        result, completed = self._completed(plan, index_file=lambda *_: None)
        self.assertEqual(result["indexed"], 1)
        removed, errors = cleanup_filed_inbox(plan, completed)
        self.assertEqual((removed, errors), (2, []))
        self.assertFalse((self.inbox / "one.jpg").exists())
        self.assertFalse(duplicate.parent.exists())
        self.assertTrue(Path(completed["one.jpg"]["target"]).exists())
        self.assertEqual(apply_plan(plan, completed=completed)["errors"], [])

    def test_cleanup_retains_file_if_target_changed_or_index_failed(self) -> None:
        item = self._item("one.jpg", b"original", "2026-12-01 Paris Visit")
        plan = self._plan(item)
        failed, completed = self._completed(plan, index_file=lambda *_: (_ for _ in ()).throw(RuntimeError("db busy")))
        self.assertEqual(len(failed["errors"]), 1)
        self.assertEqual(cleanup_filed_inbox(plan, completed), (0, []))
        self.assertTrue((self.inbox / "one.jpg").exists())

        _, completed = self._completed(plan, index_file=lambda *_: None)
        Path(completed["one.jpg"]["target"]).write_bytes(b"corrupt")
        removed, errors = cleanup_filed_inbox(plan, completed)
        self.assertEqual(removed, 0)
        self.assertEqual(len(errors), 1)
        self.assertTrue((self.inbox / "one.jpg").exists())

    def test_cleanup_keeps_review_and_unsettled_files(self) -> None:
        review = self._item("review.jpg", b"review", "2026-12-01 Paris Visit")
        review["review_reason"] = "needs review"
        pending = self.inbox / "pending.jpg"
        pending.write_bytes(b"pending")
        plan = self._plan(review)
        plan["skipped"] = [{"source": "pending.jpg", "reason": "transfer not settled"}]
        self.assertEqual(cleanup_filed_inbox(plan, {}), (0, []))
        self.assertTrue((self.inbox / "review.jpg").exists())
        self.assertTrue(pending.exists())

    def test_invalid_folder_and_escaping_source_are_rejected(self) -> None:
        item = self._item("IMG_1.JPG", b"file", "2026-12-01 Paris Visit")
        item["folder"] = "../../outside"
        self.assertEqual(len(apply_plan(self._plan(item))["errors"]), 1)
        item["folder"] = "2026-12-01 Paris Visit"
        item["source"] = "../outside.jpg"
        self.assertEqual(len(apply_plan(self._plan(item))["errors"]), 1)

    def test_mac_video_metadata_uses_null_separated_mdls_values(self) -> None:
        output = "2026-12-01 12:30:00 +0000\x0048.8566\x002.3522\n"
        with patch("scripts.iphone_import.subprocess.run") as run:
            run.return_value.stdout = output
            metadata = mac_video_metadata(self.inbox / "clip.mov")
        self.assertEqual(metadata["date_taken"].date().isoformat(), "2026-12-01")
        self.assertEqual(metadata["latitude"], 48.8566)
        self.assertEqual(metadata["longitude"], 2.3522)

    def test_indexer_stores_original_capture_date_in_local_sqlite(self) -> None:
        from PIL import Image
        from sqlalchemy import select

        photo = self.destination / "2026/2026-12-01 Paris Visit/Photo/IMG_1.jpg"
        photo.parent.mkdir(parents=True)
        Image.new("RGB", (4, 3), "red").save(photo)
        database = Path(self.temporary.name) / "test.db"
        index_file = make_indexer(self.destination, database)
        from app.db.session import Base, SessionLocal, engine
        from app.models import MediaItem

        Base.metadata.create_all(engine)
        index_file(photo, hashlib.sha256(photo.read_bytes()).hexdigest(), {
            "captured_at": "2026-12-01T12:30:00+01:00",
            "city": "Paris", "country": "France", "folder": "2026-12-01 Paris Visit",
        })
        with SessionLocal() as db:
            item = db.scalar(select(MediaItem))
            self.assertEqual(item.source_path, "/share/Public/Photo/2026/2026-12-01 Paris Visit/Photo/IMG_1.jpg")
            self.assertEqual(item.date_taken.isoformat(), "2026-12-01T12:30:00")
            self.assertEqual(item.city, "Paris")


if __name__ == "__main__":
    unittest.main()
