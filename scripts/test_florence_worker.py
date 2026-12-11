import tempfile
import unittest
from pathlib import Path

from PIL import Image

from scripts.florence_worker import PhotoHuntingApiClient


class LocalSourceMapTests(unittest.TestCase):
    def test_reads_mapped_photo_without_api_stream(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            photo = root / "trip" / "photo.jpg"
            photo.parent.mkdir()
            Image.new("RGB", (2, 3), "red").save(photo)
            client = PhotoHuntingApiClient(
                api_base_url="http://localhost:8000/api",
                worker_id="test",
                analysis_model="test",
                analysis_version="test",
                timeout_seconds=1,
                request_retries=1,
                retry_delay_seconds=0,
                source_path_maps=[f"/share/photos={root}"],
            )
            try:
                client._request = lambda *_args, **_kwargs: self.fail("unexpected network request")
                image = client.fetch_image("http://localhost/stream", "/share/photos/trip/photo.jpg")
                self.assertEqual(image.size, (2, 3))
                image.close()
                self.assertIsNone(client.mapped_source_path("/share/other/photo.jpg"))
            finally:
                client.close()


if __name__ == "__main__":
    unittest.main()
