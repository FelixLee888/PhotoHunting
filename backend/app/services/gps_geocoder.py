from __future__ import annotations

import math
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True, slots=True)
class GazetteerCity:
    name: str
    latitude: float
    longitude: float
    country_code: str
    admin1_code: str


def _gazetteer_directory() -> Path:
    configured = os.getenv("PHOTOHUNTING_GEONAMES_DIR")
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[3] / "data" / "geonames"


@lru_cache(maxsize=1)
def _load_gazetteer():
    directory = _gazetteer_directory()
    cities_path = directory / "cities5000.txt"
    countries_path = directory / "countryInfo.txt"
    admin1_path = directory / "admin1CodesASCII.txt"
    if not cities_path.exists() or not countries_path.exists():
        return {}, {}, {}

    countries: dict[str, str] = {}
    for line in countries_path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        fields = line.split("\t")
        if len(fields) > 4:
            countries[fields[0]] = fields[4]

    admin1_names: dict[str, str] = {}
    if admin1_path.exists():
        for line in admin1_path.read_text(encoding="utf-8").splitlines():
            fields = line.split("\t")
            if len(fields) > 1:
                admin1_names[fields[0]] = fields[1]

    grid: dict[tuple[int, int], list[GazetteerCity]] = {}
    for line in cities_path.read_text(encoding="utf-8").splitlines():
        fields = line.split("\t")
        if len(fields) < 11:
            continue
        try:
            latitude = float(fields[4])
            longitude = float(fields[5])
        except ValueError:
            continue
        city = GazetteerCity(
            name=fields[1],
            latitude=latitude,
            longitude=longitude,
            country_code=fields[8],
            admin1_code=fields[10],
        )
        grid.setdefault((math.floor(latitude), math.floor(longitude)), []).append(city)
    return grid, countries, admin1_names


def _distance_km(latitude: float, longitude: float, city: GazetteerCity) -> float:
    earth_radius_km = 6371.0088
    latitude_1 = math.radians(latitude)
    latitude_2 = math.radians(city.latitude)
    latitude_delta = latitude_2 - latitude_1
    longitude_delta = math.radians(city.longitude - longitude)
    haversine = (
        math.sin(latitude_delta / 2) ** 2
        + math.cos(latitude_1) * math.cos(latitude_2) * math.sin(longitude_delta / 2) ** 2
    )
    return earth_radius_km * 2 * math.atan2(math.sqrt(haversine), math.sqrt(max(0.0, 1 - haversine)))


@lru_cache(maxsize=32768)
def _reverse_geocode_cached(latitude: float, longitude: float, max_distance_km: float):
    grid, countries, admin1_names = _load_gazetteer()
    if not grid:
        return None

    origin_latitude = math.floor(latitude)
    origin_longitude = math.floor(longitude)
    best_city: GazetteerCity | None = None
    best_distance = float("inf")
    for radius in range(0, 6):
        for latitude_offset in range(-radius, radius + 1):
            for longitude_offset in range(-radius, radius + 1):
                if radius and max(abs(latitude_offset), abs(longitude_offset)) != radius:
                    continue
                candidates = grid.get((origin_latitude + latitude_offset, origin_longitude + longitude_offset), ())
                for city in candidates:
                    distance = _distance_km(latitude, longitude, city)
                    if distance < best_distance:
                        best_city = city
                        best_distance = distance
        if best_city is not None and best_distance <= max_distance_km:
            break

    if best_city is None or best_distance > max_distance_km:
        return None
    admin1_key = f"{best_city.country_code}.{best_city.admin1_code}"
    return {
        "country": countries.get(best_city.country_code),
        "region": admin1_names.get(admin1_key),
        "city": best_city.name,
        "place": best_city.name,
        "latitude": latitude,
        "longitude": longitude,
        "nearest_city_latitude": best_city.latitude,
        "nearest_city_longitude": best_city.longitude,
        "distance_km": round(best_distance, 2),
        "source": "embedded_gps_geonames",
    }


def reverse_geocode_coordinates(
    latitude: float | None,
    longitude: float | None,
    *,
    max_distance_km: float = 120.0,
) -> dict[str, object] | None:
    if latitude is None or longitude is None:
        return None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    return _reverse_geocode_cached(round(latitude, 5), round(longitude, 5), max_distance_km)
