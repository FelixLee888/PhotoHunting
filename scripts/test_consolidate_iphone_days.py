from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unicodedata
import unittest
from pathlib import Path

from scripts.consolidate_iphone_days import apply_plan, build_plan


class ConsolidateIphoneDaysTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name).resolve()
        self.destination = root / "photo"
        self.destination.mkdir()
        self.database = root / "media.db"
        self.ledger = root / "completed.json"
        self.plan_path = root / "plan.json"
        with sqlite3.connect(self.database) as db:
            db.execute("create table media_items (id text primary key, checksum text, source_path text, "
                       "file_size integer, metadata_json text, filename text, trip_name text, analysis_status text, analysis_claimed_at text)")
        self.entries = {}

    def _add(self, media_id: str, folder: str, filename: str, content: bytes, *, imported: bool = True) -> None:
        source = self.destination / "2026" / folder / "Photo" / filename
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(content)
        checksum = hashlib.sha256(content).hexdigest()
        canonical = f"/share/Public/Photo/2026/{folder}/Photo/{filename}"
        metadata = {"iphone_import": {"folder": folder}} if imported else {}
        with sqlite3.connect(self.database) as db:
            db.execute("insert into media_items values (?,?,?,?,?,?,?,?,?)",
                       (media_id, checksum, canonical, len(content), json.dumps(metadata), filename, folder, "pending", None))
        self.entries[filename + media_id] = {"target": str(source), "sha256": checksum}

    def test_migrates_imported_files_without_overwriting_name_collisions(self) -> None:
        self._add("a" * 32, "2026-11-24 Asso Visit", "IMG_1.JPG", b"first")
        self._add("b" * 32, "2026-11-24 Tanabe Visit", "IMG_1.JPG", b"second")
        self._add("c" * 32, "2026-11-23 Named Trip", "other.JPG", b"untouched", imported=False)
        self.ledger.write_text(json.dumps(self.entries))
        plan = build_plan(self.database, self.destination, self.ledger)
        self.assertEqual(len(plan["moves"]), 2)
        self.assertEqual(len({move["new"] for move in plan["moves"]}), 2)

        result = apply_plan(plan, self.plan_path)
        self.assertEqual(result["moved"], 2)
        self.assertEqual(result["remaining_old_folders"], [])
        with sqlite3.connect(self.database) as db:
            rows = db.execute("select source_path,trip_name,metadata_json from media_items order by id").fetchall()
        self.assertTrue(all("2026-11-24 Memories" in row[0] for row in rows[:2]))
        self.assertTrue(all(json.loads(row[2])["iphone_import"]["folder"] == "2026-11-24 Memories" for row in rows[:2]))
        self.assertEqual(rows[2][1], "2026-11-23 Named Trip")
        self.assertTrue(result["database_backup"] and Path(result["database_backup"]).is_file())
        saved_ledger = json.loads(self.ledger.read_text())
        self.assertTrue(all("Memories" in entry["target"] for key, entry in
                            saved_ledger.items() if key != "other.JPG" + "c" * 32), saved_ledger)
        self.assertEqual(apply_plan(plan, self.plan_path)["moved"], 0)

    def test_resolves_unicode_normalized_smb_folder_names(self) -> None:
        folder = "2026-11-26 Shingū Visit"
        self._add("d" * 32, unicodedata.normalize("NFD", folder), "IMG_3136.HEIC", b"photo")
        with sqlite3.connect(self.database) as db:
            db.execute("update media_items set source_path=? where id=?",
                       (f"/share/Public/Photo/2026/{folder}/Photo/IMG_3136.HEIC", "d" * 32))
        self.ledger.write_text(json.dumps(self.entries))

        plan = build_plan(self.database, self.destination, self.ledger)
        result = apply_plan(plan, self.plan_path)
        self.assertEqual(result["moved"], 1)
        self.assertEqual(result["remaining_old_folders"], [])
        self.assertEqual(apply_plan(plan, self.plan_path)["moved"], 0)


if __name__ == "__main__":
    unittest.main()
