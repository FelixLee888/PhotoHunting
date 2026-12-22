from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.consolidate_iphone_days import apply_plan
from scripts.rename_iphone_days import build_rename_plan


class RenameIphoneDaysTests(unittest.TestCase):
    def test_merges_adjacent_days_without_overwriting_collisions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            destination = root / "photo"
            destination.mkdir()
            database = root / "media.db"
            ledger_path = root / "completed.json"
            plan_path = root / "rename.json"
            ledger = {}
            with sqlite3.connect(database) as db:
                db.execute("create table media_items (id text primary key, checksum text, source_path text, "
                           "file_size integer, metadata_json text, filename text, trip_name text, analysis_status text, analysis_claimed_at text)")
                for index, day in enumerate(("2026-11-25", "2026-11-26")):
                    old = f"{day} Memories"
                    source = destination / "2026" / old / "Photo" / "IMG_1.JPG"
                    source.parent.mkdir(parents=True)
                    content = f"photo {index}".encode()
                    source.write_bytes(content)
                    checksum = hashlib.sha256(content).hexdigest()
                    db.execute("insert into media_items values (?,?,?,?,?,?,?,?,?)", (
                        str(index), checksum, f"/share/Public/Photo/2026/{old}/Photo/IMG_1.JPG",
                        len(content), json.dumps({"iphone_import": {"folder": old}}), "IMG_1.JPG", old, "pending", None,
                    ))
                    ledger[str(index)] = {"target": str(source), "sha256": checksum}
            ledger_path.write_text(json.dumps(ledger))
            target = "2026-11-25 Wakayama Multi-Day Hiking"
            mapping = {"2026-11-25 Memories": target, "2026-11-26 Memories": target}
            plan = build_rename_plan(database, destination, ledger_path, mapping)
            self.assertEqual(len({move["new"] for move in plan["moves"]}), 2)
            result = apply_plan(plan, plan_path)
            self.assertEqual(result["moved"], 2)
            self.assertEqual(result["remaining_old_folders"], [])
            with sqlite3.connect(database) as db:
                rows = db.execute("select source_path,trip_name from media_items").fetchall()
            self.assertTrue(all(row[1] == target and target in row[0] for row in rows))
            self.assertEqual(apply_plan(plan, plan_path)["moved"], 0)


if __name__ == "__main__":
    unittest.main()
