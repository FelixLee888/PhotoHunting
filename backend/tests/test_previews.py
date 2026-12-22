from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from app.core.config import Settings
from app.services.previews import ensure_preview, preview_url_for_media


def test_pending_photo_gets_a_preview_without_waiting_for_analysis(tmp_path):
    source = tmp_path / 'pending.jpg'
    Image.new('RGB', (200, 100), 'blue').save(source)
    settings = Settings(preview_cache_dir=str(tmp_path / 'previews'), source_path_mappings={})
    item = SimpleNamespace(id='pending-photo', media_type='image', analysis_status='pending', source_path=str(source), checksum='abcdef')
    preview = ensure_preview(item, settings)
    assert preview is not None
    with Image.open(preview) as image:
        assert image.format == 'JPEG'
        assert image.size == (200, 100)
    assert preview_url_for_media(item.id, 'image', 'pending') == '/api/media/pending-photo/preview'


def test_missing_source_does_not_claim_a_preview_exists(tmp_path):
    settings = Settings(preview_cache_dir=str(tmp_path / 'previews'), source_path_mappings={})
    item = SimpleNamespace(id='missing', media_type='image', analysis_status='pending', source_path=str(tmp_path / 'missing.jpg'), checksum='abcdef')
    assert ensure_preview(item, settings) is None


def test_video_offers_preview_without_waiting_for_analysis():
    assert preview_url_for_media('video', 'video', 'skipped') == '/api/media/video/preview'
    assert preview_url_for_media('video', 'video', 'pending', variant='tv') == '/api/media/video/preview/tv'
    assert preview_url_for_media('video', 'video', 'pending', '/custom.jpg') == '/custom.jpg'


def test_real_short_video_frame_is_generated_resized_and_cached(tmp_path):
    import subprocess
    from unittest.mock import patch
    from app.services.previews import _ffmpeg_executable
    executable = _ffmpeg_executable()
    assert executable, 'Packaged FFmpeg must be installed'
    source = tmp_path / 'short portrait.mp4'
    subprocess.run([executable, '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
                    'color=c=red:s=120x240:d=0.2', '-c:v', 'mpeg4', '-y', str(source)], check=True)
    settings = Settings(preview_cache_dir=str(tmp_path/'cache'), preview_max_dimension=96)
    item = SimpleNamespace(id='short-video', media_type='video', source_path=str(source), checksum='test')
    preview = ensure_preview(item, settings)
    assert preview is not None
    with Image.open(preview) as image:
        assert image.format == 'JPEG' and image.size == (48,96)
        assert image.getpixel((20,20))[0] > 200
    with patch('app.services.previews.subprocess.run', side_effect=AssertionError('Cached frame decoded again')):
        assert ensure_preview(item, settings) == preview
    tv = ensure_preview(item, settings, variant='tv')
    assert tv and tv != preview


def test_corrupt_video_fails_cleanly_and_does_not_leave_temp_files(tmp_path):
    source=tmp_path/'corrupt.mov';source.write_bytes(b'not a video')
    item=SimpleNamespace(id='bad-video',media_type='video',source_path=str(source),checksum='test')
    settings=Settings(preview_cache_dir=str(tmp_path/'cache'))
    assert ensure_preview(item,settings) is None
    assert not list((tmp_path/'cache').glob('*.jpg'))
    assert not list((tmp_path/'cache').glob('*.tmp'))
