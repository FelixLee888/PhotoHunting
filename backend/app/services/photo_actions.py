"""Reversible Bin operations and explicitly confirmed original-file deletion."""
from datetime import datetime
import os
import stat
from pathlib import Path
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
    if user.get("permanently_deleted_at"):
        raise ValueError("Permanently deleted items cannot be restored.")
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


def unlink_original(item, settings):
    """Unlink exactly one regular file beneath a configured media root.

    Walk using directory descriptors with NOFOLLOW so symlinks cannot redirect
    deletion. Missing leaves are retryable successes, but missing/unmounted roots
    or parents are errors. Never remove folders, sidecars, or duplicate copies.
    """
    from app.services.source_paths import resolve_source_path

    source = Path(os.path.abspath(resolve_source_path(item.source_path, settings)))
    roots = [
        Path(os.path.abspath(resolve_source_path(root, settings)))
        for root in settings.media_roots
    ]
    root = next((root for root in sorted(roots, key=lambda p: len(p.parts), reverse=True)
                 if source != root and source.is_relative_to(root)), None)
    if root is None:
        raise ValueError("Original is outside configured media roots. Nothing deleted.")
    relative = source.relative_to(root)
    # Resolving the configured root permits legitimate mount-point aliases, but
    # every directory beneath it must be a real directory, not a symlink.
    directory = os.open(root.resolve(strict=True), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in relative.parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        name = relative.name
        try:
            before = os.stat(name, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            return False
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("Original is not a regular file (symlinks and folders cannot be deleted).")
        if item.file_size is not None and item.file_size != before.st_size:
            raise ValueError("Original has changed since indexing. Nothing deleted; re-index it first.")
        if item.modified_at_fs is not None and abs(item.modified_at_fs.timestamp() - before.st_mtime) > 2:
            raise ValueError("Original has changed since indexing. Nothing deleted; re-index it first.")
        os.unlink(name, dir_fd=directory)
        return True
    finally:
        os.close(directory)


def mark_permanently_deleted(item):
    metadata = dict(item.metadata_json or {})
    user = dict(metadata.get("photohunting_user") or {})
    user.pop("trashed_at", None)
    user.pop("previous_deleted_at", None)
    user["permanently_deleted_at"] = datetime.utcnow().isoformat()
    metadata["photohunting_user"] = user
    item.metadata_json = metadata
    item.deleted_at = item.deleted_at or datetime.utcnow()
    item.analysis_status = "skipped"
    item.analysis_worker_id = None
    item.analysis_claimed_at = None
    item.analysis_heartbeat_at = None
