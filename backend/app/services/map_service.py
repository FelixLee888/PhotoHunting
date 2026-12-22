from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, time
from functools import lru_cache
from pathlib import Path
from time import monotonic, time as wall_time

from sqlalchemy import Text, and_, case, cast, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import MediaItem
from app.schemas.map import MapOverlay, MapOverlayPhoto, MapPoint, MapResponse, MapRoute, MapStats
from app.services.metadata import infer_location_from_path, infer_trip_from_path
from app.services.previews import preview_url_for_media


@dataclass(slots=True)
class RawMapPoint:
    media_id: str
    latitude: float
    longitude: float
    thumbnail: str | None
    caption: str | None
    date: datetime | None
    media_type: str
    tags: list[str]
    location: str | None
    trip_name: str | None
    place: str | None
    city: str | None
    country: str | None
    source_path: str | None = None
    cluster_size: int = 1


@dataclass(slots=True)
class CountryAggregate:
    count: int = 0
    weighted_lat_sum: float = 0.0
    weighted_lng_sum: float = 0.0
    min_lat: float | None = None
    max_lat: float | None = None
    min_lng: float | None = None
    max_lng: float | None = None


class MapService:
    COUNTRY_FILL_MAX_ZOOM = 6
    CITY_FILL_MIN_ZOOM = 10
    MAX_CACHE_ENTRIES = 64
    COUNTRY_ROTATION_POOL_LIMIT = 48
    CITY_ROTATION_POOL_LIMIT = 16
    COUNTRY_EXPLICIT_SAMPLE_SCAN_LIMIT = COUNTRY_ROTATION_POOL_LIMIT * 4
    COUNTRY_INFERRED_SAMPLE_PER_GROUP_LIMIT = 8
    GENERIC_PLACE_LABELS = {
        "album",
        "camera",
        "dcim",
        "felix",
        "iphone",
        "jance",
        "photo",
        "photos",
        "pictures",
        "public",
        "share",
        "storage",
    }
    MULTI_COUNTRY_TRIP_ALIASES = {
        "tour du mont blanc": ("France", "Italy", "Switzerland"),
    }
    COUNTRY_OVERLAY_ALIASES = {
        "Hong Kong": "Hong Kong",
        "Hong Kong SAR": "Hong Kong",
        "Macao": "China",
        "Macau": "China",
    }

    def __init__(self) -> None:
        settings = get_settings()
        self._fill_cache_ttl_seconds = max(60, settings.map_fill_cache_ttl_seconds)
        self._detail_cache_ttl_seconds = max(30, settings.map_detail_cache_ttl_seconds)
        self._response_cache: dict[tuple[object, ...], tuple[float, MapResponse]] = {}
        self._persisted_fill_cache_path: Path | None = None
        self._legacy_fill_cache_path: Path | None = None
        if settings.database_url.startswith("sqlite:///"):
            database_path = Path(settings.database_url.removeprefix("sqlite:///"))
            self._persisted_fill_cache_path = database_path.with_name("map-fill-cache-all-status-v15.json")
            # v15 includes geotagged media regardless of AI analysis status.
            # Completed-only snapshots would silently omit pending trip photos.
            self._legacy_fill_cache_path = None

    def invalidate_cache(self, *, persisted: bool = False) -> None:
        self._response_cache.clear()
        if persisted and self._persisted_fill_cache_path is not None:
            self._persisted_fill_cache_path.unlink(missing_ok=True)

    def _cache_ttl_seconds(self, *, visual_mode: str, zoom: int) -> int:
        if visual_mode == "fills":
            return self._fill_cache_ttl_seconds if zoom <= self.COUNTRY_FILL_MAX_ZOOM else self._detail_cache_ttl_seconds
        return self._detail_cache_ttl_seconds

    def _normalize_bbox(self, bbox: str | None, *, visual_mode: str, zoom: int) -> tuple[float, float, float, float] | None:
        if not bbox:
            return None
        if visual_mode == "fills" and zoom <= self.COUNTRY_FILL_MAX_ZOOM:
            return None
        try:
            values = [float(part) for part in bbox.split(",")]
        except ValueError:
            return None
        if len(values) != 4:
            return None
        decimals = 1 if zoom <= 4 else 2 if zoom <= 8 else 3 if zoom <= 12 else 4
        return tuple(round(value, decimals) for value in values)  # type: ignore[return-value]

    def _build_cache_key(
        self,
        *,
        bbox: str | None,
        zoom: int,
        visual_mode: str,
        media_type: str | None,
        analysis_status: str | None,
        trip_name: str | None,
        country: str | None,
        region: str | None,
        city: str | None,
        tag: str | None,
        date_from,
        date_to,
    ) -> tuple[object, ...]:
        normalized_bbox = self._normalize_bbox(bbox, visual_mode=visual_mode, zoom=zoom)
        return (
            visual_mode,
            zoom if visual_mode != "fills" or zoom > self.COUNTRY_FILL_MAX_ZOOM else self.COUNTRY_FILL_MAX_ZOOM,
            normalized_bbox,
            media_type,
            analysis_status,
            trip_name,
            country,
            region,
            city,
            tag,
            date_from.isoformat() if date_from else None,
            date_to.isoformat() if date_to else None,
        )

    def _get_cached_response(self, cache_key: tuple[object, ...], *, ttl_seconds: int) -> MapResponse | None:
        cached = self._response_cache.get(cache_key)
        if not cached:
            return None
        saved_at, response = cached
        if monotonic() - saved_at >= ttl_seconds:
            self._response_cache.pop(cache_key, None)
            return None
        return response

    def _store_cached_response(self, cache_key: tuple[object, ...], response: MapResponse, *, ttl_seconds: int) -> None:
        now = monotonic()
        expired_keys = [
            key
            for key, (saved_at, _) in self._response_cache.items()
            if now - saved_at >= ttl_seconds
        ]
        for key in expired_keys:
            self._response_cache.pop(key, None)
        if len(self._response_cache) >= self.MAX_CACHE_ENTRIES:
            oldest_key = min(self._response_cache.items(), key=lambda item: item[1][0])[0]
            self._response_cache.pop(oldest_key, None)
        self._response_cache[cache_key] = (now, response)


    @staticmethod
    def _is_default_fill_request(
        *,
        bbox: str | None,
        zoom: int,
        visual_mode: str,
        media_type: str | None,
        analysis_status: str | None,
        trip_name: str | None,
        country: str | None,
        region: str | None,
        city: str | None,
        tag: str | None,
        date_from,
        date_to,
    ) -> bool:
        return (
            visual_mode == "fills"
            and zoom <= MapService.COUNTRY_FILL_MAX_ZOOM
            and bbox is None
            and media_type is None
            and analysis_status is None
            and trip_name is None
            and country is None
            and region is None
            and city is None
            and tag is None
            and date_from is None
            and date_to is None
        )

    def _load_persisted_fill_cache(self) -> MapResponse | None:
        if self._persisted_fill_cache_path is None:
            return None
        cache_path = self._persisted_fill_cache_path
        migrated = False
        if not cache_path.exists() and self._legacy_fill_cache_path and self._legacy_fill_cache_path.exists():
            cache_path = self._legacy_fill_cache_path
            migrated = True
        if not cache_path.exists():
            return None
        try:
            # Persisted snapshots also expire; otherwise newly repaired/imported
            # locations can remain absent across every backend restart.
            if wall_time() - cache_path.stat().st_mtime >= self._fill_cache_ttl_seconds:
                return None
            response = MapResponse.model_validate_json(cache_path.read_text())
            response.overlays = [
                overlay
                for overlay in response.overlays
                if overlay.kind == "city"
            ]
            for overlay in response.overlays:
                overlay.photos = overlay.photos[:self.CITY_ROTATION_POOL_LIMIT]
            if migrated:
                self._store_persisted_fill_cache(response)
            return response
        except Exception:
            return None

    def _store_persisted_fill_cache(self, response: MapResponse) -> None:
        if self._persisted_fill_cache_path is None:
            return
        try:
            self._persisted_fill_cache_path.write_text(response.model_dump_json())
        except Exception:
            return

    def get_points(
        self,
        db: Session,
        *,
        bbox: str | None,
        zoom: int | None,
        visual_mode: str | None,
        media_type: str | None,
        analysis_status: str | None,
        trip_name: str | None,
        country: str | None,
        region: str | None,
        city: str | None,
        tag: str | None,
        date_from,
        date_to,
    ) -> MapResponse:
        effective_zoom = zoom or 2
        resolved_visual_mode = visual_mode or ("fills" if effective_zoom <= self.COUNTRY_FILL_MAX_ZOOM else "markers")
        country_fill_mode = resolved_visual_mode == "fills" and effective_zoom <= self.COUNTRY_FILL_MAX_ZOOM
        # Country-fill responses ignore bbox filters; normalize these requests so
        # they can hit the same default persisted/cache path used by world fills.
        effective_bbox = None if country_fill_mode else bbox
        cache_key = self._build_cache_key(
            bbox=effective_bbox,
            zoom=effective_zoom,
            visual_mode=resolved_visual_mode,
            media_type=media_type,
            analysis_status=analysis_status,
            trip_name=trip_name,
            country=country,
            region=region,
            city=city,
            tag=tag,
            date_from=date_from,
            date_to=date_to,
        )
        ttl_seconds = self._cache_ttl_seconds(visual_mode=resolved_visual_mode, zoom=effective_zoom)
        cached_response = self._get_cached_response(cache_key, ttl_seconds=ttl_seconds)
        if cached_response is not None:
            return cached_response
        if self._is_default_fill_request(
            bbox=effective_bbox,
            zoom=effective_zoom,
            visual_mode=resolved_visual_mode,
            media_type=media_type,
            analysis_status=analysis_status,
            trip_name=trip_name,
            country=country,
            region=region,
            city=city,
            tag=tag,
            date_from=date_from,
            date_to=date_to,
        ):
            persisted_response = self._load_persisted_fill_cache()
            if persisted_response is not None:
                if any(overlay.kind == "city" and not overlay.photos for overlay in persisted_response.overlays):
                    repair_conditions = [MediaItem.deleted_at.is_(None)]
                    self._hydrate_city_overlay_photos(db, persisted_response, repair_conditions)
                    self._store_persisted_fill_cache(persisted_response)
                self._store_cached_response(cache_key, persisted_response, ttl_seconds=ttl_seconds)
                return persisted_response

        conditions = [MediaItem.deleted_at.is_(None)]
        if not country_fill_mode:
            conditions.extend([MediaItem.latitude.is_not(None), MediaItem.longitude.is_not(None)])
        if media_type:
            conditions.append(MediaItem.media_type == media_type)
        if analysis_status:
            conditions.append(MediaItem.analysis_status == analysis_status)
        if trip_name:
            conditions.append(MediaItem.trip_name == trip_name)
        if country:
            conditions.append(MediaItem.country.ilike(f"%{country}%"))
        if region:
            conditions.append(MediaItem.region.ilike(f"%{region}%"))
        if city:
            conditions.append(or_(MediaItem.city.ilike(f"%{city}%"), MediaItem.place.ilike(f"%{city}%")))
        if tag:
            conditions.append(cast(MediaItem.tags, Text).ilike(f"%{tag}%"))
        if date_from:
            conditions.append(MediaItem.date_taken >= datetime.combine(date_from, time.min))
        if date_to:
            conditions.append(MediaItem.date_taken <= datetime.combine(date_to, time.max))
        if effective_bbox:
            min_lat, min_lng, max_lat, max_lng = [float(part) for part in effective_bbox.split(",")]
            conditions.extend(
                [
                    MediaItem.latitude >= min_lat,
                    MediaItem.latitude <= max_lat,
                    MediaItem.longitude >= min_lng,
                    MediaItem.longitude <= max_lng,
                ]
            )

        if country_fill_mode:
            response = self._build_country_fill_response(db, conditions)
            self._store_cached_response(cache_key, response, ttl_seconds=ttl_seconds)
            if self._is_default_fill_request(
                bbox=effective_bbox,
                zoom=effective_zoom,
                visual_mode=resolved_visual_mode,
                media_type=media_type,
                analysis_status=analysis_status,
                trip_name=trip_name,
                country=country,
                region=region,
                city=city,
                tag=tag,
                date_from=date_from,
                date_to=date_to,
            ):
                self._store_persisted_fill_cache(response)
            return response

        raw_points = self._fetch_raw_points(
            db,
            conditions,
            include_tags=resolved_visual_mode == "markers" and effective_zoom >= 7,
        )
        stats = self._build_stats(raw_points)

        if resolved_visual_mode == "fills":
            response = MapResponse(
                points=[],
                routes=[],
                overlays=self._build_overlays(raw_points, kind="city") if effective_zoom >= self.CITY_FILL_MIN_ZOOM else [],
                stats=stats,
            )
        else:
            response = MapResponse(
                points=[self._to_map_point(point) for point in raw_points],
                routes=self._build_routes(raw_points) if effective_zoom >= 7 else [],
                overlays=[],
                stats=stats,
            )

        self._store_cached_response(cache_key, response, ttl_seconds=ttl_seconds)
        return response

    def _build_country_fill_response(self, db: Session, conditions) -> MapResponse:
        explicit_summary_rows = self._fetch_country_summary_rows(db, conditions)
        inferred_summary_rows = self._fetch_inferred_country_summary_rows(db, conditions)
        explicit_photos_by_country = self._fetch_country_sample_photos(db, conditions)
        inferred_photos_by_country = self._fetch_inferred_country_sample_photos(db, conditions)

        country_aggregates: dict[str, CountryAggregate] = {}
        total_photos = 0

        for row in explicit_summary_rows:
            country_label = self._normalize_overlay_country_label(row.country)
            if not country_label:
                continue
            fallback_lat, fallback_lng = self._country_reference_center(country_label)
            self._merge_country_aggregate(
                country_aggregates,
                label=country_label,
                photo_count=int(row.photo_count or 0),
                avg_lat=row.avg_lat,
                avg_lng=row.avg_lng,
                min_lat=row.min_lat,
                max_lat=row.max_lat,
                min_lng=row.min_lng,
                max_lng=row.max_lng,
                fallback_lat=fallback_lat,
                fallback_lng=fallback_lng,
            )
            total_photos += int(row.photo_count or 0)

        for row in inferred_summary_rows:
            country_labels = self._resolve_country_labels(
                country=None,
                trip_name=row.trip_name,
                city=row.city,
                place=row.place,
                source_path=row.source_path,
                latitude=row.avg_lat,
                longitude=row.avg_lng,
            )
            if not country_labels:
                continue
            photo_count = int(row.photo_count or 0)
            total_photos += photo_count
            for country_label in country_labels:
                fallback_lat, fallback_lng = self._country_reference_center(country_label)
                self._merge_country_aggregate(
                    country_aggregates,
                    label=country_label,
                    photo_count=photo_count,
                    avg_lat=row.avg_lat,
                    avg_lng=row.avg_lng,
                    min_lat=row.min_lat,
                    max_lat=row.max_lat,
                    min_lng=row.min_lng,
                    max_lng=row.max_lng,
                    fallback_lat=fallback_lat,
                    fallback_lng=fallback_lng,
                )

        photos_by_country: dict[str, list[MapOverlayPhoto]] = {}
        for country_label in country_aggregates:
            merged_photos: list[MapOverlayPhoto] = []
            seen_media_ids: set[str] = set()
            for bucket in (
                explicit_photos_by_country.get(country_label, []),
                inferred_photos_by_country.get(country_label, []),
            ):
                for photo in bucket:
                    if photo.media_id in seen_media_ids:
                        continue
                    merged_photos.append(photo)
                    seen_media_ids.add(photo.media_id)
                    if len(merged_photos) >= self.COUNTRY_ROTATION_POOL_LIMIT:
                        break
                if len(merged_photos) >= self.COUNTRY_ROTATION_POOL_LIMIT:
                    break
            photos_by_country[country_label] = merged_photos

        city_overlays = self._build_city_fill_overlays(
            db,
            conditions,
            country_aggregates=country_aggregates,
            photos_by_country=photos_by_country,
        )
        overlays = city_overlays

        stats = MapStats(
            countries=len(country_aggregates),
            cities=len(city_overlays),
            photos=total_photos,
        )

        overlays.sort(key=lambda overlay: (overlay.kind, -overlay.count, overlay.label.casefold()))
        return MapResponse(points=[], routes=[], overlays=overlays, stats=stats)

    def _build_city_fill_overlays(
        self,
        db: Session,
        conditions,
        *,
        country_aggregates: dict[str, CountryAggregate],
        photos_by_country: dict[str, list[MapOverlayPhoto]],
    ) -> list[MapOverlay]:
        city_aggregates: dict[str, CountryAggregate] = {}
        city_labels: dict[str, tuple[str, str]] = {}

        for row in self._fetch_city_summary_rows(db, conditions):
            country_label = self._normalize_overlay_country_label(row.country)
            city_label = self._clean_label(row.city)
            if not country_label or not city_label or city_label.casefold() == country_label.casefold():
                continue
            group_key = f"{country_label.casefold()}::{city_label.casefold()}"
            city_labels[group_key] = (country_label, city_label)
            fallback_lat, fallback_lng = self._city_fallback_center(
                country_label,
                city_label,
                country_aggregates,
            )
            self._merge_country_aggregate(
                city_aggregates,
                label=group_key,
                photo_count=int(row.photo_count or 0),
                avg_lat=row.avg_lat,
                avg_lng=row.avg_lng,
                min_lat=row.min_lat,
                max_lat=row.max_lat,
                min_lng=row.min_lng,
                max_lng=row.max_lng,
                fallback_lat=fallback_lat,
                fallback_lng=fallback_lng,
            )

        photos_by_city = self._fetch_city_sample_photos(db, conditions)
        for country_label, country_photos in photos_by_country.items():
            for photo in country_photos:
                city_label = self._clean_label(photo.city)
                if not city_label or city_label.casefold() == country_label.casefold():
                    continue
                group_key = f"{country_label.casefold()}::{city_label.casefold()}"
                if group_key not in city_aggregates:
                    continue
                bucket = photos_by_city.setdefault(group_key, [])
                if len(bucket) < self.CITY_ROTATION_POOL_LIMIT and all(existing.media_id != photo.media_id for existing in bucket):
                    bucket.append(photo)

        overlays: list[MapOverlay] = []
        for group_key, aggregate in city_aggregates.items():
            country_label, city_label = city_labels[group_key]
            overlay_photos = photos_by_city.get(group_key, [])[:self.CITY_ROTATION_POOL_LIMIT]
            sample_photo = overlay_photos[0] if overlay_photos else None
            latitude = aggregate.weighted_lat_sum / aggregate.count if aggregate.count else 0.0
            longitude = aggregate.weighted_lng_sum / aggregate.count if aggregate.count else 0.0
            polygon = self._regular_polygon(
                center=(latitude, longitude),
                lat_radius=0.12,
                lng_radius=0.18,
                sides=8,
            )
            overlays.append(
                MapOverlay(
                    id=self._slugify(f"city:{group_key}"),
                    kind="city",
                    label=city_label,
                    subtitle=country_label,
                    count=int(aggregate.count or 0),
                    latitude=latitude,
                    longitude=longitude,
                    polygon=polygon,
                    bounds=[[latitude - 0.12, longitude - 0.18], [latitude + 0.12, longitude + 0.18]],
                    thumbnails=[],
                    sample_media_id=sample_photo.media_id if sample_photo else None,
                    sample_caption=sample_photo.caption if sample_photo else None,
                    sample_date=sample_photo.date if sample_photo else None,
                    sample_trip_name=sample_photo.trip_name if sample_photo else None,
                    sample_city=city_label,
                    sample_country=country_label,
                    photos=overlay_photos,
                )
            )
        overlays.sort(key=lambda overlay: (-overlay.count, overlay.subtitle or "", overlay.label.casefold()))
        return overlays

    def _fetch_city_summary_rows(self, db: Session, conditions):
        city_value = func.coalesce(
            func.nullif(func.trim(MediaItem.city), ""),
            func.nullif(func.trim(MediaItem.place), ""),
        )
        city_key = func.lower(city_value)
        country_value = self._country_value_expression()
        country_key = func.lower(func.trim(country_value))
        return db.execute(
            select(
                func.min(country_value).label("country"),
                func.min(city_value).label("city"),
                func.count(MediaItem.id).label("photo_count"),
                func.avg(MediaItem.latitude).label("avg_lat"),
                func.avg(MediaItem.longitude).label("avg_lng"),
                func.min(MediaItem.latitude).label("min_lat"),
                func.max(MediaItem.latitude).label("max_lat"),
                func.min(MediaItem.longitude).label("min_lng"),
                func.max(MediaItem.longitude).label("max_lng"),
            )
            .where(and_(*conditions), country_value.is_not(None))
            .where(city_value.is_not(None))
            .where(~city_key.in_(sorted(self.GENERIC_PLACE_LABELS)))
            .where(city_key != country_key)
            .group_by(country_key, city_key)
            .order_by(func.count(MediaItem.id).desc())
        ).all()

    def _fetch_city_sample_photos(self, db: Session, conditions) -> dict[str, list[MapOverlayPhoto]]:
        city_value = func.coalesce(
            func.nullif(func.trim(MediaItem.city), ""),
            func.nullif(func.trim(MediaItem.place), ""),
        )
        city_key = func.lower(city_value)
        country_value = self._country_value_expression()
        country_key = func.lower(func.trim(country_value))
        ranked_samples = (
            select(
                country_value.label("country"),
                city_value.label("city"),
                MediaItem.id.label("media_id"),
                MediaItem.thumbnail_url.label("thumbnail_url"),
                MediaItem.analysis_status.label("analysis_status"),
                MediaItem.date_taken.label("date_taken"),
                MediaItem.media_type.label("media_type"),
                MediaItem.trip_name.label("trip_name"),
                MediaItem.source_path.label("source_path"),
                func.row_number().over(
                    partition_by=(country_key, city_key),
                    order_by=(MediaItem.date_taken.desc(), MediaItem.id.desc()),
                ).label("city_row_number"),
            )
            .where(and_(*conditions), country_value.is_not(None))
            .where(city_value.is_not(None))
            .where(~city_key.in_(sorted(self.GENERIC_PLACE_LABELS)))
            .where(city_key != country_key)
            .subquery()
        )
        rows = db.execute(
            select(ranked_samples)
            .where(ranked_samples.c.city_row_number <= self.CITY_ROTATION_POOL_LIMIT)
            .order_by(
                ranked_samples.c.country.asc(),
                ranked_samples.c.city.asc(),
                ranked_samples.c.city_row_number.asc(),
            )
        ).all()

        photos_by_city: dict[str, list[MapOverlayPhoto]] = {}
        for row in rows:
            country_label = self._normalize_overlay_country_label(row.country)
            city_label = self._clean_label(row.city)
            if not country_label or not city_label:
                continue
            group_key = f"{country_label.casefold()}::{city_label.casefold()}"
            normalized_trip_name = self._resolve_trip_name(row.trip_name, row.source_path)
            photos_by_city.setdefault(group_key, []).append(
                MapOverlayPhoto(
                    media_id=row.media_id,
                    thumbnail=preview_url_for_media(
                        row.media_id,
                        row.media_type,
                        row.analysis_status,
                        row.thumbnail_url,
                    ),
                    caption=None,
                    date=row.date_taken,
                    trip_name=normalized_trip_name,
                    city=city_label,
                    country=country_label,
                )
            )
        return photos_by_city

    def _hydrate_city_overlay_photos(self, db: Session, response: MapResponse, conditions) -> None:
        photos_by_city = self._fetch_city_sample_photos(db, conditions)
        for overlay in response.overlays:
            if overlay.kind != "city" or overlay.photos:
                continue
            group_key = f"{(overlay.subtitle or '').casefold()}::{overlay.label.casefold()}"
            overlay.photos = photos_by_city.get(group_key, [])[:self.CITY_ROTATION_POOL_LIMIT]
            sample_photo = overlay.photos[0] if overlay.photos else None
            if sample_photo:
                overlay.sample_media_id = sample_photo.media_id
                overlay.sample_caption = sample_photo.caption
                overlay.sample_date = sample_photo.date
                overlay.sample_trip_name = sample_photo.trip_name
                overlay.sample_city = sample_photo.city
                overlay.sample_country = sample_photo.country

    def _city_fallback_center(
        self,
        country_label: str,
        city_label: str,
        country_aggregates: dict[str, CountryAggregate],
    ) -> tuple[float | None, float | None]:
        country = country_aggregates.get(country_label)
        if country and country.count:
            latitude = country.weighted_lat_sum / country.count
            longitude = country.weighted_lng_sum / country.count
        else:
            latitude, longitude = self._country_reference_center(country_label)
        if latitude is None or longitude is None:
            return latitude, longitude
        # Separate metadata-only cities deterministically around their country center.
        seed = sum((index + 1) * ord(character) for index, character in enumerate(city_label.casefold()))
        angle = math.radians(seed % 360)
        distance = 0.35 + (seed % 7) * 0.08
        return latitude + math.sin(angle) * distance, longitude + math.cos(angle) * distance

    @staticmethod
    def _fetch_raw_points(db: Session, conditions, *, include_tags: bool) -> list[RawMapPoint]:
        columns = [
            MediaItem.id,
            MediaItem.latitude,
            MediaItem.longitude,
            MediaItem.thumbnail_url,
            MediaItem.analysis_status,
            MediaItem.caption,
            MediaItem.date_taken,
            MediaItem.media_type,
            MediaItem.place,
            MediaItem.city,
            MediaItem.country,
            MediaItem.trip_name,
        ]
        if include_tags:
            columns.append(MediaItem.tags)

        rows = db.execute(
            select(*columns)
            .where(and_(*conditions))
            .order_by(MediaItem.date_taken, MediaItem.id)
        ).all()

        return [
            RawMapPoint(
                media_id=row.id,
                latitude=row.latitude,
                longitude=row.longitude,
                thumbnail=preview_url_for_media(row.id, row.media_type, row.analysis_status, row.thumbnail_url),
                caption=row.caption,
                date=row.date_taken,
                media_type=row.media_type,
                tags=list(row.tags or []) if include_tags else [],
                location=", ".join(filter(None, [row.place, row.city, row.country])),
                trip_name=row.trip_name,
                place=row.place,
                city=row.city,
                country=row.country,
            )
            for row in rows
            if row.latitude is not None and row.longitude is not None
        ]

    def _fetch_country_summary_rows(self, db: Session, conditions):
        country_value = self._country_value_expression()
        return db.execute(
            select(
                country_value.label("country"),
                func.count(MediaItem.id).label("photo_count"),
                func.avg(MediaItem.latitude).label("avg_lat"),
                func.avg(MediaItem.longitude).label("avg_lng"),
                func.min(MediaItem.latitude).label("min_lat"),
                func.max(MediaItem.latitude).label("max_lat"),
                func.min(MediaItem.longitude).label("min_lng"),
                func.max(MediaItem.longitude).label("max_lng"),
            )
            .where(and_(*conditions), country_value.is_not(None))
            .group_by(country_value)
            .order_by(func.count(MediaItem.id).desc(), country_value.asc())
        ).all()

    def _fetch_country_sample_photos(self, db: Session, conditions) -> dict[str, list[MapOverlayPhoto]]:
        country_value = self._country_value_expression()
        trip_key = func.coalesce(func.nullif(func.trim(MediaItem.trip_name), ""), MediaItem.id)
        ranked_samples = (
            select(
                country_value.label("country"),
                MediaItem.id.label("media_id"),
                MediaItem.thumbnail_url.label("thumbnail_url"),
                MediaItem.analysis_status.label("analysis_status"),
                MediaItem.date_taken.label("date_taken"),
                MediaItem.media_type.label("media_type"),
                MediaItem.trip_name.label("trip_name"),
                MediaItem.source_path.label("source_path"),
                MediaItem.city.label("city"),
                MediaItem.place.label("place"),
                func.row_number().over(
                    partition_by=(country_value, trip_key),
                    order_by=(MediaItem.date_taken.desc(), MediaItem.id.desc()),
                ).label("trip_row_number"),
                func.row_number().over(
                    partition_by=country_value,
                    order_by=(MediaItem.date_taken.desc(), MediaItem.id.desc()),
                ).label("row_number"),
            )
            .where(and_(*conditions), country_value.is_not(None))
            .subquery()
        )

        rows = db.execute(
            select(ranked_samples)
            .where(ranked_samples.c.row_number <= self.COUNTRY_EXPLICIT_SAMPLE_SCAN_LIMIT)
            .order_by(ranked_samples.c.country.asc(), ranked_samples.c.row_number.asc())
        ).all()

        photos_by_country: dict[str, list[MapOverlayPhoto]] = {}
        seen_trips_by_country: dict[str, set[str]] = {}
        used_media_ids_by_country: dict[str, set[str]] = {}
        for row in rows:
            country_label = self._clean_label(row.country)
            country_label = self._normalize_overlay_country_label(country_label)
            if not country_label:
                continue
            seen_trips = seen_trips_by_country.setdefault(country_label, set())
            normalized_trip_name = self._resolve_trip_name(row.trip_name, row.source_path)
            trip_key_value = normalized_trip_name or f"media:{row.media_id}"
            if int(row.trip_row_number or 0) != 1:
                continue
            if trip_key_value in seen_trips:
                continue
            bucket = photos_by_country.setdefault(country_label, [])
            if len(bucket) >= self.COUNTRY_ROTATION_POOL_LIMIT:
                continue
            bucket.append(self._build_overlay_photo_from_row(row, country_label, normalized_trip_name))
            used_media_ids_by_country.setdefault(country_label, set()).add(row.media_id)
            seen_trips.add(trip_key_value)

        for row in rows:
            country_label = self._clean_label(row.country)
            country_label = self._normalize_overlay_country_label(country_label)
            if not country_label:
                continue
            bucket = photos_by_country.setdefault(country_label, [])
            if len(bucket) >= self.COUNTRY_ROTATION_POOL_LIMIT:
                continue
            used_media_ids = used_media_ids_by_country.setdefault(country_label, set())
            if row.media_id in used_media_ids:
                continue
            normalized_trip_name = self._resolve_trip_name(row.trip_name, row.source_path)
            bucket.append(self._build_overlay_photo_from_row(row, country_label, normalized_trip_name))
            used_media_ids.add(row.media_id)
        return photos_by_country

    @classmethod
    def _location_group_expression(cls):
        generic_labels = sorted(cls.GENERIC_PLACE_LABELS)
        trimmed_city = func.nullif(func.trim(MediaItem.city), "")
        trimmed_place = func.nullif(func.trim(MediaItem.place), "")
        normalized_city = func.lower(func.trim(func.coalesce(MediaItem.city, "")))
        normalized_place = func.lower(func.trim(func.coalesce(MediaItem.place, "")))
        city_key = case((~normalized_city.in_(generic_labels), trimmed_city), else_=None)
        place_key = case((~normalized_place.in_(generic_labels), trimmed_place), else_=None)
        return func.coalesce(city_key, place_key, MediaItem.source_path)

    @classmethod
    def _inferred_trip_bucket_expression(cls):
        return func.coalesce(func.nullif(func.trim(MediaItem.trip_name), ""), cls._location_group_expression())

    def _fetch_inferred_country_summary_rows(self, db: Session, conditions):
        group_key = self._inferred_trip_bucket_expression()
        return db.execute(
            select(
                group_key.label("group_key"),
                func.min(MediaItem.source_path).label("source_path"),
                func.min(MediaItem.trip_name).label("trip_name"),
                func.min(MediaItem.city).label("city"),
                func.min(MediaItem.place).label("place"),
                func.count(MediaItem.id).label("photo_count"),
                func.avg(MediaItem.latitude).label("avg_lat"),
                func.avg(MediaItem.longitude).label("avg_lng"),
                func.min(MediaItem.latitude).label("min_lat"),
                func.max(MediaItem.latitude).label("max_lat"),
                func.min(MediaItem.longitude).label("min_lng"),
                func.max(MediaItem.longitude).label("max_lng"),
                func.avg(MediaItem.latitude).label("latitude"),
                func.avg(MediaItem.longitude).label("longitude"),
            )
            .where(and_(*conditions), MediaItem.country.is_(None))
            .group_by(group_key)
        ).all()

    def _fetch_inferred_country_sample_photos(self, db: Session, conditions) -> dict[str, list[MapOverlayPhoto]]:
        group_key = self._inferred_trip_bucket_expression()
        ranked_samples = (
            select(
                MediaItem.id.label("media_id"),
                MediaItem.thumbnail_url.label("thumbnail_url"),
                MediaItem.analysis_status.label("analysis_status"),
                MediaItem.date_taken.label("date_taken"),
                MediaItem.media_type.label("media_type"),
                MediaItem.source_path.label("source_path"),
                MediaItem.trip_name.label("trip_name"),
                MediaItem.city.label("city"),
                MediaItem.place.label("place"),
                MediaItem.latitude.label("latitude"),
                MediaItem.longitude.label("longitude"),
                func.row_number().over(
                    partition_by=group_key,
                    order_by=(MediaItem.date_taken.desc(), MediaItem.id.desc()),
                ).label("group_row_number"),
            )
            .where(and_(*conditions), MediaItem.country.is_(None))
            .subquery()
        )

        rows = db.execute(
            select(ranked_samples)
            .where(ranked_samples.c.group_row_number <= self.COUNTRY_INFERRED_SAMPLE_PER_GROUP_LIMIT)
            .order_by(
                ranked_samples.c.group_row_number.asc(),
                ranked_samples.c.date_taken.desc(),
                ranked_samples.c.media_id.desc(),
            )
        ).all()

        primary_photos_by_country: dict[str, list[MapOverlayPhoto]] = {}
        extra_photos_by_country: dict[str, list[MapOverlayPhoto]] = {}
        seen_trips_by_country: dict[str, set[str]] = {}
        used_media_ids_by_country: dict[str, set[str]] = {}
        for row in rows:
            country_labels = self._resolve_country_labels(
                country=None,
                trip_name=row.trip_name,
                city=row.city,
                place=row.place,
                source_path=row.source_path,
                latitude=row.latitude,
                longitude=row.longitude,
            )
            if not country_labels:
                continue
            normalized_trip_name = self._resolve_trip_name(row.trip_name, row.source_path)
            for country_label in country_labels:
                used_media_ids = used_media_ids_by_country.setdefault(country_label, set())
                if row.media_id in used_media_ids:
                    continue

                photo = self._build_inferred_overlay_photo_from_row(row, country_label, normalized_trip_name)
                trip_key = normalized_trip_name or f"media:{row.media_id}"
                seen_trips = seen_trips_by_country.setdefault(country_label, set())
                primary_bucket = primary_photos_by_country.setdefault(country_label, [])
                if trip_key not in seen_trips and len(primary_bucket) < self.COUNTRY_ROTATION_POOL_LIMIT:
                    primary_bucket.append(photo)
                    seen_trips.add(trip_key)
                    used_media_ids.add(row.media_id)
                    continue

                extra_bucket = extra_photos_by_country.setdefault(country_label, [])
                if len(extra_bucket) >= self.COUNTRY_ROTATION_POOL_LIMIT:
                    continue
                extra_bucket.append(photo)
                used_media_ids.add(row.media_id)

        photos_by_country: dict[str, list[MapOverlayPhoto]] = {}
        for country_label in set(primary_photos_by_country) | set(extra_photos_by_country):
            primary_bucket = primary_photos_by_country.get(country_label, [])
            extra_bucket = extra_photos_by_country.get(country_label, [])
            photos_by_country[country_label] = (
                primary_bucket + extra_bucket[: max(0, self.COUNTRY_ROTATION_POOL_LIMIT - len(primary_bucket))]
            )
        return photos_by_country

    def _resolve_trip_name(self, trip_name: str | None, source_path: str | None) -> str | None:
        inferred_trip_name: str | None = None
        if source_path:
            inferred_trip_name = self._infer_trip_name_from_source_path(source_path)
        return inferred_trip_name or self._clean_label(trip_name)

    def _build_overlay_photo_from_row(self, row, country_label: str, normalized_trip_name: str | None) -> MapOverlayPhoto:
        return MapOverlayPhoto(
            media_id=row.media_id,
            thumbnail=preview_url_for_media(row.media_id, row.media_type, row.analysis_status, row.thumbnail_url),
            caption=None,
            date=row.date_taken,
            trip_name=normalized_trip_name,
            city=self._clean_label(row.city) or self._clean_place_fallback(row.place),
            country=country_label,
        )

    def _build_inferred_overlay_photo_from_row(self, row, country_label: str, normalized_trip_name: str | None) -> MapOverlayPhoto:
        return MapOverlayPhoto(
            media_id=row.media_id,
            thumbnail=preview_url_for_media(row.media_id, row.media_type, row.analysis_status, row.thumbnail_url),
            caption=None,
            date=row.date_taken,
            trip_name=normalized_trip_name,
            city=self._resolve_city_label(
                country=country_label,
                trip_name=row.trip_name,
                city=row.city,
                place=row.place,
                source_path=row.source_path,
                latitude=row.latitude,
                longitude=row.longitude,
            ),
            country=country_label,
        )

    @classmethod
    def _merge_country_aggregate(
        cls,
        aggregates: dict[str, CountryAggregate],
        *,
        label: str,
        photo_count: int,
        avg_lat,
        avg_lng,
        min_lat,
        max_lat,
        min_lng,
        max_lng,
        fallback_lat: float | None = None,
        fallback_lng: float | None = None,
    ) -> None:
        if photo_count <= 0:
            return
        bucket = aggregates.setdefault(label, CountryAggregate())
        bucket.count += photo_count
        resolved_avg_lat = float(avg_lat) if avg_lat is not None else fallback_lat
        resolved_avg_lng = float(avg_lng) if avg_lng is not None else fallback_lng
        bucket.weighted_lat_sum += (resolved_avg_lat or 0.0) * photo_count
        bucket.weighted_lng_sum += (resolved_avg_lng or 0.0) * photo_count
        if min_lat is not None:
            bucket.min_lat = float(min_lat) if bucket.min_lat is None else min(bucket.min_lat, float(min_lat))
        if max_lat is not None:
            bucket.max_lat = float(max_lat) if bucket.max_lat is None else max(bucket.max_lat, float(max_lat))
        if min_lng is not None:
            bucket.min_lng = float(min_lng) if bucket.min_lng is None else min(bucket.min_lng, float(min_lng))
        if max_lng is not None:
            bucket.max_lng = float(max_lng) if bucket.max_lng is None else max(bucket.max_lng, float(max_lng))

    def _count_distinct_city_labels(self, db: Session, conditions, inferred_rows=None) -> int:
        city_value = func.lower(func.trim(func.coalesce(MediaItem.city, MediaItem.place, "")))
        country_value = func.lower(func.trim(func.coalesce(self._country_value_expression(), "")))
        valid_city_labels = [
            label
            for label in sorted(self.GENERIC_PLACE_LABELS)
        ]
        explicit_rows = db.execute(
            select(
                country_value.label("country_key"),
                city_value.label("city_key"),
            )
            .where(and_(*conditions))
            .where(city_value != "")
            .where(~city_value.in_(valid_city_labels))
            .where(city_value != country_value)
            .group_by(country_value, city_value)
        ).all()

        city_labels = {
            f"{row.country_key}::{row.city_key}"
            for row in explicit_rows
            if row.city_key
        }

        inferred_summary_rows = inferred_rows if inferred_rows is not None else self._fetch_inferred_country_summary_rows(db, conditions)
        for row in inferred_summary_rows:
            candidate_city = self._clean_label(row.city) or self._clean_place_fallback(row.place)
            if not candidate_city:
                continue
            country_label = self._resolve_country_label(
                country=None,
                trip_name=row.trip_name,
                city=row.city,
                place=row.place,
                source_path=row.source_path,
                latitude=row.avg_lat,
                longitude=row.avg_lng,
            )
            if country_label and candidate_city.casefold() != country_label.casefold():
                city_labels.add(f"{country_label.casefold()}::{candidate_city.casefold()}")

        return len(city_labels)

    @staticmethod
    def _to_map_point(point: RawMapPoint) -> MapPoint:
        return MapPoint(
            media_id=point.media_id,
            latitude=point.latitude,
            longitude=point.longitude,
            cluster_size=point.cluster_size,
            thumbnail=point.thumbnail,
            caption=point.caption,
            date=point.date,
            media_type=point.media_type,
            tags=point.tags,
            location=point.location,
            trip_name=point.trip_name,
        )

    @staticmethod
    def _build_routes(points: list[RawMapPoint]) -> list[MapRoute]:
        route_groups: dict[str, list[RawMapPoint]] = {}
        for point in points:
            if point.trip_name:
                route_groups.setdefault(point.trip_name, []).append(point)

        return [
            MapRoute(
                trip_name=trip_name,
                media_ids=[point.media_id for point in route_points],
                coordinates=[[point.latitude, point.longitude] for point in route_points],
            )
            for trip_name, route_points in route_groups.items()
            if len(route_points) > 1
        ]

    def _build_overlays(self, points: list[RawMapPoint], *, kind: str) -> list[MapOverlay]:
        groups: dict[str, dict[str, object]] = {}

        for point in points:
            if kind == "country":
                label = self._clean_label(point.country)
                subtitle = None
            else:
                subtitle = self._clean_label(point.country)
                city_label = self._clean_label(point.city)
                if city_label and subtitle and city_label.casefold() == subtitle.casefold():
                    city_label = None
                label = city_label or self._clean_place_fallback(point.place)
                if label and subtitle and label.casefold() == subtitle.casefold():
                    label = None

            if not label:
                continue

            group_key = f"{kind}:{(subtitle or '').casefold()}:{label.casefold()}"
            bucket = groups.setdefault(group_key, {"label": label, "subtitle": subtitle, "points": []})
            bucket["points"].append(point)  # type: ignore[index]

        overlays = [
            self._build_overlay(
                group_key=group_key,
                kind=kind,
                label=bucket["label"],  # type: ignore[index]
                subtitle=bucket["subtitle"],  # type: ignore[index]
                points=bucket["points"],  # type: ignore[index]
            )
            for group_key, bucket in groups.items()
        ]
        overlays.sort(key=lambda overlay: (-overlay.count, overlay.label.casefold()))
        return overlays

    def _build_stats(self, points: list[RawMapPoint]) -> MapStats:
        country_labels = {
            label
            for label in (self._clean_label(point.country) for point in points)
            if label
        }
        city_labels = set()
        for point in points:
            city_label = self._clean_label(point.city)
            country_label = self._clean_label(point.country)
            if city_label and country_label and city_label.casefold() == country_label.casefold():
                city_label = None
            city_label = city_label or self._clean_place_fallback(point.place)
            if city_label and country_label and city_label.casefold() == country_label.casefold():
                city_label = None
            if city_label:
                city_labels.add(f"{(country_label or '').casefold()}::{city_label.casefold()}")

        return MapStats(
            countries=len(country_labels),
            cities=len(city_labels),
            photos=len(points),
        )

    def _build_overlay(self, *, group_key: str, kind: str, label: str, subtitle: str | None, points: list[RawMapPoint]) -> MapOverlay:
        sorted_points = sorted(
            points,
            key=lambda point: (point.date or datetime.min, point.media_id),
            reverse=True,
        )
        display_coordinates = self._trim_outlier_coordinates([(point.latitude, point.longitude) for point in points])
        centroid_lat = sum(latitude for latitude, _ in display_coordinates) / len(display_coordinates)
        centroid_lng = sum(longitude for _, longitude in display_coordinates) / len(display_coordinates)

        overlay_photos: list[MapOverlayPhoto] = []
        seen_thumbnails: set[str] = set()
        for point in sorted_points:
            if not point.thumbnail or point.thumbnail in seen_thumbnails:
                continue
            overlay_photos.append(
                MapOverlayPhoto(
                    media_id=point.media_id,
                    thumbnail=point.thumbnail,
                    caption=point.caption,
                    date=point.date,
                    trip_name=point.trip_name,
                    city=self._clean_label(point.city) or self._clean_place_fallback(point.place),
                    country=self._clean_label(point.country),
                )
            )
            seen_thumbnails.add(point.thumbnail)
            if len(overlay_photos) >= 12:
                break

        sample_point = sorted_points[0]
        sample_photo = overlay_photos[0] if overlay_photos else None
        polygon = self._build_overlay_polygon(display_coordinates, kind=kind)
        min_lat = min(latitude for latitude, _ in polygon)
        max_lat = max(latitude for latitude, _ in polygon)
        min_lng = min(longitude for _, longitude in polygon)
        max_lng = max(longitude for _, longitude in polygon)

        return MapOverlay(
            id=self._slugify(group_key),
            kind=kind,
            label=label,
            subtitle=subtitle,
            count=len(points),
            latitude=centroid_lat,
            longitude=centroid_lng,
            polygon=polygon,
            bounds=[[min_lat, min_lng], [max_lat, max_lng]],
            thumbnails=[photo.thumbnail for photo in overlay_photos if photo.thumbnail],
            sample_media_id=sample_point.media_id,
            sample_caption=sample_point.caption,
            sample_date=sample_point.date,
            sample_trip_name=sample_point.trip_name,
            sample_city=sample_photo.city if sample_photo else self._clean_label(sample_point.city) or self._clean_place_fallback(sample_point.place),
            sample_country=sample_photo.country if sample_photo else self._clean_label(sample_point.country),
            photos=overlay_photos,
        )

    def _build_overlay_polygon(self, coordinates: list[tuple[float, float]], *, kind: str) -> list[list[float]]:
        unique_coordinates = self._trim_outlier_coordinates(self._unique_coordinates(coordinates))
        if not unique_coordinates:
            return []

        centroid_lat = sum(latitude for latitude, _ in unique_coordinates) / len(unique_coordinates)
        centroid_lng = sum(longitude for _, longitude in unique_coordinates) / len(unique_coordinates)
        min_lat = min(latitude for latitude, _ in unique_coordinates)
        max_lat = max(latitude for latitude, _ in unique_coordinates)
        min_lng = min(longitude for _, longitude in unique_coordinates)
        max_lng = max(longitude for _, longitude in unique_coordinates)

        lat_span = max_lat - min_lat
        lng_span = max_lng - min_lng
        min_lat_radius = 0.85 if kind == "country" else 0.045
        min_lng_radius = 1.25 if kind == "country" else 0.065

        if len(unique_coordinates) >= 3 and lat_span > 0 and lng_span > 0:
            hull = self._convex_hull(unique_coordinates)
            if len(hull) >= 3:
                return self._expand_polygon(
                    hull,
                    center=(centroid_lat, centroid_lng),
                    min_lat_radius=min_lat_radius,
                    min_lng_radius=min_lng_radius,
                    scale=1.14 if kind == "country" else 1.08,
                )

        lat_radius = max(lat_span * 0.68, min_lat_radius)
        lng_radius = max(lng_span * 0.68, min_lng_radius)
        return self._regular_polygon(
            center=(centroid_lat, centroid_lng),
            lat_radius=lat_radius,
            lng_radius=lng_radius,
            sides=6,
        )

    @staticmethod
    def _unique_coordinates(coordinates: list[tuple[float, float]]) -> list[tuple[float, float]]:
        seen: set[tuple[float, float]] = set()
        unique: list[tuple[float, float]] = []
        for latitude, longitude in coordinates:
            key = (round(latitude, 5), round(longitude, 5))
            if key in seen:
                continue
            seen.add(key)
            unique.append((latitude, longitude))
        return unique

    @classmethod
    def _trim_outlier_coordinates(cls, coordinates: list[tuple[float, float]]) -> list[tuple[float, float]]:
        if len(coordinates) < 6:
            return coordinates

        latitudes = sorted(latitude for latitude, _ in coordinates)
        longitudes = sorted(longitude for _, longitude in coordinates)
        min_lat, max_lat = cls._inclusive_iqr_range(latitudes)
        min_lng, max_lng = cls._inclusive_iqr_range(longitudes)

        filtered = [
            (latitude, longitude)
            for latitude, longitude in coordinates
            if min_lat <= latitude <= max_lat and min_lng <= longitude <= max_lng
        ]
        if len(filtered) >= max(4, int(len(coordinates) * 0.45)):
            return filtered
        return coordinates

    @staticmethod
    def _inclusive_iqr_range(values: list[float]) -> tuple[float, float]:
        if len(values) < 4:
            return values[0], values[-1]

        q1 = values[len(values) // 4]
        q3 = values[(len(values) * 3) // 4]
        iqr = q3 - q1
        padding = max(iqr * 1.5, 0.25)
        return q1 - padding, q3 + padding

    @staticmethod
    def _convex_hull(coordinates: list[tuple[float, float]]) -> list[tuple[float, float]]:
        points = sorted({(round(longitude, 6), round(latitude, 6)) for latitude, longitude in coordinates})
        if len(points) <= 1:
            return [(latitude, longitude) for longitude, latitude in points]

        def cross(origin, first, second) -> float:
            return (first[0] - origin[0]) * (second[1] - origin[1]) - (first[1] - origin[1]) * (second[0] - origin[0])

        lower: list[tuple[float, float]] = []
        for point in points:
            while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
                lower.pop()
            lower.append(point)

        upper: list[tuple[float, float]] = []
        for point in reversed(points):
            while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
                upper.pop()
            upper.append(point)

        hull = lower[:-1] + upper[:-1]
        return [(latitude, longitude) for longitude, latitude in hull]

    @staticmethod
    def _expand_polygon(
        polygon: list[tuple[float, float]],
        *,
        center: tuple[float, float],
        min_lat_radius: float,
        min_lng_radius: float,
        scale: float,
    ) -> list[list[float]]:
        center_lat, center_lng = center
        expanded: list[list[float]] = []
        for latitude, longitude in polygon:
            lat_delta = latitude - center_lat
            lng_delta = longitude - center_lng
            lat_direction = 1.0 if lat_delta >= 0 else -1.0
            lng_direction = 1.0 if lng_delta >= 0 else -1.0
            lat_radius = max(abs(lat_delta) * scale, min_lat_radius)
            lng_radius = max(abs(lng_delta) * scale, min_lng_radius)
            expanded.append([
                center_lat + lat_radius * lat_direction,
                center_lng + lng_radius * lng_direction,
            ])
        return expanded

    @staticmethod
    def _regular_polygon(
        *,
        center: tuple[float, float],
        lat_radius: float,
        lng_radius: float,
        sides: int,
    ) -> list[list[float]]:
        center_lat, center_lng = center
        points: list[list[float]] = []
        for index in range(sides):
            angle = (2 * math.pi * index / sides) - (math.pi / 6)
            points.append([
                center_lat + math.sin(angle) * lat_radius,
                center_lng + math.cos(angle) * lng_radius,
            ])
        return points

    @staticmethod
    def _clean_label(value: str | None) -> str | None:
        if not value:
            return None
        normalized = " ".join(value.strip().split())
        return normalized or None

    @staticmethod
    def _infer_location_fields(
        source_path: str | None,
        trip_name: str | None,
        city: str | None,
        place: str | None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> tuple[str | None, str | None, str | None]:
        normalized_source_path = MapService._normalize_source_path_for_inference(source_path)
        latitude_key = round(latitude, 3) if latitude is not None else None
        longitude_key = round(longitude, 3) if longitude is not None else None
        return MapService._infer_location_fields_cached(
            normalized_source_path,
            trip_name,
            city,
            place,
            latitude_key,
            longitude_key,
        )

    @staticmethod
    @lru_cache(maxsize=8192)
    def _infer_location_fields_cached(
        normalized_source_path: str | None,
        trip_name: str | None,
        city: str | None,
        place: str | None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> tuple[str | None, str | None, str | None]:
        candidates: list[Path] = []
        if normalized_source_path:
            candidates.append(Path(normalized_source_path))
        virtual_parts = [value for value in (trip_name, city, place) if value]
        if virtual_parts:
            candidates.append(Path("/virtual").joinpath(*virtual_parts, "__atlas__.jpg"))

        for candidate in candidates:
            inferred = infer_location_from_path(candidate)
            inferred_country = MapService._clean_label(inferred.get("country"))
            inferred_city = MapService._clean_label(inferred.get("city"))
            inferred_place = MapService._clean_label(inferred.get("place"))
            if inferred_country or inferred_city or inferred_place:
                return inferred_country, inferred_city, inferred_place

        inferred_country, inferred_city, inferred_place = MapService._infer_location_from_coordinates(latitude, longitude)
        if inferred_country or inferred_city or inferred_place:
            return inferred_country, inferred_city, inferred_place

        return None, None, None

    @staticmethod
    @lru_cache(maxsize=8192)
    def _normalize_source_path_for_inference(source_path: str | None) -> str | None:
        if not source_path:
            return None
        path = Path(source_path)
        parent = path.parent if path.suffix else path
        return str(parent / "__atlas__.jpg")

    @staticmethod
    def _infer_trip_name_from_source_path(source_path: str | None) -> str | None:
        normalized_source_path = MapService._normalize_source_path_for_inference(source_path)
        if not normalized_source_path:
            return None
        return MapService._infer_trip_name_from_normalized_source_path(normalized_source_path)

    @staticmethod
    @lru_cache(maxsize=8192)
    def _infer_trip_name_from_normalized_source_path(normalized_source_path: str) -> str | None:
        return MapService._clean_label(infer_trip_from_path(Path(normalized_source_path)).get("trip_name"))

    @classmethod
    def _normalize_overlay_country_label(cls, label: str | None) -> str | None:
        cleaned_label = cls._clean_label(label)
        if not cleaned_label:
            return None
        return cls.COUNTRY_OVERLAY_ALIASES.get(cleaned_label, cleaned_label)

    @staticmethod
    def _coordinates_in_hong_kong(latitude: float | None, longitude: float | None) -> bool:
        return (
            latitude is not None
            and longitude is not None
            and 22.15 <= latitude <= 22.6
            and 113.8 <= longitude <= 114.5
        )

    @classmethod
    def _country_value_expression(cls):
        normalized_country = func.lower(func.trim(MediaItem.country))
        return case(
            (
                and_(
                    MediaItem.latitude.between(22.15, 22.6),
                    MediaItem.longitude.between(113.8, 114.5),
                ),
                "Hong Kong",
            ),
            (normalized_country.in_(("hong kong", "hong kong sar")), "Hong Kong"),
            else_=MediaItem.country,
        )

    @staticmethod
    def _infer_location_from_coordinates(
        latitude: float | None,
        longitude: float | None,
    ) -> tuple[str | None, str | None, str | None]:
        if latitude is None or longitude is None:
            return None, None, None

        if MapService._coordinates_in_hong_kong(latitude, longitude):
            return "Hong Kong", "Hong Kong", "Hong Kong"
        if 22.08 <= latitude <= 22.24 and 113.52 <= longitude <= 113.61:
            return "China", "Macau", "Macau"

        return None, None, None

    @classmethod
    def _resolve_country_label(
        cls,
        *,
        country: str | None,
        trip_name: str | None,
        city: str | None,
        place: str | None,
        source_path: str | None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> str | None:
        if cls._coordinates_in_hong_kong(latitude, longitude):
            return "Hong Kong"
        inferred_country, _, _ = cls._infer_location_fields(source_path, trip_name, city, place, latitude, longitude)
        if cls._normalize_overlay_country_label(inferred_country) == "Hong Kong":
            return "Hong Kong"
        cleaned_country = cls._normalize_overlay_country_label(country)
        if cleaned_country:
            return cleaned_country
        return cls._normalize_overlay_country_label(inferred_country)

    @classmethod
    def _resolve_country_labels(
        cls,
        *,
        country: str | None,
        trip_name: str | None,
        city: str | None,
        place: str | None,
        source_path: str | None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> tuple[str, ...]:
        if cls._coordinates_in_hong_kong(latitude, longitude):
            return ("Hong Kong",)
        inferred_country, _, _ = cls._infer_location_fields(source_path, trip_name, city, place, latitude, longitude)
        if cls._normalize_overlay_country_label(inferred_country) == "Hong Kong":
            return ("Hong Kong",)
        cleaned_country = cls._normalize_overlay_country_label(country)
        if cleaned_country:
            return (cleaned_country,)

        trip_text = (trip_name or "").casefold()
        for alias, labels in cls.MULTI_COUNTRY_TRIP_ALIASES.items():
            if alias in trip_text:
                return labels

        normalized_country = cls._normalize_overlay_country_label(inferred_country)
        return (normalized_country,) if normalized_country else ()

    @classmethod
    @lru_cache(maxsize=128)
    def _country_reference_center(cls, label: str) -> tuple[float | None, float | None]:
        if not label:
            return None, None
        inferred = infer_location_from_path(Path("/virtual").joinpath(label, "__atlas__.jpg"))
        latitude = inferred.get("latitude")
        longitude = inferred.get("longitude")
        try:
            return (float(latitude), float(longitude)) if latitude is not None and longitude is not None else (None, None)
        except (TypeError, ValueError):
            return None, None

    @classmethod
    def _resolve_city_label(
        cls,
        *,
        country: str | None,
        trip_name: str | None,
        city: str | None,
        place: str | None,
        source_path: str | None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> str | None:
        resolved_country = cls._normalize_overlay_country_label(country)
        cleaned_city = cls._clean_label(city)
        if cleaned_city and resolved_country and cleaned_city.casefold() == resolved_country.casefold():
            cleaned_city = None

        inferred_country, inferred_city, inferred_place = cls._infer_location_fields(source_path, trip_name, city, place, latitude, longitude)
        resolved_country = resolved_country or cls._normalize_overlay_country_label(inferred_country)
        candidate_city = cleaned_city or inferred_city or cls._clean_place_fallback(place) or inferred_place
        if candidate_city and resolved_country and candidate_city.casefold() == resolved_country.casefold():
            return None
        return candidate_city

    @classmethod
    def _clean_place_fallback(cls, value: str | None) -> str | None:
        normalized = cls._clean_label(value)
        if not normalized:
            return None
        if normalized.casefold() in cls.GENERIC_PLACE_LABELS:
            return None
        return normalized

    @staticmethod
    def _slugify(value: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
        return slug[:120] or "overlay"
