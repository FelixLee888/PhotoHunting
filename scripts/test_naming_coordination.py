import json
import sqlite3
import unicodedata
from pathlib import Path

from consolidate_iphone_days import NAMING_STATUS, _path_key, _reserve_for_naming, _finish_naming


def database(tmp_path):
    path=tmp_path/"test.db"
    db=sqlite3.connect(path,timeout=.1)
    db.executescript("""
        create table media_items (id text primary key, source_path text, filename text,
        trip_name text, metadata_json text, analysis_status text, analysis_claimed_at text);
        create table photo_naming_reservations (media_id text primary key,old_path text,
        new_path text,old_status text);
    """)
    db.execute("insert into media_items values (?,?,?,?,?,?,?)",
        ("photo","old","a.jpg","old-folder",json.dumps({"iphone_import":{"folder":"old-folder"},"ai_analysis":{"caption":"keep"}}),"pending",None))
    db.commit()
    return db,path


def move():
    return {"id":"photo","old":"old","new":"new","new_folder":"new-folder"}


def test_claimed_photo_is_untouched(tmp_path):
    db,path=database(tmp_path)
    db.execute("update media_items set analysis_status='claimed',analysis_claimed_at='now'");db.commit()
    assert _reserve_for_naming(db,move()) is None
    assert db.execute("select source_path,analysis_status from media_items").fetchone()==("old","claimed")
    assert db.execute("select count(*) from photo_naming_reservations").fetchone()[0]==0


def test_reservation_blocks_worker_claim_and_releases_db_lock(tmp_path):
    db,path=database(tmp_path)
    assert _reserve_for_naming(db,move())==("old","pending")
    # Same conditional status update used by Florence's atomic claim.
    with sqlite3.connect(path,timeout=.1) as worker:
        assert worker.execute("update media_items set analysis_status='claimed' where id='photo' "
            "and analysis_status in ('pending','failed','completed')").rowcount==0
        # Other workers can still write while NAS operations are in progress.
        worker.execute("insert into media_items (id,analysis_status) values ('other','claimed')")
    _finish_naming(db,move(),"b.jpg","pending")
    assert db.execute("select source_path,filename,analysis_status from media_items where id='photo'").fetchone()==("new","b.jpg","pending")
    with sqlite3.connect(path) as worker:
        assert worker.execute("update media_items set analysis_status='claimed' where id='photo' "
            "and analysis_status in ('pending','failed','completed')").rowcount==1
        assert worker.execute("select source_path from media_items where id='photo'").fetchone()[0]=="new"


def test_crash_resume_and_ai_metadata_survive(tmp_path):
    db,path=database(tmp_path)
    _reserve_for_naming(db,move())
    db.close()
    db=sqlite3.connect(path)
    assert _reserve_for_naming(db,move())==("old","pending")
    db.execute("update media_items set metadata_json=json_set(metadata_json,'$.ai_analysis.caption','new AI result')")
    db.commit()
    _finish_naming(db,move(),"a.jpg","pending")
    meta=json.loads(db.execute("select metadata_json from media_items where id='photo'").fetchone()[0])
    assert meta["ai_analysis"]["caption"]=="new AI result"
    assert meta["iphone_import"]["folder"]=="new-folder"
    assert db.execute("select count(*) from photo_naming_reservations").fetchone()[0]==0


def test_worker_claim_first_wins(tmp_path):
    db,path=database(tmp_path)
    with sqlite3.connect(path) as worker:
        worker.execute("update media_items set analysis_status='claimed',analysis_claimed_at='now' where id='photo'")
    assert _reserve_for_naming(db,move()) is None


def test_path_matching_never_stats_nas(monkeypatch):
    def fail(*args,**kwargs):
        raise AssertionError("Unexpected filesystem lookup")
    monkeypatch.setattr(Path,"resolve",fail)
    monkeypatch.setattr(Path,"stat",fail)
    p="/Volumes/Public/Photo/Café/a.jpg"
    assert _path_key(Path(unicodedata.normalize("NFD",p)))==p
    assert _path_key(Path("/Volumes/Public/Photo/2021/../2022/a.jpg"))=="/Volumes/Public/Photo/2022/a.jpg"


def test_full_plan_moves_only_unclaimed_and_updates_ledger(tmp_path):
    from consolidate_iphone_days import apply_plan, CANONICAL_ROOT
    import hashlib
    db,path=database(tmp_path)
    root=tmp_path/"photos"
    old_folder="2021-01-01 Memories"
    new_folder="2021-01-01 London"
    source=root/"2021"/old_folder/"Photo"/"a.jpg"
    source.parent.mkdir(parents=True);source.write_bytes(b"test photo")
    companion=Path(str(source)+".takeout.json")
    companion.write_text(json.dumps({"schema":"photohunting.takeout.v1", "media_sha256":hashlib.sha256(b"test photo").hexdigest()}))
    old=CANONICAL_ROOT+str(source.relative_to(root))
    new=CANONICAL_ROOT+str(Path("2021")/new_folder/"Photo"/"a.jpg")
    db.execute("update media_items set source_path=?,trip_name=? where id='photo'",(old,old_folder));db.commit()
    ledger=tmp_path/"ledger.json"
    ledger.write_text(json.dumps({"test":{"target":str(source)}}))
    plan={"database":str(path),"destination":str(root),"ledger":str(ledger),
        "moves":[{"id":"photo","old":old,"new":new,"old_folder":old_folder,
            "new_folder":new_folder,"size":10,"checksum":hashlib.sha256(b"test photo").hexdigest()}]}
    result=apply_plan(plan,tmp_path/"plan.json")
    assert result["moved"]==1 and result["deferred"]==0
    target=root/"2021"/new_folder/"Photo"/"a.jpg"
    assert target.read_bytes()==b"test photo" and not source.exists()
    assert Path(str(target)+".takeout.json").is_file() and not companion.exists()
    assert json.loads(ledger.read_text())["test"]["target"]==str(target)
    assert db.execute("select source_path,analysis_status from media_items where id='photo'").fetchone()==(new,"pending")
    assert apply_plan(plan,tmp_path/"plan.json")["moved"]==0


def test_busy_result_writer_keeps_recoverable_reservation(tmp_path):
    db,path=database(tmp_path)
    _reserve_for_naming(db,move())
    writer=sqlite3.connect(path)
    writer.execute("BEGIN IMMEDIATE")
    assert _finish_naming(db,move(),"a.jpg","pending") is False
    writer.rollback();writer.close()
    assert _reserve_for_naming(db,move())==("old","pending")
    assert _finish_naming(db,move(),"a.jpg","pending") is True
