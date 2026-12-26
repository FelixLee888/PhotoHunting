from PIL import Image, ImageDraw

from app.core.config import Settings
from app.services.face_previews import crop_face, ensure_person_preview
from test_faces_people import db_engine, db, add_media, face, ALICE_A
from app.services.people import replace_media_faces
from app.models import Person
from sqlalchemy import select


def test_crop_uses_original_pixels_and_preserves_aspect_ratio():
    image = Image.new("RGB", (2400, 1200), "blue")
    ImageDraw.Draw(image).rectangle((1000, 400, 1200, 600), fill="red")
    crop = crop_face(image, [1000 / 2400, 400 / 1200, 200 / 2400, 200 / 1200])
    assert crop.size == (360, 360)
    assert crop.getpixel((180, 180)) == (255, 0, 0)
    # A 20-pixel face is not resampled into a fake 384-pixel image.
    assert crop_face(image, [0.1, 0.1, 20 / 2400, 20 / 1200]).size == (36, 36)


def test_preview_prefers_large_face_and_caches_original_crop(db, tmp_path):
    for key, size, color, bbox in [
        ("small", (100, 100), "blue", [0.1, 0.1, 0.1, 0.1]),
        ("large", (2000, 1000), "red", [0.1, 0.1, 0.2, 0.4]),
    ]:
        source = tmp_path / f"{key}.jpg"
        Image.new("RGB", size, color).save(source)
        add_media(db, key, width=size[0], height=size[1])
        from app.models import MediaItem
        db.get(MediaItem, key).source_path = str(source)
        replace_media_faces(db, key, [face(ALICE_A, bbox=bbox, score=0.99 if key == "small" else 0.9)])
        db.commit()
    person = db.execute(select(Person)).scalar_one()
    settings = Settings(preview_cache_dir=str(tmp_path / "cache"))
    preview = ensure_person_preview(db, person.id, settings)
    assert preview.is_file()
    with Image.open(preview) as image:
        assert image.size == (384, 384)
        assert image.getpixel((192, 192))[0] > 240
    assert ensure_person_preview(db, person.id, settings) == preview
