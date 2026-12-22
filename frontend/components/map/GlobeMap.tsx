"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { detailLevel, prepareGrid, prepareRing, projection, projectVector, renderPixelRatio, ringVisible, traceRing, unitVector, type DetailLevel, type PreparedRing } from "../../lib/globeGeometry";
import { MapGestures } from "../../lib/mapGestures";
import type { MapOverlay } from "../../lib/types";

type GlobeMapProps = {
  overlays: MapOverlay[];
  randomizeInitialCity?: boolean;
  stats?: {
    countries: number;
    cities: number;
    photos: number;
  } | null;
  onPreview: (mediaId: string) => void;
  onViewportChange: (bbox: string, zoom: number) => void;
};

type CountryFeature = {
  coordinates: unknown;
  name: string;
  type: "Polygon" | "MultiPolygon";
};

type GlobePhoto = MapOverlay["photos"][number];

type ProjectedMarker = {
  overlay: MapOverlay;
  anchorX: number;
  anchorY: number;
  x: number;
  y: number;
  radius: number;
  depth: number;
};

type HoverState = {
  overlay: MapOverlay;
  x: number;
  y: number;
};

type CameraTransition = {
  destination: {
    longitude: number;
    latitude: number;
  };
  phase: "direct" | "zoom-out" | "rotate" | "zoom-in";
};

const COUNTRY_SHAPE_ASSET_URL = "/data/atlas-country-shapes.json";
const COUNT_FORMATTER = new Intl.NumberFormat("en-GB");
const DATE_FORMATTER = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
});
const FULL_WORLD_BBOX = "-90,-180,90,180";
const DEFAULT_CITY_STAY_SECONDS = 30;
const MIN_CITY_STAY_SECONDS = 10;
const MAX_CITY_STAY_SECONDS = 60;
const CITY_STAY_STEP_SECONDS = 5;
const CITY_FOCUS_ZOOM = 3.45;
const GLOBAL_TRAVEL_ZOOM = 0.74;
const FAR_CITY_DISTANCE_DEGREES = 32;
const MAX_GLOBE_ZOOM = 12;
const LOCAL_DETAIL_ZOOM = 3.5;
const CITY_LABEL_ZOOM = 3.2;
const SAFE_FIT_PROJECTION_ZOOM = 1.28;
const CITY_PHOTO_CACHE_LIMIT = 8;
const CITY_CARD_TRANSITION_MS = 650;

function revealCityPhoto(image: HTMLImageElement): void {
  const slot = image.parentElement;
  if (!slot || slot.dataset.revealScheduled === "true") {
    return;
  }
  slot.dataset.revealScheduled = "true";
  window.requestAnimationFrame(() => {
    window.requestAnimationFrame(() => {
      if (slot.isConnected) {
        slot.classList.add("loaded");
      }
    });
  });
}

function toRadians(value: number): number {
  return value * Math.PI / 180;
}

function normalizeLongitude(value: number): number {
  return ((value + 540) % 360) - 180;
}

function cityDistance(left: MapOverlay, right: MapOverlay): number {
  const latitudeDelta = left.latitude - right.latitude;
  const longitudeDelta = normalizeLongitude(left.longitude - right.longitude)
    * Math.cos(toRadians((left.latitude + right.latitude) / 2));
  return latitudeDelta * latitudeDelta + longitudeDelta * longitudeDelta;
}

function angularDistanceDegrees(
  fromLatitude: number,
  fromLongitude: number,
  toLatitude: number,
  toLongitude: number,
): number {
  const fromPhi = toRadians(fromLatitude);
  const toPhi = toRadians(toLatitude);
  const latitudeDelta = toRadians(toLatitude - fromLatitude);
  const longitudeDelta = toRadians(normalizeLongitude(toLongitude - fromLongitude));
  const haversine = Math.sin(latitudeDelta / 2) ** 2
    + Math.cos(fromPhi) * Math.cos(toPhi) * Math.sin(longitudeDelta / 2) ** 2;
  return 2 * Math.asin(Math.min(1, Math.sqrt(haversine))) * 180 / Math.PI;
}

function buildCityTour(overlays: MapOverlay[]): MapOverlay[] {
  if (overlays.length < 2) {
    return overlays;
  }
  const remaining = [...overlays].sort((left, right) => right.count - left.count);
  const tour = [remaining.shift()!];
  while (remaining.length) {
    const current = tour[tour.length - 1];
    let closestIndex = 0;
    let closestDistance = Number.POSITIVE_INFINITY;
    for (let index = 0; index < remaining.length; index += 1) {
      const distance = cityDistance(current, remaining[index]);
      if (distance < closestDistance) {
        closestDistance = distance;
        closestIndex = index;
      }
    }
    tour.push(remaining.splice(closestIndex, 1)[0]);
  }
  return tour;
}

function flattenRings(value: unknown): [number, number][][] {
  if (!Array.isArray(value)) {
    return [];
  }
  if (
    value.length >= 2
    && typeof value[0] === "number"
    && typeof value[1] === "number"
  ) {
    return [[[value[0], value[1]]]];
  }
  const directRing = value.every((entry) => (
    Array.isArray(entry)
    && entry.length >= 2
    && typeof entry[0] === "number"
    && typeof entry[1] === "number"
  ));
  if (directRing) {
    return [value.map((entry) => [entry[0], entry[1]] as [number, number])];
  }
  return value.flatMap((entry) => flattenRings(entry));
}

function stableHash(value: string): number {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function countrySurfaceColour(name: string, depth: number): string {
  const hash = stableHash(name);
  const hue = 164 + hash % 30;
  const saturation = 18 + (hash >>> 5) % 18;
  const lightness = 10 + (hash >>> 10) % 7 + Math.max(0, depth) * 5;
  return `hsl(${hue}, ${saturation}%, ${lightness}%)`;
}

function overlayPhotos(overlay: MapOverlay): GlobePhoto[] {
  if (overlay.photos?.length) {
    return overlay.photos.filter((photo) => photo.thumbnail);
  }
  return overlay.thumbnails.filter(Boolean).map((thumbnail, index) => ({
    media_id: overlay.sample_media_id ?? `${overlay.id}-${index}`,
    thumbnail,
    caption: overlay.sample_caption,
    date: overlay.sample_date,
    trip_name: overlay.sample_trip_name,
    city: overlay.sample_city,
    country: overlay.sample_country ?? overlay.label,
  }));
}

function randomUniquePhotos(overlay: MapOverlay, limit: number): GlobePhoto[] {
  const seenThumbnails = new Set<string>();
  const photos = overlayPhotos(overlay).filter((photo) => {
    if (!photo.thumbnail || seenThumbnails.has(photo.thumbnail)) {
      return false;
    }
    seenThumbnails.add(photo.thumbnail);
    return true;
  });
  for (let index = photos.length - 1; index > 0; index -= 1) {
    const swapIndex = Math.floor(Math.random() * (index + 1));
    [photos[index], photos[swapIndex]] = [photos[swapIndex], photos[index]];
  }
  return photos.slice(0, limit);
}

function formatDate(value?: string | null): string {
  if (!value) {
    return "";
  }
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : DATE_FORMATTER.format(date);
}

function drawDensityDot(
  context: CanvasRenderingContext2D,
  marker: ProjectedMarker,
  time: number,
  isHovered: boolean,
  isActive: boolean,
) {
  const { x, y, radius, depth } = marker;
  const pulse = isActive ? 1 + Math.sin(time / 430) * 0.18 : 1;
  const drawRadius = radius * pulse * (isHovered ? 1.35 : 1);
  const glowRadius = drawRadius * (isActive ? 4.4 : isHovered ? 3.2 : 2.15);
  const glow = context.createRadialGradient(x, y, 0, x, y, glowRadius);
  glow.addColorStop(0, isActive ? "rgba(255, 240, 224, 1)" : "rgba(255, 91, 76, 0.92)");
  glow.addColorStop(0.28, isActive ? "rgba(255, 52, 40, 0.82)" : "rgba(255, 42, 36, 0.54)");
  glow.addColorStop(1, "rgba(255, 24, 20, 0)");
  context.fillStyle = glow;
  context.beginPath();
  context.arc(x, y, glowRadius, 0, Math.PI * 2);
  context.fill();

  context.globalAlpha = Math.max(0.38, Math.min(1, depth * 1.45));
  context.fillStyle = isActive || isHovered ? "#fff5ec" : "#ff3128";
  context.beginPath();
  context.arc(x, y, drawRadius, 0, Math.PI * 2);
  context.fill();
  context.globalAlpha = 1;

  if (isHovered || isActive) {
    context.strokeStyle = isActive ? "rgba(255, 226, 211, 0.68)" : "rgba(255, 125, 112, 0.45)";
    context.lineWidth = 0.8;
    for (let ring = 1; ring <= 2; ring += 1) {
      context.globalAlpha = 1 - ring * 0.25;
      context.beginPath();
      context.arc(x, y, drawRadius + 8 + ring * 6 + Math.sin(time / 520) * 1.5, 0, Math.PI * 2);
      context.stroke();
    }
    context.globalAlpha = 1;
  }

  if (isActive) {
    context.strokeStyle = "rgba(255, 245, 232, 0.88)";
    context.lineWidth = 1.3;
    context.beginPath();
    context.arc(x, y, drawRadius + 5 + Math.sin(time / 430) * 1.5, 0, Math.PI * 2);
    context.stroke();
  }
}

function roundedRectPath(
  context: CanvasRenderingContext2D,
  x: number,
  y: number,
  width: number,
  height: number,
  radius: number,
) {
  const corner = Math.min(radius, width / 2, height / 2);
  context.moveTo(x + corner, y);
  context.lineTo(x + width - corner, y);
  context.quadraticCurveTo(x + width, y, x + width, y + corner);
  context.lineTo(x + width, y + height - corner);
  context.quadraticCurveTo(x + width, y + height, x + width - corner, y + height);
  context.lineTo(x + corner, y + height);
  context.quadraticCurveTo(x, y + height, x, y + height - corner);
  context.lineTo(x, y + corner);
  context.quadraticCurveTo(x, y, x + corner, y);
  context.closePath();
}

function drawCityLabel(
  context: CanvasRenderingContext2D,
  marker: ProjectedMarker,
  isActive: boolean,
  occupied: Array<{ left: number; right: number; top: number; bottom: number }>,
) {
  const label = marker.overlay.label;
  context.font = `${isActive ? 700 : 600} ${isActive ? 12 : 10}px "IBM Plex Mono", monospace`;
  const textWidth = context.measureText(label).width;
  const width = textWidth + 14;
  const height = isActive ? 24 : 20;
  const left = marker.x + marker.radius + 7;
  const top = marker.y - height / 2;
  const bounds = { left, right: left + width, top, bottom: top + height };
  if (!isActive && occupied.some((entry) => (
    bounds.left < entry.right + 4
    && bounds.right > entry.left - 4
    && bounds.top < entry.bottom + 3
    && bounds.bottom > entry.top - 3
  ))) {
    return;
  }
  occupied.push(bounds);
  context.fillStyle = isActive ? "rgba(80, 16, 14, 0.94)" : "rgba(2, 12, 14, 0.78)";
  context.strokeStyle = isActive ? "rgba(255, 214, 202, 0.9)" : "rgba(135, 225, 216, 0.48)";
  context.lineWidth = 0.8;
  context.beginPath();
  roundedRectPath(context, left, top, width, height, height / 2);
  context.fill();
  context.stroke();
  context.fillStyle = isActive ? "#fff4ec" : "rgba(221, 248, 244, 0.92)";
  context.textBaseline = "middle";
  context.fillText(label, left + 7, top + height / 2 + 0.5);
}

export default function GlobeMap({
  overlays,
  randomizeInitialCity = false,
  stats,
  onPreview,
  onViewportChange,
}: GlobeMapProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const baseCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const baseFrameKeyRef = useRef("");
  const baseDrawCountRef = useRef(0);
  const sizeRef = useRef({width: 1, height: 1});
  const interactionUntilRef = useRef(0);
  const markerSpriteRef = useRef<HTMLCanvasElement | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const projectedMarkersRef = useRef<ProjectedMarker[]>([]);
  const rotationRef = useRef({ longitude: -8, latitude: 22 });
  const cameraTransitionRef = useRef<CameraTransition | null>(null);
  const zoomRef = useRef(1);
  const zoomDisplayRef = useRef(1);
  const gestureRef = useRef(new MapGestures());
  const draggingRef = useRef<{ x: number; y: number; longitude: number; latitude: number } | null>(null);
  const hoveredIdRef = useRef<string | null>(null);
  const activeIdRef = useRef<string | null>(null);
  const [features, setFeatures] = useState<CountryFeature[]>([]);
  const [detailFeatures, setDetailFeatures] = useState<Partial<Record<DetailLevel, CountryFeature[]>>>({});
  const [hoverState, setHoverState] = useState<HoverState | null>(null);
  const [selectedOverlay, setSelectedOverlay] = useState<MapOverlay | null>(null);
  const [displayedOverlay, setDisplayedOverlay] = useState<MapOverlay | null>(null);
  const [isCityChanging, setIsCityChanging] = useState(false);
  const [isPaused, setIsPaused] = useState(false);
  const [isRandomTour, setIsRandomTour] = useState(true);
  const [cityStaySeconds, setCityStaySeconds] = useState(DEFAULT_CITY_STAY_SECONDS);
  const [tourIndex, setTourIndex] = useState(0);
  const [zoom, setZoom] = useState(1);
  const citySwapTimerRef = useRef<number | null>(null);
  const hasChosenInitialCityRef = useRef(false);
  const plannedNextIndexRef = useRef<number | null>(null);
  const wasPausedBeforeGalleryRef = useRef(false);
  const photoSelectionCacheRef = useRef<Map<string, GlobePhoto[]>>(new Map());
  const decodedCityCacheRef = useRef<Map<string, HTMLImageElement[]>>(new Map());
  const isSamsungTVRef = useRef(
    typeof navigator !== "undefined"
      && /Tizen|SMART-TV|SamsungBrowser/i.test(navigator.userAgent),
  );

  const densityOverlays = useMemo(() => {
    return buildCityTour(overlays.filter((overlay) => overlay.kind === "city"));
  }, [overlays]);

  const activeOverlay = densityOverlays.length
    ? densityOverlays[tourIndex % densityOverlays.length]
    : null;
  activeIdRef.current = activeOverlay?.id ?? null;

  const atlasStats = useMemo(() => stats ?? ({
    countries: overlays.filter((overlay) => overlay.kind === "country").length,
    cities: overlays.filter((overlay) => overlay.kind === "city").length,
    photos: overlays.reduce((total, overlay) => total + overlay.count, 0),
  }), [overlays, stats]);

  const countryRings = useMemo(() => {
    const prepare = (entries: CountryFeature[]) => entries.flatMap((feature) => (
      flattenRings(feature.coordinates).map((points) => prepareRing(feature.name, points))
    ));
    return {world: prepare(features), regional: prepare(detailFeatures.regional ?? []),
      detail: prepare(detailFeatures.detail ?? [])};
  }, [features, detailFeatures]);
  const gridRings = useMemo(() => ({5: prepareGrid(5), 10: prepareGrid(10), 20: prepareGrid(20)}), []);
  const preparedMarkers = useMemo(() => densityOverlays.map((overlay) => ({overlay,
    vector: unitVector(overlay.longitude, overlay.latitude),
    radius: Math.min(6.2, 1.7 + Math.log2(Math.max(2, overlay.count)) * .36),
  })), [densityOverlays]);
  const countryColours = useMemo(() => new Map(Object.values(countryRings).flat().map((ring) => (
    [ring.name, countrySurfaceColour(ring.name, .6)]
  ))), [countryRings]);

  const selectedPhotos = useMemo(
    () => selectedOverlay ? overlayPhotos(selectedOverlay).slice(0, 30) : [],
    [selectedOverlay],
  );

  const openCityGallery = useCallback((overlay: MapOverlay) => {
    wasPausedBeforeGalleryRef.current = isPaused;
    setIsPaused(true);
    setSelectedOverlay(overlay);
  }, [isPaused]);

  const closeCityGallery = useCallback(() => {
    setSelectedOverlay(null);
    setIsPaused(wasPausedBeforeGalleryRef.current);
  }, []);

  const cityPhotoSelection = useCallback((overlay: MapOverlay): GlobePhoto[] => {
    const cached = photoSelectionCacheRef.current.get(overlay.id);
    if (cached) {
      return cached;
    }
    const selected = randomUniquePhotos(overlay, 4);
    photoSelectionCacheRef.current.set(overlay.id, selected);
    return selected;
  }, []);

  const preloadCityPhotos = useCallback((overlay: MapOverlay | undefined) => {
    if (!overlay || typeof window === "undefined") {
      return;
    }
    const existing = decodedCityCacheRef.current.get(overlay.id);
    if (existing) {
      decodedCityCacheRef.current.delete(overlay.id);
      decodedCityCacheRef.current.set(overlay.id, existing);
      return;
    }
    const decoded = cityPhotoSelection(overlay).map((photo) => {
      const image = new Image();
      image.decoding = "async";
      image.src = photo.thumbnail!;
      if (typeof image.decode === "function") {
        image.decode().catch(() => undefined);
      }
      return image;
    });
    decodedCityCacheRef.current.set(overlay.id, decoded);
    while (decodedCityCacheRef.current.size > CITY_PHOTO_CACHE_LIMIT) {
      const oldestKey = decodedCityCacheRef.current.keys().next().value as string | undefined;
      if (!oldestKey) {
        break;
      }
      decodedCityCacheRef.current.delete(oldestKey);
    }
  }, [cityPhotoSelection]);

  const activePhotos = useMemo(
    () => displayedOverlay ? cityPhotoSelection(displayedOverlay) : [],
    [cityPhotoSelection, displayedOverlay],
  );

  const displayedTourIndex = displayedOverlay
    ? densityOverlays.findIndex((overlay) => overlay.id === displayedOverlay.id)
    : -1;

  useEffect(() => {
    onViewportChange(FULL_WORLD_BBOX, 2);
  }, [onViewportChange]);

  useEffect(() => {
    setTourIndex((current) => {
      if (!densityOverlays.length) {
        return 0;
      }
      if (randomizeInitialCity && !hasChosenInitialCityRef.current) {
        hasChosenInitialCityRef.current = true;
        return Math.floor(Math.random() * densityOverlays.length);
      }
      return current % densityOverlays.length;
    });
  }, [densityOverlays.length, randomizeInitialCity]);

  useEffect(() => {
    if (!densityOverlays.length) {
      plannedNextIndexRef.current = null;
      return;
    }
    const current = tourIndex % densityOverlays.length;
    let next = (current + 1) % densityOverlays.length;
    if (isRandomTour && densityOverlays.length > 1) {
      next = (current + 1 + Math.floor(Math.random() * (densityOverlays.length - 1)))
        % densityOverlays.length;
    }
    plannedNextIndexRef.current = next;
    preloadCityPhotos(densityOverlays[current]);
    preloadCityPhotos(densityOverlays[next]);
    preloadCityPhotos(densityOverlays[(current - 1 + densityOverlays.length) % densityOverlays.length]);
  }, [densityOverlays, isRandomTour, preloadCityPhotos, tourIndex]);

  useEffect(() => {
    if (citySwapTimerRef.current !== null) {
      window.clearTimeout(citySwapTimerRef.current);
      citySwapTimerRef.current = null;
    }
    if (!activeOverlay) {
      setDisplayedOverlay(null);
      setIsCityChanging(false);
      return undefined;
    }
    if (!displayedOverlay) {
      setDisplayedOverlay(activeOverlay);
      return undefined;
    }
    if (displayedOverlay.id === activeOverlay.id) {
      setIsCityChanging(false);
      return undefined;
    }
    setIsCityChanging(true);
    citySwapTimerRef.current = window.setTimeout(() => {
      setDisplayedOverlay(activeOverlay);
      setIsCityChanging(false);
      citySwapTimerRef.current = null;
    }, CITY_CARD_TRANSITION_MS);
    return () => {
      if (citySwapTimerRef.current !== null) {
        window.clearTimeout(citySwapTimerRef.current);
        citySwapTimerRef.current = null;
      }
    };
  }, [activeOverlay, displayedOverlay]);

  useEffect(() => {
    if (!activeOverlay || draggingRef.current) {
      return;
    }
    const destination = {
      longitude: activeOverlay.longitude,
      latitude: Math.max(-62, Math.min(62, activeOverlay.latitude)),
    };
    const travelDistance = angularDistanceDegrees(
      rotationRef.current.latitude,
      rotationRef.current.longitude,
      destination.latitude,
      destination.longitude,
    );
    cameraTransitionRef.current = {
      destination,
      phase: travelDistance > FAR_CITY_DISTANCE_DEGREES ? "zoom-out" : "direct",
    };
  }, [activeOverlay]);

  useEffect(() => {
    if (isPaused || selectedOverlay || densityOverlays.length < 2) {
      return undefined;
    }
    const timer = window.setInterval(() => {
      setTourIndex((current) => {
        const plannedNext = plannedNextIndexRef.current;
        if (plannedNext !== null && plannedNext !== current) {
          return plannedNext;
        }
        if (!isRandomTour) {
          return (current + 1) % densityOverlays.length;
        }
        const offset = 1 + Math.floor(Math.random() * (densityOverlays.length - 1));
        return (current + offset) % densityOverlays.length;
      });
    }, cityStaySeconds * 1000);
    return () => window.clearInterval(timer);
  }, [cityStaySeconds, densityOverlays.length, isPaused, isRandomTour, selectedOverlay]);

  useEffect(() => {
    const controller = new AbortController();
    fetch(COUNTRY_SHAPE_ASSET_URL, { signal: controller.signal })
      .then((response) => response.ok ? response.json() : Promise.reject(new Error("Country shapes unavailable")))
      .then((payload: { features?: CountryFeature[] }) => {
        setFeatures(Array.isArray(payload.features) ? payload.features : []);
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setFeatures([]);
        }
      });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const resize = () => { sizeRef.current = {width: stage.clientWidth, height: stage.clientHeight}; };
    resize();
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(resize) : null;
    observer?.observe(stage);
    window.addEventListener("resize", resize);
    return () => {observer?.disconnect(); window.removeEventListener("resize", resize);};
  }, []);

  const requestedDetail = zoom >= 4 ? "detail" : zoom >= 1.8 ? "regional" : null;
  useEffect(() => {
    if (!requestedDetail || detailFeatures[requestedDetail]) return;
    const controller = new AbortController();
    fetch(`/data/atlas-country-shapes-${requestedDetail}.json`, {signal: controller.signal})
      .then((response) => response.ok ? response.json() : Promise.reject(new Error("Map detail unavailable")))
      .then((payload: {features?: CountryFeature[]}) => {
        if (Array.isArray(payload.features)) setDetailFeatures((current) => ({...current, [requestedDetail]: payload.features}));
      })
      .catch(() => undefined); // The offline world layer remains usable on failure.
    return () => controller.abort();
  }, [requestedDetail, detailFeatures]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      cameraTransitionRef.current = null;
      zoomRef.current = Math.max(.72, Math.min(MAX_GLOBE_ZOOM, zoomRef.current * Math.exp(-event.deltaY * .0015)));
      interactionUntilRef.current = performance.now() + 180;
      setIsPaused(true);
    };
    canvas.addEventListener("wheel", wheel, {passive: false});
    return () => canvas.removeEventListener("wheel", wheel);
  }, []);

  const renderGlobe = useCallback((time: number) => {
    const canvas = canvasRef.current, baseCanvas = baseCanvasRef.current;
    if (!canvas || !baseCanvas) return;
    const {width, height} = sizeRef.current;
    if (width <= 1 || height <= 1) return;
    const isSamsungTV = isSamsungTVRef.current;
    const moving = gestureRef.current.active || cameraTransitionRef.current !== null || time < interactionUntilRef.current;
    const dpr = renderPixelRatio(window.devicePixelRatio, width, height, moving, isSamsungTV);
    for (const layer of [canvas, baseCanvas]) {
      if (layer.width !== Math.round(width * dpr) || layer.height !== Math.round(height * dpr)) {
        layer.width = Math.round(width * dpr); layer.height = Math.round(height * dpr);
        baseFrameKeyRef.current = "";
      }
    }
    const overlayContext = canvas.getContext("2d"), context = baseCanvas.getContext("2d");
    if (!context || !overlayContext) return;
    const centerX = width >= 900 ? width * .72 : width * .5, centerY = height * .51;
    const currentZoom = zoomRef.current;
    const baseRadius = Math.max(120, Math.min(width * .39, height * .46));
    const radius = baseRadius * Math.max(SAFE_FIT_PROJECTION_ZOOM, currentZoom);
    const useViewportClip = currentZoom >= LOCAL_DETAIL_ZOOM;
    const showLocalDetail = currentZoom >= CITY_LABEL_ZOOM;
    const {longitude, latitude} = rotationRef.current;
    const view = projection(longitude, latitude, centerX, centerY, radius);
    const level = detailLevel(currentZoom, moving);
    const rings: PreparedRing[] = countryRings[level].length ? countryRings[level]
      : level === "detail" && countryRings.regional.length ? countryRings.regional : countryRings.world;
    const key = `${width}/${height}/${dpr}/${longitude}/${latitude}/${currentZoom}/${level}/${activeIdRef.current}`;
    if (key !== baseFrameKeyRef.current) {
      const started = performance.now();
      context.setTransform(dpr, 0, 0, dpr, 0, 0);
      context.clearRect(0, 0, width, height);
      // Older Samsung TV browsers fail to paint very large radial gradients and
      // circular clips. At city zoom the globe edge is off-screen anyway, so a
      // viewport-sized surface preserves the same view without oversized paths.
      const atmosphereRadius = useViewportClip
        ? Math.max(width, height) * 0.82
        : radius * 1.08;
      const atmosphere = context.createRadialGradient(
        centerX - Math.min(radius, width) * 0.28,
        centerY - Math.min(radius, height) * 0.32,
        Math.min(baseRadius * 0.2, atmosphereRadius * 0.08),
        centerX,
        centerY,
        atmosphereRadius,
      );
      atmosphere.addColorStop(0, "#17343a");
      atmosphere.addColorStop(0.38, "#0a2025");
      atmosphere.addColorStop(0.76, "#041216");
      atmosphere.addColorStop(0.94, "#010809");
      atmosphere.addColorStop(1, "#000");
      context.fillStyle = atmosphere;
      context.shadowColor = "rgba(103, 236, 224, 0.34)";
      context.shadowBlur = useViewportClip ? 0 : 28;
      if (useViewportClip) {
        context.fillRect(0, 0, width, height);
      } else {
        context.beginPath();
        context.arc(centerX, centerY, radius, 0, Math.PI * 2);
        context.fill();
      }
      context.shadowBlur = 0;

      context.save();
      if (!useViewportClip) {
        context.beginPath();
        context.arc(centerX, centerY, radius - 1, 0, Math.PI * 2);
        context.clip();
      }
      // Canvas pixels are already bounded by the viewport. Avoid an explicit
      // rectangular clip at city zoom: Samsung TV browsers drop stroked paths
      // inside that clip even though fills and markers continue to render.

      // Build the earth from local vector boundaries. This keeps the detailed
      // map available offline and avoids WebGL texture failures on older TVs.
      context.strokeStyle = currentZoom >= 2.5
        ? "rgba(159, 245, 234, 0.82)"
        : "rgba(139, 237, 226, 0.66)";
      context.lineWidth = showLocalDetail
        ? 0.84
        : Math.max(0.68, Math.min(1.25, radius / 560));
      let drawnVertices = 0;
      for (const countryRing of rings) {
        if (!ringVisible(countryRing, view, width, height)) continue;
        context.beginPath();
        const visible = traceRing(context, countryRing, view);
        drawnVertices += visible;
        if (visible < 3) continue;
        context.fillStyle = countryColours.get(countryRing.name) ?? "#19382f";
        context.fill();
        context.stroke();
      }

      // A directional sheen gives the locally-rendered vector land a spherical
      // relief treatment similar to a lit satellite globe without remote tiles.
      const earthLight = context.createRadialGradient(
        centerX - Math.min(radius, width) * 0.3,
        centerY - Math.min(radius, height) * 0.32,
        0,
        centerX,
        centerY,
        useViewportClip ? Math.max(width, height) * 0.8 : radius,
      );
      earthLight.addColorStop(0, "rgba(164, 218, 184, 0.15)");
      earthLight.addColorStop(0.48, "rgba(18, 68, 60, 0.04)");
      earthLight.addColorStop(1, "rgba(0, 0, 0, 0.34)");
      context.fillStyle = earthLight;
      if (useViewportClip) {
        context.fillRect(0, 0, width, height);
      } else {
        context.beginPath();
        context.arc(centerX, centerY, radius, 0, Math.PI * 2);
        context.fill();
      }

      const gridStep: 5 | 10 | 20 = moving ? 20 : showLocalDetail ? (isSamsungTV ? 10 : 5) : currentZoom >= 2 ? 10 : 20;
      context.strokeStyle = showLocalDetail ? "rgba(126, 222, 213, 0.13)" : "rgba(126, 222, 213, 0.1)";
      context.lineWidth = showLocalDetail ? .42 : .62;
      context.beginPath();
      for (const ring of gridRings[gridStep]) traceRing(context, ring, view);
      context.stroke();

      const markers: ProjectedMarker[] = [];
      for (const marker of preparedMarkers) {
        const point = projectVector(marker.vector, view);
        if (point.depth <= .02 || point.x < -30 || point.x > width + 30 || point.y < -30 || point.y > height + 30) continue;
        markers.push({...marker, ...point, anchorX: point.x, anchorY: point.y});
      }
      markers.sort((left, right) => left.depth - right.depth);
      projectedMarkersRef.current = markers;
      if (!markerSpriteRef.current) {
        const sprite = document.createElement("canvas"); sprite.width = sprite.height = 64;
        const painter = sprite.getContext("2d")!;
        const glow = painter.createRadialGradient(32, 32, 0, 32, 32, 32);
        glow.addColorStop(0, "rgba(255,91,76,.92)"); glow.addColorStop(.28, "rgba(255,42,36,.54)"); glow.addColorStop(1,"rgba(255,24,20,0)");
        painter.fillStyle = glow; painter.fillRect(0, 0, 64, 64);
        painter.fillStyle = "#ff3128"; painter.beginPath(); painter.arc(32, 32, 32 / 2.15, 0, Math.PI * 2); painter.fill();
        markerSpriteRef.current = sprite;
      }
      for (const marker of markers) {
        const r = marker.radius * 2.15;
        context.globalAlpha = Math.max(.38, Math.min(1, marker.depth * 1.45));
        context.drawImage(markerSpriteRef.current, marker.x - r, marker.y - r, r * 2, r * 2);
      }
      context.globalAlpha = 1;
      if (!moving && currentZoom >= CITY_LABEL_ZOOM) {
        const occupied: Array<{ left: number; right: number; top: number; bottom: number }> = [];
        const visibleLabels = markers
          .filter((marker) => (
            marker.depth > 0.3
            && marker.x > 20
            && marker.x < width - 120
            && marker.y > 20
            && marker.y < height - 86
          ))
          .sort((left, right) => {
            const leftActive = left.overlay.id === activeIdRef.current ? 1 : 0;
            const rightActive = right.overlay.id === activeIdRef.current ? 1 : 0;
            return rightActive - leftActive || right.overlay.count - left.overlay.count;
          })
          .slice(0, isSamsungTV ? 12 : 18);
        for (const marker of visibleLabels) {
          drawCityLabel(context, marker, marker.overlay.id === activeIdRef.current, occupied);
        }
      }
      context.restore();

      if (!useViewportClip) {
        context.strokeStyle = "rgba(160, 244, 235, 0.62)";
        context.lineWidth = 1.1;
        context.shadowColor = "rgba(106, 238, 225, 0.5)";
        context.shadowBlur = 12;
        context.beginPath();
        context.arc(centerX, centerY, radius, 0, Math.PI * 2);
        context.stroke();
        context.shadowBlur = 0;
      }
      baseFrameKeyRef.current = key;
      baseCanvas.dataset.detail = rings === countryRings.detail ? "detail" : rings === countryRings.regional ? "regional" : "world";
      baseCanvas.dataset.vertices = String(drawnVertices);
      baseCanvas.dataset.draws = String(++baseDrawCountRef.current);
      baseCanvas.dataset.drawMs = (performance.now() - started).toFixed(2);
    }
    // Only the two animated highlights redraw while the camera is stationary.
    overlayContext.setTransform(dpr, 0, 0, dpr, 0, 0);
    overlayContext.clearRect(0, 0, width, height);
    for (const marker of projectedMarkersRef.current) {
      const active = marker.overlay.id === activeIdRef.current, hovered = marker.overlay.id === hoveredIdRef.current;
      if (active || hovered) drawDensityDot(overlayContext, marker, time, hovered, active);
    }
  }, [countryRings, preparedMarkers, gridRings, countryColours]);

  useEffect(() => {
    let frame = 0;
    let previousTime = performance.now();
    let lastRenderTime = 0;
    let lastUiTime = 0;
    baseFrameKeyRef.current = "";
    const updateZoom = (target: number, ease: number) => {
      zoomRef.current += (target - zoomRef.current) * ease;
    };
    const animate = (time: number) => {
      const delta = Math.min(40, time - previousTime);
      previousTime = time;
      const transition = cameraTransitionRef.current;
      if (transition && !draggingRef.current) {
        const { destination } = transition;
        const longitudeDelta = normalizeLongitude(destination.longitude - rotationRef.current.longitude);
        const latitudeDelta = destination.latitude - rotationRef.current.latitude;
        if (transition.phase === "zoom-out") {
          updateZoom(GLOBAL_TRAVEL_ZOOM, Math.min(1, delta * 0.0035));
          if (Math.abs(zoomRef.current - GLOBAL_TRAVEL_ZOOM) < 0.025) {
            transition.phase = "rotate";
          }
        } else if (transition.phase === "rotate") {
          const travelEase = Math.min(1, delta * 0.0026);
          updateZoom(GLOBAL_TRAVEL_ZOOM, Math.min(1, delta * 0.005));
          rotationRef.current.longitude = normalizeLongitude(
            rotationRef.current.longitude + longitudeDelta * travelEase,
          );
          rotationRef.current.latitude += latitudeDelta * travelEase;
          if (Math.abs(longitudeDelta) < 1.2 && Math.abs(latitudeDelta) < 0.8) {
            transition.phase = "zoom-in";
          }
        } else {
          const focusEase = Math.min(1, delta * (transition.phase === "direct" ? 0.0075 : 0.009));
          rotationRef.current.longitude = normalizeLongitude(
            rotationRef.current.longitude + longitudeDelta * focusEase,
          );
          rotationRef.current.latitude += latitudeDelta * focusEase;
          updateZoom(
            CITY_FOCUS_ZOOM,
            Math.min(1, delta * (transition.phase === "direct" ? 0.0105 : 0.006)),
          );
          if (
            Math.abs(longitudeDelta) < 0.18
            && Math.abs(latitudeDelta) < 0.14
            && Math.abs(zoomRef.current - CITY_FOCUS_ZOOM) < 0.015
          ) {
            rotationRef.current = { ...destination };
            zoomRef.current = CITY_FOCUS_ZOOM;
            zoomDisplayRef.current = CITY_FOCUS_ZOOM;
            setZoom(CITY_FOCUS_ZOOM);
            cameraTransitionRef.current = null;
          }
        }
      }
      if (time - lastUiTime >= 120 && Math.abs(zoomRef.current - zoomDisplayRef.current) >= .015) {
        zoomDisplayRef.current = zoomRef.current;
        setZoom(zoomRef.current);
        lastUiTime = time;
      }
      const moving = gestureRef.current.active || cameraTransitionRef.current !== null || time < interactionUntilRef.current;
      const interval = isSamsungTVRef.current ? 30 : moving ? 0 : 32;
      if (!document.hidden && time - lastRenderTime >= interval) {
        renderGlobe(time);
        lastRenderTime = time;
      }
      frame = window.requestAnimationFrame(animate);
    };
    frame = window.requestAnimationFrame(animate);
    return () => window.cancelAnimationFrame(frame);
  }, [renderGlobe]);

  const findMarker = useCallback((x: number, y: number) => {
    return [...projectedMarkersRef.current]
      .reverse()
      .find((marker) => Math.hypot(marker.x - x, marker.y - y) <= Math.max(10, marker.radius * 1.9)) ?? null;
  }, []);

  const pointerPosition = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    return { x: event.clientX - bounds.left, y: event.clientY - bounds.top };
  };

  const moveTour = useCallback((direction: -1 | 1) => {
    if (!densityOverlays.length) {
      return;
    }
    setTourIndex((current) => {
      if (direction > 0 && isRandomTour && densityOverlays.length > 1) {
        const plannedNext = plannedNextIndexRef.current;
        if (plannedNext !== null && plannedNext !== current) {
          return plannedNext;
        }
        const offset = 1 + Math.floor(Math.random() * (densityOverlays.length - 1));
        return (current + offset) % densityOverlays.length;
      }
      return (current + direction + densityOverlays.length) % densityOverlays.length;
    });
  }, [densityOverlays.length, isRandomTour]);

  return (
    <div className="globeMapShell">
      <div className="globeHud">
        <div>
          <p className="globeEyebrow">Photo atlas</p>
        </div>
        <div className="globeStats" aria-label="Map statistics">
          <span><strong>{COUNT_FORMATTER.format(atlasStats.countries)}</strong> countries</span>
          <span><strong>{COUNT_FORMATTER.format(atlasStats.cities)}</strong> cities</span>
          <span><strong>{COUNT_FORMATTER.format(atlasStats.photos)}</strong> photos</span>
        </div>
      </div>

      <div className="globeStage" ref={stageRef}>
        <canvas aria-hidden="true" className="globeCanvas" ref={baseCanvasRef} style={{pointerEvents: "none"}} />
        <canvas
          aria-label="Interactive 3D globe showing photo concentration by city"
          className="globeCanvas"
          onPointerDown={(event) => {
            if (event.pointerType === "mouse" && event.button !== 0) return;
            const point = pointerPosition(event);
            hoveredIdRef.current = null;
            if (hoverState) setHoverState(null);
            interactionUntilRef.current = performance.now() + 180;
            event.currentTarget.setPointerCapture(event.pointerId);
            gestureRef.current.start(event.pointerId, point, { ...rotationRef.current, zoom: zoomRef.current });
            cameraTransitionRef.current = null;
            draggingRef.current = { ...point, ...rotationRef.current };
          }}
          onPointerMove={(event) => {
            const point = pointerPosition(event);
            const result = gestureRef.current.move(event.pointerId, point, MAX_GLOBE_ZOOM);
            if (result) {
              rotationRef.current = { longitude: result.longitude, latitude: result.latitude };
              zoomRef.current = result.zoom;
              interactionUntilRef.current = performance.now() + 180;
              if (gestureRef.current.moved && !isPaused) setIsPaused(true);
              cameraTransitionRef.current = null;
              hoveredIdRef.current = null;
              return;
            }
            if (event.pointerType === "touch") return;
            const marker = findMarker(point.x, point.y);
            const nextId = marker?.overlay.id ?? null;
            if (nextId !== hoveredIdRef.current) {
              hoveredIdRef.current = nextId;
              setHoverState(marker ? { overlay: marker.overlay, x: point.x, y: point.y } : null);
            }
            event.currentTarget.style.cursor = marker ? "pointer" : "grab";
          }}
          onPointerUp={(event) => {
            const point = pointerPosition(event);
            const tap = gestureRef.current.end(event.pointerId, point, { ...rotationRef.current, zoom: zoomRef.current });
            if (!gestureRef.current.active) draggingRef.current = null;
            if (tap) {
              const marker = findMarker(point.x, point.y);
              if (marker) {
                const selectedIndex = densityOverlays.findIndex((overlay) => overlay.id === marker.overlay.id);
                if (selectedIndex >= 0) setTourIndex(selectedIndex);
                openCityGallery(marker.overlay);
                setHoverState(null);
              }
            }
            if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
          }}
          onPointerCancel={(event) => {
            gestureRef.current.end(event.pointerId, pointerPosition(event), { ...rotationRef.current, zoom: zoomRef.current }, true);
            if (!gestureRef.current.active) draggingRef.current = null;
          }}
          onLostPointerCapture={(event) => {
            gestureRef.current.end(event.pointerId, pointerPosition(event), { ...rotationRef.current, zoom: zoomRef.current }, true);
            if (!gestureRef.current.active) draggingRef.current = null;
          }}
          onPointerLeave={() => {
            hoveredIdRef.current = null;
            setHoverState(null);
          }}

          ref={canvasRef}
          role="img"
        />

        {selectedOverlay || displayedOverlay ? (() => {
          const visibleOverlay = selectedOverlay ?? displayedOverlay!;
          const isGalleryOpen = selectedOverlay !== null;
          const visiblePhotos = isGalleryOpen ? selectedPhotos : activePhotos;
          const visibleTourIndex = densityOverlays.findIndex((overlay) => overlay.id === visibleOverlay.id);
          return (
          <section
            className={`globeTourCard${isGalleryOpen ? " galleryOpen" : ""}${isCityChanging && !isGalleryOpen ? " cityLeaving" : ""}`}
            aria-live="polite"
            key={`${visibleOverlay.id}-${isGalleryOpen ? "gallery" : "tour"}`}
          >
            {visiblePhotos[0]?.thumbnail ? (
              <div
                aria-hidden="true"
                className="globeTourBackdrop"
                style={{ backgroundImage: `url(${visiblePhotos[0].thumbnail})` }}
              />
            ) : null}
            <div className={`globeTourProgress${isGalleryOpen ? " galleryProgress" : ""}`}>
              {isGalleryOpen ? (
                <button
                  aria-label="Back to city map"
                  className="globeTourBackButton"
                  onClick={closeCityGallery}
                  title="Back to city map"
                  type="button"
                >
                  <svg aria-hidden="true" viewBox="0 0 24 24">
                    <path d="M15 5 8 12l7 7M8 12h11" />
                  </svg>
                </button>
              ) : null}
              <em>{Math.max(0, visibleTourIndex) + 1} / {densityOverlays.length}</em>
            </div>
            <h4>{visibleOverlay.label}</h4>
            <p>{visibleOverlay.subtitle ?? "Mapped memory"}</p>
            <div className="globeTourMeta">
              <strong>{COUNT_FORMATTER.format(visibleOverlay.count)} photos</strong>
              {!isGalleryOpen ? (
                <button
                  aria-label={`Explore photos from ${visibleOverlay.label}`}
                  className="globeTourExploreButton"
                  onClick={() => openCityGallery(visibleOverlay)}
                  title="Explore this city"
                  type="button"
                >
                  <svg aria-hidden="true" viewBox="0 0 24 24">
                    <rect height="6" rx="1" width="6" x="3" y="3" />
                    <rect height="6" rx="1" width="6" x="15" y="3" />
                    <rect height="6" rx="1" width="6" x="3" y="15" />
                    <path d="M15 18h6M18 15v6" />
                  </svg>
                </button>
              ) : null}
            </div>
            {!isGalleryOpen && activePhotos.length ? (
              <div className="globeTourPhotos" aria-hidden="true">
                {activePhotos.map((photo, index) => photo.thumbnail ? (
                  <span
                    className={`globeTourPhotoSlot globeTourPhotoSlot${index + 1}`}
                    key={`${photo.media_id}-${photo.thumbnail}`}
                    style={{ transitionDelay: `${index * 90}ms` }}
                  >
                    <img
                      alt=""
                      className={`globeTourPhoto globeTourPhoto${index + 1}`}
                      decoding="async"
                      onLoad={(event) => revealCityPhoto(event.currentTarget)}
                      ref={(image) => {
                        if (image?.complete && image.naturalWidth > 0) {
                          revealCityPhoto(image);
                        }
                      }}
                      src={photo.thumbnail}
                    />
                    {photo.date ? (
                      <time className="globePhotoDate" dateTime={photo.date}>{formatDate(photo.date)}</time>
                    ) : null}
                  </span>
                ) : null)}
              </div>
            ) : null}
            {isGalleryOpen ? (
              <div className="globeCityGallery">
                {selectedPhotos.map((photo, index) => photo.thumbnail ? (
                  <button
                    className="globeCityGalleryItem"
                    key={photo.media_id}
                    onClick={() => onPreview(photo.media_id)}
                    style={{ transitionDelay: `${Math.min(index, 12) * 55}ms` }}
                    title={[photo.trip_name, formatDate(photo.date)].filter(Boolean).join(" · ")}
                    type="button"
                  >
                    <img
                      alt={photo.caption ?? photo.trip_name ?? "Mapped memory"}
                      decoding="async"
                      loading={index < 8 ? "eager" : "lazy"}
                      onLoad={(event) => revealCityPhoto(event.currentTarget)}
                      ref={(image) => {
                        if (image?.complete && image.naturalWidth > 0) {
                          revealCityPhoto(image);
                        }
                      }}
                      src={photo.thumbnail}
                    />
                    {photo.date ? (
                      <time className="globePhotoDate" dateTime={photo.date}>{formatDate(photo.date)}</time>
                    ) : null}
                  </button>
                ) : null)}
                {!selectedPhotos.length ? (
                  <p className="globeCityGalleryEmpty">No cached previews are available for this city yet.</p>
                ) : null}
              </div>
            ) : null}
          </section>
          );
        })() : null}

        <div className="globeLegend">
          <span className="globeLegendDot small" />
          <span>fewer</span>
          <span className="globeLegendDot medium" />
          <span className="globeLegendDot large" />
          <span>more photos</span>
        </div>

        <div className="globeControls">
          <button aria-label="Previous city" onClick={() => moveTour(-1)} type="button">Previous</button>
          <button
            aria-label="Zoom out"
            onClick={() => {
              const next = Math.max(0.72, zoomRef.current - 0.14);
              cameraTransitionRef.current = null;
              zoomRef.current = next;
              zoomDisplayRef.current = next;
              setZoom(next);
            }}
            type="button"
          >−</button>
          <span>{Math.round(zoom * 100)}%</span>
          <button
            aria-label="Zoom in"
            onClick={() => {
              const next = Math.min(MAX_GLOBE_ZOOM, zoomRef.current + 0.2);
              cameraTransitionRef.current = null;
              zoomRef.current = next;
              zoomDisplayRef.current = next;
              setZoom(next);
            }}
            type="button"
          >+</button>
          <button
            aria-label="Shorter city stay"
            disabled={cityStaySeconds <= MIN_CITY_STAY_SECONDS}
            onClick={() => setCityStaySeconds((current) => (
              Math.max(MIN_CITY_STAY_SECONDS, current - CITY_STAY_STEP_SECONDS)
            ))}
            type="button"
          >−</button>
          <span aria-label="Time per city" title="Time per city">{cityStaySeconds}s</span>
          <button
            aria-label="Longer city stay"
            disabled={cityStaySeconds >= MAX_CITY_STAY_SECONDS}
            onClick={() => setCityStaySeconds((current) => (
              Math.min(MAX_CITY_STAY_SECONDS, current + CITY_STAY_STEP_SECONDS)
            ))}
            type="button"
          >+</button>
          <button
            className={isPaused ? "active" : ""}
            onClick={() => {
              const shouldResume = isPaused;
              setIsPaused(!shouldResume);
              if (shouldResume && activeOverlay) {
                draggingRef.current = null;
                cameraTransitionRef.current = {
                  destination: {
                    longitude: activeOverlay.longitude,
                    latitude: Math.max(-62, Math.min(62, activeOverlay.latitude)),
                  },
                  phase: "direct",
                };
              }
            }}
            type="button"
          >{isPaused ? "Play tour" : "Pause tour"}</button>
          <button
            aria-pressed={isRandomTour}
            className={isRandomTour ? "active" : ""}
            onClick={() => setIsRandomTour((current) => !current)}
            title={isRandomTour ? "Use geographic city order" : "Choose cities randomly"}
            type="button"
          >{isRandomTour ? "Random on" : "Random off"}</button>
          <button aria-label="Next city" onClick={() => moveTour(1)} type="button">Next</button>
        </div>

        <p className="globeHint">
          {isRandomTour ? "Random city tour" : "Geographic city tour"} · {cityStaySeconds}s per city · Drag to explore · Pinch to zoom
        </p>

        {hoverState ? (
          <div
            className="globeTooltip"
            style={{
              left: `${Math.min((stageRef.current?.clientWidth ?? 400) - 230, hoverState.x + 18)}px`,
              top: `${Math.max(18, hoverState.y - 24)}px`,
            }}
          >
            <strong>{hoverState.overlay.label}</strong>
            {hoverState.overlay.subtitle ? <span>{hoverState.overlay.subtitle}</span> : null}
            <em>{COUNT_FORMATTER.format(hoverState.overlay.count)} photos</em>
          </div>
        ) : null}

      </div>
    </div>
  );
}
