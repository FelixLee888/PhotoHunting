from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services.metadata import extract_image_metadata


def test_iphone_exif_sub_ifds_provide_capture_date_and_gps():
    image = MagicMock()
    image.__enter__.return_value = image
    image.size = (4284, 5712)
    image.format = "JPEG"
    image.mode = "RGB"
    image.getbands.return_value = ("R", "G", "B")
    image.info = {}
    image.getxmp.return_value = {}
    exif = MagicMock()
    exif.items.return_value = [(34853, 1234), (34665, 5678), (271, "Apple")]
    exif.get_ifd.side_effect = lambda key: {
        34665: {36867: "2026:12:06 18:24:43"},
        34853: {1: "N", 2: (22, 16, 46.908), 3: "E", 4: (114, 11, 28.95)},
    }[key]
    image.getexif.return_value = exif

    with patch("app.services.metadata.Image.open", return_value=image):
        metadata = extract_image_metadata(Path("iphone.jpeg"))

    assert metadata["date_taken"] == datetime(2026, 12, 6, 18, 24, 43)
    assert abs(metadata["latitude"] - 22.27969667) < 0.00001
    assert abs(metadata["longitude"] - 114.191375) < 0.00001
