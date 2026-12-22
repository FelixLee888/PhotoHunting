#!/usr/bin/env python3
"""Reclassify a repaired imported album by verified Takeout capture dates.

Metadata restoration and naming are separate operations. This saved-plan command
handles cross-year moves that the ordinary same-year title refinement forbids.
It reuses naming reservations, backups, companion moves and ledger reconciliation.
"""
import argparse
from datetime import datetime, timezone
import fcntl
import os
from concurrent.futures import ThreadPoolExecutor
import json
import re
import unicodedata
import time
from pathlib import Path
import sqlite3

from consolidate_iphone_days import CANONICAL_ROOT, apply_plan, _atomic_json, _backup_database, _path_key
from auto_title_iphone_days import _refresh_renamed_trips


def build_plan(database: Path, destination: Path, ledger: Path, folder: Path) -> dict:
    relative = folder.relative_to(destination)
    if len(relative.parts) != 2 or relative.parts[0] != relative.parts[1][:4]:
        raise ValueError('Expected year/date-title folder')
    old_folder = relative.parts[1]
    datetime.strptime(old_folder[:10], '%Y-%m-%d')
    title = old_folder[11:].strip()
    if not title:
        raise ValueError('Missing album title')
    canonical = CANONICAL_ROOT + str(relative) + '/'
    moves = []
    reserved = set()
    with sqlite3.connect(database) as db:
        named_folders = {}
        for (name,) in db.execute('select distinct trip_name from media_items where deleted_at is null and trip_name is not null'):
            if re.fullmatch(r'\d{4}-\d{2}-\d{2} [^/\\]+', name) and not name.endswith(' Memories'):
                named_folders.setdefault(name[:10], set()).add(name)
        rows=db.execute('select id,checksum,source_path,file_size,date_taken,metadata_json from media_items '
                        'where deleted_at is null and substr(source_path,1,?)=? order by source_path',
                        (len(canonical),canonical))
        for media_id, checksum, source, size, date_taken, raw in rows:
            metadata=json.loads(raw or '{}')
            takeout=metadata.get('google_takeout',{}).get('metadata',{})
            # Never use Google upload creationTime or a filesystem modification date.
            stamp=takeout.get('photoTakenTime',{}).get('timestamp')
            if not metadata.get('iphone_import'):
                raise ValueError(f'Missing verified import provenance: {media_id}')
            if stamp:
                captured=datetime.fromtimestamp(int(stamp),timezone.utc).replace(tzinfo=None)
            else:
                provenance=metadata.get('google_takeout',{})
                original=provenance.get('original_embedded') or {}
                value=original.get('Keys:CreationDate') or original.get('QuickTime:CreateDate')
                if provenance.get('match_method') != 'original_takeout_embedded_creation_date' or not value:
                    raise ValueError(f'Missing verified Takeout capture provenance: {media_id}')
                value=re.sub(r'^(\d{4}):(\d{2}):(\d{2})',r'\1-\2-\3',value)
                captured=datetime.fromisoformat(value)
                captured=captured.replace(tzinfo=timezone.utc) if captured.tzinfo is None else captured
                captured=captured.astimezone(timezone.utc).replace(tzinfo=None)
            stored=datetime.fromisoformat(date_taken)
            if stored.tzinfo:
                stored=stored.astimezone(timezone.utc).replace(tzinfo=None)
            if abs((stored-captured).total_seconds()) > 1:
                raise ValueError(f'Repair metadata before reclassification: {media_id}')
            tail=Path(source.removeprefix(canonical))
            if len(tail.parts)!=2 or tail.parts[0] not in {'Photo','video'}:
                raise ValueError(f'Unexpected imported media layout: {source}')
            new_folder=f'{captured:%Y-%m-%d} {title}'
            existing=named_folders.get(f'{captured:%Y-%m-%d}',set())
            if title == 'Memories' and len(existing) == 1:
                new_folder=next(iter(existing))
            target=CANONICAL_ROOT+f'{captured:%Y}/'+new_folder+'/'+str(tail)
            if target == source:
                continue
            if target in reserved or db.execute('select 1 from media_items where source_path=? and id!=?',(target,media_id)).fetchone():
                tail=tail.with_name(f'{tail.stem[:180]}-{checksum[:10]}-{media_id[:8]}{tail.suffix}')
                target=CANONICAL_ROOT+f'{captured:%Y}/'+new_folder+'/'+str(tail)
                if target in reserved or db.execute('select 1 from media_items where source_path=? and id!=?',(target,media_id)).fetchone():
                    raise ValueError(f'Target path collision: {target}')
            reserved.add(target)
            moves.append(dict(id=media_id,checksum=checksum,size=size,old=source,new=target,
                              old_folder=old_folder,new_folder=new_folder))
    if not moves:
        raise ValueError('No misclassified repaired photos in this folder')
    return dict(version=1,database=str(database.resolve()),destination=str(destination.resolve()),
                ledger=str(ledger.resolve()),moves=moves)


def adopt_correctly_renamed_paths(plan: dict, plan_path: Path) -> dict:
    """Accept verified same-date title refinements made between saved-plan runs."""
    changed=[]
    with sqlite3.connect(plan['database']) as db:
        db.row_factory=sqlite3.Row
        for move in plan['moves']:
            row=db.execute('select source_path,checksum,file_size,date_taken,trip_name,metadata_json from media_items where id=?',(move['id'],)).fetchone()
            current=row['source_path']
            if current in {move['old'],move['new']}:continue
            if not current.startswith(CANONICAL_ROOT):raise ValueError('Unexpected relocated path: '+move['id'])
            parts=Path(current.removeprefix(CANONICAL_ROOT)).parts
            day=row['date_taken'][:10]
            if (day!=move['new_folder'][:10] or len(parts)!=4 or parts[0]!=day[:4] or parts[1][:10]!=day or
                parts[1]!=row['trip_name'] or row['checksum']!=move['checksum'] or
                row['file_size']!=move['size'] or
                json.loads(row['metadata_json']).get('iphone_import',{}).get('folder')!=parts[1]):
                raise ValueError('Unverified path change: '+move['id'])
            if db.execute('select 1 from photo_naming_reservations where media_id=?',(move['id'],)).fetchone():
                raise ValueError('Unexpected lease on relocated record: '+move['id'])
            move.setdefault('previous_targets',[]).append(move['new'])
            move['new']=current;move['new_folder']=parts[1];changed.append(move['id'])
    if changed:
        snapshot=plan_path.with_suffix('.pre-title-rebase.json')
        if not snapshot.exists():snapshot.write_bytes(plan_path.read_bytes())
        _atomic_json(plan_path,plan)
    print(json.dumps({'verified_title_refinements_adopted':len(changed)}),flush=True)
    return plan


def resolve_filesystem_collisions(plan: dict, plan_path: Path) -> dict:
    """Inventory directories once, retaining unindexed/case-equivalent files."""
    directories={}
    def key(value):return unicodedata.normalize('NFC',value).casefold()
    def names(directory):
        directory=Path(directory)
        if directory not in directories:
            try:directories[directory]={key(name) for name in os.listdir(directory)}
            except FileNotFoundError:directories[directory]=set()
        return directories[directory]
    with sqlite3.connect(plan['database']) as db:
        current=dict(db.execute('select id,source_path from media_items'))
    changed=[]
    for move in plan['moves']:
        if current[move['id']] == move['new']:continue
        source=Path(plan['destination'])/move['old'].removeprefix(CANONICAL_ROOT)
        target=Path(plan['destination'])/move['new'].removeprefix(CANONICAL_ROOT)
        if key(source.name) not in names(source.parent):continue  # Resume existing moved target; checksum checked by mover.
        if key(target.name) in names(target.parent):
            old_target=move['new']
            base=f'{source.stem[:180]}-{move["checksum"][:10]}-{move["id"][:8]}'
            candidate=target.with_name(base+source.suffix);number=1
            while key(candidate.name) in names(target.parent):
                candidate=target.with_name(f'{base}-{number}'+source.suffix);number+=1
            move.setdefault('previous_targets',[]).append(old_target)
            move['new']=CANONICAL_ROOT+str(candidate.relative_to(plan['destination']))
            changed.append(move['id'])
            names(target.parent).add(key(candidate.name))
        else:names(target.parent).add(key(target.name))
    if changed:
        snapshot=plan_path.with_suffix('.pre-collision-recovery.json')
        if not snapshot.exists():snapshot.write_bytes(plan_path.read_bytes())
        _atomic_json(plan_path,plan)
    # Repair a durable lease after a plan's collision target was changed. The
    # history also makes a crash between plan save and lease commit recoverable.
    with sqlite3.connect(plan['database'],timeout=10) as db:
        for move in plan['moves']:
            lease=db.execute('select new_path from photo_naming_reservations where media_id=?',(move['id'],)).fetchone()
            if lease and lease[0] != move['new']:
                if current[move['id']] != move['old'] or lease[0] not in move.get('previous_targets',[]):
                    raise ValueError('Conflicting lease: '+move['id'])
                db.execute('update photo_naming_reservations set new_path=? where media_id=?',(move['new'],move['id']))
    print(json.dumps({'filesystem_collisions_avoided':len(changed)}),flush=True)
    return plan


def apply_parallel(plan: dict, plan_path: Path, workers: int) -> dict:
    """Parallelize NAS latency; isolate worker ledgers and merge centrally.

    Caller holds the importer lock. Workers operate on disjoint IDs using the
    existing durable database leases. Only the coordinator writes the real ledger.
    """
    backup=plan_path.with_suffix('.sqlite.backup')
    ledger_backup=plan_path.with_suffix('.ledger.backup.json')
    _backup_database(Path(plan['database']),backup)
    if not ledger_backup.exists():
        ledger_backup.write_bytes(Path(plan['ledger']).read_bytes())
    directory=plan_path.parent/(plan_path.stem+'.workers')
    directory.mkdir(exist_ok=True)
    # A committed path means its companion was already moved before commit.
    # Avoid thousands of redundant NAS stats when retrying a handful of leases.
    with sqlite3.connect(plan['database']) as db:
        db.execute('create table if not exists photo_naming_reservations (media_id text primary key, old_path text not null, new_path text not null, old_status text not null)')
        db.commit()
        pending=[]
        for move in plan['moves']:
            current=db.execute('select source_path from media_items where id=?',(move['id'],)).fetchone()[0]
            lease=db.execute('select 1 from photo_naming_reservations where media_id=?',(move['id'],)).fetchone()
            if current != move['new'] or lease:
                pending.append(move)
    shards=[]
    for number in range(workers):
        saved=directory/f'worker-{number}.json'
        ledger=directory/f'worker-{number}.ledger.json'
        # Only this shard's records are needed; copying the complete importer
        # ledger into every worker caused unnecessary serialization and I/O.
        master=json.loads(Path(plan['ledger']).read_text())
        wanted={_path_key(Path(plan['destination'])/move[path].removeprefix(CANONICAL_ROOT))
                for move in pending[number::workers] for path in ('old','new')}
        subset={name:entry for name,entry in master.items() if entry.get('target') and _path_key(Path(entry['target'])) in wanted}
        _atomic_json(ledger,subset)
        # Share the immutable pre-job backup rather than copy multi-GB SQLite.
        for source,target in [(backup,saved.with_suffix('.sqlite.backup')),
                              (ledger_backup,saved.with_suffix('.ledger.backup.json'))]:
            if not target.exists():os.link(source,target)
        shard=dict(plan,ledger=str(ledger.resolve()),moves=pending[number::workers])
        _atomic_json(saved,shard)
        shards.append((shard,saved))
    results=[];errors=[]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures=[pool.submit(apply_plan,shard,saved,db_timeout=2.0) for shard,saved in shards]
        for future in futures:
            try:results.append(future.result())
            except Exception as error:errors.append(str(error))
    # Reconcile all committed moves, including any completed before an interruption.
    ledger=json.loads(Path(plan['ledger']).read_text())
    by_target={_path_key(Path(entry['target'])):entry for entry in ledger.values() if entry.get('target')}
    with sqlite3.connect(plan['database']) as db:
        remaining=0
        for move in plan['moves']:
            current=db.execute('select source_path from media_items where id=?',(move['id'],)).fetchone()[0]
            if current != move['new']:remaining+=1
            old=Path(plan['destination'])/move['old'].removeprefix(CANONICAL_ROOT)
            target=Path(plan['destination'])/move['new'].removeprefix(CANONICAL_ROOT)
            entry=by_target.get(_path_key(old)) or by_target.get(_path_key(target))
            if entry is None:raise ValueError('Missing importer ledger entry: '+move['id'])
            entry['target']=str(Path(plan['destination'])/current.removeprefix(CANONICAL_ROOT))
    _atomic_json(Path(plan['ledger']),ledger)
    if errors:raise RuntimeError('; '.join(errors))
    return dict(planned=len(plan['moves']),completed_total=len(plan['moves'])-remaining,moved=sum(r['moved'] for r in results),
                resumed=sum(r['resumed'] for r in results),deferred=remaining,
                database_backup=str(backup),ledger_backup=str(ledger_backup))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder',type=Path,required=True)
    parser.add_argument('--destination',type=Path,default=Path('/Volumes/Public/Photo'))
    parser.add_argument('--database',type=Path,default=Path('data/photohunting.db'))
    parser.add_argument('--ledger',type=Path,default=Path('import-plans/completed.json'))
    parser.add_argument('--plan',type=Path,required=True)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--workers',type=int,choices=range(1,5),default=1)
    args=parser.parse_args()
    args.plan.parent.mkdir(parents=True,exist_ok=True)
    with (args.ledger.parent/'.iphone-import.lock').open('a+') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if not args.apply:
            if args.plan.exists():
                raise FileExistsError('Saved plan already exists')
            plan=build_plan(args.database,args.destination,args.ledger,args.folder)
            _atomic_json(args.plan,plan)
            print(json.dumps({'planned':len(plan['moves']),'folders':len({m['new_folder'] for m in plan['moves']}),'years':sorted({m['new_folder'][:4] for m in plan['moves']})}),flush=True)
            return
        plan=json.loads(args.plan.read_text())
        if (plan['database'],plan['destination'],plan['ledger']) != (str(args.database.resolve()),str(args.destination.resolve()),str(args.ledger.resolve())):
            raise ValueError('Saved plan paths differ from arguments')
        plan=adopt_correctly_renamed_paths(plan,args.plan)
        plan=resolve_filesystem_collisions(plan,args.plan)
        result=apply_parallel(plan,args.plan,args.workers)
        for attempt in range(2):
            if not result['deferred']:break
            print(json.dumps({'retry_deferred':result['deferred'],'attempt':attempt+1}),flush=True)
            time.sleep(1)
            result=apply_parallel(plan,args.plan,args.workers)
        _atomic_json(args.plan.with_suffix('.result.json'),result)
        if result['deferred']:
            raise RuntimeError('Some active worker items deferred; rerun this saved plan')
        _refresh_renamed_trips(plan)
        print(json.dumps(result),flush=True)


if __name__=='__main__':main()
