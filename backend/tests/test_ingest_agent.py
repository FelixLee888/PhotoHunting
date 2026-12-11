from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException

from app.api.ingest import _agent_media_path, _verify_agent_token
from app.core.config import Settings
from app.services.metadata import metadata_to_json_safe


class AgentIngestSecurityTests(unittest.TestCase):
    def test_agent_media_path_accepts_child(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            self.assertEqual(_agent_media_path(root, "2026/photo.jpg"), root / "2026/photo.jpg")

    def test_agent_media_path_rejects_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(HTTPException) as caught:
                _agent_media_path(Path(directory).resolve(), "../secret.jpg")
            self.assertEqual(caught.exception.status_code, 400)

    def test_agent_token_uses_configured_secret(self):
        settings = Settings(ingest_agent_token="scanner-secret")
        _verify_agent_token(settings, "scanner-secret")
        with self.assertRaises(HTTPException) as caught:
            _verify_agent_token(settings, "wrong")
        self.assertEqual(caught.exception.status_code, 401)

    def test_agent_sources_parse_json(self):
        settings = Settings(ingest_agent_sources='{"ts228":"/mnt/photos"}')
        self.assertEqual(settings.ingest_agent_sources, {"ts228": "/mnt/photos"})

    def test_nested_metadata_is_json_safe(self):
        captured_at = datetime(2026, 11, 6, 18, 30, 45)
        metadata = {
            "date_taken": captured_at,
            "exif": {"original": captured_at},
            "source": Path("2026/photo.jpg"),
        }

        self.assertEqual(
            metadata_to_json_safe(metadata),
            {
                "date_taken": "2026-11-06T18:30:45",
                "exif": {"original": "2026-11-06T18:30:45"},
                "source": "2026/photo.jpg",
            },
        )


if __name__ == "__main__":
    unittest.main()
