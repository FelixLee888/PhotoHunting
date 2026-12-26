import type { AnalysisStats, LibraryStats, LibraryYear, MapResponse, MediaCard, MediaDetail, MediaPersonTag, PeopleListResponse, PersonSummary, ScanStatus, SearchRequest, SearchResponse, TimelineMonth, TripSummary, TVHomeResponse, TVPlaylistResponse, WordCloudEntry, YearMediaGroup } from "./types";

const MONTHS_CACHE_TTL_MS = 60_000;
const MAP_CACHE_VERSION = "v10";
const MAP_FETCH_TIMEOUT_MS = 20_000;
const MAP_SCOPE_CACHE_TTL_MS = 300_000;

type CachedMapPayload = {
  savedAt?: number;
  data?: MapResponse;
};

type MapRequestParams = {
  bbox?: string;
  zoom?: number;
  visualMode?: "markers" | "fills";
  mediaType?: string;
  analysisStatus?: string;
  tripName?: string;
  country?: string;
  region?: string;
  city?: string;
  tag?: string;
  dateFrom?: string;
  dateTo?: string;
};

function roundMapCoordinate(value: number, decimals: number): number {
  const factor = 10 ** decimals;
  return Math.round(value * factor) / factor;
}

function normalizeMapBboxForCache(bbox?: string, zoom?: number, visualMode?: "markers" | "fills"): string | undefined {
  if (!bbox) {
    return undefined;
  }
  if (visualMode === "fills" && (zoom ?? 0) <= 6) {
    return undefined;
  }
  const parts = bbox.split(",").map((part) => Number(part));
  if (parts.length !== 4 || parts.some((part) => Number.isNaN(part))) {
    return bbox;
  }
  const decimals = zoom == null ? 2 : zoom <= 3 ? 1 : zoom <= 5 ? 2 : zoom <= 8 ? 3 : 4;
  return parts.map((part) => roundMapCoordinate(part, decimals).toFixed(decimals)).join(",");
}

function buildMapScopeCacheKey(params: MapRequestParams, normalizedBbox?: string): string {
  const query = new URLSearchParams();
  if (params.visualMode) query.set("visual_mode", params.visualMode);
  if (params.mediaType) query.set("media_type", params.mediaType);
  if (params.analysisStatus) query.set("analysis_status", params.analysisStatus);
  if (params.tripName) query.set("trip_name", params.tripName);
  if (params.country) query.set("country", params.country);
  if (params.region) query.set("region", params.region);
  if (params.city) query.set("city", params.city);
  if (params.tag) query.set("tag", params.tag);
  if (params.dateFrom) query.set("date_from", params.dateFrom);
  if (params.dateTo) query.set("date_to", params.dateTo);
  const zoomBucket = params.zoom == null
    ? "0"
    : params.visualMode === "fills"
      ? (params.zoom >= 6 ? "detail" : "world")
      : String(Math.round(params.zoom));
  query.set("zoom_bucket", zoomBucket);
  if (normalizedBbox) {
    query.set("bbox_hint", normalizedBbox);
  }
  return `photohunting:mapscope:${MAP_CACHE_VERSION}:${query.toString()}`;
}

function normalizeMapPoint(value: unknown) {
  const payload = value && typeof value === "object" ? value as Record<string, unknown> : {};
  return {
    media_id: typeof payload.media_id === "string" ? payload.media_id : "",
    latitude: typeof payload.latitude === "number" ? payload.latitude : 0,
    longitude: typeof payload.longitude === "number" ? payload.longitude : 0,
    cluster_size: typeof payload.cluster_size === "number" ? payload.cluster_size : undefined,
    thumbnail: typeof payload.thumbnail === "string" ? payload.thumbnail : null,
    caption: typeof payload.caption === "string" ? payload.caption : null,
    date: typeof payload.date === "string" ? payload.date : null,
    media_type: typeof payload.media_type === "string" ? payload.media_type : "image",
    tags: Array.isArray(payload.tags) ? payload.tags.filter((item): item is string => typeof item === "string") : [],
    location: typeof payload.location === "string" ? payload.location : null,
    trip_name: typeof payload.trip_name === "string" ? payload.trip_name : null,
  };
}

function normalizeMapRoute(value: unknown) {
  const payload = value && typeof value === "object" ? value as Record<string, unknown> : {};
  return {
    trip_name: typeof payload.trip_name === "string" ? payload.trip_name : "Trip",
    media_ids: Array.isArray(payload.media_ids) ? payload.media_ids.filter((item): item is string => typeof item === "string") : [],
    coordinates: Array.isArray(payload.coordinates)
      ? payload.coordinates
          .map((pair) => (
            Array.isArray(pair)
            && pair.length >= 2
            && typeof pair[0] === "number"
            && typeof pair[1] === "number"
              ? [pair[0], pair[1]] as [number, number]
              : null
          ))
          .filter((pair): pair is [number, number] => Boolean(pair))
      : [],
  };
}

function normalizeMapOverlay(value: unknown) {
  const payload = value && typeof value === "object" ? value as Record<string, unknown> : {};
  return {
    id: typeof payload.id === "string" ? payload.id : `overlay-${Math.random().toString(36).slice(2, 8)}`,
    kind: typeof payload.kind === "string" ? payload.kind : "country",
    label: typeof payload.label === "string" ? payload.label : "Unknown place",
    subtitle: typeof payload.subtitle === "string" ? payload.subtitle : null,
    count: typeof payload.count === "number" ? payload.count : 0,
    latitude: typeof payload.latitude === "number" ? payload.latitude : 0,
    longitude: typeof payload.longitude === "number" ? payload.longitude : 0,
    polygon: Array.isArray(payload.polygon)
      ? payload.polygon
          .map((pair) => (
            Array.isArray(pair)
            && pair.length >= 2
            && typeof pair[0] === "number"
            && typeof pair[1] === "number"
              ? [pair[0], pair[1]] as [number, number]
              : null
          ))
          .filter((pair): pair is [number, number] => Boolean(pair))
      : [],
    bounds: Array.isArray(payload.bounds)
      ? payload.bounds
          .map((pair) => (
            Array.isArray(pair)
            && pair.length >= 2
            && typeof pair[0] === "number"
            && typeof pair[1] === "number"
              ? [pair[0], pair[1]] as [number, number]
              : null
          ))
          .filter((pair): pair is [number, number] => Boolean(pair))
      : [],
    thumbnails: Array.isArray(payload.thumbnails)
      ? payload.thumbnails.filter((item): item is string => typeof item === "string")
      : [],
    sample_media_id: typeof payload.sample_media_id === "string" ? payload.sample_media_id : null,
    sample_caption: typeof payload.sample_caption === "string" ? payload.sample_caption : null,
    sample_date: typeof payload.sample_date === "string" ? payload.sample_date : null,
    sample_trip_name: typeof payload.sample_trip_name === "string" ? payload.sample_trip_name : null,
    sample_city: typeof payload.sample_city === "string" ? payload.sample_city : null,
    sample_country: typeof payload.sample_country === "string" ? payload.sample_country : null,
    photos: Array.isArray(payload.photos)
      ? payload.photos
          .map((photo) => {
            const item = photo && typeof photo === "object" ? photo as Record<string, unknown> : {};
            return {
              media_id: typeof item.media_id === "string" ? item.media_id : "",
              thumbnail: typeof item.thumbnail === "string" ? item.thumbnail : null,
              caption: typeof item.caption === "string" ? item.caption : null,
              date: typeof item.date === "string" ? item.date : null,
              trip_name: typeof item.trip_name === "string" ? item.trip_name : null,
              city: typeof item.city === "string" ? item.city : null,
              country: typeof item.country === "string" ? item.country : null,
            };
          })
          .filter((photo) => Boolean(photo.media_id || photo.thumbnail))
      : [],
  };
}

function normalizeMapResponse(value: unknown): MapResponse {
  const payload = value && typeof value === "object" ? value as Partial<MapResponse> : {};
  return {
    points: Array.isArray(payload.points) ? payload.points.map(normalizeMapPoint) : [],
    routes: Array.isArray(payload.routes) ? payload.routes.map(normalizeMapRoute) : [],
    overlays: Array.isArray(payload.overlays) ? payload.overlays.map(normalizeMapOverlay) : [],
    stats: payload.stats && typeof payload.stats === "object"
      ? {
          countries: typeof payload.stats.countries === "number" ? payload.stats.countries : 0,
          cities: typeof payload.stats.cities === "number" ? payload.stats.cities : 0,
          photos: typeof payload.stats.photos === "number" ? payload.stats.photos : 0,
        }
      : undefined,
  };
}

function readCachedMapResponse(cacheKey: string, maxAgeMs: number): MapResponse | null {
  try {
    const cached = window.sessionStorage.getItem(cacheKey);
    if (!cached) {
      return null;
    }
    const payload = JSON.parse(cached) as CachedMapPayload;
    if (!payload.savedAt || !payload.data) {
      return null;
    }
    if (Date.now() - payload.savedAt > maxAgeMs) {
      return null;
    }
    return normalizeMapResponse(payload.data);
  } catch {
    return null;
  }
}

function readStaleCachedMapResponse(cacheKey: string): MapResponse | null {
  try {
    const cached = window.sessionStorage.getItem(cacheKey);
    if (!cached) {
      return null;
    }
    const payload = JSON.parse(cached) as CachedMapPayload;
    return payload.data ? normalizeMapResponse(payload.data) : null;
  } catch {
    return null;
  }
}

function resolveApiBase(): string {
  const configuredBase = process.env.NEXT_PUBLIC_API_BASE_URL?.trim();
  if (configuredBase) {
    return configuredBase.replace(/\/$/, "");
  }
  if (typeof window !== "undefined") {
    return `${window.location.origin}/api`;
  }
  return "http://localhost:8000/api";
}

export function mediaStreamUrl(mediaId: string): string {
  return `${resolveApiBase()}/media/${mediaId}/stream`;
}

export function mediaPreviewUrl(mediaId: string, variant: "default" | "tv" = "default"): string {
  const suffix = variant === "tv" ? "/preview/tv" : "/preview";
  return `${resolveApiBase()}/media/${mediaId}${suffix}`;
}

export async function fetchTVHome(params?: {
  recentLimit?: number;
  tripLimit?: number;
  tripOffset?: number;
  randomSeed?: number;
  analysisStatus?: string;
}, signal?: AbortSignal): Promise<TVHomeResponse> {
  const query = new URLSearchParams();
  if (params?.recentLimit) query.set("recent_limit", String(params.recentLimit));
  if (params?.tripLimit) query.set("trip_limit", String(params.tripLimit));
  if (params?.tripOffset) query.set("trip_offset", String(params.tripOffset));
  if (params?.randomSeed !== undefined) query.set("random_seed", String(params.randomSeed));
  if (params?.analysisStatus) query.set("analysis_status", params.analysisStatus);
  const response = await fetch(`${resolveApiBase()}/tv/home?${query.toString()}`, {
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(`TV home request failed with ${response.status}`);
  }
  return response.json();
}

export async function fetchTVPlaylist(params: {
  kind: "recent" | "trip";
  tripName?: string;
  limit?: number;
  offset?: number;
  analysisStatus?: string;
}, signal?: AbortSignal): Promise<TVPlaylistResponse> {
  const query = new URLSearchParams();
  if (params.limit) query.set("limit", String(params.limit));
  if (params.offset) query.set("offset", String(params.offset));
  if (params.analysisStatus) query.set("analysis_status", params.analysisStatus);
  const endpoint = params.kind === "trip" && params.tripName
    ? `${resolveApiBase()}/tv/playlists/trips/${encodeURIComponent(params.tripName)}`
    : `${resolveApiBase()}/tv/playlists/recent`;
  const response = await fetch(`${endpoint}?${query.toString()}`, {
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(`TV playlist request failed with ${response.status}`);
  }
  return response.json();
}

export async function searchMedia(request: SearchRequest, signal?: AbortSignal): Promise<SearchResponse> {
  const response = await fetch(`${resolveApiBase()}/search/query`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(`Search request failed with ${response.status}`);
  }
  return response.json();
}

export function personPreviewUrl(personId: string): string {
  return `${resolveApiBase()}/people/${encodeURIComponent(personId)}/preview`;
}

export async function fetchPeople(params?: {
  sort?: "name" | "popularity";
  namedOnly?: boolean;
  minFaces?: number;
  q?: string;
  limit?: number;
  offset?: number;
}, signal?: AbortSignal): Promise<PeopleListResponse> {
  const query = new URLSearchParams();
  if (params?.sort) query.set("sort", params.sort);
  if (params?.namedOnly) query.set("named_only", "true");
  if (params?.minFaces) query.set("min_faces", String(params.minFaces));
  if (params?.q) query.set("q", params.q);
  if (params?.limit) query.set("limit", String(params.limit));
  if (params?.offset) query.set("offset", String(params.offset));
  const response = await fetch(`${resolveApiBase()}/people?${query.toString()}`, {
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(await responseError(response, "People request failed"));
  }
  return response.json();
}

async function responseError(response: Response, fallback: string): Promise<string> {
  try {
    const payload = await response.clone().json() as { detail?: unknown };
    if (typeof payload.detail === "string" && payload.detail.trim()) {
      return payload.detail;
    }
  } catch {
    // Fall back to the status code below.
  }
  return `${fallback} (${response.status})`;
}

export async function renamePerson(personId: string, name: string | null, signal?: AbortSignal): Promise<PersonSummary> {
  const response = await fetch(`${resolveApiBase()}/people/${encodeURIComponent(personId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(await responseError(response, "Unable to save name"));
  }
  return response.json();
}

export async function mergePeople(targetId: string, sourceId: string, signal?: AbortSignal): Promise<PersonSummary> {
  const response = await fetch(`${resolveApiBase()}/people/${encodeURIComponent(targetId)}/merge`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_id: sourceId }),
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(await responseError(response, "Unable to merge people"));
  }
  return response.json();
}

export async function deletePerson(personId: string, signal?: AbortSignal): Promise<void> {
  const response = await fetch(`${resolveApiBase()}/people/${encodeURIComponent(personId)}`, {
    method: "DELETE",
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(await responseError(response, "Unable to delete person"));
  }
}

export async function fetchLibraryStats(signal?: AbortSignal): Promise<LibraryStats> {
  const response = await fetch(`${resolveApiBase()}/library/stats`, {
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(`Library stats request failed with ${response.status}`);
  }
  return response.json();
}

export async function fetchRecentMedia(params: {
  limit?: number;
  offset?: number;
  mediaType?: string;
  analysisStatus?: string;
  tripName?: string;
  country?: string;
  region?: string;
  city?: string;
  tag?: string;
  dateFrom?: string;
  dateTo?: string;
  bbox?: string;
}, signal?: AbortSignal): Promise<MediaCard[]> {
  const query = new URLSearchParams();
  if (params.limit) query.set("limit", String(params.limit));
  if (params.offset) query.set("offset", String(params.offset));
  if (params.mediaType) query.set("media_type", params.mediaType);
  if (params.analysisStatus) query.set("analysis_status", params.analysisStatus);
  if (params.tripName) query.set("trip_name", params.tripName);
  if (params.country) query.set("country", params.country);
  if (params.region) query.set("region", params.region);
  if (params.city) query.set("city", params.city);
  if (params.tag) query.set("tag", params.tag);
  if (params.dateFrom) query.set("date_from", params.dateFrom);
  if (params.dateTo) query.set("date_to", params.dateTo);
  if (params.bbox) query.set("bbox", params.bbox);

  const response = await fetch(`${resolveApiBase()}/media?${query.toString()}`, {
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(`Recent media request failed with ${response.status}`);
  }
  return response.json();
}

export async function fetchYearMediaGroups(params: {
  perYear?: number;
  mediaType?: string;
  analysisStatus?: string;
  tripName?: string;
  country?: string;
  region?: string;
  city?: string;
  tag?: string;
  dateFrom?: string;
  dateTo?: string;
}, signal?: AbortSignal): Promise<YearMediaGroup[]> {
  const query = new URLSearchParams();
  if (params.perYear) query.set("per_year", String(params.perYear));
  if (params.mediaType) query.set("media_type", params.mediaType);
  if (params.analysisStatus) query.set("analysis_status", params.analysisStatus);
  if (params.tripName) query.set("trip_name", params.tripName);
  if (params.country) query.set("country", params.country);
  if (params.region) query.set("region", params.region);
  if (params.city) query.set("city", params.city);
  if (params.tag) query.set("tag", params.tag);
  if (params.dateFrom) query.set("date_from", params.dateFrom);
  if (params.dateTo) query.set("date_to", params.dateTo);

  const response = await fetch(`${resolveApiBase()}/media/year-groups?${query.toString()}`, {
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(`Year media groups request failed with ${response.status}`);
  }
  return response.json();
}

export async function fetchMediaYears(params: {
  mediaType?: string;
  analysisStatus?: string;
  tripName?: string;
  country?: string;
  region?: string;
  city?: string;
  tag?: string;
  dateFrom?: string;
  dateTo?: string;
}, signal?: AbortSignal): Promise<LibraryYear[]> {
  const query = new URLSearchParams();
  if (params.mediaType) query.set("media_type", params.mediaType);
  if (params.analysisStatus) query.set("analysis_status", params.analysisStatus);
  if (params.tripName) query.set("trip_name", params.tripName);
  if (params.country) query.set("country", params.country);
  if (params.region) query.set("region", params.region);
  if (params.city) query.set("city", params.city);
  if (params.tag) query.set("tag", params.tag);
  if (params.dateFrom) query.set("date_from", params.dateFrom);
  if (params.dateTo) query.set("date_to", params.dateTo);

  const response = await fetch(`${resolveApiBase()}/media/years?${query.toString()}`, {
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(`Media years request failed with ${response.status}`);
  }
  return response.json();
}

export async function fetchMediaMonths(params: {
  year?: number;
  mediaType?: string;
  analysisStatus?: string;
  tripName?: string;
  country?: string;
  region?: string;
  city?: string;
  tag?: string;
  dateFrom?: string;
  dateTo?: string;
}, signal?: AbortSignal): Promise<TimelineMonth[]> {
  const query = new URLSearchParams();
  if (params.year != null) query.set("year", String(params.year));
  if (params.mediaType) query.set("media_type", params.mediaType);
  if (params.analysisStatus) query.set("analysis_status", params.analysisStatus);
  if (params.tripName) query.set("trip_name", params.tripName);
  if (params.country) query.set("country", params.country);
  if (params.region) query.set("region", params.region);
  if (params.city) query.set("city", params.city);
  if (params.tag) query.set("tag", params.tag);
  if (params.dateFrom) query.set("date_from", params.dateFrom);
  if (params.dateTo) query.set("date_to", params.dateTo);

  const queryString = query.toString();
  const cacheKey = `photohunting:months:${queryString}`;
  if (typeof window !== "undefined") {
    try {
      const cached = window.sessionStorage.getItem(cacheKey);
      if (cached) {
        const payload = JSON.parse(cached) as { savedAt?: number; data?: TimelineMonth[] };
        if (
          payload.savedAt
          && Array.isArray(payload.data)
          && Date.now() - payload.savedAt < MONTHS_CACHE_TTL_MS
        ) {
          return payload.data;
        }
      }
    } catch {
      // Ignore sessionStorage read issues and fall back to the network.
    }
  }

  const response = await fetch(`${resolveApiBase()}/media/months?${queryString}`, {
    cache: "default",
    signal,
  });
  if (!response.ok) {
    throw new Error(`Media months request failed with ${response.status}`);
  }
  const months = await response.json();
  if (typeof window !== "undefined") {
    try {
      window.sessionStorage.setItem(cacheKey, JSON.stringify({
        savedAt: Date.now(),
        data: months,
      }));
    } catch {
      // Ignore sessionStorage write issues.
    }
  }
  return months;
}

export async function fetchWordCloud(params: {
  limit?: number;
  mediaType?: string;
  analysisStatus?: string;
  tripName?: string;
  country?: string;
  region?: string;
  city?: string;
  tag?: string;
  dateFrom?: string;
  dateTo?: string;
  bbox?: string;
}, signal?: AbortSignal): Promise<WordCloudEntry[]> {
  const query = new URLSearchParams();
  if (params.limit) query.set("limit", String(params.limit));
  if (params.mediaType) query.set("media_type", params.mediaType);
  if (params.analysisStatus) query.set("analysis_status", params.analysisStatus);
  if (params.tripName) query.set("trip_name", params.tripName);
  if (params.country) query.set("country", params.country);
  if (params.region) query.set("region", params.region);
  if (params.city) query.set("city", params.city);
  if (params.tag) query.set("tag", params.tag);
  if (params.dateFrom) query.set("date_from", params.dateFrom);
  if (params.dateTo) query.set("date_to", params.dateTo);
  if (params.bbox) query.set("bbox", params.bbox);

  const response = await fetch(`${resolveApiBase()}/media/word-cloud?${query.toString()}`, {
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(`Word cloud request failed with ${response.status}`);
  }
  return response.json();
}

export async function fetchTripSummaries(params: {
  limit?: number;
  offset?: number;
  mediaType?: string;
  analysisStatus?: string;
  country?: string;
  region?: string;
  city?: string;
  tag?: string;
  dateFrom?: string;
  dateTo?: string;
}, signal?: AbortSignal): Promise<TripSummary[]> {
  const query = new URLSearchParams();
  if (params.limit) query.set("limit", String(params.limit));
  if (params.offset) query.set("offset", String(params.offset));
  if (params.mediaType) query.set("media_type", params.mediaType);
  if (params.analysisStatus) query.set("analysis_status", params.analysisStatus);
  if (params.country) query.set("country", params.country);
  if (params.region) query.set("region", params.region);
  if (params.city) query.set("city", params.city);
  if (params.tag) query.set("tag", params.tag);
  if (params.dateFrom) query.set("date_from", params.dateFrom);
  if (params.dateTo) query.set("date_to", params.dateTo);

  const response = await fetch(`${resolveApiBase()}/media/trips?${query.toString()}`, {
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(`Trip summaries request failed with ${response.status}`);
  }
  return response.json();
}

export async function fetchScanStatus(signal?: AbortSignal): Promise<ScanStatus> {
  const response = await fetch(`${resolveApiBase()}/library/scan-status`, {
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(`Scan status request failed with ${response.status}`);
  }
  return response.json();
}

export async function fetchAnalysisStats(signal?: AbortSignal): Promise<AnalysisStats> {
  const response = await fetch(`${resolveApiBase()}/analysis/stats`, {
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    throw new Error(`Analysis stats request failed with ${response.status}`);
  }
  return response.json();
}

export async function fetchMapPoints(params: MapRequestParams, signal?: AbortSignal): Promise<MapResponse> {
  const query = new URLSearchParams();
  const normalizedBbox = normalizeMapBboxForCache(params.bbox, params.zoom, params.visualMode);
  if (normalizedBbox) query.set("bbox", normalizedBbox);
  if (params.zoom != null) query.set("zoom", String(params.zoom));
  if (params.visualMode) query.set("visual_mode", params.visualMode);
  if (params.mediaType) query.set("media_type", params.mediaType);
  if (params.analysisStatus) query.set("analysis_status", params.analysisStatus);
  if (params.tripName) query.set("trip_name", params.tripName);
  if (params.country) query.set("country", params.country);
  if (params.region) query.set("region", params.region);
  if (params.city) query.set("city", params.city);
  if (params.tag) query.set("tag", params.tag);
  if (params.dateFrom) query.set("date_from", params.dateFrom);
  if (params.dateTo) query.set("date_to", params.dateTo);

  const cacheKey = `photohunting:map:${MAP_CACHE_VERSION}:${query.toString()}`;
  const scopeCacheKey = buildMapScopeCacheKey(params, normalizedBbox);
  const cacheTtlMs = params.visualMode === "fills" ? 120_000 : 30_000;
  const freshCached = readCachedMapResponse(cacheKey, cacheTtlMs);
  if (freshCached) {
    return freshCached;
  }

  const requestController = new AbortController();
  let timedOut = false;
  const timeoutId = window.setTimeout(() => {
    timedOut = true;
    requestController.abort();
  }, MAP_FETCH_TIMEOUT_MS);
  const abortHandler = () => {
    requestController.abort();
  };

  if (signal) {
    if (signal.aborted) {
      window.clearTimeout(timeoutId);
      throw new DOMException("Aborted", "AbortError");
    }
    signal.addEventListener("abort", abortHandler, { once: true });
  }

  try {
    const response = await fetch(`${resolveApiBase()}/map/points?${query.toString()}`, {
      cache: "no-store",
      signal: requestController.signal,
    });
    if (!response.ok) {
      throw new Error(`Map request failed with ${response.status}`);
    }
    const result = normalizeMapResponse(await response.json());
    try {
      const payload = JSON.stringify({ savedAt: Date.now(), data: result });
      window.sessionStorage.setItem(cacheKey, payload);
      window.sessionStorage.setItem(scopeCacheKey, payload);
    } catch {}
    return result;
  } catch (error) {
    if (timedOut) {
      const staleCached = readStaleCachedMapResponse(cacheKey)
        ?? readCachedMapResponse(scopeCacheKey, MAP_SCOPE_CACHE_TTL_MS)
        ?? readStaleCachedMapResponse(scopeCacheKey);
      if (staleCached) {
        return staleCached;
      }
      throw new Error("Map request timed out");
    }
    throw error;
  } finally {
    window.clearTimeout(timeoutId);
    signal?.removeEventListener("abort", abortHandler);
  }
}

export async function fetchMedia(mediaId: string, signal?: AbortSignal): Promise<MediaDetail> {
  const response = await fetch(`${resolveApiBase()}/media/${mediaId}`, { cache: "no-store", signal });
  if (!response.ok) {
    throw new Error(`Media request failed with ${response.status}`);
  }
  return response.json();
}

export async function removeMediaPersonTag(mediaId: string, personId: string, faceId?: string): Promise<MediaPersonTag[]> {
  const target = faceId ? `faces/${encodeURIComponent(faceId)}` : `people/${encodeURIComponent(personId)}`;
  const response = await fetch(`${resolveApiBase()}/media/${encodeURIComponent(mediaId)}/${target}`, { method: "DELETE", cache: "no-store" });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(typeof error?.detail === "string" ? error.detail : "Tag could not be removed. Please try again.");
  }
  return response.json();
}

export async function fetchAllTripSummaries(signal?: AbortSignal): Promise<TripSummary[]> {
  const albums: TripSummary[] = [];
  const limit = 500;
  for (let offset = 0; ; offset += limit) {
    const page = await fetchTripSummaries({limit, offset, mediaType: "image"}, signal);
    albums.push(...page);
    if (page.length < limit) return albums;
  }
}

export async function photoOperation<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`${resolveApiBase()}/media/operations/${path}`, {method: body === undefined ? "GET" : "POST", headers: body === undefined ? undefined : {"Content-Type":"application/json"}, body: body === undefined ? undefined : JSON.stringify(body), signal, cache:"no-store"});
  if (!response.ok) { const error = await response.json().catch(() => null); throw new Error(typeof error?.detail === "string" ? error.detail : "Operation failed. Please try again."); }
  return response.json();
}
export function selectionDownloadUrl(ids: string[]): string { return `${resolveApiBase()}/media/operations/download?ids=${encodeURIComponent(ids.join(","))}`; }


export type CinematicJob = { id: string; media_id: string; state: "waiting" | "running" | "restoring" | "completed" | "failed"; message: string };
export function cinematicImageUrl(jobId: string): string {
  return `${resolveApiBase()}/effects/cinematic/${encodeURIComponent(jobId)}/image`;
}
export async function cinematicRequest<T>(jobId?: string, mediaId?: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`${resolveApiBase()}/effects/cinematic${jobId ? `/${encodeURIComponent(jobId)}` : ""}`, {
    method: mediaId ? "POST" : "GET", cache: "no-store", signal,
    headers: mediaId ? {"Content-Type":"application/json"} : undefined,
    body: mediaId ? JSON.stringify({media_id:mediaId}) : undefined,
  });
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(typeof detail.detail === "string" ? detail.detail : "AI effect unavailable. Please try again.");
  }
  return response.json();
}
