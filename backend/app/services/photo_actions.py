"""User operations preserve source files and the analysis queue's ownership fields."""
from datetime import datetime
from sqlalchemy import Column, String, Table, MetaData

collection_metadata = MetaData()
collections = Table('photo_collections', collection_metadata,
    Column('id', String(32), primary_key=True), Column('name', String(160), nullable=False, unique=True))
collection_members = Table('photo_collection_members', collection_metadata,
    Column('collection_id', String(32), primary_key=True), Column('media_id', String(32), primary_key=True))


def user_trashed(item):
    return bool((item.metadata_json or {}).get('photohunting_user', {}).get('trashed_at'))


def set_user_trash(item, trashed):
    metadata = dict(item.metadata_json or {})
    user = dict(metadata.get('photohunting_user') or {})
    if trashed:
        if not user.get('trashed_at'):
            user['previous_deleted_at'] = item.deleted_at.isoformat() if item.deleted_at else None
            user['trashed_at'] = datetime.utcnow().isoformat()
        item.deleted_at = datetime.fromisoformat(user['trashed_at'])
    else:
        if not user.get('trashed_at'):
            return
        previous = user.pop('previous_deleted_at', None)
        user.pop('trashed_at', None)
        item.deleted_at = datetime.fromisoformat(previous) if previous else None
    metadata['photohunting_user'] = user
    item.metadata_json = metadata
