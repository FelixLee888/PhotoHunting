"""Local, serialized creative effects. Original media and analysis records stay untouched."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import platform
import subprocess
import shutil
import time
from uuid import UUID, uuid4

from fastapi import HTTPException
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[3]
WORKER = 'FelixsMacStudio-qwen4-mlx'
JOBS = ROOT / 'data/image-edit/jobs'
GATE = ROOT / 'data/image-edit/cinematic.lock'


def available() -> bool:
    model = ROOT / 'data/image-edit/models/flux2-klein-9b-q4'
    return (platform.system() == 'Darwin' and platform.machine() == 'arm64'
            and (ROOT / '.venv-image-edit/bin/python').is_file()
            and all((model / c / 'model.safetensors.index.json').is_file()
                    for c in ('transformer', 'text_encoder', 'vae')))


def open_gate():
    GATE.parent.mkdir(parents=True, exist_ok=True)
    return GATE.open('a+')


@contextmanager
def analysis_slot(worker_id: str):
    """Shared lock spans the claim commit, closing the claim/pause race."""
    if worker_id != WORKER:
        yield
        return
    with open_gate() as gate:
        try:
            fcntl.flock(gate, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise HTTPException(503, 'Local GPU is reserved for a photo effect. Retry shortly.')
        try:
            yield
        finally:
            fcntl.flock(gate, fcntl.LOCK_UN)


def job_dir(job_id: str) -> Path:
    try:
        if str(UUID(job_id)) != job_id:
            raise ValueError
    except ValueError:
        raise HTTPException(404, 'Effect not found')
    return JOBS / job_id


def read_job(job_id: str) -> dict:
    path = job_dir(job_id) / 'status.json'
    try:
        status = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, 'Effect not found')
    # Do not expose local paths, subprocess logs or process IDs to clients.
    return {key: status.get(key) for key in ('id', 'media_id', 'state', 'message')}


def start_job(media_id: str, preview: Path, database_url: str) -> dict:
    if not available():
        raise HTTPException(503, 'FLUX Cinematic is not installed on this server.')
    if not database_url.startswith('sqlite:///'):
        raise HTTPException(503, 'Local GPU coordination requires SQLite.')
    gate = open_gate()
    try:
        try:
            fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise HTTPException(409, 'Another AI effect is running. Try again after it finishes.')
        # Temporary previews only; bound both retention and total storage.
        JOBS.mkdir(parents=True, exist_ok=True)
        old = sorted((p for p in JOBS.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
        for index, path in enumerate(old):
            try:
                UUID(path.name)
            except ValueError:
                continue
            if time.time() - path.stat().st_mtime > 7 * 86400 or index < len(old) - 49:
                shutil.rmtree(path)
        job_id = str(uuid4())
        folder = job_dir(job_id)
        folder.mkdir(parents=True, mode=0o700)
        # Restrict cost: long edge 768, dimensions in multiples of 16; tiny
        # padding preserves framing and avoids stretching extreme aspect ratios.
        with Image.open(preview) as source:
            im = ImageOps.exif_transpose(source).convert('RGB')
            im.thumbnail((768, 768), Image.Resampling.LANCZOS)
            width = max(128, (im.width + 15) // 16 * 16)
            height = max(128, (im.height + 15) // 16 * 16)
            ImageOps.pad(im, (width, height), method=Image.Resampling.LANCZOS).save(folder / 'input.png')
        status = {'id': job_id, 'media_id': media_id, 'state': 'waiting',
                  'message': 'Waiting for Florence to finish its current photo…'}
        (folder / 'status.json').write_text(json.dumps(status))
        database = str(Path(database_url.removeprefix('sqlite:///')).expanduser().resolve())
        with (folder / 'job.log').open('w') as log:
            subprocess.Popen([
                str(ROOT / '.venv-image-edit/bin/python'), str(ROOT / 'scripts/flux_cinematic_job.py'),
                '--job', str(folder), '--database', database, '--gate-fd', str(gate.fileno()),
                '--width', str(width), '--height', str(height),
            ], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                pass_fds=(gate.fileno(),), start_new_session=True,
                env=dict(os.environ, PYTHONUNBUFFERED='1', HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1'))
        return status
    finally:
        # Child inherited this same open-file description and retains the lock.
        gate.close()
