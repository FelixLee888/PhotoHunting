from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import bindparam, or_, select, update

from app.db.session import SessionLocal
from app.models import MediaItem
from app.services.metadata import infer_location_from_path


DEFAULT_USER_AGENT = "PhotoHunting/1.0 (location metadata backfill)"
NOMINATIM_REVERSE_URL = "https://nominatim.openstreetmap.org/reverse"

CITY_KEYS = (
    "city",
    "town",
    "village",
    "municipality",
    "hamlet",
    "suburb",
    "county",
)
REGION_KEYS = (
    "state",
    "region",
    "state_district",
    "province",
    "county",
)
LANDMARK_KEYS = (
    "attraction",
    "tourism",
    "amenity",
    "building",
    "historic",
    "leisure",
    "natural",
    "peak",
    "island",
)
PLACE_KEYS = (
    *LANDMARK_KEYS,
    "neighbourhood",
    "suburb",
    "quarter",
    "city",
    "town",
    "village",
    "municipality",
    "county",
    "state",
    "country",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill missing location metadata. First uses path inference, then reverse geocodes "
            "GPS coordinates for rows still missing country/city/place."
        )
    )
    parser.add_argument("--batch-size", type=int, default=250)
    parser.add_argument("--coordinate-precision", type=int, default=4)
    parser.add_argument("--sleep-seconds", type=float, default=1.1)
    parser.add_argument("--timeout-seconds", type=float, default=20.0)
    parser.add_argument("--max-items", type=int, default=0)
    parser.add_argument("--max-requests", type=int, default=0)
    parser.add_argument("--analysis-status", type=str, default=None)
    parser.add_argument("--trip-name-like", type=str, default=None)
    parser.add_argument("--require-geotagged", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _first_non_empty(mapping: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = _clean_text(mapping.get(key))
        if value:
            return value
    return None


def _build_reverse_geocode_patch(latitude: float, longitude: float, payload: dict[str, Any]) -> dict[str, Any]:
    address = payload.get("address") or {}
    landmark = _first_non_empty(address, LANDMARK_KEYS)
    city = _first_non_empty(address, CITY_KEYS)
    region = _first_non_empty(address, REGION_KEYS)
    country = _clean_text(address.get("country"))
    place = landmark or _first_non_empty(address, PLACE_KEYS)

    patch = {
        "country": country,
        "region": region,
        "city": city,
        "place": place,
        "landmark": landmark,
        "reverse_geocode": {
            "provider": "nominatim",
            "query_latitude": round(latitude, 6),
            "query_longitude": round(longitude, 6),
            "country": country,
            "region": region,
            "city": city,
            "place": place,
            "landmark": landmark,
            "display_name": _clean_text(payload.get("display_name")),
        },
    }
    return {key: value for key, value in patch.items() if value}


def _reverse_geocode(
    client: httpx.Client,
    *,
    latitude: float,
    longitude: float,
    timeout_seconds: float,
    sleep_seconds: float,
    attempts: int = 4,
) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = client.get(
                NOMINATIM_REVERSE_URL,
                params={
                    "format": "jsonv2",
                    "lat": latitude,
                    "lon": longitude,
                    "zoom": 18,
                    "addressdetails": 1,
                    "namedetails": 0,
                },
                timeout=timeout_seconds,
            )
            if response.status_code in {429, 500, 502, 503, 504}:
                response.raise_for_status()
            response.raise_for_status()
            payload = response.json()
            time.sleep(sleep_seconds)
            return _build_reverse_geocode_patch(latitude, longitude, payload)
        except Exception as exc:  # pragma: no cover - operational path
            last_error = exc
            if attempt >= attempts:
                break
            time.sleep(max(sleep_seconds, attempt * 1.5))
    if last_error is not None:
        raise last_error
    return {}


def _location_missing(row) -> bool:
    return any(
        not _clean_text(value)
        for value in (row.country, row.region, row.city, row.place)
    )


def main() -> int:
    args = parse_args()
    scanned = 0
    updated = 0
    path_inferred = 0
    reverse_inferred = 0
    geocode_requests = 0
    geocode_cache_hits = 0
    geocode_failures = 0
    last_id: str | None = None
    coordinate_cache: dict[tuple[float, float], dict[str, Any]] = {}

    client = httpx.Client(
        headers={
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "application/json",
        }
    )

    try:
        with SessionLocal() as db:
            while True:
                statement = (
                    select(
                        MediaItem.id,
                        MediaItem.source_path,
                        MediaItem.latitude,
                        MediaItem.longitude,
                        MediaItem.country,
                        MediaItem.region,
                        MediaItem.city,
                        MediaItem.place,
                        MediaItem.landmark,
                        MediaItem.metadata_json,
                    )
                    .where(
                        MediaItem.deleted_at.is_(None),
                        or_(
                            MediaItem.country.is_(None),
                            MediaItem.country == "",
                            MediaItem.region.is_(None),
                            MediaItem.region == "",
                            MediaItem.city.is_(None),
                            MediaItem.city == "",
                            MediaItem.place.is_(None),
                            MediaItem.place == "",
                        ),
                    )
                    .order_by(MediaItem.id)
                    .limit(args.batch_size)
                )
                if args.analysis_status:
                    statement = statement.where(MediaItem.analysis_status == args.analysis_status)
                if args.trip_name_like:
                    statement = statement.where(MediaItem.trip_name.ilike(args.trip_name_like))
                if args.require_geotagged:
                    statement = statement.where(
                        MediaItem.latitude.is_not(None),
                        MediaItem.longitude.is_not(None),
                    )
                if last_id is not None:
                    statement = statement.where(MediaItem.id > last_id)

                rows = db.execute(statement).all()
                if not rows:
                    break

                updates: list[dict[str, Any]] = []
                for row in rows:
                    if args.max_items and scanned >= args.max_items:
                        break

                    scanned += 1
                    last_id = row.id

                    current_metadata = dict(row.metadata_json or {})
                    next_values = {
                        "country": _clean_text(row.country),
                        "region": _clean_text(row.region),
                        "city": _clean_text(row.city),
                        "place": _clean_text(row.place),
                        "landmark": _clean_text(row.landmark),
                    }

                    inferred_from_path = infer_location_from_path(Path(row.source_path))
                    used_path = False
                    for field in ("country", "region", "city", "place", "landmark"):
                        if next_values[field]:
                            continue
                        inferred_value = _clean_text(inferred_from_path.get(field))
                        if inferred_value:
                            next_values[field] = inferred_value
                            used_path = True

                    if used_path:
                        path_inferred += 1
                        current_metadata["path_location"] = {
                            key: value
                            for key, value in inferred_from_path.items()
                            if _clean_text(value)
                        }

                    needs_reverse = (
                        row.latitude is not None
                        and row.longitude is not None
                        and (not next_values["country"] or not next_values["city"] or not next_values["place"])
                    )

                    if needs_reverse:
                        coord_key = (
                            round(float(row.latitude), args.coordinate_precision),
                            round(float(row.longitude), args.coordinate_precision),
                        )
                        reverse_patch = coordinate_cache.get(coord_key)
                        if reverse_patch is None:
                            if not args.max_requests or geocode_requests < args.max_requests:
                                try:
                                    geocode_requests += 1
                                    reverse_patch = _reverse_geocode(
                                        client,
                                        latitude=coord_key[0],
                                        longitude=coord_key[1],
                                        timeout_seconds=args.timeout_seconds,
                                        sleep_seconds=args.sleep_seconds,
                                    )
                                except Exception as exc:  # pragma: no cover - operational path
                                    geocode_failures += 1
                                    reverse_patch = {}
                                    print(
                                        f"reverse_geocode_failed id={row.id} lat={coord_key[0]} lon={coord_key[1]} error={exc}",
                                        flush=True,
                                    )
                            else:
                                reverse_patch = {}
                            coordinate_cache[coord_key] = reverse_patch
                        else:
                            geocode_cache_hits += 1

                        used_reverse = False
                        for field in ("country", "region", "city", "place", "landmark"):
                            if next_values[field]:
                                continue
                            reverse_value = _clean_text(reverse_patch.get(field))
                            if reverse_value:
                                next_values[field] = reverse_value
                                used_reverse = True
                        if used_reverse:
                            reverse_inferred += 1
                            current_metadata["reverse_geocode"] = reverse_patch.get("reverse_geocode", reverse_patch)

                    if (
                        next_values["country"] == _clean_text(row.country)
                        and next_values["region"] == _clean_text(row.region)
                        and next_values["city"] == _clean_text(row.city)
                        and next_values["place"] == _clean_text(row.place)
                        and next_values["landmark"] == _clean_text(row.landmark)
                        and current_metadata == dict(row.metadata_json or {})
                    ):
                        continue

                    updates.append(
                        {
                            "target_id": row.id,
                            "country": next_values["country"],
                            "region": next_values["region"],
                            "city": next_values["city"],
                            "place": next_values["place"],
                            "landmark": next_values["landmark"],
                            "metadata_json": current_metadata,
                        }
                    )
                    updated += 1

                if updates and not args.dry_run:
                    db.execute(
                        update(MediaItem)
                        .execution_options(synchronize_session=False)
                        .where(MediaItem.id == bindparam("target_id"))
                        .values(
                            country=bindparam("country"),
                            region=bindparam("region"),
                            city=bindparam("city"),
                            place=bindparam("place"),
                            landmark=bindparam("landmark"),
                            metadata_json=bindparam("metadata_json"),
                        ),
                        updates,
                    )
                if not args.dry_run:
                    db.commit()
                else:
                    db.rollback()

                print(
                    "progress "
                    f"scanned={scanned} updated={updated} "
                    f"path_inferred={path_inferred} reverse_inferred={reverse_inferred} "
                    f"requests={geocode_requests} cache_hits={geocode_cache_hits} failures={geocode_failures}",
                    flush=True,
                )

                if args.max_items and scanned >= args.max_items:
                    break
    finally:
        client.close()

    print(f"scanned={scanned}")
    print(f"updated={updated}")
    print(f"path_inferred={path_inferred}")
    print(f"reverse_inferred={reverse_inferred}")
    print(f"requests={geocode_requests}")
    print(f"cache_hits={geocode_cache_hits}")
    print(f"failures={geocode_failures}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
