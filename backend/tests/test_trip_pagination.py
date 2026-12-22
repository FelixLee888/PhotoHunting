from datetime import datetime,timedelta
from unittest.mock import patch

from sqlalchemy import create_engine,text
from sqlalchemy.orm import Session

from app.api import media
from app.db.session import Base
from app.models import MediaItem
from app.services.summary_store import ensure_materialized_summary_schema


def test_album_pages_continue_past_500_and_dates_filter_before_paging():
    engine=create_engine('sqlite:///:memory:')
    with engine.begin() as connection:
        ensure_materialized_summary_schema(connection)
        for n in range(610):
            day=datetime(2020,1,1)+timedelta(days=n)
            connection.execute(text('insert into media_summary_trips values (:m,:s,:t,1,:d,:d,null,CURRENT_TIMESTAMP)'),dict(m='image',s='*',t=f'{day:%Y-%m-%d} Trip',d=day))
    media.invalidate_media_summary_caches()
    args=dict(media_type='image',analysis_status=None,country=None,region=None,city=None,tag=None,date_from=None,date_to=None)
    with Session(engine) as db,patch.object(media,'_supports_materialized_summary',return_value=True):
        first=media.list_media_trips(db=db,limit=500,offset=0,**args)
        second=media.list_media_trips(db=db,limit=500,offset=500,**args)
        assert len(first)==500 and len(second)==110
        assert len({r.trip_name for r in first+second})==610
        assert (first+second)[-1].trip_name=='2020-01-01 Trip'
        assert media.list_media_trips(db=db,limit=500,offset=1000,**args)==[]
        args['date_to']=datetime(2020,1,2).date()
        early=media.list_media_trips(db=db,limit=1,offset=1,**args)
        assert early[0].trip_name=='2020-01-01 Trip'
    media.invalidate_media_summary_caches();engine.dispose()
