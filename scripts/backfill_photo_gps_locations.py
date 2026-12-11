from __future__ import annotations

import argparse
from typing import Any

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models import MediaItem
from app.services.gps_geocoder import reverse_geocode_coordinates


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Replace path-derived locations with cities resolved from embedded photo GPS metadata."
    )
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--max-distance-km", type=float, default=120.0)
    parser.add_argument("--max-items", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def _float_value(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def main() -> int:
    args = parse_args()
    scanned = 0
    geotagged = 0
    located = 0
    cleared = 0
    corrected = 0
    last_id: str | None = None

    with SessionLocal() as db:
        raw_connection = db.connection().connection
        if not args.dry_run:
            raw_connection.execute("DROP TABLE IF EXISTS temp.gps_location_updates")
            raw_connection.execute(
                """
                CREATE TEMP TABLE gps_location_updates (
                    id TEXT PRIMARY KEY,
                    latitude REAL,
                    longitude REAL,
                    country TEXT,
                    region TEXT,
                    city TEXT,
                    place TEXT,
                    landmark TEXT
                )
                """
            )
        while True:
            statement = (
                select(
                    MediaItem.id,
                    MediaItem.metadata_json,
                    MediaItem.latitude,
                    MediaItem.longitude,
                    MediaItem.country,
                    MediaItem.region,
                    MediaItem.city,
                    MediaItem.place,
                    MediaItem.landmark,
                )
                .where(MediaItem.deleted_at.is_(None), MediaItem.media_type == "image")
                .order_by(MediaItem.id)
                .limit(args.batch_size)
            )
            if last_id is not None:
                statement = statement.where(MediaItem.id > last_id)
            rows = db.execute(statement).all()
            if not rows:
                break

            updates: list[dict[str, object]] = []
            for row in rows:
                if args.max_items and scanned >= args.max_items:
                    break
                scanned += 1
                last_id = row.id
                metadata = row.metadata_json or {}
                latitude = _float_value(metadata.get("latitude"))
                longitude = _float_value(metadata.get("longitude"))
                location = reverse_geocode_coordinates(
                    latitude,
                    longitude,
                    max_distance_km=args.max_distance_km,
                )
                if latitude is not None and longitude is not None:
                    geotagged += 1
                if location:
                    located += 1
                else:
                    cleared += 1

                expected = {
                    "id": row.id,
                    "latitude": latitude,
                    "longitude": longitude,
                    "country": location.get("country") if location else None,
                    "region": location.get("region") if location else None,
                    "city": location.get("city") if location else None,
                    "place": location.get("place") if location else None,
                    "landmark": None,
                }
                current = {
                    "id": row.id,
                    "latitude": row.latitude,
                    "longitude": row.longitude,
                    "country": row.country,
                    "region": row.region,
                    "city": row.city,
                    "place": row.place,
                    "landmark": row.landmark,
                }
                if expected != current:
                    corrected += 1
                    updates.append(expected)

            if updates and not args.dry_run:
                raw_connection.executemany(
                    """
                    INSERT OR REPLACE INTO gps_location_updates (
                        id, latitude, longitude, country, region, city, place, landmark
                    ) VALUES (
                        :id, :latitude, :longitude, :country, :region, :city, :place, :landmark
                    )
                    """,
                    updates,
                )
            elif args.dry_run:
                db.rollback()

            print(
                f"progress scanned={scanned} geotagged={geotagged} located={located} "
                f"cleared={cleared} corrected={corrected}",
                flush=True,
            )
            if args.max_items and scanned >= args.max_items:
                break

        if corrected and not args.dry_run:
            raw_connection.execute(
                """
                UPDATE media_items
                SET latitude = (SELECT latitude FROM gps_location_updates u WHERE u.id = media_items.id),
                    longitude = (SELECT longitude FROM gps_location_updates u WHERE u.id = media_items.id),
                    country = (SELECT country FROM gps_location_updates u WHERE u.id = media_items.id),
                    region = (SELECT region FROM gps_location_updates u WHERE u.id = media_items.id),
                    city = (SELECT city FROM gps_location_updates u WHERE u.id = media_items.id),
                    place = (SELECT place FROM gps_location_updates u WHERE u.id = media_items.id),
                    landmark = (SELECT landmark FROM gps_location_updates u WHERE u.id = media_items.id)
                WHERE id IN (SELECT id FROM gps_location_updates)
                """
            )
            raw_connection.commit()

    print(f"scanned={scanned}")
    print(f"geotagged={geotagged}")
    print(f"located={located}")
    print(f"cleared={cleared}")
    print(f"corrected={corrected}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
