from __future__ import annotations

import argparse

from sqlalchemy import and_, func, not_, or_, select, update

from app.db.session import SessionLocal
from app.models import MediaItem


HONG_KONG_BOUNDS = (22.15, 22.6, 113.8, 114.5)


def hong_kong_gps_filter():
    min_latitude, max_latitude, min_longitude, max_longitude = HONG_KONG_BOUNDS
    return and_(
        MediaItem.latitude.between(min_latitude, max_latitude),
        MediaItem.longitude.between(min_longitude, max_longitude),
    )


def hong_kong_alias_filter():
    return MediaItem.country.in_(("Hong Kong", "Hong Kong SAR", "hong kong", "hong kong sar"))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Normalize existing Hong Kong photo records to country='Hong Kong'.",
    )
    parser.add_argument("--dry-run", action="store_true", help="Count matching records without updating them.")
    args = parser.parse_args()

    active = MediaItem.deleted_at.is_(None)
    gps_match = hong_kong_gps_filter()
    alias_match = hong_kong_alias_filter()
    outside_gps = or_(
        MediaItem.latitude.is_(None),
        MediaItem.longitude.is_(None),
        not_(gps_match),
    )
    with SessionLocal() as db:
        gps_count = int(db.scalar(select(func.count(MediaItem.id)).where(active, gps_match)) or 0)
        alias_only_count = int(
            db.scalar(select(func.count(MediaItem.id)).where(active, alias_match, outside_gps)) or 0
        )
        matched = gps_count + alias_only_count

        if not args.dry_run and matched:
            gps_result = db.execute(
                update(MediaItem)
                .where(active, gps_match, or_(MediaItem.country.is_(None), MediaItem.country != "Hong Kong"))
                .values(country="Hong Kong")
            )
            alias_result = db.execute(
                update(MediaItem)
                .where(active, alias_match, MediaItem.country != "Hong Kong")
                .values(country="Hong Kong")
            )
            db.commit()
            updated = int(gps_result.rowcount or 0) + int(alias_result.rowcount or 0)
        else:
            updated = 0

    action = "would update" if args.dry_run else "updated"
    print(
        f"Hong Kong country backfill: matched={matched} (gps={gps_count}, alias_only={alias_only_count}), "
        f"{action}={matched if args.dry_run else updated}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
