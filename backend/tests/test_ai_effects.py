from pathlib import Path
from unittest.mock import patch, MagicMock
import fcntl
import importlib.util
import json
import os
import subprocess
import sys
from uuid import uuid4

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import effects
from app.api.deps import settings_dependency
from app.core.config import Settings
from app.db.session import Base, get_db
from app.models import MediaItem
from app.services import ai_effects as ai


def test_gate_blocks_only_local_worker_and_releases(tmp_path, monkeypatch):
    monkeypatch.setattr(ai, 'GATE', tmp_path/'gate')
    with ai.analysis_slot(ai.WORKER): pass
    assert ai.GATE.exists()
    with ai.open_gate() as gate:
        fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(HTTPException) as e:
            with ai.analysis_slot(ai.WORKER): pass
        assert e.value.status_code == 503
        with ai.analysis_slot('other-worker'): pass
    with ai.analysis_slot(ai.WORKER): pass


def test_start_copies_preview_and_passes_serialization_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(ai, 'ROOT', tmp_path)
    monkeypatch.setattr(ai, 'JOBS', tmp_path/'jobs')
    monkeypatch.setattr(ai, 'GATE', tmp_path/'gate')
    monkeypatch.setattr(ai, 'available', lambda: True)
    source = tmp_path/'source.jpg'; Image.new('RGB', (1200,1600), 'red').save(source)
    original = source.read_bytes(); held = []
    def spawn(command, **kwargs):
        held.append(os.dup(kwargs['pass_fds'][0]))
        assert command[command.index('--width')+1] == '576'
        assert command[command.index('--height')+1] == '768'
        return MagicMock(pid=1)
    with patch.object(ai.subprocess, 'Popen', side_effect=spawn):
        job = ai.start_job('a'*32, source, 'sqlite:///'+str(tmp_path/'library.db'))
        assert source.read_bytes() == original
        assert Image.open(ai.job_dir(job['id'])/'input.png').size == (576,768)
        with pytest.raises(HTTPException) as e: ai.start_job('a'*32,source,'sqlite:///library.db')
        assert e.value.status_code == 409
    for fd in held: os.close(fd)
    assert ai.read_job(job['id'])['state'] == 'waiting'
    with pytest.raises(HTTPException): ai.job_dir('../source.jpg')


def test_endpoints_validate_media_and_hide_unfinished_files(tmp_path, monkeypatch):
    engine=create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool)
    Base.metadata.create_all(engine)
    mid='a'*32
    with Session(engine) as db:
        db.add(MediaItem(id=mid,checksum='preview',source_path='test.jpg',filename='test.jpg',media_type='video',analysis_status='pending',metadata_json={},tags=[])); db.commit()
    app=FastAPI();app.include_router(effects.router)
    def session():
        with Session(engine) as db: yield db
    app.dependency_overrides[get_db]=session
    app.dependency_overrides[settings_dependency]=lambda: Settings(_env_file=None,preview_cache_dir=str(tmp_path))
    monkeypatch.setattr(ai,'JOBS',tmp_path/'jobs'); monkeypatch.setattr(ai,'available',lambda:True)
    with TestClient(app) as client:
        assert client.post('/effects/cinematic',json={'media_id':'bad'}).status_code==422
        assert client.post('/effects/cinematic',json={'media_id':'b'*32}).status_code==404
        assert client.post('/effects/cinematic',json={'media_id':mid}).status_code==422
        with Session(engine) as db:
            item=db.get(MediaItem,mid);item.media_type='image';db.commit()
        preview=tmp_path/f'{mid}-preview-tv.jpg';Image.new('RGB',(10,10)).save(preview)
        with patch.object(ai,'start_job',return_value={'id':str(uuid4()),'state':'waiting'}) as start:
            assert client.post('/effects/cinematic',json={'media_id':mid}).status_code==202
            assert start.call_args.args[1]==preview
        job=str(uuid4());folder=ai.job_dir(job);folder.mkdir(parents=True)
        (folder/'status.json').write_text(json.dumps({'id':job,'state':'running','secret':'not exposed'}))
        assert 'secret' not in client.get(f'/effects/cinematic/{job}').json()
        assert client.get(f'/effects/cinematic/{job}/image').status_code==409
        Image.new('RGB',(8,8)).save(folder/'cinematic.png')
        (folder/'status.json').write_text(json.dumps({'id':job,'state':'completed'}))
        response=client.get(f'/effects/cinematic/{job}/image');assert response.status_code==200
        assert response.headers['cache-control']=='private, no-store'
    engine.dispose()


def test_supervisor_restores_florence_when_generation_fails(tmp_path, monkeypatch):
    # Load the pure-Python supervisor without importing MLX or using real launchctl.
    script = Path(__file__).resolve().parents[2]/'scripts/flux_cinematic_job.py'
    spec=importlib.util.spec_from_file_location('cinematic_supervisor_test',script)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    (tmp_path/'status.json').write_text(json.dumps({'id':'test','media_id':'a'*32}))
    gate=(tmp_path/'gate').open('w');fd=os.dup(gate.fileno())
    monkeypatch.setattr(sys,'argv',['job','--job',str(tmp_path),'--database','unused','--gate-fd',str(fd),'--width','576','--height','768'])
    db=MagicMock();db.__enter__.return_value.execute.return_value.fetchone.return_value=(0,)
    monkeypatch.setattr(module.sqlite3,'connect',lambda *a,**kw:db)
    commands=[]
    def run(command,**kw):
        commands.append(command)
        return subprocess.CompletedProcess(command,0,stdout='\n path = /existing/florence.plist\n',stderr='')
    monkeypatch.setattr(module.subprocess,'run',run)
    monkeypatch.setattr(module.subprocess,'Popen',lambda *a,**kw: MagicMock(pid=999,poll=lambda:1,returncode=1))
    monkeypatch.setattr(module.os,'setpriority',lambda *a:None)
    monkeypatch.setattr(module,'swap_mb',lambda:0)
    monkeypatch.setattr(module.signal,'signal',lambda *a:None)
    assert module.main()==1
    receipt=json.loads((tmp_path/'florence-receipt.json').read_text())
    assert receipt['paused'] and receipt['resumed'] and receipt['claims_at_pause']==0
    assert any(c[:2]==['launchctl','bootstrap'] and c[-1]=='/existing/florence.plist' for c in commands)
    assert json.loads((tmp_path/'status.json').read_text())['state']=='failed'
    gate.close()
