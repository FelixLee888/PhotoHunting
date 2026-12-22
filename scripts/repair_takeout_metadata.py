"""Restore provenance-matched Takeout metadata, retaining originals and worker state."""
import argparse,fcntl,hashlib,json,os,re,shutil,sqlite3,subprocess,sys,time
from pathlib import Path
from datetime import datetime,timezone

REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO/'backend'));sys.path.insert(0,str(REPO/'scripts'))
from consolidate_iphone_days import _reserve_for_naming, NAMING_STATUS
from app.services.gps_geocoder import reverse_geocode_coordinates

def digest(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  while b:=f.read(8*1024*1024):h.update(b)
 return h.hexdigest()
def atomic(path,data):
 path.parent.mkdir(parents=True,exist_ok=True)
 tmp=path.with_name('.'+path.name+'.tmp')
 with tmp.open('w') as f:json.dump(data,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
 tmp.replace(path)
def epoch(value):
 if not isinstance(value,str) or value.startswith(('0000','1904')):return None
 try:
  dt=datetime.fromisoformat(re.sub(r'^(\d{4}):(\d{2}):(\d{2})',r'\1-\2-\3',value))
  return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp()
 except ValueError:return None
def has_date(meta,timestamp):
 return any(k.split(':')[-1] in ('DateTimeOriginal','CreationDate','CreateDate')
   and (t:=epoch(v)) is not None and abs(t-timestamp)<=2 for k,v in meta.items())
def has_gps(meta,gps):
 if not gps:return True
 lat=meta.get('Composite:GPSLatitude',meta.get('EXIF:GPSLatitude'))
 lon=meta.get('Composite:GPSLongitude',meta.get('EXIF:GPSLongitude'))
 return isinstance(lat,(float,int)) and isinstance(lon,(float,int)) and abs(lat-gps['latitude'])<.00001 and abs(lon-gps['longitude'])<.00001
def write_tags(item,meta):
 dt=datetime.fromtimestamp(item['timestamp'],timezone.utc).strftime('%Y:%m:%d %H:%M:%S')
 tags=[]
 if not has_date(meta,item['timestamp']):
  if item['media_type']=='image':
   tags += ['-EXIF:DateTimeOriginal='+dt,'-EXIF:CreateDate='+dt,'-EXIF:OffsetTimeOriginal=+00:00','-EXIF:OffsetTimeDigitized=+00:00']
  else:
   tags += ['-QuickTime:CreateDate='+dt+'+00:00','-Keys:CreationDate='+dt+'+00:00','-TrackCreateDate='+dt+'+00:00','-MediaCreateDate='+dt+'+00:00']
  tags+=['-XMP-exif:DateTimeOriginal='+dt+'+00:00','-XMP:CreateDate='+dt+'+00:00']
 g=item['gps']
 if g and not has_gps(meta,g):
  lat,lon=g['latitude'],g['longitude'];alt=g.get('altitude') or 0
  if item['media_type']=='image':
   tags+=['-EXIF:GPSLatitude='+str(abs(lat)),'-EXIF:GPSLatitudeRef='+('N' if lat>=0 else 'S'),
    '-EXIF:GPSLongitude='+str(abs(lon)),'-EXIF:GPSLongitudeRef='+('E' if lon>=0 else 'W'),
    '-EXIF:GPSAltitude='+str(abs(alt)),'-EXIF:GPSAltitudeRef='+str(int(alt<0))]
  else:tags+=['-Keys:GPSCoordinates#='+f'{lat} {lon} {alt}']
 desc=item['takeout'].get('description')
 if desc:tags+=['-XMP-dc:Description='+desc]
 return tags
def probe(tool,path):
 proc=subprocess.run(tool+['-j','-n','-G1','-api','QuickTimeUTC=1','-DateTimeOriginal','-CreationDate','-CreateDate','-GPSLatitude','-GPSLongitude','-GPSCoordinates',str(path)],
   capture_output=True,text=True,env={**os.environ,'TZ':'UTC'},timeout=90,check=True)
 return json.loads(proc.stdout)[0]

def apply(plan_path,tool,work,backup_root,limit=0):
 plan=json.loads(plan_path.read_text());database=Path(plan['database']);ledger_path=Path(plan['ledger'])
 work.mkdir(parents=True,exist_ok=True)
 if not (work/'database.sqlite.backup').exists():
  with sqlite3.connect(database) as src,sqlite3.connect(work/'database.sqlite.backup') as out:src.backup(out)
 if not (work/'ledger.backup.json').exists():shutil.copy2(ledger_path,work/'ledger.backup.json')
 ledger=json.loads(ledger_path.read_text())
 embedded=json.loads((work/'embedded.json').read_text())
 by_file={r['SourceFile']:r for r in embedded['metadata']}
 summary={'updated':0,'embedded_changed':0,'embedded_preserved':0,'deferred':0,'errors':[]}
 start=time.monotonic()
 db=sqlite3.connect(database,timeout=10);db.row_factory=sqlite3.Row
 db.execute("""create table if not exists photo_naming_reservations (
  media_id text primary key,old_path text not null,new_path text not null,old_status text not null)""");db.commit()
 items=sorted(plan['matches'],key=lambda m:(m['media_type']!='image',m['file_size'] or 0))
 for item in items:
  journal=work/'items'/(item['id']+'.json')
  if journal.exists() and (receipt:=json.loads(journal.read_text())).get('state')=='done':
   record=ledger[item['ledger_source']]
   record['target_sha256']=receipt['new_sha256'];record['target_size']=receipt['new_size']
   record['takeout_metadata_repair']={'sidecar':item['sidecar'],'backup':receipt.get('backup')}
   continue
  if limit and summary['updated']>=limit:break
  target=Path(item['target']);lease=None
  try:
   if target.is_symlink() or not target.is_file():raise ValueError('Target is not a regular file')
   row=db.execute('select * from media_items where id=?',(item['id'],)).fetchone()
   if row['source_path']!=item['source_path']:raise ValueError('Target path changed since plan')
   record=ledger[item['ledger_source']]
   if row['checksum']!=item['checksum']:raise ValueError('Database checksum changed since plan')
   if not journal.exists():
    atomic(journal,{'state':'prepared','original_row':dict(row),'source':item['sidecar'],
       'old_mtime_ns':target.stat().st_mtime_ns})
   else:
    raise ValueError('Interrupted item requires recovery review before retry')
   lease={'id':item['id'],'old':item['source_path'],'new':item['source_path']}
   reservation=_reserve_for_naming(db,lease)
   if reservation is None:
    journal.unlink();summary['deferred']+=1;continue
   old_status=reservation[1]
   current=by_file[item['original']]
   tags=write_tags(item,current)
   changed=bool(tags)
   backup=None
   if changed:
    # Verify the actual NAS bytes against the import ledger before editing them.
    if digest(target)!=item['checksum']:raise ValueError('NAS checksum differs from verified import')
    original=Path(str(target)+'_original')
    if original.exists():raise ValueError('An ExifTool original backup already exists')
    rel=target.relative_to('/Volumes/Public/Photo')
    backup=backup_root/'media'/rel
    if backup.exists():raise ValueError('Backup collision')
    backup.parent.mkdir(parents=True,exist_ok=True)
    proc=subprocess.run(tool+['-P','-api','QuickTimeUTC=1']+tags+[str(target)],
      capture_output=True,text=True,env={**os.environ,'TZ':'UTC'},timeout=600)
    if proc.returncode or not original.is_file():raise ValueError('ExifTool did not produce a verified backup: '+proc.stderr[-400:])
    readback=probe(tool,target)
    if not has_date(readback,item['timestamp']) or not has_gps(readback,item['gps']):
     raise ValueError('Embedded metadata read-back did not match Takeout')
    original.rename(backup)
    new_sha=digest(target)
   else:
    # Bytes are unchanged, so preserve the existing verified content hash.
    new_sha=item['checksum']
   g=item['gps'];date=datetime.fromtimestamp(item['timestamp'],timezone.utc).replace(tzinfo=None).isoformat(sep=' ')
   normalized={'date_taken':date,'google_takeout':{'source_sidecar':item['sidecar'],'metadata':item['takeout'],'original_embedded':item.get('original_embedded'),
    'original_sha256':item['checksum'],'capture_timezone':'UTC','match_method':item.get('match_method','import_ledger_and_sidecar_name')}}
   if g:normalized.update({'latitude':g['latitude'],'longitude':g['longitude'],'gps_altitude':g.get('altitude')})
   if item['takeout'].get('description'):normalized['description']=item['takeout']['description']
   companion={'schema':'photohunting.takeout.v1','media_sha256':new_sha,'metadata':normalized}
   atomic(Path(str(target)+'.takeout.json'),companion)
   location=reverse_geocode_coordinates(g.get('latitude'),g.get('longitude')) if g else None
   stat=target.stat()
   db.execute('BEGIN IMMEDIATE')
   latest=db.execute('select metadata_json from media_items where id=? and analysis_status=?',(item['id'],NAMING_STATUS)).fetchone()
   if latest is None:raise ValueError('Metadata reservation changed')
   meta=json.loads(latest[0] or '{}');meta.update(normalized)
   if isinstance(meta.get('iphone_import'),dict):meta['iphone_import']['captured_at']=item['date_utc']
   values=[date,new_sha,stat.st_size,json.dumps(meta,ensure_ascii=False),old_status,datetime.fromtimestamp(stat.st_mtime).isoformat(sep=' ')]
   sql="update media_items set date_taken=?,checksum=?,file_size=?,metadata_json=?,analysis_status=?,modified_at_fs=?"
   if g:
    sql+=",latitude=?,longitude=?";values += [g['latitude'],g['longitude']]
    if location:
     for name in ('country','region','city','place'):
      sql+=','+name+'=?';values.append(location.get(name))
   sql+=' where id=? and analysis_status=?';values += [item['id'],NAMING_STATUS]
   if db.execute(sql,values).rowcount!=1:raise ValueError('Reserved record changed')
   db.execute('delete from photo_naming_reservations where media_id=?',(item['id'],));db.commit()
   record['target_sha256']=new_sha;record['target_size']=stat.st_size
   record['takeout_metadata_repair']={'sidecar':item['sidecar'],'backup':str(backup) if backup else None}
   original_journal=json.loads(journal.read_text());original_journal.update({'state':'done','new_sha256':new_sha,
    'backup':str(backup) if backup else None,'embedded_changed':changed,'new_size':stat.st_size})
   atomic(journal,original_journal)
   summary['updated']+=1;summary['embedded_changed' if changed else 'embedded_preserved']+=1
   if summary['updated']%25==0:
    atomic(ledger_path,ledger)
    print(json.dumps({**summary,'elapsed_seconds':round(time.monotonic()-start)}),flush=True);atomic(work/'status.json',summary)
  except Exception as exc:
   db.rollback()
   summary['errors'].append({'id':item['id'],'file':str(target),'error':str(exc)})
   # The durable reservation keeps a possibly edited file out of Florence's queue.
   # Unchanged files can safely be released while leaving the failure journal.
   if lease:
    try:
     if digest(target)==item['checksum']:
      db.execute('BEGIN IMMEDIATE')
      r=db.execute('select old_status from photo_naming_reservations where media_id=?',(item['id'],)).fetchone()
      if r:
       db.execute('update media_items set analysis_status=? where id=? and analysis_status=?',(r[0],item['id'],NAMING_STATUS))
       db.execute('delete from photo_naming_reservations where media_id=?',(item['id'],))
      db.commit()
    except Exception:db.rollback()
   print(json.dumps({'error':summary['errors'][-1]}),flush=True)
   if len(summary['errors'])>=5:break
 atomic(ledger_path,ledger)
 atomic(work/'status.json',summary)
 print(json.dumps(summary),flush=True)
 return summary

if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--plan',type=Path,required=True);p.add_argument('--work-dir',type=Path,required=True)
 p.add_argument('--backup-root',type=Path,required=True);p.add_argument('--exiftool',type=Path,required=True);p.add_argument('--limit',type=int,default=0)
 a=p.parse_args()
 with (REPO/'import-plans/.iphone-import.lock').open('a+') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
  apply(a.plan,['/usr/bin/perl',str(a.exiftool)],a.work_dir,a.backup_root,a.limit)
