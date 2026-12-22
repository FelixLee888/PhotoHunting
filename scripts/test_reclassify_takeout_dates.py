import json
import sqlite3
import sys
from datetime import datetime,timezone
from pathlib import Path

import pytest
sys.path.insert(0,str(Path(__file__).parent))
from reclassify_takeout_dates import build_plan


def test_repaired_album_splits_across_capture_years(tmp_path):
    database=tmp_path/'db.sqlite';destination=tmp_path/'Photo';ledger=tmp_path/'ledger.json'
    folder=destination/'2026/2026-12-17 Wedding'
    with sqlite3.connect(database) as db:
        db.execute('create table media_items(id,checksum,source_path,file_size,date_taken,metadata_json,deleted_at,trip_name)')
        for n,day in enumerate(['2002-12-31','2004-06-06']):
            captured=datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
            meta={'iphone_import':{'folder':folder.name},'google_takeout':{'metadata':{
                'creationTime':{'timestamp':'1545375976'},'photoTakenTime':{'timestamp':str(int(captured.timestamp()))}}}}
            db.execute('insert into media_items(id,checksum,source_path,file_size,date_taken,metadata_json,deleted_at) values (?,?,?,?,?,?,null)',(str(n),'sha',
                '/share/Public/Photo/2026/2026-12-17 Wedding/Photo/'+str(n)+'.jpg',12,
                captured.replace(tzinfo=None).isoformat(),json.dumps(meta)))
    plan=build_plan(database,destination,ledger,folder)
    assert [m['new_folder'] for m in plan['moves']]==['2002-12-31 Wedding','2004-06-06 Wedding']
    assert plan['moves'][0]['new']=='/share/Public/Photo/2002/2002-12-31 Wedding/Photo/0.jpg'
    with sqlite3.connect(database) as db:
        db.execute("update media_items set date_taken='2026-12-17 00:00:00' where id='0'")
    with pytest.raises(ValueError,match='Repair metadata'):
        build_plan(database,destination,ledger,folder)



def test_original_video_capture_timezone_and_existing_title(tmp_path):
    database=tmp_path/'db.sqlite';destination=tmp_path/'Photo';ledger=tmp_path/'ledger.json'
    folder=destination/'2026/2026-12-15 Memories'
    with sqlite3.connect(database) as db:
        db.execute('create table media_items(id,checksum,source_path,file_size,date_taken,metadata_json,deleted_at,trip_name)')
        meta={'iphone_import':{'folder':folder.name},'google_takeout':{
            'match_method':'original_takeout_embedded_creation_date',
            'original_embedded':{'Keys:CreationDate':'2017:11:10 08:55:19+09:00'}}}
        db.execute('insert into media_items values (?,?,?,?,?,?,null,?)',('video','sha',
            '/share/Public/Photo/2026/2026-12-15 Memories/video/clip.mp4',12,
            '2017-11-09 23:55:19',json.dumps(meta),folder.name))
        db.execute('insert into media_items values (?,?,?,?,?,?,null,?)',('existing','other',
            '/share/Public/Photo/2017/2017-11-09 Jeju/video/clip.mp4',12,
            '2017-11-09 23:55:19','{}','2017-11-09 Jeju'))
    plan=build_plan(database,destination,ledger,folder)
    assert plan['moves'][0]['new_folder']=='2017-11-09 Jeju'
    assert plan['moves'][0]['new'].endswith('clip-sha-video.mp4')


def test_parallel_moves_preserve_single_ledger_and_resume(tmp_path):
    from reclassify_takeout_dates import apply_parallel
    import hashlib
    database=tmp_path/'db.sqlite';destination=tmp_path/'Photo';ledger=tmp_path/'ledger.json'
    old_folder='2026-12-15 Memories';moves=[];entries={}
    with sqlite3.connect(database) as db:
        db.execute('create table media_items(id primary key,source_path,filename,trip_name,metadata_json,analysis_status,analysis_claimed_at)')
        for number in range(8):
            filename=f'{number}.mp4';old=f'/share/Public/Photo/2026/{old_folder}/video/{filename}'
            source=destination/old.removeprefix('/share/Public/Photo/');source.parent.mkdir(parents=True,exist_ok=True)
            content=f'video-{number}'.encode();source.write_bytes(content);checksum=hashlib.sha256(content).hexdigest()
            new=f'/share/Public/Photo/2017/2017-11-09 Jeju/video/{filename}'
            moves.append(dict(id=str(number),old=old,new=new,old_folder=old_folder,new_folder='2017-11-09 Jeju',size=len(content),checksum=checksum))
            entries[str(number)]={'target':str(source),'target_sha256':checksum}
            db.execute('insert into media_items values(?,?,?,?,?,?,null)',(str(number),old,filename,old_folder,json.dumps({'iphone_import':{'folder':old_folder}}),'skipped'))
    ledger.write_text(json.dumps(entries));plan=dict(database=str(database),destination=str(destination),ledger=str(ledger),moves=moves)
    plan_path=tmp_path/'plan.json'
    result=apply_parallel(plan,plan_path,4)
    assert result['moved']==8 and result['deferred']==0
    assert all('/2017/2017-11-09 Jeju/' in entry['target'] for entry in json.loads(ledger.read_text()).values())
    assert apply_parallel(plan,plan_path,4)['moved']==0
    with sqlite3.connect(database) as db:
        assert db.execute("select count(*) from media_items where analysis_status='skipped'").fetchone()[0]==8
        assert db.execute('select count(*) from photo_naming_reservations').fetchone()[0]==0


def test_unindexed_collision_gets_new_target_and_lease_is_updated(tmp_path):
    from reclassify_takeout_dates import resolve_filesystem_collisions
    database=tmp_path/'db.sqlite';destination=tmp_path/'Photo'
    old='/share/Public/Photo/2026/2026-12-15 Memories/video/clip.mp4'
    new='/share/Public/Photo/2017/2017-11-09 Jeju/video/clip.mp4'
    source=destination/old.removeprefix('/share/Public/Photo/');source.parent.mkdir(parents=True);source.write_bytes(b'incoming')
    target=destination/new.removeprefix('/share/Public/Photo/');target.parent.mkdir(parents=True);target.write_bytes(b'existing')
    with sqlite3.connect(database) as db:
        db.execute('create table media_items(id,source_path)');db.execute('insert into media_items values(?,?)',('video',old))
        db.execute('create table photo_naming_reservations(media_id,new_path)');db.execute('insert into photo_naming_reservations values(?,?)',('video',new))
    plan=dict(database=str(database),destination=str(destination),moves=[dict(id='video',old=old,new=new,checksum='abcdef')])
    saved=tmp_path/'plan.json';saved.write_text(json.dumps(plan))
    fixed=resolve_filesystem_collisions(plan,saved)
    assert fixed['moves'][0]['new'].endswith('clip-abcdef-video.mp4')
    assert target.read_bytes()==b'existing' and source.read_bytes()==b'incoming'
    with sqlite3.connect(database) as db:assert db.execute('select new_path from photo_naming_reservations').fetchone()[0]==fixed['moves'][0]['new']


def test_resume_adopts_verified_same_date_title_refinement(tmp_path):
    from reclassify_takeout_dates import adopt_correctly_renamed_paths
    database=tmp_path/'db.sqlite';old='/share/Public/Photo/2026/2026-12-15 Memories/video/a.mp4'
    planned='/share/Public/Photo/2017/2017-11-09 Memories/video/a.mp4'
    current='/share/Public/Photo/2017/2017-11-09 Jeju/video/a.mp4'
    with sqlite3.connect(database) as db:
        db.execute('create table media_items(id,source_path,checksum,file_size,date_taken,trip_name,metadata_json)')
        db.execute('create table photo_naming_reservations(media_id)')
        db.execute('insert into media_items values(?,?,?,?,?,?,?)',('video',current,'sha',10,'2017-11-09 23:55:19','2017-11-09 Jeju',json.dumps({'iphone_import':{'folder':'2017-11-09 Jeju'}})))
    plan=dict(database=str(database),moves=[dict(id='video',old=old,new=planned,new_folder='2017-11-09 Memories',checksum='sha',size=10)])
    saved=tmp_path/'plan.json';saved.write_text(json.dumps(plan))
    fixed=adopt_correctly_renamed_paths(plan,saved)
    assert fixed['moves'][0]['new']==current
    assert fixed['moves'][0]['new_folder']=='2017-11-09 Jeju'
    with sqlite3.connect(database) as db:db.execute("update media_items set checksum='changed'")
    fixed['moves'][0]['new']=planned
    with pytest.raises(ValueError,match='Unverified path'):
        adopt_correctly_renamed_paths(fixed,saved)
