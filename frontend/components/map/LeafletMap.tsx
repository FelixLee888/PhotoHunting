"use client";

import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";

import type {
  LatLngBounds,
  LatLngBoundsExpression,
  LeafletMouseEvent,
  Map as LeafletMapInstance,
  Polygon as LeafletPolygonLayer,
} from "leaflet";
import { CircleMarker, MapContainer, Polygon, Polyline, Popup, TileLayer, Tooltip, useMap, useMapEvents } from "react-leaflet";

import type { MapOverlay, MapPoint, MapRoute } from "../../lib/types";
import GlobeMap from "./GlobeMap";

type LeafletMapProps = {
  overlays: MapOverlay[];
  points: MapPoint[];
  routes: MapRoute[];
  selectedId: string | null;
  showRoutes: boolean;
  themeMode: "day" | "night";
  visualMode: "markers" | "fills";
  zoom: number;
  analysisStatus?: string | null;
  stats?: {
    countries: number;
    cities: number;
    photos: number;
  } | null;
  onPreview: (mediaId: string) => void;
  onOpen: (mediaId: string) => void;
  onViewportChange: (bbox: string, zoom: number) => void;
  randomizeInitialCity?: boolean;
};

type OverlayPhoto = NonNullable<MapOverlay["photos"]>[number];
type ReadyOverlayPhoto = OverlayPhoto & { thumbnail: string };
type PhotoTransitionState = {
  from: ReadyOverlayPhoto[];
  to: ReadyOverlayPhoto[];
  token: number;
};

type FillTooltipState = {
  overlayId: string;
  x: number;
  y: number;
  country: string;
  city?: string | null;
  date?: string | null;
  count: number;
};

type FillSidebarState = {
  overlay: MapOverlay;
  photo: OverlayPhoto;
};

type RotationEntry = {
  index: number;
  angle: number;
  nextAt: number;
};

type AtlasCountryFeature = {
  alt?: string[];
  coordinates: unknown;
  name: string;
  type: "Polygon" | "MultiPolygon";
};

type AtlasShapePositions = [number, number][] | [number, number][][] | [number, number][][][];

type AtlasCountryShape = {
  bounds: LatLngBoundsExpression;
  id: string;
  keys: string[];
  name: string;
  positions: AtlasShapePositions;
};

const SVG_NS = "http://www.w3.org/2000/svg";
const XLINK_NS = "http://www.w3.org/1999/xlink";
const COUNT_FORMATTER = new Intl.NumberFormat("en-GB");
const DATE_FORMATTER = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
});
const COUNTRY_SHAPE_ASSET_URL = "/data/atlas-country-shapes.json";
const ATLAS_DEFAULT_CENTER: [number, number] = [53.8, 7.5];
const ATLAS_DEFAULT_ZOOM = 4;
const ATLAS_PAN_STEP_PX = 180;
const ATLAS_PRELOAD_CONCURRENCY = 4;
const atlasPhotoLoadCache = new Map<string, "loaded" | "failed">();
const atlasPhotoPendingPreloads = new Map<string, Promise<boolean>>();
const atlasPhotoPreloadQueue: Array<() => void> = [];
let atlasActivePreloads = 0;
const COUNTRY_NAME_ALIASES: Record<string, string[]> = {
  "china": ["hong kong", "hong kong sar", "macau", "macao"],
  "czech republic": ["czechia"],
  "czechia": ["czech republic"],
  "great britain": ["united kingdom", "uk"],
  "hong kong": ["china", "hong kong sar"],
  "hong kong sar": ["hong kong", "china"],
  "macau": ["china", "macao"],
  "macao": ["china", "macau"],
  "republic of korea": ["south korea"],
  "south korea": ["republic of korea"],
  "uk": ["united kingdom", "great britain"],
  "united kingdom": ["uk", "great britain", "britain"],
  "united states": ["united states of america", "usa", "us"],
  "united states of america": ["united states", "usa", "us"],
  "usa": ["united states", "united states of america", "us"],
};

function normalizeCountryKey(value?: string | null): string {
  return (value ?? "")
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/&/g, " and ")
    .replace(/[^a-z0-9]+/gi, " ")
    .trim()
    .toLowerCase();
}

function collectLatLngTuples(value: unknown): [number, number][] {
  if (!Array.isArray(value)) {
    return [];
  }
  if (
    value.length >= 2
    && typeof value[0] === "number"
    && typeof value[1] === "number"
  ) {
    return [[value[0], value[1]]];
  }
  return value.flatMap((entry) => collectLatLngTuples(entry));
}

function convertPolygonCoordinates(coordinates: unknown): [number, number][][] | null {
  if (!Array.isArray(coordinates)) {
    return null;
  }
  const rings = coordinates
    .map((ring) => {
      if (!Array.isArray(ring)) {
        return [];
      }
      return ring
        .map((pair) => {
          if (
            Array.isArray(pair)
            && pair.length >= 2
            && typeof pair[0] === "number"
            && typeof pair[1] === "number"
          ) {
            return [pair[1], pair[0]] as [number, number];
          }
          return null;
        })
        .filter((pair): pair is [number, number] => Boolean(pair));
    })
    .filter((ring) => ring.length >= 3);
  return rings.length ? rings : null;
}

function convertFeatureToPositions(feature: AtlasCountryFeature): AtlasShapePositions | null {
  if (feature.type === "Polygon") {
    return convertPolygonCoordinates(feature.coordinates);
  }
  if (feature.type === "MultiPolygon" && Array.isArray(feature.coordinates)) {
    const polygons = feature.coordinates
      .map((polygon) => convertPolygonCoordinates(polygon))
      .filter((polygon): polygon is [number, number][][] => Boolean(polygon));
    return polygons.length ? polygons : null;
  }
  return null;
}

function computeBoundsFromPositions(positions: AtlasShapePositions): LatLngBoundsExpression | null {
  const points = collectLatLngTuples(positions);
  if (points.length < 3) {
    return null;
  }
  const latitudes = points.map(([latitude]) => latitude);
  const longitudes = points.map(([, longitude]) => longitude);
  return [
    [Math.min(...latitudes), Math.min(...longitudes)],
    [Math.max(...latitudes), Math.max(...longitudes)],
  ];
}

function buildCountryShapeSet(features: AtlasCountryFeature[]) {
  const shapes: AtlasCountryShape[] = [];
  const lookup = new Map<string, AtlasCountryShape>();

  for (const feature of features) {
    const positions = convertFeatureToPositions(feature);
    if (!positions) {
      continue;
    }
    const bounds = computeBoundsFromPositions(positions);
    if (!bounds) {
      continue;
    }

    const keys = Array.from(new Set(
      [
        feature.name,
        ...(feature.alt ?? []),
        ...(COUNTRY_NAME_ALIASES[normalizeCountryKey(feature.name)] ?? []),
      ]
        .map((value) => normalizeCountryKey(value))
        .filter(Boolean),
    ));

    const shape: AtlasCountryShape = {
      bounds,
      id: `atlas-country-${normalizeCountryKey(feature.name)}`,
      keys,
      name: feature.name,
      positions,
    };

    shapes.push(shape);
    for (const key of keys) {
      if (!lookup.has(key)) {
        lookup.set(key, shape);
      }
    }
  }

  return { shapes, lookup };
}

function buildClusters(points: MapPoint[], zoom: number) {
  const decimals = zoom <= 3 ? 0 : zoom <= 5 ? 1 : zoom <= 7 ? 2 : zoom <= 10 ? 3 : 4;
  const buckets = new Map<string, { count: number; latitude: number; longitude: number; points: MapPoint[] }>();
  for (const point of points) {
    const pointCount = point.cluster_size ?? 1;
    const key = `${point.latitude.toFixed(decimals)}:${point.longitude.toFixed(decimals)}`;
    const existing = buckets.get(key);
    if (existing) {
      existing.points.push(point);
      existing.latitude = (existing.latitude * existing.count + point.latitude * pointCount) / (existing.count + pointCount);
      existing.longitude = (existing.longitude * existing.count + point.longitude * pointCount) / (existing.count + pointCount);
      existing.count += pointCount;
    } else {
      buckets.set(key, { count: pointCount, latitude: point.latitude, longitude: point.longitude, points: [point] });
    }
  }
  return [...buckets.values()];
}

function boundsToBbox(bounds: LatLngBounds): string {
  const southWest = bounds.getSouthWest();
  const northEast = bounds.getNorthEast();
  return `${southWest.lat},${southWest.lng},${northEast.lat},${northEast.lng}`;
}

function listOverlayPhotos(overlay: MapOverlay): OverlayPhoto[] {
  if (overlay.photos?.length) {
    return overlay.photos.filter((photo) => photo.thumbnail);
  }
  return overlay.thumbnails
    .filter(Boolean)
    .map((thumbnail, index) => ({
      media_id: `${overlay.id}-${index}`,
      thumbnail,
      caption: overlay.sample_caption,
      date: overlay.sample_date,
      trip_name: overlay.sample_trip_name,
      city: overlay.sample_city,
      country: overlay.sample_country ?? overlay.label,
    }));
}

function pseudoRandomScore(value: string, seed: number): number {
  let hash = seed ^ 0x9e3779b9;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 0x45d9f3b);
    hash ^= hash >>> 13;
  }
  return (hash >>> 0) / 0xffffffff;
}

function buildSessionOverlayPhotoDeck(overlay: MapOverlay, sessionSeed: number): OverlayPhoto[] {
  const basePhotos = listOverlayPhotos(overlay);
  if (basePhotos.length <= 1) {
    return basePhotos;
  }

  const groups = new Map<string, OverlayPhoto[]>();
  for (const photo of basePhotos) {
    const groupKey = [
      (photo.trip_name ?? "").trim().toLowerCase(),
      (photo.country ?? overlay.sample_country ?? overlay.label ?? "").trim().toLowerCase(),
      (photo.city ?? "").trim().toLowerCase(),
    ]
      .filter(Boolean)
      .join("::") || "unknown";
    const bucket = groups.get(groupKey);
    if (bucket) {
      bucket.push(photo);
    } else {
      groups.set(groupKey, [photo]);
    }
  }

  const sortedGroupEntries = [...groups.entries()]
    .map(([key, photos]) => ({
      key,
      photos: [...photos].sort((left, right) => (
        pseudoRandomScore(
          `${sessionSeed}:${overlay.id}:${key}:${left.media_id ?? left.thumbnail ?? ""}`,
          sessionSeed,
        )
        - pseudoRandomScore(
          `${sessionSeed}:${overlay.id}:${key}:${right.media_id ?? right.thumbnail ?? ""}`,
          sessionSeed,
        )
      )),
    }))
    .sort((left, right) => (
      pseudoRandomScore(`${sessionSeed}:${overlay.id}:group:${left.key}`, sessionSeed)
      - pseudoRandomScore(`${sessionSeed}:${overlay.id}:group:${right.key}`, sessionSeed)
    ));

  const interleaved: OverlayPhoto[] = [];
  let remaining = true;
  let round = 0;
  while (remaining) {
    remaining = false;
    for (const group of sortedGroupEntries) {
      const candidate = group.photos[round];
      if (!candidate) {
        continue;
      }
      interleaved.push(candidate);
      remaining = true;
    }
    round += 1;
  }

  if (!interleaved.length) {
    return basePhotos;
  }
  return interleaved;
}

function buildOverlayPhotoDeckMap(overlays: MapOverlay[], sessionSeed: number): Record<string, OverlayPhoto[]> {
  return Object.fromEntries(
    overlays.map((overlay, index) => [overlay.id, buildSessionOverlayPhotoDeck(overlay, sessionSeed + ((index + 1) * 131))]),
  );
}

function buildOverlayPhotoCandidates(photoDeck: OverlayPhoto[], activePhoto: OverlayPhoto | null): ReadyOverlayPhoto[] {
  const seen = new Set<string>();
  return [activePhoto, ...photoDeck]
    .filter((photo): photo is ReadyOverlayPhoto => typeof photo?.thumbnail === "string" && photo.thumbnail.length > 0)
    .filter((photo) => {
      if (seen.has(photo.thumbnail)) {
        return false;
      }
      seen.add(photo.thumbnail);
      return true;
    });
}

function photoWindowKey(photos: ReadyOverlayPhoto[]): string {
  return photos.map((photo) => photo.thumbnail).join("|");
}

function buildPatternPhotoWindow(overlay: MapOverlay, activePhoto: OverlayPhoto | null, photoDeck: OverlayPhoto[]): ReadyOverlayPhoto[] {
  const candidates = buildOverlayPhotoCandidates(photoDeck, activePhoto);
  if (!candidates.length) {
    return [];
  }

  const maxItems = overlay.kind === "country"
    ? overlay.count >= 4000 ? 14
      : overlay.count >= 1500 ? 12
      : overlay.count >= 700 ? 10
      : overlay.count >= 280 ? 8
      : 6
    : 1;

  const anchorThumbnail = activePhoto?.thumbnail ?? candidates[0]?.thumbnail;
  const anchorIndex = Math.max(0, candidates.findIndex((photo) => photo.thumbnail === anchorThumbnail));

  return Array.from({ length: Math.min(maxItems, candidates.length) }, (_, index) => (
    candidates[(anchorIndex + index) % candidates.length]
  ));
}

function drainAtlasPhotoPreloadQueue() {
  while (atlasActivePreloads < ATLAS_PRELOAD_CONCURRENCY && atlasPhotoPreloadQueue.length) {
    const startPreload = atlasPhotoPreloadQueue.shift();
    startPreload?.();
  }
}

function preloadAtlasPhoto(url: string, priority = false): Promise<boolean> {
  const cached = atlasPhotoLoadCache.get(url);
  if (cached === "loaded") {
    return Promise.resolve(true);
  }
  if (cached === "failed") {
    return Promise.resolve(false);
  }
  const pending = atlasPhotoPendingPreloads.get(url);
  if (pending) {
    return pending;
  }

  const promise = new Promise<boolean>((resolve) => {
    const startPreload = () => {
      atlasActivePreloads += 1;
      let finished = false;
      const finish = (loaded: boolean) => {
        if (finished) {
          return;
        }
        finished = true;
        atlasPhotoLoadCache.set(url, loaded ? "loaded" : "failed");
        atlasPhotoPendingPreloads.delete(url);
        atlasActivePreloads = Math.max(0, atlasActivePreloads - 1);
        resolve(loaded);
        drainAtlasPhotoPreloadQueue();
      };

    const image = new window.Image();
    image.decoding = "async";
    image.onload = async () => {
      try {
        if (typeof image.decode === "function") {
          await image.decode();
        }
      } catch {
        // A successful onload is still good enough for our SVG pattern fill.
      }
      finish(true);
    };
    image.onerror = () => {
      finish(false);
    };
    image.src = url;
    if (image.complete && image.naturalWidth > 0) {
      finish(true);
    }
    };

    if (priority) {
      atlasPhotoPreloadQueue.unshift(startPreload);
    } else {
      atlasPhotoPreloadQueue.push(startPreload);
    }
    drainAtlasPhotoPreloadQueue();
  });

  atlasPhotoPendingPreloads.set(url, promise);
  return promise;
}

function isAtlasPhotoLoaded(url: string | null | undefined): boolean {
  return typeof url === "string" && atlasPhotoLoadCache.get(url) === "loaded";
}

function formatOverlayDate(date?: string | null): string {
  if (!date) {
    return "Date unknown";
  }
  const parsed = new Date(date);
  if (Number.isNaN(parsed.getTime())) {
    return date;
  }
  return DATE_FORMATTER.format(parsed);
}

function randomAngle(): number {
  return Number(((Math.random() * 12) - 6).toFixed(1));
}

function randomDelayMs(): number {
  return 20_000 + Math.floor(Math.random() * 5_001);
}

function createRotationEntry(photoDeck: OverlayPhoto[], previousIndex = -1): RotationEntry {
  const photos = photoDeck;
  if (!photos.length) {
    return {
      index: 0,
      angle: 0,
      nextAt: Date.now() + randomDelayMs(),
    };
  }

  let nextIndex = 0;
  if (photos.length > 1) {
    nextIndex = Math.floor(Math.random() * photos.length);
    while (nextIndex === previousIndex) {
      nextIndex = Math.floor(Math.random() * photos.length);
    }
  }

  return {
    index: nextIndex,
    angle: randomAngle(),
    nextAt: Date.now() + randomDelayMs(),
  };
}

function buildInitialRotationState(overlays: MapOverlay[], photoDeckByOverlayId: Record<string, OverlayPhoto[]>): Record<string, RotationEntry> {
  return Object.fromEntries(
    overlays.map((overlay) => [overlay.id, createRotationEntry(photoDeckByOverlayId[overlay.id] ?? listOverlayPhotos(overlay))]),
  );
}

function appendOpacityAnimation(target: SVGElement, from: number, to: number, durationMs: number) {
  const animation = document.createElementNS(SVG_NS, "animate");
  animation.setAttribute("attributeName", "opacity");
  animation.setAttribute("from", String(from));
  animation.setAttribute("to", String(to));
  animation.setAttribute("dur", `${durationMs}ms`);
  animation.setAttribute("fill", "freeze");
  target.appendChild(animation);
}

function buildCountryPhotoFrames(width: number, height: number, count: number) {
  if (count <= 1) {
    return [
      { height: height * 0.9, rotate: -2.8, width: width * 0.92, x: width * 0.04, y: height * 0.05 },
    ];
  }
  if (count === 2) {
    return [
      { height: height * 0.86, rotate: -3.4, width: width * 0.5, x: width * 0.015, y: height * 0.065 },
      { height: height * 0.84, rotate: 3.2, width: width * 0.49, x: width * 0.485, y: height * 0.085 },
    ];
  }
  if (count === 3) {
    return [
      { height: height * 0.87, rotate: -3.8, width: width * 0.49, x: width * 0.01, y: height * 0.055 },
      { height: height * 0.42, rotate: 2.8, width: width * 0.5, x: width * 0.47, y: height * 0.055 },
      { height: height * 0.42, rotate: -2.1, width: width * 0.5, x: width * 0.455, y: height * 0.49 },
    ];
  }
  if (count === 4) {
    return [
      { height: height * 0.42, rotate: -3.8, width: width * 0.47, x: width * 0.01, y: height * 0.055 },
      { height: height * 0.42, rotate: 2.9, width: width * 0.47, x: width * 0.49, y: height * 0.055 },
      { height: height * 0.42, rotate: 3.1, width: width * 0.47, x: width * 0.03, y: height * 0.485 },
      { height: height * 0.42, rotate: -2.7, width: width * 0.47, x: width * 0.49, y: height * 0.485 },
    ];
  }
  return [
    { height: height * 0.335, rotate: -3.6, width: width * 0.325, x: width * 0.005, y: height * 0.035 },
    { height: height * 0.335, rotate: 2.9, width: width * 0.325, x: width * 0.335, y: height * 0.025 },
    { height: height * 0.335, rotate: -2.5, width: width * 0.325, x: width * 0.665, y: height * 0.04 },
    { height: height * 0.335, rotate: 3.2, width: width * 0.325, x: width * 0.02, y: height * 0.365 },
    { height: height * 0.335, rotate: -2.2, width: width * 0.325, x: width * 0.34, y: height * 0.39 },
    { height: height * 0.335, rotate: 2.7, width: width * 0.325, x: width * 0.67, y: height * 0.375 },
  ];
}

function buildDenseCountryPhotoFrames(width: number, height: number, count: number) {
  const columns = count >= 12 ? 4 : count >= 9 ? 3 : 2;
  const rows = Math.max(1, Math.ceil(count / columns));
  const gutterX = width * 0.006;
  const gutterY = height * 0.009;
  const outerPaddingX = width * 0.008;
  const outerPaddingY = height * 0.01;
  const cellWidth = (width - outerPaddingX * 2 - gutterX * (columns - 1)) / columns;
  const cellHeight = (height - outerPaddingY * 2 - gutterY * (rows - 1)) / rows;

  return Array.from({ length: count }, (_, index) => {
    const column = index % columns;
    const row = Math.floor(index / columns);
    const x = outerPaddingX + column * (cellWidth + gutterX);
    const y = outerPaddingY + row * (cellHeight + gutterY);
    const rotate = ((index % 2 === 0 ? -1 : 1) * (0.9 + (index % 3) * 0.33));
    return {
      width: cellWidth,
      height: cellHeight,
      x,
      y,
      rotate,
    };
  });
}

function appendPhotoCollageLayer(
  pattern: SVGPatternElement,
  {
    angle,
    height,
    layerId,
    opacity,
    patternId,
    photos,
    themeMode,
    width,
    animateFrom = null,
    animateTo = null,
  }: {
    angle: number;
    height: number;
    layerId: string;
    opacity: number;
    patternId: string;
    photos: ReadyOverlayPhoto[];
    themeMode: "day" | "night";
    width: number;
    animateFrom?: number | null;
    animateTo?: number | null;
  },
) {
  const layer = document.createElementNS(SVG_NS, "g");
  layer.setAttribute("data-pattern-layer", layerId);
  layer.setAttribute("opacity", String(opacity));

  if (animateFrom !== null && animateTo !== null) {
    appendOpacityAnimation(layer, animateFrom, animateTo, 720);
  }

  if (photos.length <= 1) {
    const imageGroup = document.createElementNS(SVG_NS, "g");
    imageGroup.setAttribute("transform", `rotate(${angle} ${width / 2} ${height / 2})`);

    const image = document.createElementNS(SVG_NS, "image");
    image.setAttribute("x", String(-28));
    image.setAttribute("y", String(-24));
    image.setAttribute("width", String(width + 56));
    image.setAttribute("height", String(height + 48));
    image.setAttribute("preserveAspectRatio", "xMidYMid slice");
    image.setAttribute("href", photos[0].thumbnail);
    image.setAttributeNS(XLINK_NS, "href", photos[0].thumbnail);
    imageGroup.appendChild(image);

    const tint = document.createElementNS(SVG_NS, "rect");
    tint.setAttribute("width", String(width));
    tint.setAttribute("height", String(height));
    tint.setAttribute(
      "fill",
      themeMode === "night" ? "rgba(7, 6, 5, 0.18)" : "rgba(255, 248, 235, 0.14)",
    );
    imageGroup.appendChild(tint);
    layer.appendChild(imageGroup);
    pattern.appendChild(layer);
    return;
  }

  const backdropPhoto = photos[Math.floor(photos.length / 2)] ?? photos[0];
  if (backdropPhoto) {
    const backdropGroup = document.createElementNS(SVG_NS, "g");
    backdropGroup.setAttribute("transform", `rotate(${angle * 0.08} ${width / 2} ${height / 2})`);

    const backdropImage = document.createElementNS(SVG_NS, "image");
    backdropImage.setAttribute("x", String(-20));
    backdropImage.setAttribute("y", String(-18));
    backdropImage.setAttribute("width", String(width + 40));
    backdropImage.setAttribute("height", String(height + 36));
    backdropImage.setAttribute("preserveAspectRatio", "xMidYMid slice");
    backdropImage.setAttribute("href", backdropPhoto.thumbnail);
    backdropImage.setAttributeNS(XLINK_NS, "href", backdropPhoto.thumbnail);
    backdropGroup.appendChild(backdropImage);

    const backdropTint = document.createElementNS(SVG_NS, "rect");
    backdropTint.setAttribute("width", String(width));
    backdropTint.setAttribute("height", String(height));
    backdropTint.setAttribute(
      "fill",
      themeMode === "night" ? "rgba(8, 6, 5, 0.16)" : "rgba(255, 249, 240, 0.1)",
    );
    backdropGroup.appendChild(backdropTint);
    layer.appendChild(backdropGroup);
  }

  const frames = photos.length >= 8
    ? buildDenseCountryPhotoFrames(width, height, photos.length)
    : buildCountryPhotoFrames(width, height, photos.length);
  photos.slice(0, frames.length).forEach((photo, index) => {
    const frame = frames[index];
    const cardGroup = document.createElementNS(SVG_NS, "g");
    const centerX = frame.x + frame.width / 2;
    const centerY = frame.y + frame.height / 2;
    const rotation = frame.rotate + (angle * 0.18);
    cardGroup.setAttribute("transform", `rotate(${rotation} ${centerX} ${centerY})`);

    const backing = document.createElementNS(SVG_NS, "rect");
    backing.setAttribute("x", String(frame.x));
    backing.setAttribute("y", String(frame.y));
    backing.setAttribute("width", String(frame.width));
    backing.setAttribute("height", String(frame.height));
    backing.setAttribute("rx", "8");
    backing.setAttribute(
      "fill",
      themeMode === "night" ? "rgba(248, 240, 229, 0.95)" : "rgba(255, 252, 246, 0.96)",
    );
    backing.setAttribute(
      "stroke",
      themeMode === "night" ? "rgba(16, 12, 10, 0.22)" : "rgba(102, 77, 48, 0.12)",
    );
    backing.setAttribute("stroke-width", "0.55");
    cardGroup.appendChild(backing);

    const inset = 2;
    const image = document.createElementNS(SVG_NS, "image");
    image.setAttribute("x", String(frame.x + inset));
    image.setAttribute("y", String(frame.y + inset));
    image.setAttribute("width", String(frame.width - inset * 2));
    image.setAttribute("height", String(frame.height - inset * 2));
    image.setAttribute("preserveAspectRatio", "xMidYMid slice");
    image.setAttribute("href", photo.thumbnail);
    image.setAttributeNS(XLINK_NS, "href", photo.thumbnail);
    cardGroup.appendChild(image);

    const tint = document.createElementNS(SVG_NS, "rect");
    tint.setAttribute("x", String(frame.x + inset));
    tint.setAttribute("y", String(frame.y + inset));
    tint.setAttribute("width", String(frame.width - inset * 2));
    tint.setAttribute("height", String(frame.height - inset * 2));
    tint.setAttribute("rx", "6");
    tint.setAttribute(
      "fill",
      themeMode === "night" ? "rgba(9, 7, 6, 0.1)" : "rgba(255, 249, 240, 0.08)",
    );
    cardGroup.appendChild(tint);

    const shadow = document.createElementNS(SVG_NS, "rect");
    shadow.setAttribute("x", String(frame.x + 1));
    shadow.setAttribute("y", String(frame.y + 1));
    shadow.setAttribute("width", String(frame.width));
    shadow.setAttribute("height", String(frame.height));
    shadow.setAttribute("rx", "8");
    shadow.setAttribute("fill", "transparent");
    shadow.setAttribute("stroke", themeMode === "night" ? "rgba(0, 0, 0, 0.18)" : "rgba(0, 0, 0, 0.08)");
    shadow.setAttribute("stroke-width", "0.3");
    cardGroup.insertBefore(shadow, backing);

    layer.appendChild(cardGroup);
  });

  const glaze = document.createElementNS(SVG_NS, "rect");
  glaze.setAttribute("width", String(width));
  glaze.setAttribute("height", String(height));
  glaze.setAttribute(
    "fill",
    themeMode === "night" ? "rgba(7, 6, 5, 0.1)" : "rgba(255, 248, 235, 0.08)",
  );
  layer.appendChild(glaze);
  pattern.appendChild(layer);
}

function ensurePatternDefinition(
  svg: SVGSVGElement,
  overlay: MapOverlay,
  patternId: string,
  photos: ReadyOverlayPhoto[],
  transition: PhotoTransitionState | null,
  angle: number,
  themeMode: "day" | "night",
  patternBox?: DOMRect | null,
) {
  let defs = svg.querySelector("defs[data-map-photo-patterns='true']") as SVGDefsElement | null;
  if (!defs) {
    defs = document.createElementNS(SVG_NS, "defs");
    defs.setAttribute("data-map-photo-patterns", "true");
    svg.insertBefore(defs, svg.firstChild);
  }

  let pattern = defs.querySelector(`#${patternId}`) as SVGPatternElement | null;
  if (!pattern) {
    pattern = document.createElementNS(SVG_NS, "pattern");
    pattern.setAttribute("id", patternId);
    defs.appendChild(pattern);
  }

  const patternWidth = patternBox
    ? Math.max(Math.round(patternBox.width), overlay.kind === "country" ? 320 : 180)
    : overlay.kind === "country" ? 260 : 180;
  const patternHeight = patternBox
    ? Math.max(Math.round(patternBox.height), overlay.kind === "country" ? 240 : 132)
    : overlay.kind === "country" ? 190 : 132;
  pattern.setAttribute("patternUnits", "userSpaceOnUse");
  pattern.setAttribute("x", String(patternBox?.x ?? 0));
  pattern.setAttribute("y", String(patternBox?.y ?? 0));
  pattern.setAttribute("width", String(patternWidth));
  pattern.setAttribute("height", String(patternHeight));

  while (pattern.firstChild) {
    pattern.removeChild(pattern.firstChild);
  }

  const background = document.createElementNS(SVG_NS, "rect");
  background.setAttribute("width", String(patternWidth));
  background.setAttribute("height", String(patternHeight));
  background.setAttribute(
    "fill",
    themeMode === "night"
      ? overlay.kind === "country" ? "#161311" : "#1b1714"
      : overlay.kind === "country" ? "#d8c5ab" : "#e6d9c8",
  );
  pattern.appendChild(background);

  if (!photos.length) {
    const hatch = document.createElementNS(SVG_NS, "path");
    hatch.setAttribute("d", `M0 ${patternHeight} L${patternWidth} 0 M-${patternWidth / 4} ${patternHeight} L${patternWidth * 0.75} 0 M${patternWidth * 0.25} ${patternHeight} L${patternWidth * 1.25} 0`);
    hatch.setAttribute("stroke", "rgba(255,255,255,0.08)");
    hatch.setAttribute("stroke-width", "10");
    pattern.appendChild(hatch);
    return;
  }

  if (transition?.from.length && photoWindowKey(transition.from) !== photoWindowKey(transition.to)) {
    appendPhotoCollageLayer(pattern, {
      angle,
      height: patternHeight,
      layerId: `${patternId}-from-${transition.token}`,
      opacity: 1,
      patternId,
      photos: transition.from,
      themeMode,
      width: patternWidth,
      animateFrom: 1,
      animateTo: 0,
    });
    appendPhotoCollageLayer(pattern, {
      angle,
      height: patternHeight,
      layerId: `${patternId}-to-${transition.token}`,
      opacity: 0,
      patternId,
      photos: transition.to,
      themeMode,
      width: patternWidth,
      animateFrom: 0,
      animateTo: 1,
    });
    return;
  }

  appendPhotoCollageLayer(pattern, {
    angle,
    height: patternHeight,
    layerId: `${patternId}-current`,
    opacity: 1,
    patternId,
    photos,
    themeMode,
    width: patternWidth,
  });
}

function ViewportReporter({ onViewportChange }: { onViewportChange: (bbox: string, zoom: number) => void }) {
  const lastReport = useRef<{ bbox: string | null; zoom: number | null }>({ bbox: null, zoom: null });

  const reportViewport = (mapInstance: ReturnType<typeof useMapEvents>) => {
    const nextBbox = boundsToBbox(mapInstance.getBounds());
    const nextZoom = mapInstance.getZoom();
    if (lastReport.current.bbox === nextBbox && lastReport.current.zoom === nextZoom) {
      return;
    }
    lastReport.current = { bbox: nextBbox, zoom: nextZoom };
    onViewportChange(nextBbox, nextZoom);
  };
  const map = useMapEvents({
    moveend: () => reportViewport(map),
    zoomend: () => reportViewport(map),
  });

  useEffect(() => {
    reportViewport(map);
  }, [map]);

  return null;
}

function AtlasMapBridge({ onMapChange }: { onMapChange: (map: LeafletMapInstance | null) => void }) {
  const map = useMap();

  useEffect(() => {
    onMapChange(map);
    return () => {
      onMapChange(null);
    };
  }, [map, onMapChange]);

  return null;
}

function PhotoFillPolygon({
  activePhoto,
  bounds,
  isHovered,
  onHover,
  onLeave,
  onSelect,
  overlay,
  photoDeck,
  positions,
  rotationAngle,
  themeMode,
}: {
  activePhoto: OverlayPhoto | null;
  bounds?: LatLngBoundsExpression | null;
  isHovered: boolean;
  onHover: (overlay: MapOverlay, photo: OverlayPhoto | null, event: LeafletMouseEvent) => void;
  onLeave: () => void;
  onSelect: (overlay: MapOverlay, photo: OverlayPhoto | null) => void;
  overlay: MapOverlay;
  photoDeck: OverlayPhoto[];
  positions: AtlasShapePositions;
  rotationAngle: number;
  themeMode: "day" | "night";
}) {
  const map = useMap();
  const layerRef = useRef<LeafletPolygonLayer | null>(null);
  const patternId = useMemo(() => `map-fill-${overlay.id}`, [overlay.id]);
  const resolvedPhotoRef = useRef<OverlayPhoto | null>(activePhoto);
  const [resolvedPhoto, setResolvedPhoto] = useState<OverlayPhoto | null>(activePhoto);
  const [patternRefreshToken, setPatternRefreshToken] = useState(0);
  const previousPhotoWindowRef = useRef<ReadyOverlayPhoto[]>([]);
  const [transitionState, setTransitionState] = useState<PhotoTransitionState | null>(null);
  const resolvedBounds = useMemo(() => {
    if (bounds) {
      return bounds;
    }
    return computeBoundsFromPositions(positions);
  }, [bounds, positions]);
  const photoCandidates = useMemo(
    () => buildOverlayPhotoCandidates(photoDeck, activePhoto),
    [activePhoto, photoDeck],
  );
  const resolvedPhotoWindow = useMemo(
    () => buildPatternPhotoWindow(overlay, resolvedPhoto, photoDeck),
    [overlay, photoDeck, resolvedPhoto],
  );
  const resolvedPhotoWindowKey = useMemo(
    () => photoWindowKey(resolvedPhotoWindow),
    [resolvedPhotoWindow],
  );
  const patternPhotoWindow = useMemo(() => {
    const loaded = resolvedPhotoWindow.filter((photo) => atlasPhotoLoadCache.get(photo.thumbnail) === "loaded");
    return loaded;
  }, [patternRefreshToken, resolvedPhotoWindow]);
  const patternPhotoWindowKey = useMemo(
    () => photoWindowKey(patternPhotoWindow),
    [patternPhotoWindow],
  );
  const effectiveTransitionState = useMemo(() => {
    if (!transitionState) {
      return null;
    }
    const transitionTargetKey = photoWindowKey(transitionState.to);
    return transitionTargetKey === patternPhotoWindowKey ? transitionState : null;
  }, [patternPhotoWindowKey, transitionState]);
  const polygonPathOptions = useMemo(() => ({
    color: themeMode === "night" ? "#faf3e8" : "#f7efe3",
    fillColor: themeMode === "night"
      ? overlay.kind === "country" ? "#161311" : "#1b1714"
      : overlay.kind === "country" ? "#d8c5ab" : "#e6d9c8",
    fillOpacity: 1,
    opacity: 1,
    weight: overlay.kind === "country" ? (isHovered ? 4.8 : 4.1) : (isHovered ? 3.9 : 3.1),
  }), [isHovered, overlay.kind, themeMode]);

  useEffect(() => {
    resolvedPhotoRef.current = resolvedPhoto;
  }, [resolvedPhoto]);

  useEffect(() => {
    const previousWindow = previousPhotoWindowRef.current;
    if (!patternPhotoWindow.length) {
      previousPhotoWindowRef.current = [];
      setTransitionState(null);
      return;
    }

    if (!previousWindow.length) {
      previousPhotoWindowRef.current = patternPhotoWindow;
      setTransitionState(null);
      return;
    }

    if (photoWindowKey(previousWindow) === patternPhotoWindowKey) {
      previousPhotoWindowRef.current = patternPhotoWindow;
      return;
    }

    const token = Date.now();
    setTransitionState({
      from: previousWindow,
      to: patternPhotoWindow,
      token,
    });
    previousPhotoWindowRef.current = patternPhotoWindow;

    const timeoutId = window.setTimeout(() => {
      setTransitionState((current) => (current?.token === token ? null : current));
    }, 760);

    return () => {
      window.clearTimeout(timeoutId);
    };
  }, [patternPhotoWindow, patternPhotoWindowKey]);

  useEffect(() => {
    let cancelled = false;

    if (!photoCandidates.length) {
      setResolvedPhoto(null);
      return () => {
        cancelled = true;
      };
    }

    const currentThumbnail = resolvedPhotoRef.current?.thumbnail ?? null;
    const preferredThumbnail = photoCandidates[0]?.thumbnail ?? null;
    if (
      currentThumbnail
      && currentThumbnail === preferredThumbnail
      && isAtlasPhotoLoaded(currentThumbnail)
    ) {
      return () => {
        cancelled = true;
      };
    }

    const loadFirstAvailablePhoto = async () => {
      for (const candidate of photoCandidates) {
        const loaded = await preloadAtlasPhoto(candidate.thumbnail, true);
        if (cancelled) {
          return;
        }
        if (loaded) {
          setResolvedPhoto((current) => (
            current?.thumbnail === candidate.thumbnail ? current : candidate
          ));
          return;
        }
      }

      if (!cancelled) {
        setResolvedPhoto((current) => current ?? null);
      }
    };

    void loadFirstAvailablePhoto();

    return () => {
      cancelled = true;
    };
  }, [photoCandidates]);

  useEffect(() => {
    let cancelled = false;

    const requestRefresh = () => {
      if (cancelled) {
        return;
      }
      setPatternRefreshToken((current) => current + 1);
    };

    if (!resolvedPhotoWindow.length) {
      return () => {
        cancelled = true;
      };
    }

    const preloadPatternPhotos = async () => {
      const preloadPromises = resolvedPhotoWindow.map(async (photo, index) => {
        const loaded = await preloadAtlasPhoto(photo.thumbnail, index === 0);
        if (loaded) {
          requestRefresh();
        }
        return loaded;
      });

      await Promise.allSettled(preloadPromises);
      requestRefresh();
    };

    const fallbackRefreshId = window.setTimeout(() => {
      requestRefresh();
    }, 1200);

    void preloadPatternPhotos();

    return () => {
      cancelled = true;
      window.clearTimeout(fallbackRefreshId);
    };
  }, [resolvedPhotoWindowKey, resolvedPhotoWindow]);

  useEffect(() => {
    let frameId: number | null = null;
    let disposed = false;

    const syncPattern = () => {
      if (disposed) {
        return;
      }
      const overlayPane = map?.getPanes?.().overlayPane;
      const svg = overlayPane?.querySelector("svg") as SVGSVGElement | null;
      const path = layerRef.current?.getElement() as SVGGraphicsElement | null;
      if (!svg || !path) {
        // Keep waiting until the polygon path is mounted; this avoids the
        // initial blank-fill state seen before first hover on slower renders.
        frameId = window.requestAnimationFrame(syncPattern);
        return;
      }

      let patternBox: DOMRect | null = null;
      try {
        const candidateBox = path.getBBox();
        if (candidateBox.width > 1 && candidateBox.height > 1) {
          patternBox = candidateBox;
        }
      } catch {
        patternBox = null;
      }

      if (!patternBox) {
        // Wait for a valid geometry box before generating pattern tiles.
        frameId = window.requestAnimationFrame(syncPattern);
        return;
      }

      ensurePatternDefinition(
        svg,
        overlay,
        patternId,
        patternPhotoWindow,
        effectiveTransitionState,
        rotationAngle,
        themeMode,
        patternBox,
      );

      path.setAttribute("fill", `url(#${patternId})`);
      path.setAttribute("fill-opacity", "1");
      path.style.setProperty("fill", `url(#${patternId})`, "important");
      path.style.setProperty("fill-opacity", "1", "important");
      path.setAttribute("stroke", isHovered ? (themeMode === "night" ? "#e8c97a" : "#8f6a36") : (themeMode === "night" ? "#faf3e8" : "#f7efe3"));
      path.setAttribute("stroke-width", overlay.kind === "country" ? (isHovered ? "4.8" : "4.1") : (isHovered ? "3.9" : "3.1"));
      path.setAttribute("stroke-linejoin", "round");
      path.setAttribute("paint-order", "stroke fill");
      path.classList.add("mapPhotoFillPath");
      path.classList.toggle("mapPhotoFillPathActive", isHovered);
    };

    frameId = window.requestAnimationFrame(syncPattern);
    map.on("zoomend", syncPattern);
    map.on("moveend", syncPattern);
    map.on("resize", syncPattern);
    map.on("viewreset", syncPattern);

    return () => {
      disposed = true;
      if (frameId !== null) {
        window.cancelAnimationFrame(frameId);
      }
      map.off("zoomend", syncPattern);
      map.off("moveend", syncPattern);
      map.off("resize", syncPattern);
      map.off("viewreset", syncPattern);
    };
  }, [effectiveTransitionState, isHovered, map, overlay, patternId, patternPhotoWindow, rotationAngle, themeMode]);

  useEffect(() => () => {
    const overlayPane = map?.getPanes?.().overlayPane;
    const svg = overlayPane?.querySelector("svg") as SVGSVGElement | null;
    const stalePattern = svg?.querySelector(`#${patternId}`);
    if (stalePattern?.parentNode) {
      stalePattern.parentNode.removeChild(stalePattern);
    }
  }, [map, patternId]);

  if (collectLatLngTuples(positions).length < 3) {
    return null;
  }

  const zoomToOverlay = (mapInstance: LeafletMapInstance) => {
    if (!resolvedBounds) {
      return;
    }
    mapInstance.flyToBounds(resolvedBounds, {
      padding: [48, 48],
      maxZoom: overlay.kind === "country" ? 7 : 12,
    });
  };

  return (
    <Polygon
      eventHandlers={{
        click: () => {
          onSelect(overlay, resolvedPhoto);
        },
        dblclick: () => {
          zoomToOverlay(map);
        },
        mousemove: (event) => {
          onHover(overlay, resolvedPhoto, event);
        },
        mouseout: () => {
          onLeave();
        },
        mouseover: (event) => {
          layerRef.current?.bringToFront();
          onHover(overlay, resolvedPhoto, event);
        },
      }}
      pathOptions={polygonPathOptions}
      positions={positions}
      ref={layerRef}
    />
  );
}

function PhotoAtlasMap({
  onPreview,
  onViewportChange,
  overlays,
  stats,
  themeMode,
}: Pick<LeafletMapProps, "onPreview" | "onViewportChange" | "overlays" | "stats" | "themeMode">) {
  const sessionSeedRef = useRef(Math.floor(Math.random() * 0x7fffffff));
  const [rotationState, setRotationState] = useState<Record<string, RotationEntry>>(() => (
    buildInitialRotationState(overlays, buildOverlayPhotoDeckMap(overlays, sessionSeedRef.current))
  ));
  const [atlasZoom, setAtlasZoom] = useState(2);
  const [countryFeatures, setCountryFeatures] = useState<AtlasCountryFeature[]>([]);
  const [tooltipState, setTooltipState] = useState<FillTooltipState | null>(null);
  const [sidebarState, setSidebarState] = useState<FillSidebarState | null>(null);
  const [atlasMap, setAtlasMap] = useState<LeafletMapInstance | null>(null);
  const overlayPhotoDecks = useMemo(
    () => buildOverlayPhotoDeckMap(overlays, sessionSeedRef.current),
    [overlays],
  );

  useEffect(() => {
    const controller = new AbortController();
    fetch(COUNTRY_SHAPE_ASSET_URL, { signal: controller.signal })
      .then((response) => {
        if (!response.ok) {
          throw new Error(`Failed to load atlas country shapes: ${response.status}`);
        }
        return response.json() as Promise<{ features?: AtlasCountryFeature[] }>;
      })
      .then((payload) => {
        setCountryFeatures(Array.isArray(payload.features) ? payload.features : []);
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setCountryFeatures([]);
        }
      });

    return () => {
      controller.abort();
    };
  }, []);

  useEffect(() => {
    setRotationState(buildInitialRotationState(overlays, overlayPhotoDecks));
  }, [overlayPhotoDecks, overlays]);

  useEffect(() => {
    setTooltipState((current) => {
      if (!current) {
        return current;
      }
      return overlays.some((overlay) => overlay.id === current.overlayId) ? current : null;
    });
    setSidebarState((current) => {
      if (!current) {
        return current;
      }
      return overlays.some((overlay) => overlay.id === current.overlay.id) ? current : null;
    });
  }, [overlays]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      setRotationState((current) => {
        const now = Date.now();
        let changed = false;
        const nextState: Record<string, RotationEntry> = { ...current };

        for (const overlay of overlays) {
          const photos = overlayPhotoDecks[overlay.id] ?? listOverlayPhotos(overlay);
          const existing = current[overlay.id] ?? createRotationEntry(photos);
          if (!current[overlay.id]) {
            nextState[overlay.id] = existing;
            changed = true;
            continue;
          }
          if (photos.length <= 1) {
            continue;
          }
          if (existing.nextAt <= now) {
            nextState[overlay.id] = createRotationEntry(photos, existing.index);
            changed = true;
          }
        }

        return changed ? nextState : current;
      });
    }, 1000);

    return () => {
      window.clearInterval(timer);
    };
  }, [overlayPhotoDecks, overlays]);

  useEffect(() => {
    if (!atlasMap) {
      return;
    }

    const invalidate = () => {
      atlasMap.invalidateSize({ pan: false, animate: false });
    };

    invalidate();
    const timeoutIds = [
      window.setTimeout(invalidate, 80),
      window.setTimeout(invalidate, 280),
      window.setTimeout(invalidate, 720),
    ];

    return () => {
      timeoutIds.forEach((timeoutId) => window.clearTimeout(timeoutId));
    };
  }, [atlasMap, atlasZoom, overlays.length]);

  const { lookup: countryShapeLookup, shapes: countryShapes } = useMemo(
    () => buildCountryShapeSet(countryFeatures),
    [countryFeatures],
  );

  const visibleOverlays = useMemo(
    () => overlays.filter((overlay) => overlay.kind === "country" || atlasZoom >= 4.8),
    [atlasZoom, overlays],
  );

  useEffect(() => {
    const thumbnails = Array.from(
      new Set(
        visibleOverlays.flatMap((overlay) => (
          (overlayPhotoDecks[overlay.id] ?? listOverlayPhotos(overlay))
            .slice(0, 6)
            .flatMap((photo) => photo.thumbnail ? [photo.thumbnail] : [])
        )),
      ),
    );

    for (const thumbnail of thumbnails) {
      window.setTimeout(() => {
        void preloadAtlasPhoto(thumbnail);
      }, 300);
    }
  }, [overlayPhotoDecks, visibleOverlays]);

  useEffect(() => {
    setTooltipState((current) => {
      if (!current) {
        return current;
      }
      return visibleOverlays.some((overlay) => overlay.id === current.overlayId) ? current : null;
    });
    setSidebarState((current) => {
      if (!current) {
        return current;
      }
      return visibleOverlays.some((overlay) => overlay.id === current.overlay.id) ? current : null;
    });
  }, [visibleOverlays]);

  const renderableOverlays = useMemo(() => (
    visibleOverlays
      .map((overlay) => {
        const matchedCountryShape = overlay.kind === "country"
          ? [overlay.label, overlay.sample_country, overlay.subtitle]
            .map((value) => normalizeCountryKey(value))
            .map((key) => countryShapeLookup.get(key))
            .find((shape): shape is AtlasCountryShape => Boolean(shape))
          : null;

        return {
          bounds: matchedCountryShape?.bounds ?? (overlay.bounds.length === 2 ? overlay.bounds as LatLngBoundsExpression : null),
          overlay,
          positions: matchedCountryShape?.positions ?? (overlay.polygon as AtlasShapePositions),
        };
      })
      .filter(({ positions }) => collectLatLngTuples(positions).length >= 3)
  ), [countryShapeLookup, visibleOverlays]);

  const handleAtlasViewportChange = useCallback((bbox: string, zoomLevel: number) => {
    setAtlasZoom(zoomLevel);
    onViewportChange(bbox, zoomLevel);
  }, [onViewportChange]);

  const overlayPhotoMap = useMemo(() => (
    Object.fromEntries(
      visibleOverlays.map((overlay) => {
        const photos = overlayPhotoDecks[overlay.id] ?? listOverlayPhotos(overlay);
        const entry = rotationState[overlay.id] ?? createRotationEntry(photos);
        const photo = photos.length ? photos[entry.index % photos.length] : null;
        return [overlay.id, photo];
      }),
    )
  ), [overlayPhotoDecks, rotationState, visibleOverlays]);

  const atlasStats = useMemo(() => {
    if (stats) {
      return stats;
    }
    return {
      countries: overlays.filter((overlay) => overlay.kind === "country").length,
      cities: overlays.filter((overlay) => overlay.kind === "city").length,
      photos: overlays.reduce((total, overlay) => total + overlay.count, 0),
    };
  }, [overlays, stats]);

  const hoveredOverlay = tooltipState ? visibleOverlays.find((overlay) => overlay.id === tooltipState.overlayId) ?? null : null;
  const atlasMapInstanceKey = useMemo(
    () => `atlas-${countryShapes.length}-${renderableOverlays.length}-${atlasStats.photos}`,
    [atlasStats.photos, countryShapes.length, renderableOverlays.length],
  );
  const sidebarGalleryPhotos = useMemo(() => {
    if (!sidebarState) {
      return [];
    }
    const overlayPhotos = overlayPhotoDecks[sidebarState.overlay.id] ?? listOverlayPhotos(sidebarState.overlay);
    if (sidebarState.overlay.kind === "country") {
      return overlayPhotos.slice(0, 24);
    }
    const matchingTrip = sidebarState.photo.trip_name
      ? overlayPhotos.filter((photo) => photo.trip_name === sidebarState.photo.trip_name)
      : overlayPhotos;
    return (matchingTrip.length ? matchingTrip : overlayPhotos).slice(0, 12);
  }, [overlayPhotoDecks, sidebarState]);

  const handleHover = useCallback((overlay: MapOverlay, photo: OverlayPhoto | null, event: LeafletMouseEvent) => {
    const nativeEvent = event.originalEvent as MouseEvent;
    setTooltipState({
      overlayId: overlay.id,
      x: nativeEvent.clientX,
      y: nativeEvent.clientY,
      country: overlay.kind === "country" ? overlay.label : overlay.subtitle ?? photo?.country ?? overlay.sample_country ?? "Unknown country",
      city: overlay.kind === "city" ? overlay.label : photo?.city ?? overlay.sample_city ?? null,
      date: photo?.date ?? overlay.sample_date ?? null,
      count: overlay.count,
    });
  }, []);

  const handleSelect = useCallback((overlay: MapOverlay, photo: OverlayPhoto | null) => {
    const selectedPhoto = photo ?? overlayPhotoDecks[overlay.id]?.[0] ?? listOverlayPhotos(overlay)[0] ?? null;
    if (!selectedPhoto) {
      return;
    }
    setSidebarState({ overlay, photo: selectedPhoto });
    setTooltipState(null);
  }, [overlayPhotoDecks]);

  const heroImage = sidebarState?.photo.thumbnail ?? null;
  const sidebarLocation = sidebarState
    ? [sidebarState.photo.city ?? sidebarState.overlay.sample_city ?? (sidebarState.overlay.kind === "city" ? sidebarState.overlay.label : null), sidebarState.photo.country ?? sidebarState.overlay.sample_country ?? (sidebarState.overlay.kind === "country" ? sidebarState.overlay.label : sidebarState.overlay.subtitle)]
      .filter(Boolean)
      .join(", ")
    : "";
  const sidebarTitle = sidebarState?.photo.trip_name ?? sidebarState?.overlay.label ?? hoveredOverlay?.label ?? "Trip memory";

  return (
    <div className={`atlasMapShell ${themeMode}Theme`}>
      <div className="atlasStatsBar">
        <div className="atlasStat">
          <strong>{COUNT_FORMATTER.format(atlasStats.countries)}</strong>
          <span>Countries</span>
        </div>
        <div className="atlasStat">
          <strong>{COUNT_FORMATTER.format(atlasStats.cities)}</strong>
          <span>Cities</span>
        </div>
        <div className="atlasStat">
          <strong>{COUNT_FORMATTER.format(atlasStats.photos)}</strong>
          <span>Photos</span>
        </div>
      </div>

      <div className={`atlasMapStage ${themeMode}Theme`}>
        <MapContainer
          center={ATLAS_DEFAULT_CENTER}
          className={`mapCanvas fillsMode atlasMapCanvas ${themeMode}Theme`}
          key={atlasMapInstanceKey}
          preferCanvas={false}
          scrollWheelZoom
          zoom={ATLAS_DEFAULT_ZOOM}
          zoomControl={false}
        >
          <AtlasMapBridge onMapChange={setAtlasMap} />
          <ViewportReporter onViewportChange={handleAtlasViewportChange} />
          {countryShapes.map((shape) => (
            <Polygon
              interactive={false}
              key={shape.id}
              pathOptions={{
                color: themeMode === "night" ? "#2f261f" : "#c7b395",
                fillColor: themeMode === "night" ? "#181412" : "#f2e6d6",
                fillOpacity: themeMode === "night" ? 0.95 : 0.9,
                opacity: themeMode === "night" ? 0.94 : 0.88,
                weight: 1.9,
              }}
              positions={shape.positions}
            />
          ))}
          {renderableOverlays.map(({ bounds, overlay, positions }) => (
            <PhotoFillPolygon
              activePhoto={overlayPhotoMap[overlay.id] ?? null}
              bounds={bounds}
              isHovered={tooltipState?.overlayId === overlay.id}
              key={overlay.id}
              onHover={handleHover}
              onLeave={() => setTooltipState((current) => (current?.overlayId === overlay.id ? null : current))}
              onSelect={handleSelect}
              overlay={overlay}
              photoDeck={overlayPhotoDecks[overlay.id] ?? listOverlayPhotos(overlay)}
              positions={positions}
              rotationAngle={rotationState[overlay.id]?.angle ?? 0}
              themeMode={themeMode}
            />
          ))}
        </MapContainer>
        <div className={`atlasNavOverlay ${themeMode}Theme`}>
          <div className="atlasZoomPad">
            <button
              aria-label="Zoom in"
              className="atlasNavButton"
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                atlasMap?.zoomIn();
              }}
              type="button"
            >
              +
            </button>
            <button
              aria-label="Zoom out"
              className="atlasNavButton"
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                atlasMap?.zoomOut();
              }}
              type="button"
            >
              −
            </button>
          </div>
          <div className="atlasPanPad">
            <button
              aria-label="Pan up"
              className="atlasNavButton atlasPanUp"
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                atlasMap?.panBy([0, -ATLAS_PAN_STEP_PX], { animate: true });
              }}
              type="button"
            >
              ↑
            </button>
            <button
              aria-label="Pan left"
              className="atlasNavButton atlasPanLeft"
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                atlasMap?.panBy([-ATLAS_PAN_STEP_PX, 0], { animate: true });
              }}
              type="button"
            >
              ←
            </button>
            <button
              aria-label="Pan right"
              className="atlasNavButton atlasPanRight"
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                atlasMap?.panBy([ATLAS_PAN_STEP_PX, 0], { animate: true });
              }}
              type="button"
            >
              →
            </button>
            <button
              aria-label="Pan down"
              className="atlasNavButton atlasPanDown"
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                atlasMap?.panBy([0, ATLAS_PAN_STEP_PX], { animate: true });
              }}
              type="button"
            >
              ↓
            </button>
          </div>
        </div>

        {tooltipState ? (
          <div
            className={`atlasTooltip ${themeMode}Theme`}
            style={{
              left: `${Math.min(window.innerWidth - 220, tooltipState.x + 16)}px`,
              top: `${Math.max(24, tooltipState.y + 16)}px`,
            }}
          >
            <strong>{tooltipState.country}</strong>
            {tooltipState.city ? <span>{tooltipState.city}</span> : null}
            <small>{formatOverlayDate(tooltipState.date)}</small>
            <em>{COUNT_FORMATTER.format(tooltipState.count)} photos in this region</em>
          </div>
        ) : null}

        {sidebarState ? (
          <>
            <button
              aria-label="Close atlas sidebar"
              className="atlasSidebarScrim"
              onClick={() => setSidebarState(null)}
              type="button"
            />
            <aside className={`atlasSidebar ${themeMode}Theme`}>
              <button
                aria-label="Close atlas sidebar"
                className="atlasSidebarClose"
                onClick={() => setSidebarState(null)}
                type="button"
              >
                ×
              </button>
              {heroImage ? (
                <button
                  className="atlasSidebarHero"
                  onClick={() => onPreview(sidebarState.photo.media_id)}
                  type="button"
                >
                  <img alt={sidebarTitle} decoding="async" fetchPriority="high" src={heroImage} />
                </button>
              ) : null}
              <h4 className="atlasSidebarTitle">{sidebarTitle}</h4>
              {sidebarLocation ? <p className="atlasSidebarLocation">{sidebarLocation}</p> : null}
              <p className="atlasSidebarDate">{formatOverlayDate(sidebarState.photo.date ?? sidebarState.overlay.sample_date)}</p>
              <p className="atlasSidebarSectionTitle">
                {sidebarState.overlay.kind === "country" ? "Cached map photos from this country" : "More from this trip"}
              </p>
              <div className="atlasSidebarGrid">
                {sidebarGalleryPhotos.map((item) => {
                  const mediaId = item.media_id;
                  const thumbnail = item.thumbnail;
                  if (!thumbnail) {
                    return null;
                  }
                  return (
                    <button
                      className="atlasSidebarGridItem"
                      key={mediaId}
                      onClick={() => onPreview(mediaId)}
                      type="button"
                    >
                      <img
                        alt={item.caption ?? item.trip_name ?? "Trip memory"}
                        decoding="async"
                        loading="lazy"
                        src={thumbnail}
                      />
                    </button>
                  );
                })}
              </div>
            </aside>
          </>
        ) : null}
      </div>

    </div>
  );
}

const LeafletMap = memo(function LeafletMap({
  overlays,
  points,
  routes,
  selectedId,
  showRoutes,
  stats,
  themeMode,
  visualMode,
  zoom,
  onPreview,
  onOpen,
  onViewportChange,
  randomizeInitialCity,
}: LeafletMapProps) {
  const clusters = useMemo(() => buildClusters(points, zoom), [points, zoom]);

  if (visualMode === "fills") {
    return (
      <GlobeMap
        onPreview={onPreview}
        onViewportChange={onViewportChange}
        overlays={overlays}
        randomizeInitialCity={randomizeInitialCity}
        stats={stats}
      />
    );
  }

  return (
    <MapContainer
      center={[32, 20]}
      className={`mapCanvas markersMode ${themeMode}Theme`}
      preferCanvas
      scrollWheelZoom
      zoom={2}
      zoomControl
    >
      <TileLayer
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
        url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
      />
      <ViewportReporter onViewportChange={onViewportChange} />

      {showRoutes
        ? routes.map((route) => (
            <Polyline
              color="#f0b44c"
              key={route.trip_name}
              opacity={0.75}
              positions={route.coordinates}
              weight={3}
            />
          ))
        : null}

      {clusters.map((cluster, index) => {
        const first = cluster.points[0];
        const isCluster = cluster.count > 1;
        const isSelected = !isCluster && selectedId === first.media_id;

        return (
          <CircleMarker
            center={[cluster.latitude, cluster.longitude]}
            eventHandlers={{
              click: (event) => {
                const map = (event.target as { _map?: { flyTo: (center: [number, number], zoomLevel: number) => void; getZoom: () => number } })._map;
                if (isCluster && map) {
                  map.flyTo([cluster.latitude, cluster.longitude], Math.min(map.getZoom() + 2, 12));
                  return;
                }
                onPreview(first.media_id);
              },
            }}
            fillColor={isCluster ? "#f0b44c" : first.media_type === "video" ? "#43b2a7" : "#fc7d5b"}
            fillOpacity={0.92}
            key={`${cluster.latitude}-${cluster.longitude}-${index}`}
            pathOptions={{ color: isSelected ? "#fff7e6" : "#13261f", weight: isSelected ? 3 : 1 }}
            radius={isCluster ? 14 + Math.min(cluster.count, 18) : 8}
          >
            <Tooltip direction="top" opacity={1} permanent={isCluster}>
              {isCluster ? `${cluster.count}` : first.media_type}
            </Tooltip>
            <Popup>
              <div className="mapPopup">
                {first.thumbnail ? (
                  <button
                    className="mapPopupPreviewButton"
                    onClick={(event) => {
                      event.stopPropagation();
                      onPreview(first.media_id);
                    }}
                    onDoubleClick={(event) => {
                      event.stopPropagation();
                      onOpen(first.media_id);
                    }}
                    type="button"
                  >
                    <img
                      alt={first.caption ?? "Preview"}
                      className="mapThumb"
                      decoding="async"
                      loading="lazy"
                      src={first.thumbnail}
                    />
                  </button>
                ) : null}
                <p>{first.caption}</p>
                <p>{first.location}</p>
                {isCluster ? <p>{cluster.count} media items in this area</p> : null}
                {!isCluster ? <p className="mapPopupHint">Double-click the photo to open details.</p> : null}
              </div>
            </Popup>
          </CircleMarker>
        );
      })}
    </MapContainer>
  );
});

LeafletMap.displayName = "LeafletMap";

export default LeafletMap;
