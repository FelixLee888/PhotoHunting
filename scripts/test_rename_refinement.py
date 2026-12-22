import sqlite3,json,hashlib
import pytest
from rename_iphone_days import build_rename_plan

def test_explicit_placeholder_refinement_preserves_import_requirement(tmp_path):
    dest=tmp_path/'photos';old='2005-01-20 South America Trip';new='2005-01-20 Santiago @ Chile Trip'
    photo=dest/'2005'/old/'Photo/a.jpg';photo.parent.mkdir(parents=True);photo.write_bytes(b'a')
    dbpath=tmp_path/'db.sqlite'
    with sqlite3.connect(dbpath) as db:
        db.execute('create table media_items(id text,checksum text,source_path text,file_size int,metadata_json text,trip_name text)')
        db.execute('insert into media_items values (?,?,?,?,?,?)',('a',hashlib.sha256(b'a').hexdigest(),'/share/Public/Photo/2005/'+old+'/Photo/a.jpg',1,json.dumps({'iphone_import':{}}),old))
    args=(dbpath,dest,tmp_path/'ledger.json',{old:new})
    with pytest.raises(ValueError):build_rename_plan(*args)
    assert len(build_rename_plan(*args,placeholder_title='South America Trip')['moves'])==1
    with pytest.raises(ValueError):build_rename_plan(*args,placeholder_title='Other Trip')
    with sqlite3.connect(dbpath) as db:db.execute("update media_items set metadata_json='{}'")
    with pytest.raises(ValueError):build_rename_plan(*args,placeholder_title='South America Trip')
