"""Apply individually reviewed approximate landmark geotags with original backups."""
import argparse,fcntl,json,os,sqlite3,subprocess,time
from pathlib import Path
from datetime import datetime
from repair_takeout_metadata import atomic,digest,probe
from consolidate_iphone_days import _reserve_for_naming,_media_path,_path_key,NAMING_STATUS

def gps_tags(location):
    if location.get('confidence') != 'high' or not location.get('reference'):
        raise ValueError('A reviewed high-confidence identification and reference are required')
    lat,lon=location['latitude'],location['longitude']
    radius=location['radius_m']
    if not (-90 <= lat <= 90 and -180 <= lon <= 180 and radius > 0):
        raise ValueError('Invalid approximate coordinates or radius')
    tags = ['-EXIF:GPSLatitude='+str(abs(lat)), '-EXIF:GPSLatitudeRef='+('N' if lat>=0 else 'S'),
            '-EXIF:GPSLongitude='+str(abs(lon)), '-EXIF:GPSLongitudeRef='+('E' if lon>=0 else 'W'),
            '-EXIF:GPSProcessingMethod='+('USER CONFIRMED LOCATION' if location.get('basis') == 'user_confirmed_location' else 'USER ITINERARY INFERENCE' if location.get('basis') == 'user_itinerary' else 'VISUAL LANDMARK INFERENCE'), '-EXIF:GPSHPositioningError='+str(radius)]
    if location.get('basis') == 'user_confirmed_location':
        tags += ['-XMP-photoshop:Country='+location['country'], '-XMP-photoshop:State='+(location.get('region') or ''), '-XMP-photoshop:City='+(location.get('city') or ''), '-XMP-iptcCore:Location='+location['place']]
    return tags

def apply(plan_path,backup_root,tool,limit=0):
    plan=json.loads(plan_path.read_text());work=plan_path.parent
    ledger_path=Path(plan['ledger']);root=ledger_path.parent
    with (root/'.iphone-import.lock').open('a+') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        db=sqlite3.connect(plan['database'],timeout=10);db.row_factory=sqlite3.Row
        backup=work/'database.sqlite.backup'
        if not backup.exists():
            with sqlite3.connect(backup) as out:db.backup(out)
        ledger=json.loads(ledger_path.read_text())
        if not (work/'ledger.backup.json').exists():atomic(work/'ledger.backup.json',ledger)
        entries={_path_key(Path(v['target'])):v for v in ledger.values() if v.get('target')}
        result={'updated':0,'deferred':0,'preserved_existing_gps':0,'total':len(plan['items'])}
        for item in plan['items']:
            if limit and result['updated']>=limit:break
            journal=work/'items'/(item['id']+'.json')
            if journal.exists():
                receipt=json.loads(journal.read_text())
                if receipt.get('state')!='done':raise ValueError('Interrupted item needs recovery review: '+item['id'])
                current=db.execute('select source_path,checksum,file_size from media_items where id=?',(item['id'],)).fetchone()
                if current is None or current['checksum']!=receipt['new_sha256']:raise ValueError('Completed receipt no longer matches database')
                actual=_media_path(Path('/Volumes/Public/Photo'),current['source_path'])
                entry=entries.get(_path_key(actual))
                if entry is not None:entry.update(target_sha256=receipt['new_sha256'],target_size=current['file_size'],visual_geolocation_repair={'backup':receipt['backup'],'location':item['visual_geolocation']})
                result['updated']+=1;continue
            row=db.execute('select * from media_items where id=?',(item['id'],)).fetchone()
            if row is None or row['deleted_at']:raise ValueError('Media disappeared: '+item['id'])
            if row['latitude'] is not None or row['longitude'] is not None:
                result['preserved_existing_gps']+=1;continue
            target=_media_path(Path('/Volumes/Public/Photo'),row['source_path'])
            if target.suffix.lower() not in {'.jpg','.jpeg'}:raise ValueError('Reviewed JPEG required')
            location=item['visual_geolocation'];tags=gps_tags(location)
            move={'id':item['id'],'old':row['source_path'],'new':row['source_path']}
            reservation=_reserve_for_naming(db,move)
            if reservation is None:result['deferred']+=1;continue
            atomic(journal,{'state':'prepared','original_row':dict(row),'location':location})
            if digest(target)!=row['checksum']:raise ValueError('Source checksum changed')
            before=probe(tool,target)
            if before.get('Composite:GPSLatitude') is not None or before.get('EXIF:GPSLatitude') is not None:
                raise ValueError('Embedded GPS already exists; preserve and review')
            original=Path(str(target)+'_original')
            backup=backup_root/'media'/target.relative_to('/Volumes/Public/Photo')
            if original.exists() or backup.exists():raise ValueError('Original backup collision')
            backup.parent.mkdir(parents=True,exist_ok=True)
            subprocess.run(tool+['-P']+tags+[str(target)],capture_output=True,text=True,check=True,timeout=120)
            after=probe(tool,target)
            lat=after.get('Composite:GPSLatitude',after.get('EXIF:GPSLatitude'))
            lon=after.get('Composite:GPSLongitude',after.get('EXIF:GPSLongitude'))
            if lat is None or lon is None or abs(lat-location['latitude'])>1e-5 or abs(lon-location['longitude'])>1e-5:
                raise ValueError('Embedded GPS read-back failed')
            original.rename(backup)
            sha=digest(target);stat=target.stat()
            companion={'schema':'photohunting.location.v1','media_sha256':sha,'metadata':{'visual_geolocation':location,'latitude':lat,'longitude':lon}}
            atomic(Path(str(target)+'.location.json'),companion)
            takeout=Path(str(target)+'.takeout.json')
            if takeout.exists():
                data=json.loads(takeout.read_text())
                if data.get('media_sha256')!=row['checksum']:raise ValueError('Unexpected Takeout companion checksum')
                data['media_sha256']=sha;atomic(takeout,data)
            db.execute('BEGIN IMMEDIATE')
            latest=db.execute('select metadata_json from media_items where id=? and analysis_status=?',(item['id'],NAMING_STATUS)).fetchone()
            if latest is None:raise ValueError('Lost metadata reservation')
            metadata=json.loads(latest[0] or '{}');metadata.update(companion['metadata'])
            db.execute('update media_items set latitude=?,longitude=?,country=?,region=?,city=?,place=?,landmark=?,checksum=?,file_size=?,metadata_json=?,analysis_status=?,modified_at_fs=? where id=? and analysis_status=?',
                (lat,lon,location['country'],location.get('region'),location.get('city'),location['place'],None if location.get('basis') == 'user_confirmed_location' else location['place'],sha,stat.st_size,json.dumps(metadata,ensure_ascii=False),reservation[1],datetime.fromtimestamp(stat.st_mtime).isoformat(sep=' '),item['id'],NAMING_STATUS))
            db.execute('delete from photo_naming_reservations where media_id=?',(item['id'],));db.commit()
            entry=entries.get(_path_key(target))
            if entry is not None:entry.update(target_sha256=sha,target_size=stat.st_size,visual_geolocation_repair={'backup':str(backup),'location':location})
            receipt=json.loads(journal.read_text());receipt.update(state='done',new_sha256=sha,backup=str(backup),source_path=row['source_path'])
            atomic(journal,receipt)
            if (result['updated']+1)%25==0:atomic(ledger_path,ledger)
            result['updated']+=1;atomic(work/'status.json',dict(state='running',**result))
            print(json.dumps(result),flush=True)
        atomic(ledger_path,ledger)
        atomic(work/'status.json',dict(state='complete' if result['updated']+result['preserved_existing_gps']==result['total'] else 'partial',**result))
        return result

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--plan',type=Path,required=True);p.add_argument('--backup-root',type=Path,required=True);p.add_argument('--exiftool',type=Path,required=True);p.add_argument('--limit',type=int,default=0)
    args=p.parse_args()
    try:apply(args.plan,args.backup_root,['/usr/bin/perl',str(args.exiftool)],args.limit)
    except Exception as error:
        atomic(args.plan.parent/'status.json',{'state':'needs_recovery_review','error':str(error)})
        raise
