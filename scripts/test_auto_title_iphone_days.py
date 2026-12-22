from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.auto_title_iphone_days import choose_title, eligible_mapping, pending_plans, album_title, original_album_title, caption_title


class AutoTitleIphoneDaysTests(unittest.TestCase):
    def test_uses_dominant_city_only_when_location_is_clear(self) -> None:
        self.assertEqual(choose_title("2026-12-03", [("Sai Kung", "Hong Kong")] * 8 +
                                      [("Che Ha", "Hong Kong")] * 2), "2026-12-03 Sai Kung")
        self.assertEqual(choose_title("2026-12-04", [("Central", "Hong Kong")] * 5 +
                                      [("Yau Ma Tei", "Hong Kong")] * 4 + [(None, None)]),
                         "2026-12-04 Central and Yau Ma Tei")
        self.assertIsNone(choose_title("2026-12-07", [(None, None)] * 10))

    def test_waits_24_hours_after_latest_import(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "media.db"
            destination = root / "photo"
            destination.mkdir()
            now = datetime(2026, 12, 12, 16, tzinfo=timezone.utc)
            with sqlite3.connect(database) as db:
                db.execute("create table media_items (trip_name text,city text,country text,indexed_at text,"
                           "metadata_json text,analysis_claimed_at text,source_path text,caption text,analysis_status text,deleted_at text)")
                for folder, hours_ago in (("2026-12-03 Memories", 25), ("2026-12-04 Memories", 23)):
                    db.execute("insert into media_items values (?,?,?,?,?,?,?,?,?,?)", (
                        folder, "Sai Kung", "Hong Kong", (now - timedelta(hours=hours_ago)).isoformat(),
                        json.dumps({"iphone_import": {}}), None, "/share/Public/Photo/test.jpg", None, "pending", None,
                    ))
            mapping = eligible_mapping(database, destination, min_age_hours=24, now=now)
            self.assertEqual(mapping, {"2026-12-03 Memories": "2026-12-03 Sai Kung"})
            confirmed = eligible_mapping(database, destination, min_age_hours=24, now=now,
                                         confirmed_titles={"2026": "South America Trip"})
            self.assertEqual(confirmed, {"2026-12-03 Memories": "2026-12-03 South America Trip"})
            dated = eligible_mapping(database, destination, min_age_hours=24, now=now,
                                     confirmed_titles={"2026": "Year Trip", "2026-12-03": "North Island Family Trip"})
            self.assertEqual(dated, {"2026-12-03 Memories": "2026-12-03 North Island Family Trip"})

    def test_original_album_without_gps(self):
        self.assertEqual(album_title("2009-02-22", ["2009-02-22 森波拉溫泉/a.jpg"] * 3),
                         "2009-02-22 森波拉溫泉")
        self.assertEqual(original_album_title("2012 Giant 單車環台/a.jpg"), "Giant 單車環台")
        self.assertIsNone(original_album_title("Photos from 2009/a.jpg"))
        self.assertIsNone(album_title("2009-02-22", ["Wedding/a.jpg", "Photos from 2009/b.jpg"]))

    def test_caption_evidence_requires_coverage_and_repetition(self):
        self.assertEqual(caption_title("2019-02-20", ["A person swimming in water"] * 8 + [None] * 2),
                         "2019-02-20 Swimming")
        self.assertIsNone(caption_title("2019-02-20", ["A person swimming"] * 2 + [None] * 20))
        self.assertIsNone(caption_title("2019-02-20", ["Image captured at swimming.jpg"] * 3))

    def test_retry_scan_ignores_ledger_backups(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan = root / "auto-title-20261212-160000-123.json"
            plan.touch()
            (root / "auto-title-20261212-160000-123.ledger.backup.json").touch()
            self.assertEqual(pending_plans(root), [plan])
            plan.with_suffix(".done").touch()
            self.assertEqual(pending_plans(root), [])


if __name__ == "__main__":
    unittest.main()
