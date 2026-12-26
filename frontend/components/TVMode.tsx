"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties } from "react";

import { DiscoveryMap } from "./DiscoveryMap";
import { fetchMapPoints, fetchTVHome, fetchTVPlaylist, mediaPreviewUrl, mediaStreamUrl } from "../lib/api";
import type { MapResponse, TVHomeResponse, TVPlaylistResponse } from "../lib/types";

const HOME_RECENT_LIMIT = 50;
const HOME_TRIP_LIMIT = 12;
const HOME_TRIP_PAGE_SIZE = 12;
const MEMORY_WALL_PAGE_INTERVAL_MS = 40_000;
const MEMORY_WALL_LANE_SPEEDS = [22, 18] as const;
const PLAYLIST_LIMIT = 120;
const SLIDESHOW_INTERVAL_MS = 7000;
const TV_GEOMAP_INITIAL_ZOOM = 4;
const TV_GEOMAP_INITIAL_BBOX = "34,-12,66,35";
const TV_VIEWER_CHROME_HIDE_DELAY_MS = 3000;
const TV_BACKGROUND_MUSIC_VOLUME = 0.34;
const TV_MODE_MUSIC_VOLUME = 0.3;
const MEMORY_WALL_TRACK = `/mp3/${encodeURIComponent("KEEM.THE.CIPHER.mp3")}`;
const CITY_JOURNEY_TRACK = `/mp3/${encodeURIComponent("_Wendy_Wander_-_Officia_(getmp3.pro).mp3")}`;
const NEW_MODE_TRACKS = [
  "Hatsukoi Piano Strings.mp3",
  "kalaido - technicolor midnight.mp3",
  "Jose Gonzalez - Stay Alive.mp3",
  "Miki Matsubara - Stay With Me Night Tempo.mp3",
  "KIRINJI - killer tune kills me.mp3",
].map((filename) => `/mp3/${encodeURIComponent(filename)}`);
const MEMORY_WALL_TRACKS = [MEMORY_WALL_TRACK, ...NEW_MODE_TRACKS];
const CITY_JOURNEY_TRACKS = [CITY_JOURNEY_TRACK, ...NEW_MODE_TRACKS];
const TV_BACKGROUND_TRACKS = [
  "A Town With an Ocean View.mp3",
  "A Year Ago (Instrumental) - NEFFEX.mp3",
  "All_Ways_Moving_(getmp3.pro).mp3",
  "Alone Time - Slynk.mp3",
  "Gemini - half.cool.mp3",
  "KEEM.THE.CIPHER.mp3",
  "Mama Makzo Polaroid.mp3",
  "Ouska - Alive.mp3",
  "Pabzzz Together BChillhop Release.mp3",
  "While_My_Guitar_Gently_Weeps_The_B_(getmp3.pro).mp3",
  "_Wendy_Wander_-_Officia_(getmp3.pro).mp3",
  "海が見える街.mp3",
].map((filename) => `/mp3/${encodeURIComponent(filename)}`);

type TVScreen = "home" | "geomap";
type TripFrameOrientation = "landscape" | "portrait";
type TripFrameStyle = "black" | "frameless" | "walnut" | "white" | "wood";
type TripFrameSize = "large" | "medium" | "small";
type TripFrameAlignment = "bottom" | "center" | "top";
type WallLaunchTransition = {
  height: number;
  left: number;
  phase: "expanding" | "preparing" | "revealing";
  thumbnailUrl: string;
  top: number;
  tripName: string;
  width: number;
};
const TRIP_FRAME_STYLES: TripFrameStyle[] = ["wood", "black", "frameless", "white", "walnut"];
const TRIP_FRAME_SIZES: TripFrameSize[] = ["large", "small", "medium", "large", "medium", "small"];
const TRIP_FRAME_ALIGNMENTS: TripFrameAlignment[] = ["bottom", "top", "center", "top", "bottom", "center"];

function pickRandomTrack(previousTrack?: string | null): string | null {
  if (!TV_BACKGROUND_TRACKS.length) {
    return null;
  }
  const availableTracks = TV_BACKGROUND_TRACKS.length > 1 && previousTrack
    ? TV_BACKGROUND_TRACKS.filter((track) => track !== previousTrack)
    : TV_BACKGROUND_TRACKS;
  return availableTracks[Math.floor(Math.random() * availableTracks.length)] ?? TV_BACKGROUND_TRACKS[0] ?? null;
}

function shuffledTracks(tracks: string[], previousTrack?: string | null): string[] {
  const shuffled = [...tracks];
  for (let index = shuffled.length - 1; index > 0; index -= 1) {
    const swapIndex = Math.floor(Math.random() * (index + 1));
    [shuffled[index], shuffled[swapIndex]] = [shuffled[swapIndex], shuffled[index]];
  }
  if (previousTrack && shuffled.length > 1 && shuffled[0] === previousTrack) {
    shuffled.push(shuffled.shift()!);
  }
  return shuffled;
}

function getNextSlideIndex(current: number, total: number, direction: -1 | 1, randomPlayback: boolean): number {
  if (total <= 0) {
    return current;
  }
  if (randomPlayback && direction > 0 && total > 1) {
    let nextIndex = current;
    while (nextIndex === current) {
      nextIndex = Math.floor(Math.random() * total);
    }
    return nextIndex;
  }
  const nextIndex = current + direction;
  if (nextIndex < 0) {
    return total - 1;
  }
  if (nextIndex >= total) {
    return 0;
  }
  return nextIndex;
}

function formatDateLabel(value?: string | null): string {
  if (!value) {
    return "Recently added";
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return "Recently added";
  }
  return parsed.toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
}

function preloadWallCoverImages(home: TVHomeResponse): Promise<void> {
  if (typeof window === "undefined") {
    return Promise.resolve();
  }
  const urls = home.recent_trips
    .map((trip) => trip.cover?.thumbnail_url)
    .filter((url): url is string => Boolean(url));
  return Promise.all(urls.map((url) => new Promise<void>((resolve) => {
    const image = new Image();
    let settled = false;
    let timer: number | null = null;
    const finish = () => {
      if (settled) {
        return;
      }
      settled = true;
      if (timer !== null) {
        window.clearTimeout(timer);
      }
      resolve();
    };
    timer = window.setTimeout(finish, 3_000);
    image.onload = finish;
    image.onerror = finish;
    image.src = url;
    if (image.complete) {
      finish();
    }
  }))).then(() => undefined);
}

export function TVMode({ initialScreen = "home" }: { initialScreen?: TVScreen }) {
  const [home, setHome] = useState<TVHomeResponse | null>(null);
  const [homeLoading, setHomeLoading] = useState(true);
  const [homeError, setHomeError] = useState<string | null>(null);
  const [tripOffset, setTripOffset] = useState(0);
  const [screen, setScreenState] = useState<TVScreen>(initialScreen);
  const screenRef = useRef<TVScreen>(initialScreen);
  const setScreen = useCallback((next: TVScreen | ((current: TVScreen) => TVScreen)) => {
    const target = typeof next === "function" ? next(screenRef.current) : next;
    const path = target === "geomap" ? "/places/" : "/tv/";
    if (window.location.pathname.replace(/\/$/, "") !== path.replace(/\/$/, "")) {
      window.history.pushState({ ...window.history.state }, "", path);
    }
    screenRef.current = target;
    setScreenState(target);
  }, []);
  useEffect(() => {
    const restore = () => {
      const target = ["/map", "/places"].includes(window.location.pathname.replace(/\/$/, "")) ? "geomap" : "home";
      screenRef.current = target;
      setScreenState(target);
    };
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, []);
  const [focusIndex, setFocusIndex] = useState(0);
  const [tripFrameOrientations, setTripFrameOrientations] = useState<Record<string, TripFrameOrientation>>({});
  const [activePlaylist, setActivePlaylist] = useState<TVPlaylistResponse | null>(null);
  const [activeSlideIndex, setActiveSlideIndex] = useState(0);
  const [viewerLoading, setViewerLoading] = useState(false);
  const [viewerError, setViewerError] = useState<string | null>(null);
  const [viewerReturnScreen, setViewerReturnScreen] = useState<TVScreen>("home");
  const [autoPlay, setAutoPlay] = useState(true);
  const [randomPlayback, setRandomPlayback] = useState(false);
  const [viewerChromeVisible, setViewerChromeVisible] = useState(true);
  const [imageFallback, setImageFallback] = useState(false);
  const [geoMapData, setGeoMapData] = useState<MapResponse | null>(null);
  const [geoMapLoading, setGeoMapLoading] = useState(false);
  const [geoMapError, setGeoMapError] = useState<string | null>(null);
  const [geoMapZoom, setGeoMapZoom] = useState(TV_GEOMAP_INITIAL_ZOOM);
  const [geoMapBbox, setGeoMapBbox] = useState<string | null>(TV_GEOMAP_INITIAL_BBOX);
  const [wallTrips, setWallTrips] = useState<TVHomeResponse["recent_trips"]>([]);
  const [wallPageLoading, setWallPageLoading] = useState(false);
  const [wallLaunchTransition, setWallLaunchTransition] = useState<WallLaunchTransition | null>(null);
  const homePageCacheRef = useRef<Map<number, TVHomeResponse>>(new Map());
  const homePageRequestRef = useRef<Map<number, Promise<TVHomeResponse>>>(new Map());
  const wallRandomSeedRef = useRef(Math.floor(Math.random() * 2_147_483_647));
  const wallPageTransitioningRef = useRef(false);
  const wallTrackRefs = useRef<Array<HTMLDivElement | null>>([]);
  const wallTrackOffsetsRef = useRef([0, 120]);
  const wallTrackAnimationRef = useRef<number | null>(null);
  const wallTrackLastFrameRef = useRef<number | null>(null);
  const wallTrackPausedRef = useRef(false);
  const playlistCacheRef = useRef<Map<string, TVPlaylistResponse>>(new Map());
  const playlistRequestCacheRef = useRef<Map<string, Promise<TVPlaylistResponse>>>(new Map());
  const viewerChromeTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const backgroundAudioRef = useRef<HTMLAudioElement | null>(null);
  const modeAudioRef = useRef<HTMLAudioElement | null>(null);
  const currentBackgroundTrackRef = useRef<string | null>(null);
  const currentModeTrackRef = useRef<string | null>(null);
  const modeTrackQueueRef = useRef<Record<TVScreen, string[]>>({ home: [], geomap: [] });

  const fetchHomePage = useCallback((offset: number, signal?: AbortSignal): Promise<TVHomeResponse> => {
    const cached = homePageCacheRef.current.get(offset);
    if (cached) {
      return Promise.resolve(cached);
    }
    const existingRequest = homePageRequestRef.current.get(offset);
    if (existingRequest) {
      return existingRequest;
    }
    const request = fetchTVHome(
      {
        recentLimit: HOME_RECENT_LIMIT,
        tripLimit: HOME_TRIP_LIMIT,
        tripOffset: offset,
        randomSeed: wallRandomSeedRef.current,
        analysisStatus: "completed",
      },
      signal,
    )
      .then((response) => {
        homePageCacheRef.current.set(offset, response);
        return response;
      })
      .finally(() => {
        homePageRequestRef.current.delete(offset);
      });
    homePageRequestRef.current.set(offset, request);
    return request;
  }, []);

  const loadHome = useCallback(async (offset: number, signal?: AbortSignal) => {
    const cached = homePageCacheRef.current.get(offset);
    if (cached) {
      setHome(cached);
      setHomeLoading(false);
      return;
    }
    setHomeLoading(true);
    setHomeError(null);
    try {
      const response = await fetchHomePage(offset, signal);
      setHome(response);
    } catch (error) {
      if (!(error instanceof DOMException && error.name === "AbortError")) {
        setHomeError(error instanceof Error ? error.message : "Unable to load TV mode.");
      }
    } finally {
      setHomeLoading(false);
    }
  }, [fetchHomePage]);

  useEffect(() => {
    const controller = new AbortController();
    void loadHome(tripOffset, controller.signal);
    return () => {
      controller.abort();
    };
  }, [loadHome, tripOffset]);

  useEffect(() => {
    if (home && tripOffset === 0 && wallTrips.length === 0) {
      setWallTrips(home.recent_trips);
    }
  }, [home, tripOffset, wallTrips.length]);

  const tripItems = wallTrips.length ? wallTrips : (home?.recent_trips ?? []);
  const photoItems = home?.recent_photos ?? [];
  const hasPreviousTripsPage = tripOffset > 0;
  const hasNextTripsPage = Boolean(home?.trips_has_more);

  useEffect(() => {
    if (activePlaylist || screen !== "geomap") {
      return undefined;
    }

    const controller = new AbortController();
    setGeoMapLoading(true);
    setGeoMapError(null);

    void fetchMapPoints(
      {
        // GPS/location metadata is usable before AI caption analysis completes.
        bbox: geoMapBbox ?? undefined,
        visualMode: "fills",
        zoom: geoMapZoom,
      },
      controller.signal,
    )
      .then((response) => {
        setGeoMapData(response);
      })
      .catch((error) => {
        if (!(error instanceof DOMException && error.name === "AbortError")) {
          setGeoMapError(error instanceof Error ? error.message : "Unable to load GeoMap.");
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setGeoMapLoading(false);
        }
      });

    return () => {
      controller.abort();
    };
  }, [activePlaylist, geoMapBbox, geoMapZoom, screen]);

  useEffect(() => {
    if (!tripItems.length) {
      setFocusIndex(0);
      return;
    }
    if (focusIndex > tripItems.length - 1) {
      setFocusIndex(tripItems.length - 1);
    }
  }, [focusIndex, tripItems]);

  const focusedTrip = tripItems[focusIndex] ?? tripItems[0];
  const heroPhoto = focusedTrip?.cover ?? photoItems[0] ?? tripItems[0]?.cover ?? null;
  const rememberTripOrientation = useCallback((tripName: string, width: number, height: number) => {
    const orientation: TripFrameOrientation = height > width ? "portrait" : "landscape";
    setTripFrameOrientations((current) => (
      current[tripName] === orientation ? current : { ...current, [tripName]: orientation }
    ));
  }, []);

  const loadPlaylist = useCallback(
    async (kind: "recent" | "trip", tripName?: string) => {
      const cacheKey = kind === "trip" && tripName ? `trip:${tripName}` : "recent";
      const cached = playlistCacheRef.current.get(cacheKey);
      if (cached) {
        return cached;
      }

      const existingRequest = playlistRequestCacheRef.current.get(cacheKey);
      if (existingRequest) {
        return existingRequest;
      }

      const request = fetchTVPlaylist({
        kind,
        tripName,
        limit: PLAYLIST_LIMIT,
        analysisStatus: "completed",
      })
        .then((playlist) => {
          playlistCacheRef.current.set(cacheKey, playlist);
          return playlist;
        })
        .finally(() => {
          playlistRequestCacheRef.current.delete(cacheKey);
        });
      playlistRequestCacheRef.current.set(cacheKey, request);
      return request;
    },
    [],
  );

  const openPlaylist = useCallback(
    async (kind: "recent" | "trip", startIndex: number, tripName?: string) => {
      setViewerReturnScreen(screen);
      setViewerError(null);
      setViewerLoading(true);
      setAutoPlay(true);
      setRandomPlayback(kind === "trip");
      setViewerChromeVisible(true);

      try {
        const playlist = await loadPlaylist(kind, tripName);
        setActivePlaylist(playlist);
        setActiveSlideIndex(Math.min(startIndex, Math.max(playlist.items.length - 1, 0)));
      } catch (error) {
        setViewerError(error instanceof Error ? error.message : "Unable to open playlist.");
      } finally {
        setViewerLoading(false);
      }
    },
    [loadPlaylist, screen],
  );

  const openWallTrip = useCallback(async (
    trip: TVHomeResponse["recent_trips"][number],
    index: number,
    sourceElement?: HTMLElement | null,
  ) => {
    if (wallLaunchTransition) {
      return;
    }
    setFocusIndex(index);
    wallTrackPausedRef.current = true;
    const rect = sourceElement?.getBoundingClientRect();
    const thumbnailUrl = trip.cover?.thumbnail_url;
    if (!rect || !thumbnailUrl) {
      await openPlaylist("trip", 0, trip.trip_name);
      wallTrackPausedRef.current = false;
      return;
    }

    setWallLaunchTransition({
      height: rect.height,
      left: rect.left,
      phase: "preparing",
      thumbnailUrl,
      top: rect.top,
      tripName: trip.trip_name,
      width: rect.width,
    });
    const openingPlaylist = openPlaylist("trip", 0, trip.trip_name);
    const expandingFrame = new Promise<void>((resolve) => {
      window.requestAnimationFrame(() => {
        window.requestAnimationFrame(() => {
          setWallLaunchTransition((current) => current ? { ...current, phase: "expanding" } : null);
          window.setTimeout(resolve, 720);
        });
      });
    });

    await Promise.all([openingPlaylist, expandingFrame]);
    setWallLaunchTransition((current) => current ? { ...current, phase: "revealing" } : null);
    window.setTimeout(() => {
      setWallLaunchTransition(null);
      wallTrackPausedRef.current = false;
    }, 320);
  }, [openPlaylist, wallLaunchTransition]);

  const closeViewer = useCallback(() => {
    setActivePlaylist(null);
    setActiveSlideIndex(0);
    setViewerError(null);
    setImageFallback(false);
    setViewerChromeVisible(true);
    setScreen(viewerReturnScreen);
  }, [viewerReturnScreen]);

  const openMediaFromGeoMap = useCallback(async (mediaId: string) => {
    setGeoMapError(null);
    setViewerError(null);
    setViewerLoading(true);
    setViewerReturnScreen("geomap");
    setAutoPlay(false);
    setRandomPlayback(false);
    setViewerChromeVisible(true);

    try {
      const playlist = await loadPlaylist("recent");
      const slideIndex = Math.max(playlist.items.findIndex((item) => item.id === mediaId), 0);
      setActivePlaylist(playlist);
      setActiveSlideIndex(slideIndex);
      setImageFallback(false);
    } catch (error) {
      setGeoMapError(error instanceof Error ? error.message : "Unable to open map photo.");
    } finally {
      setViewerLoading(false);
    }
  }, [loadPlaylist]);

  const handleGeoMapViewportChange = useCallback((bbox: string, zoom: number) => {
    setGeoMapBbox((current) => (current === bbox ? current : bbox));
    setGeoMapZoom((current) => (current === zoom ? current : zoom));
  }, []);

  const advanceSlide = useCallback((direction: -1 | 1) => {
    setActiveSlideIndex((current) => {
      const total = activePlaylist?.items.length ?? 0;
      if (!total) {
        return current;
      }
      return getNextSlideIndex(current, total, direction, randomPlayback);
    });
  }, [activePlaylist, randomPlayback]);

  const transitionToTripsPage = useCallback(async (nextOffset: number, direction: -1 | 1) => {
    if (homeLoading || wallPageTransitioningRef.current || nextOffset === tripOffset) {
      return;
    }
    wallPageTransitioningRef.current = true;
    setWallPageLoading(true);
    setHomeError(null);
    try {
      const nextHome = await fetchHomePage(nextOffset);
      await preloadWallCoverImages(nextHome);
      setWallTrips((current) => {
        if (direction < 0) {
          const currentPageSize = home?.recent_trips.length ?? HOME_TRIP_PAGE_SIZE;
          return current.slice(0, Math.max(nextHome.recent_trips.length, current.length - currentPageSize));
        }
        const knownTrips = new Set(current.map((trip) => trip.trip_name));
        return [...current, ...nextHome.recent_trips.filter((trip) => !knownTrips.has(trip.trip_name))];
      });
      setHome(nextHome);
      setTripOffset(nextOffset);
      setFocusIndex(direction > 0 ? tripItems.length : Math.max(tripItems.length - HOME_TRIP_PAGE_SIZE - 1, 0));
    } catch (error) {
      setHomeError(error instanceof Error ? error.message : "Unable to load the next memory wall page.");
    } finally {
      setWallPageLoading(false);
      wallPageTransitioningRef.current = false;
    }
  }, [fetchHomePage, home?.recent_trips.length, homeLoading, tripItems.length, tripOffset]);

  const goToPreviousTripsPage = useCallback(() => {
    if (!hasPreviousTripsPage) {
      return;
    }
    void transitionToTripsPage(Math.max(tripOffset - HOME_TRIP_PAGE_SIZE, 0), -1);
  }, [hasPreviousTripsPage, transitionToTripsPage, tripOffset]);

  const goToNextTripsPage = useCallback(() => {
    if (!hasNextTripsPage) {
      return;
    }
    void transitionToTripsPage(tripOffset + HOME_TRIP_PAGE_SIZE, 1);
  }, [hasNextTripsPage, transitionToTripsPage, tripOffset]);

  useEffect(() => {
    if (!home || activePlaylist || screen !== "home") {
      return undefined;
    }
    const offsets = new Set<number>();
    offsets.add(hasNextTripsPage ? tripOffset + HOME_TRIP_PAGE_SIZE : 0);
    if (hasPreviousTripsPage) {
      offsets.add(Math.max(0, tripOffset - HOME_TRIP_PAGE_SIZE));
    }
    offsets.delete(tripOffset);
    for (const offset of offsets) {
      void fetchHomePage(offset)
        .then(preloadWallCoverImages)
        .catch(() => undefined);
    }
    return undefined;
  }, [activePlaylist, fetchHomePage, hasNextTripsPage, hasPreviousTripsPage, home, screen, tripOffset]);

  useEffect(() => {
    if (!home || homeLoading || activePlaylist || screen !== "home" || wallPageLoading) {
      return undefined;
    }
    if (!hasNextTripsPage) {
      return undefined;
    }
    const timer = window.setTimeout(() => {
      void transitionToTripsPage(tripOffset + HOME_TRIP_PAGE_SIZE, 1);
    }, MEMORY_WALL_PAGE_INTERVAL_MS);
    return () => window.clearTimeout(timer);
  }, [activePlaylist, hasNextTripsPage, home, homeLoading, screen, transitionToTripsPage, tripOffset, wallPageLoading]);

  useEffect(() => {
    if (activePlaylist || screen !== "home" || !tripItems.length) {
      return undefined;
    }
    const animateWall = (timestamp: number) => {
      const previousTimestamp = wallTrackLastFrameRef.current ?? timestamp;
      const elapsedSeconds = Math.min((timestamp - previousTimestamp) / 1000, 0.05);
      wallTrackLastFrameRef.current = timestamp;
      if (!wallTrackPausedRef.current) {
        wallTrackRefs.current.forEach((track, laneIndex) => {
          const firstSet = track?.firstElementChild as HTMLElement | null;
          if (!track || !firstSet || firstSet.offsetWidth <= 0) {
            return;
          }
          const setWidth = firstSet.offsetWidth;
          const speed = MEMORY_WALL_LANE_SPEEDS[laneIndex] ?? MEMORY_WALL_LANE_SPEEDS[0];
          wallTrackOffsetsRef.current[laneIndex] = (wallTrackOffsetsRef.current[laneIndex] + speed * elapsedSeconds) % setWidth;
          track.style.transform = `translate3d(${-wallTrackOffsetsRef.current[laneIndex]}px, 0, 0)`;
        });
      }
      wallTrackAnimationRef.current = window.requestAnimationFrame(animateWall);
    };
    wallTrackLastFrameRef.current = null;
    wallTrackAnimationRef.current = window.requestAnimationFrame(animateWall);
    return () => {
      if (wallTrackAnimationRef.current !== null) {
        window.cancelAnimationFrame(wallTrackAnimationRef.current);
        wallTrackAnimationRef.current = null;
      }
      wallTrackLastFrameRef.current = null;
    };
  }, [activePlaylist, screen, tripItems.length]);

  const clearViewerChromeTimer = useCallback(() => {
    if (viewerChromeTimerRef.current !== null) {
      clearTimeout(viewerChromeTimerRef.current);
      viewerChromeTimerRef.current = null;
    }
  }, []);

  const scheduleViewerChromeHide = useCallback(() => {
    clearViewerChromeTimer();
    viewerChromeTimerRef.current = setTimeout(() => {
      setViewerChromeVisible(false);
      viewerChromeTimerRef.current = null;
    }, TV_VIEWER_CHROME_HIDE_DELAY_MS);
  }, [clearViewerChromeTimer]);

  const revealViewerChrome = useCallback(() => {
    setViewerChromeVisible(true);
    scheduleViewerChromeHide();
  }, [scheduleViewerChromeHide]);

  const stopBackgroundMusic = useCallback(() => {
    const audio = backgroundAudioRef.current;
    if (!audio) {
      return;
    }
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
    currentBackgroundTrackRef.current = null;
  }, []);

  const playBackgroundMusic = useCallback((track?: string | null) => {
    const audio = backgroundAudioRef.current;
    const nextTrack = track ?? pickRandomTrack(currentBackgroundTrackRef.current);
    if (!audio || !nextTrack) {
      return;
    }
    currentBackgroundTrackRef.current = nextTrack;
    audio.volume = TV_BACKGROUND_MUSIC_VOLUME;
    if (!audio.src.endsWith(nextTrack)) {
      audio.src = nextTrack;
    }
    audio.currentTime = 0;
    void audio.play().catch(() => {
      // Browser autoplay policy may reject play() until the viewer is opened by user input.
    });
  }, []);

  useEffect(() => {
    if (!activePlaylist?.items.length) {
      return undefined;
    }
    setImageFallback(false);
    return undefined;
  }, [activePlaylist, activeSlideIndex]);

  useEffect(() => {
    const items = activePlaylist?.items ?? [];
    if (items.length < 2) {
      return;
    }

    const candidateIndexes = randomPlayback
      ? items
        .map((_, index) => index)
        .filter((index) => index !== activeSlideIndex)
        .sort(() => Math.random() - 0.5)
        .slice(0, 4)
      : [1, 2, -1].map((offset) => (activeSlideIndex + offset + items.length) % items.length);

    for (const index of new Set(candidateIndexes)) {
      const item = items[index];
      if (!item) {
        continue;
      }
      const image = new Image();
      image.decoding = "async";
      image.src = item.thumbnail_url ?? mediaPreviewUrl(item.id, "tv");
    }
  }, [activePlaylist, activeSlideIndex, randomPlayback]);

  useEffect(() => {
    if (!activePlaylist?.items.length || !autoPlay) {
      return undefined;
    }
    const timer = window.setInterval(() => {
      setActiveSlideIndex((current) => {
        const total = activePlaylist.items.length;
        if (!total) {
          return current;
        }
        return getNextSlideIndex(current, total, 1, randomPlayback);
      });
    }, SLIDESHOW_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [activePlaylist, autoPlay, randomPlayback]);

  useEffect(() => {
    clearViewerChromeTimer();
    if (!activePlaylist) {
      setViewerChromeVisible(true);
      return undefined;
    }
    setViewerChromeVisible(true);
    scheduleViewerChromeHide();
    return () => {
      clearViewerChromeTimer();
    };
  }, [activePlaylist, clearViewerChromeTimer, scheduleViewerChromeHide]);

  useEffect(() => {
    const audio = backgroundAudioRef.current;
    if (!audio) {
      return undefined;
    }
    audio.volume = TV_BACKGROUND_MUSIC_VOLUME;
    const handleEnded = () => {
      playBackgroundMusic();
    };
    audio.addEventListener("ended", handleEnded);
    return () => {
      audio.removeEventListener("ended", handleEnded);
    };
  }, [playBackgroundMusic]);

  useEffect(() => {
    if (!activePlaylist?.items.length) {
      stopBackgroundMusic();
      return undefined;
    }
    if (!currentBackgroundTrackRef.current) {
      playBackgroundMusic(pickRandomTrack());
    } else {
      const audio = backgroundAudioRef.current;
      if (audio?.paused) {
        void audio.play().catch(() => {
          // Ignore autoplay rejections and let the next user interaction resume playback.
        });
      }
    }
    return undefined;
  }, [activePlaylist, playBackgroundMusic, stopBackgroundMusic]);

  useEffect(() => {
    const audio = modeAudioRef.current;
    if (!audio) {
      return undefined;
    }
    if (activePlaylist) {
      audio.pause();
      return undefined;
    }

    const tracks = screen === "geomap" ? CITY_JOURNEY_TRACKS : MEMORY_WALL_TRACKS;
    audio.volume = TV_MODE_MUSIC_VOLUME;
    audio.loop = false;

    const playNextModeTrack = () => {
      let queue = modeTrackQueueRef.current[screen];
      if (!queue.length) {
        queue = shuffledTracks(tracks, currentModeTrackRef.current);
      } else if (queue.length > 1 && queue[0] === currentModeTrackRef.current) {
        queue = [...queue.slice(1), queue[0]];
      }
      const nextTrack = queue.shift();
      modeTrackQueueRef.current[screen] = queue;
      if (!nextTrack) {
        return;
      }
      currentModeTrackRef.current = nextTrack;
      audio.src = nextTrack;
      audio.currentTime = 0;
      void audio.play().catch(() => {
        // Samsung may require one remote or pointer interaction before audio starts.
      });
    };

    const resumeModeMusic = () => {
      if (audio.paused) {
        void audio.play().catch(() => {
          // Samsung may require one remote or pointer interaction before audio starts.
        });
      }
    };

    playNextModeTrack();
    audio.addEventListener("ended", playNextModeTrack);
    window.addEventListener("keydown", resumeModeMusic);
    window.addEventListener("pointerdown", resumeModeMusic);
    return () => {
      audio.removeEventListener("ended", playNextModeTrack);
      window.removeEventListener("keydown", resumeModeMusic);
      window.removeEventListener("pointerdown", resumeModeMusic);
      audio.pause();
    };
  }, [activePlaylist, screen]);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (activePlaylist) {
        if (event.key === "ArrowRight") {
          event.preventDefault();
          advanceSlide(1);
          return;
        }
        if (event.key === "ArrowLeft") {
          event.preventDefault();
          advanceSlide(-1);
          return;
        }
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          setAutoPlay((current) => !current);
          return;
        }
        if (event.key === "r" || event.key === "R") {
          event.preventDefault();
          setRandomPlayback((current) => !current);
          return;
        }
        if (event.key === "Escape" || event.key === "Backspace") {
          event.preventDefault();
          closeViewer();
        }
        return;
      }

      if (event.key === "g" || event.key === "G") {
        event.preventDefault();
        setScreen((current) => (current === "geomap" ? "home" : "geomap"));
        return;
      }

      if (screen === "geomap") {
        if (event.key === "Escape" || event.key === "Backspace") {
          event.preventDefault();
          setScreen("home");
        }
        return;
      }

      if (!tripItems.length) {
        return;
      }
      if (event.key === "ArrowRight") {
        event.preventDefault();
        if (focusIndex >= tripItems.length - 1 && hasNextTripsPage) {
          goToNextTripsPage();
          return;
        }
        setFocusIndex((current) => Math.min(current + 1, tripItems.length - 1));
        return;
      }
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        if (focusIndex <= 0 && hasPreviousTripsPage) {
          goToPreviousTripsPage();
          return;
        }
        setFocusIndex((current) => Math.max(current - 1, 0));
        return;
      }
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        const trip = tripItems[focusIndex];
        if (trip) {
          const focusedFrame = document.querySelector<HTMLElement>(`[data-wall-trip-index="${focusIndex}"]`);
          void openWallTrip(trip, focusIndex, focusedFrame);
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [activePlaylist, advanceSlide, closeViewer, focusIndex, goToNextTripsPage, goToPreviousTripsPage, hasNextTripsPage, hasPreviousTripsPage, openWallTrip, screen, tripItems]);

  const activeSlide = useMemo(() => {
    if (!activePlaylist?.items.length) {
      return null;
    }
    return activePlaylist.items[activeSlideIndex] ?? activePlaylist.items[0] ?? null;
  }, [activePlaylist, activeSlideIndex]);
  const activeSlideSrc = activeSlide
    ? imageFallback
      ? mediaStreamUrl(activeSlide.id)
      : (activeSlide.thumbnail_url ?? mediaStreamUrl(activeSlide.id))
    : null;

  const renderTripWallPage = (
    items: TVHomeResponse["recent_trips"],
    pageKey: string,
    interactive: boolean,
  ) => {
    const lanes = [
      items.map((trip, index) => ({ trip, index })).filter(({ index }) => index % 2 === 0),
      items.map((trip, index) => ({ trip, index })).filter(({ index }) => index % 2 === 1),
    ];
    return (
      <div aria-hidden={!interactive} className="tvPhotoWallPage" key={pageKey}>
        {lanes.map((lane, laneIndex) => (
          <div className={`tvPhotoWallLane lane${laneIndex + 1}`} key={`${pageKey}-lane-${laneIndex}`}>
            <div
              className="tvPhotoWallTrack"
              ref={(element) => {
                wallTrackRefs.current[laneIndex] = element;
              }}
            >
              {[0, 1].map((copyIndex) => (
                <div aria-hidden={copyIndex === 1} className="tvPhotoWallSet" key={`${pageKey}-copy-${copyIndex}`}>
                  {lane.map(({ trip, index }) => {
                    const orientation = tripFrameOrientations[trip.trip_name]
                      ?? (index % 3 === 0 ? "portrait" : "landscape");
                    const frameStyle = TRIP_FRAME_STYLES[index % TRIP_FRAME_STYLES.length];
                    const frameSize = TRIP_FRAME_SIZES[index % TRIP_FRAME_SIZES.length];
                    const frameAlignment = TRIP_FRAME_ALIGNMENTS[index % TRIP_FRAME_ALIGNMENTS.length];
                    return (
                      <button
                        className={`tvWallFrame ${orientation} frame-${frameStyle} size-${frameSize} align-${frameAlignment} ${interactive && focusIndex === index ? "focused" : ""}`}
                        data-wall-trip-index={copyIndex === 0 ? index : undefined}
                        key={`${pageKey}-${copyIndex}-${trip.trip_name}`}
                        onClick={interactive ? (event) => {
                          void openWallTrip(trip, index, event.currentTarget);
                        } : undefined}
                        tabIndex={interactive && copyIndex === 0 ? 0 : -1}
                        type="button"
                      >
                        <span className="tvWallFrameInner">
                          {trip.cover?.thumbnail_url ? (
                            <img
                              alt={interactive && copyIndex === 0 ? trip.trip_name : ""}
                              className="tvWallFrameImage"
                              decoding="async"
                              fetchPriority={interactive && copyIndex === 0 && index < 4 ? "high" : "auto"}
                              loading={interactive && copyIndex === 0 && index < 6 ? "eager" : "lazy"}
                              onLoad={(event) => {
                                rememberTripOrientation(
                                  trip.trip_name,
                                  event.currentTarget.naturalWidth,
                                  event.currentTarget.naturalHeight,
                                );
                              }}
                              src={trip.cover.thumbnail_url}
                            />
                          ) : (
                            <span className="tvWallFramePlaceholder" aria-hidden="true">
                              {trip.trip_name.charAt(0)}
                            </span>
                          )}
                        </span>
                        <span className="tvWallFrameCaption">
                          <strong>{trip.trip_name}</strong>
                          <small>{formatDateLabel(trip.latest_date)} · {trip.count.toLocaleString()} photos</small>
                        </span>
                      </button>
                    );
                  })}
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    );
  };

  return (
    <main className={`tvModeShell ${activePlaylist ? "viewerActive" : "modeFullscreen"} ${!activePlaylist && screen === "home" ? "photoWallHome" : ""}`}>
      <audio ref={backgroundAudioRef} preload="none" />
      <audio preload="auto" ref={modeAudioRef} />
      {wallLaunchTransition ? (
        <div
          aria-hidden="true"
          className={`tvWallLaunchTransition ${wallLaunchTransition.phase}`}
          style={{
            "--wall-launch-height": `${wallLaunchTransition.height}px`,
            "--wall-launch-left": `${wallLaunchTransition.left}px`,
            "--wall-launch-top": `${wallLaunchTransition.top}px`,
            "--wall-launch-width": `${wallLaunchTransition.width}px`,
          } as CSSProperties}
        >
          <div className="tvWallLaunchBackdrop" />
          <div className="tvWallLaunchFrame">
            <img alt="" decoding="sync" src={wallLaunchTransition.thumbnailUrl} />
            <span>{wallLaunchTransition.tripName}</span>
          </div>
        </div>
      ) : null}
      <div className="tvBackdrop" aria-hidden="true">
        {heroPhoto?.thumbnail_url ? <img alt="" className="tvBackdropImage" decoding="async" src={heroPhoto.thumbnail_url} /> : null}
      </div>

      {!activePlaylist ? (
        <a className="tvFireworkLink" href="/tv/firework/" title="People fireworks over the sea" onKeyDown={(event) => {
          if (event.key === "Enter") event.stopPropagation();
          if (event.key === " ") { event.preventDefault(); event.stopPropagation(); event.currentTarget.click(); }
        }}>✦ Firework</a>
      ) : null}
      {!activePlaylist ? (
        <button
          aria-label={screen === "geomap" ? "Show memory wall" : "Show GeoMap"}
          className={`tvModeSwitchIcon ${screen === "geomap" ? "showWall" : "showMap"}`}
          onClick={() => setScreen((current) => (current === "geomap" ? "home" : "geomap"))}
          title={screen === "geomap" ? "Memory wall" : "GeoMap"}
          type="button"
        >
          {screen === "geomap" ? (
            <svg aria-hidden="true" viewBox="0 0 32 32">
              <rect height="9" rx="1.5" width="11" x="3" y="4" />
              <rect height="14" rx="1.5" width="11" x="18" y="3" />
              <rect height="13" rx="1.5" width="11" x="3" y="17" />
              <rect height="8" rx="1.5" width="11" x="18" y="21" />
            </svg>
          ) : (
            <svg aria-hidden="true" viewBox="0 0 32 32">
              <circle cx="16" cy="16" r="12" />
              <path d="M4.5 16h23M16 4c4 4.2 5.5 8.2 5.5 12S20 23.8 16 28M16 4c-4 4.2-5.5 8.2-5.5 12S12 23.8 16 28" />
            </svg>
          )}
        </button>
      ) : null}

      {activePlaylist ? (
        <section className="tvViewer" onMouseMove={revealViewerChrome}>
          <button className={`tvViewerClose ${viewerChromeVisible ? "" : "hidden"}`} onClick={closeViewer} type="button">
            Back to TV home
          </button>
          {viewerError ? <p className="tvError">{viewerError}</p> : null}
          {activeSlide ? (
            <>
              <div className={`tvViewerStage ${viewerChromeVisible ? "" : "chromeHidden"}`}>
                <img
                  alt={activeSlide.caption || activeSlide.filename}
                  className="tvViewerImage"
                  decoding="async"
                  fetchPriority="high"
                  onError={() => setImageFallback(true)}
                  src={activeSlideSrc ?? mediaStreamUrl(activeSlide.id)}
                />
              </div>
              <div className={`tvViewerOverlay ${viewerChromeVisible ? "" : "hidden"}`}>
                <div>
                  <p className="tvEyebrow">{activePlaylist.title}</p>
                  <h2>{activeSlide.trip_name || activeSlide.caption || activeSlide.filename}</h2>
                  <p>{activePlaylist.subtitle || formatDateLabel(activeSlide.date_taken)}</p>
                </div>
                <div className="tvViewerStatus">
                  <span>
                    {activeSlideIndex + 1} / {activePlaylist.total_count}
                  </span>
                  <button className={`tvAutoPlayButton ${autoPlay ? "active" : ""}`} onClick={() => setAutoPlay((current) => !current)} type="button">
                    {autoPlay ? "Pause" : "Play"}
                  </button>
                  <button className={`tvAutoPlayButton ${randomPlayback ? "active" : ""}`} onClick={() => setRandomPlayback((current) => !current)} type="button">
                    Random
                  </button>
                </div>
              </div>
              <div className={`tvViewerControls ${viewerChromeVisible ? "" : "hidden"}`}>
                <button className="tvNavButton" onClick={() => advanceSlide(-1)} type="button">
                  Previous
                </button>
                <button className="tvNavButton" onClick={() => advanceSlide(1)} type="button">
                  Next
                </button>
              </div>
            </>
          ) : viewerLoading ? (
            <div className="tvLoadingState">
              <p className="tvEyebrow">Loading playlist</p>
              <h2>Preparing your slideshow…</h2>
            </div>
          ) : null}
        </section>
      ) : screen === "geomap" ? (
        <section className="tvGeoMap tvModeScene" key="geomap">
          {geoMapError ? <p className="tvError">{geoMapError}</p> : null}
          <section className="tvGeoMapPanel mapPanel atlasPanel nightTheme">
            <DiscoveryMap
              analysisStatus="completed"
              onOpen={(mediaId) => {
                void openMediaFromGeoMap(mediaId);
              }}
              onPreview={(mediaId) => {
                void openMediaFromGeoMap(mediaId);
              }}
              onViewportChange={handleGeoMapViewportChange}
              overlays={geoMapData?.overlays ?? []}
              points={geoMapData?.points ?? []}
              randomizeInitialCity
              routes={[]}
              selectedId={null}
              showRoutes={false}
              stats={geoMapData?.stats ?? null}
              themeMode="night"
              visualMode="fills"
              zoom={geoMapZoom}
            />
          </section>
        </section>
      ) : (
        <section className="tvHome tvModeScene" key="home">
          {homeError ? <p className="tvError">{homeError}</p> : null}

          <section className="tvRowSection tvPhotoWallSection">
            <button
              className={`tvTripsPagerButton tvTripsPagerButtonPrev ${hasPreviousTripsPage ? "" : "disabled"}`}
              disabled={!hasPreviousTripsPage || homeLoading || wallPageLoading}
              onClick={goToPreviousTripsPage}
              type="button"
            >
              <span aria-hidden="true">‹</span>
            </button>
            <button
              className={`tvTripsPagerButton tvTripsPagerButtonNext ${hasNextTripsPage ? "" : "disabled"}`}
              disabled={!hasNextTripsPage || homeLoading || wallPageLoading}
              onClick={goToNextTripsPage}
              type="button"
            >
              <span aria-hidden="true">›</span>
            </button>
            <div className="tvRowHeader">
              <div>
                <p className="tvEyebrow">Trips</p>
                <h3>Memory wall</h3>
              </div>
              <p>{tripItems.length ? `1-${tripItems.length} · Select a frame to play` : "No trips ready yet"}</p>
            </div>
            <div
              className="tvPhotoWall"
              aria-label="Continuously scrolling trip photo wall"
              onBlur={() => {
                wallTrackPausedRef.current = false;
              }}
              onFocus={() => {
                wallTrackPausedRef.current = true;
              }}
              onMouseEnter={() => {
                wallTrackPausedRef.current = true;
              }}
              onMouseLeave={() => {
                wallTrackPausedRef.current = false;
              }}
            >
              {homeLoading && !home ? (
                <div className="tvPhotoWallLoading">
                  {Array.from({ length: 8 }, (_, index) => (
                    <div className={`tvWallFrameSkeleton ${index % 3 === 0 ? "portrait" : "landscape"}`} key={`trip-skeleton-${index}`} />
                  ))}
                </div>
              ) : home ? (
                <div className="tvPhotoWallPageStack">
                  {renderTripWallPage(tripItems, "continuous-wall", true)}
                </div>
              ) : null}
            </div>
          </section>
        </section>
      )}
    </main>
  );
}
