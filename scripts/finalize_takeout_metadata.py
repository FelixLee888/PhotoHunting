"""Verify a completed repair and refresh only affected browsing summaries."""
import argparse
import json
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'backend'))
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from app.services.summary_store import _refresh_year_summary, _refresh_month_summary, _refresh_trip_summary, refresh_materialized_totals
from repair_takeout_metadata import atomic


def finalize(work, wait=False):
    plan = json.loads((work / 'plan.json').read_text())
    expected = {item['id'] for item in plan['matches']}
    while True:
        receipts = {}
        for path in (work / 'items').glob('*.json'):
            record = json.loads(path.read_text())
            if record.get('state') == 'done':
                receipts[path.stem] = record
        if expected <= receipts.keys():
            break
        atomic(work / 'completion.json', {'state': 'waiting_for_repair', 'done': len(expected & receipts.keys()), 'total': len(expected)})
        if not wait:
            return
        time.sleep(30)
    db = sqlite3.connect(plan['database'], timeout=10)
    db.row_factory = sqlite3.Row
    years, months, trips = set(), set(), set()
    methods = Counter()
    folder_date_mismatches = Counter()
    for item in plan['matches']:
        row = db.execute('select * from media_items where id=?', (item['id'],)).fetchone()
        receipt = receipts[item['id']]
        metadata = json.loads(row['metadata_json'] or '{}')
        if row['checksum'] != receipt['new_sha256'] or metadata.get('date_taken') != row['date_taken']:
            raise ValueError('Database verification failed for ' + item['id'])
        if row['analysis_status'] == 'naming_reserved':
            raise ValueError('Outstanding repair reservation for ' + item['id'])
        methods[item.get('match_method', 'import_ledger_and_sidecar_name')] += 1
        imported_folder = metadata.get('iphone_import', {}).get('folder', '')
        if imported_folder and row['date_taken'] and imported_folder[:10] != row['date_taken'][:10]:
            folder_date_mismatches[imported_folder] += 1
        for before_after in (receipt['original_row'], dict(row)):
            date = before_after.get('date_taken')
            for media in ('*', row['media_type']):
                for status in ('*', before_after.get('analysis_status') or '*'):
                    if date:
                        year, month = int(date[:4]), int(date[5:7])
                        years.add((media, status, year))
                        months.add((media, status, year, month))
                    if before_after.get('trip_name'):
                        trips.add((media, status, before_after['trip_name']))
    db.close()
    engine = create_engine('sqlite:///' + plan['database'], connect_args={'timeout': 0.25})
    tasks = [(_refresh_year_summary, dict(media_scope=m, status_scope=s, year_value=y)) for m,s,y in sorted(years)]
    tasks += [(_refresh_month_summary, dict(media_scope=m, status_scope=s, year_value=y, month_value=n)) for m,s,y,n in sorted(months)]
    tasks += [(_refresh_trip_summary, dict(media_scope=m, status_scope=s, trip_name=t)) for m,s,t in sorted(trips)]
    tasks += [(refresh_materialized_totals, {})]
    for index, (function, kwargs) in enumerate(tasks):
        for attempt in range(120):
            try:
                with engine.begin() as connection:
                    function(connection, **kwargs)
                break
            except OperationalError as error:
                if 'locked' not in str(error).lower() or attempt == 119:
                    raise
                time.sleep(1)
        if index % 25 == 0:
            atomic(work / 'completion.json', {'state': 'refreshing_summaries', 'verified': len(expected), 'summaries_done': index + 1, 'summaries_total': len(tasks)})
        time.sleep(0.1)
    atomic(work / 'completion.json', {'state': 'complete', 'verified': len(expected), 'embedded_changed': sum(receipts[i]['embedded_changed'] for i in expected), 'match_methods': dict(methods), 'summary_scopes_refreshed': len(tasks),
        'folder_reclassification_required': dict(folder_date_mismatches)})

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--work-dir', type=Path, required=True)
    parser.add_argument('--wait', action='store_true')
    args = parser.parse_args()
    try:
        finalize(args.work_dir, args.wait)
    except Exception as error:
        atomic(args.work_dir / 'completion.json', {'state': 'verification_failed', 'error': str(error)})
        raise
