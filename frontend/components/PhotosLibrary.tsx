"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type FormEvent } from "react";
import { fetchLibraryStats, fetchMedia, fetchMediaYears, fetchRecentMedia, fetchAllTripSummaries, fetchWordCloud, mediaPreviewUrl, mediaStreamUrl, removeMediaPersonTag, searchMedia } from "../lib/api";
import type { SearchContext, LibraryStats, LibraryYear, MediaCard, MediaDetail, MediaPersonTag, PersonSummary, TripSummary, WordCloudEntry } from "../lib/types";

import { PhotoEditor } from "./PhotoEditor";
import { PhotoActionDialog, type PhotoAction } from "./PhotoActionDialog";
import { photoOperation, selectionDownloadUrl } from "../lib/api";
import { TagExplorer } from "./TagExplorer";
import { PeopleExplorer } from "./PeopleExplorer";

const PAGE_SIZE = 72;
const count = new Intl.NumberFormat();
type Section = "photos" | "memories" | "albums" | "favourites" | "tags" | "people" | "trash" | "custom";
type Criteria = { searchContext?: SearchContext | null; sort: "newest" | "oldest" | "relevance"; query: string; personIds: string[]; personLabel: string; mediaType: string; dateFrom: string; dateTo: string; country: string; trip: string; offset: number };
const initialCriteria: Criteria = { sort: "newest", query: "", personIds: [], personLabel: "", mediaType: "", dateFrom: "", dateTo: "", country: "", trip: "", offset: 0 };
type IconName = "photos" | "search" | "menu" | "close" | "albums" | "star" | "pin" | "play" | "pause" | "clock" | "tv" | "filter" | "left" | "right" | "info" | "download" | "grid" | "spark" | "expand" | "more" | "check" | "trash" | "share" | "edit" | "zoom" | "plus" | "undo" | "people";
function Icon({ name, filled = false }: { name: IconName; filled?: boolean }) {
  const paths: Record<IconName, string> = {
    check: "M5 12l4 4L19 6", trash: "M3 6h18 M9 6V3h6v3 M6 6v15h12V6 M10 10v7 M14 10v7", share: "M18 8a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M6 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M18 22a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M9 10l6-4 M9 14l6 4", edit: "M4 20l4-1L21 6l-4-4L4 15z M14 5l4 4", zoom: "M21 21l-5-5 M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0 M6 10h8 M10 6v8", plus: "M12 4v16 M4 12h16", undo: "M8 4L3 9l5 5 M3 9h10a7 7 0 0 1 0 14",
    photos: "M4 3h16v18H4z M7 16l4-5 3 4 2-2 3 5H7z M8 7h.01",
    search: "M21 21l-5-5 M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0",
    menu: "M4 6h16 M4 12h16 M4 18h16", close: "M6 6l12 12 M18 6L6 18",
    albums: "M7 3h14v16H7z M3 7v15h14 M10 14l3-4 2 3 2-2 2 5",
    star: "m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9z",
    pin: "M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 1 1 16 0z M15 10a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
    play: "m9 5 11 7-11 7z", pause: "M8 5v14 M16 5v14",
    clock: "M12 7v6l4 2 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0",
    tv: "M3 5h18v13H3z M8 22l4-4 4 4", filter: "M4 6h16 M4 12h16 M4 18h16 M8 3v6 M16 9v6 M10 15v6",
    left: "m15 5-7 7 7 7", right: "m9 5 7 7-7 7", info: "M12 11v6 M12 7h.01 M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0",
    download: "M12 3v12 M7 10l5 5 5-5 M4 16v5h16v-5", grid: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
    spark: "m12 2 2.8 7.2L22 12l-7.2 2.8L12 22l-2.8-7.2L2 12l7.2-2.8z",
    more: "M12 5v.1 M12 12v.1 M12 19v.1",
    expand: "M3 9V3h6 M15 3h6v6 M21 15v6h-6 M9 21H3v-6",
    people: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M22 21v-2a4 4 0 0 0-3-3.87 M16 3.13a4 4 0 0 1 0 7.75",
  };
  return <svg aria-hidden="true" viewBox="0 0 24 24" fill={filled ? "currentColor" : "none"} stroke="currentColor" strokeWidth={name === "more" ? 3.5 : 1.65} strokeLinecap="round" strokeLinejoin="round"><path d={paths[name]} /></svg>;
}
function labelDate(value?: string | null, options?: Intl.DateTimeFormatOptions): string {
  if (!value || Number.isNaN(Date.parse(value))) return "Date unknown";
  return new Date(value).toLocaleDateString("en-GB", options ?? { weekday: "short", day: "numeric", month: "short", year: "numeric" });
}
function cleanTrip(value: string): string { return value.replace(/^\d{4}(?:-\d{2}){0,2}\s+/, ""); }
function location(item: MediaCard): string { return [...new Set([item.place || item.city, item.country].filter(Boolean))].join(", "); }
function duration(value?: number | null): string { return value ? `${Math.floor(value / 60)}:${String(Math.floor(value % 60)).padStart(2, "0")}` : "Video"; }
function errorMessage(error: unknown): string { return error instanceof Error ? error.message : "Something went wrong. Please try again."; }

function PhotoImage({ item, large = false, eager = false, onRatio }: { item: MediaCard; large?: boolean; eager?: boolean; onRatio?: (ratio: number) => void }) {
  const [failed, setFailed] = useState(0);
  useEffect(() => setFailed(0), [item.id]);
  if (failed > 1) return <span className="phImageFallback"><Icon name={item.media_type === "video" ? "play" : "photos"} /><span>{item.media_type === "video" ? "Video preview unavailable" : "Photo unavailable"}</span></span>;
  return <img alt={item.caption || item.filename} src={failed ? item.media_type === "video" ? mediaPreviewUrl(item.id) : mediaStreamUrl(item.id) : large ? mediaPreviewUrl(item.id, "tv") : item.thumbnail_url || mediaPreviewUrl(item.id)} loading={eager ? "eager" : "lazy"} decoding="async" onError={() => setFailed((n) => n + 1)} onLoad={(event) => { const image = event.currentTarget; if (image.naturalHeight) onRatio?.(image.naturalWidth / image.naturalHeight); }} />;
}

function FaceTaggedPhoto({ item, people, showTags, disabled, onRemove }: {
  item: MediaCard; people: MediaPersonTag[]; showTags: boolean; disabled: boolean;
  onRemove: (personId: string, name: string, faceId: string) => void;
}) {
  const surface = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [ratio, setRatio] = useState(0);
  useEffect(() => {
    if (!surface.current) return;
    const observer = new ResizeObserver(([entry]) => setSize({ width: entry.contentRect.width, height: entry.contentRect.height }));
    observer.observe(surface.current);
    return () => observer.disconnect();
  }, []);
  // Match object-fit:contain's actual image rectangle, excluding letterboxing.
  // Observing the surface also keeps the boxes aligned on zoom and resize.
  const width = ratio ? Math.min(size.width, size.height * ratio) : 0;
  const height = ratio ? width / ratio : 0;
  return <div className="phTaggedPhotoSurface" ref={surface}>
    <PhotoImage item={item} large eager onRatio={setRatio} />
    {showTags && width > 0 && <div className="phFaceOverlay" aria-label="Face tags" style={{ left: (size.width - width) / 2, top: (size.height - height) / 2, width, height }}>
      {people.flatMap((person) => (person.faces ?? []).map((face) => {
        const [x, y, w, h] = face.bbox;
        if (![x, y, w, h].every(Number.isFinite) || w <= 0 || h <= 0) return null;
        const name = person.name || "Unnamed person";
        return <div key={face.id} className={`phFaceTag ${x > .6 ? "phFaceTagRight" : ""} ${y < .08 ? "phFaceTagBelow" : ""}`} style={{ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` }}>
          <div className="phFaceTagLabel"><span title={name}>{name}</span><button type="button" disabled={disabled} aria-label={`Remove ${name} face tag from this photo`} title={`Remove ${name} tag`} onClick={(event) => { event.stopPropagation(); onRemove(person.id, name, face.id); }}>×</button></div>
        </div>;
      }))}
    </div>}
  </div>;
}

type DayGroup = { key: string; month: string; label: string; place: string; items: MediaCard[] };
function PhotoMosaic({ items, compact, favourites, onOpen, onFavourite, selectedIds, onSelect }: { selectedIds?: Set<string>; onSelect?: (item: MediaCard, range?: boolean) => void; items: MediaCard[]; compact: boolean; favourites: Set<string>; onOpen: (item: MediaCard) => void; onFavourite: (item: MediaCard) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(1000);
  const [ratios, setRatios] = useState<Record<string, number>>({});
  useEffect(() => { if (!ref.current) return; const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width)); observer.observe(ref.current); return () => observer.disconnect(); }, []);
  const targetHeight = width < 600 ? (compact ? 120 : 160) : compact ? 190 : 260;
  const rows = useMemo(() => {
    const result: { items: MediaCard[]; height: number; last: boolean }[] = [];
    let row: MediaCard[] = [], sum = 0;
    for (const item of items) {
      const ratio = ratios[item.id] ?? (item.width && item.height ? item.width / item.height : 1.3);
      row.push(item); sum += Math.max(.45, Math.min(2.4, ratio));
      if (sum * targetHeight + (row.length - 1) * 4 >= width) {
        result.push({ items: row, height: Math.max(60, (width - (row.length - 1) * 4) / sum), last: false }); row = []; sum = 0;
      }
    }
    if (row.length) result.push({ items: row, height: Math.min(targetHeight, (width - (row.length - 1) * 4) / sum), last: true });
    return result;
  }, [items, ratios, targetHeight, width]);
  return <div className="phMosaic" ref={ref}>{rows.map((row) => <div className="phPhotoRow" key={row.items[0].id} style={{ height: row.height }}>{row.items.map((item) => {
    const ratio = Math.max(.45, Math.min(2.4, ratios[item.id] ?? (item.width && item.height ? item.width / item.height : 1.3)));
    return <div className={`phPhotoTile ${selectedIds?.has(item.id) ? "phIsSelected" : ""}`} key={item.id} style={{ width: row.height * ratio, flexGrow: row.last ? 0 : ratio }}>
      <button className="phPhotoOpen" type="button" onClick={event => selectedIds?.size && onSelect ? onSelect(item, event.shiftKey) : onOpen(item)} aria-label={`Open ${item.filename}, ${labelDate(item.date_taken)}`}><PhotoImage item={item} onRatio={(value) => setRatios((old) => Math.abs((old[item.id] ?? 0) - value) < .01 ? old : { ...old, [item.id]: value })} /></button>
      {onSelect && <button type="button" className="phTileSelect" aria-label={`${selectedIds?.has(item.id) ? "Deselect" : "Select"} ${item.filename}`} aria-pressed={selectedIds?.has(item.id) || false} onClick={event => onSelect(item, event.shiftKey)}><Icon name="check" /></button>}
      <button className={`phTileFavourite ${favourites.has(item.id) ? "isSaved" : ""}`} type="button" aria-label={favourites.has(item.id) ? "Remove from favourites" : "Add to favourites"} aria-pressed={favourites.has(item.id)} onClick={() => onFavourite(item)}><Icon name="star" filled={favourites.has(item.id)} /></button>
      {item.media_type === "video" ? <span className="phVideoBadge"><Icon name="play" />{duration(item.duration)}</span> : null}
    </div>;
  })}</div>)}</div>;
}

function PhotoViewer({ items: initialItems, initialId, story, title: initialTitle, tripName = "", albums, favourites, onFavourite, onClose, onSearchTag, onAction, onEdit, selectedIds, onSelect, inTrash }: { onAction: (action: PhotoAction, items: MediaCard[]) => void; onEdit: (item: MediaCard) => void; selectedIds: Set<string>; onSelect: (item: MediaCard, range?: boolean) => void; inTrash: boolean; items: MediaCard[]; initialId: string; story: boolean; title: string; tripName?: string; albums: TripSummary[]; favourites: Set<string>; onFavourite: (item: MediaCard) => void; onClose: () => void; onSearchTag: (tag: string) => void }) {
  const [items, setItems] = useState(initialItems);
  const [title, setTitle] = useState(initialTitle);
  const [album, setAlbum] = useState(tripName);
  const [albumError, setAlbumError] = useState("");
  const [failedAlbum, setFailedAlbum] = useState("");
  const [albumLoading, setAlbumLoading] = useState(false);
  const [hasMorePhotos, setHasMorePhotos] = useState(Boolean(tripName && initialItems.length >= 100));
  const cursor = useRef(100);
  const busy = useRef(false);
  const albumRequest = useRef<AbortController | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [showOverview, setShowOverview] = useState(false);
  const resume = useRef(story);
  const gridButton = useRef<HTMLElement | null>(null);
  const browsing = selected !== null;
  const scrollToGrid = (grid: boolean) => {
    const panel = scrollRef.current;
    if (panel) panel.scrollTo({ top: grid ? panel.clientHeight : 0, behavior: "smooth" });
    ref.current?.focus({ preventScroll: true });
  };
  const backToGrid = useCallback(() => {
    setSelected(null);
    setInfo(false);
    requestAnimationFrame(() => gridButton.current?.focus({ preventScroll: true }));
  }, []);
  useEffect(() => {
    if (!browsing) return;
    window.addEventListener("popstate", backToGrid);
    return () => window.removeEventListener("popstate", backToGrid);
  }, [browsing, backToGrid]);
  const openGridPhoto = (photo: MediaCard) => {
    gridButton.current = document.activeElement as HTMLElement;
    window.history.pushState({ ...window.history.state, gridPhoto: true }, "", window.location.href);
    setSelected(items.indexOf(photo));
    ref.current?.focus({ preventScroll: true });
  };
  const closePhoto = () => window.history.state?.gridPhoto ? window.history.back() : backToGrid();
  const touchY = useRef<number | null>(null);
  const [index, setIndex] = useState(Math.max(0, initialItems.findIndex((item) => item.id === initialId)));
  useEffect(() => () => albumRequest.current?.abort(), []);
  const switchAlbum = async (name: string) => {
    albumRequest.current?.abort();
    const controller = new AbortController(); albumRequest.current = controller;
    busy.current = true; setAlbumLoading(true); setAlbumError(""); setFailedAlbum(name); setPlaying(false);
    try {
      const batch = await fetchRecentMedia({ tripName: name, mediaType: "image", limit: 100 }, controller.signal);
      if (controller.signal.aborted) return;
      const photos = batch.filter((photo) => !photo.filename.startsWith("._"));
      if (!photos.length) throw new Error("This album has no available photos.");
      setItems(photos); setIndex(0); setAlbum(name); setTitle(cleanTrip(name)); setFailedAlbum("");
      cursor.current = batch.length; setHasMorePhotos(batch.length === 100);
      scrollRef.current?.scrollTo({ top: 0 });
      setShowOverview(false); setInfo(false); setPlaying(true); resume.current = true;
      ref.current?.focus({ preventScroll: true });
    } catch (error) { if (!controller.signal.aborted) setAlbumError(errorMessage(error)); }
    finally { if (!controller.signal.aborted) { busy.current = false; setAlbumLoading(false); } }
  };
  const loadMorePhotos = useCallback(async () => {
    if (!album || busy.current || !hasMorePhotos) return;
    const controller = new AbortController(); albumRequest.current = controller;
    busy.current = true; setAlbumLoading(true); setAlbumError("");
    try {
      const batch = await fetchRecentMedia({ tripName: album, mediaType: "image", limit: 100, offset: cursor.current }, controller.signal);
      if (controller.signal.aborted) return;
      cursor.current += batch.length;
      setItems((old) => [...new Map([...old, ...batch.filter((photo) => !photo.filename.startsWith("._"))].map((photo) => [photo.id, photo])).values()]);
      setHasMorePhotos(batch.length === 100);
    } catch (error) { if (!controller.signal.aborted) setAlbumError(errorMessage(error)); }
    finally { if (!controller.signal.aborted) { busy.current = false; setAlbumLoading(false); } }
  }, [album, hasMorePhotos]);
  const albumIndex = albums.findIndex((entry) => entry.trip_name === album);
  const [playing, setPlaying] = useState(story);
  const [info, setInfo] = useState(false);
  const [showTags, setShowTags] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [moreActions, setMoreActions] = useState(false);
  const [detail, setDetail] = useState<MediaDetail | null>(null);
  const [detailError, setDetailError] = useState("");
  const [removingPerson, setRemovingPerson] = useState("");
  const [personNotice, setPersonNotice] = useState("");
  const [personError, setPersonError] = useState("");
  const ref = useRef<HTMLDivElement>(null);
  const touchX = useRef<number | null>(null);
  const current = selected ?? index;
  const item = items[current];
  const activeMediaId = useRef(item.id);
  activeMediaId.current = item.id;
  const currentDetail = detail?.id === item.id ? detail : null;
  const taggedPeople = currentDetail?.tagged_people ?? [];
  const removePersonTag = async (personId: string, name: string, faceId?: string) => {
    setPlaying(false);
    if (removingPerson || !window.confirm(`Remove ${faceId ? "this face tag for" : "all tags for"} ${name} from this photo only? Their other photos and saved name will not change.`)) return;
    const mediaId = item.id;
    setRemovingPerson(personId); setPersonError(""); setPersonNotice("");
    try {
      const people = await removeMediaPersonTag(mediaId, personId, faceId);
      setDetail((old) => old?.id === mediaId ? { ...old, tagged_people: people } : old);
      if (activeMediaId.current === mediaId) setPersonNotice(`${name}'s tag removed from this photo.`);
    } catch (error) {
      if (activeMediaId.current === mediaId) setPersonError(errorMessage(error));
    } finally {
      if (activeMediaId.current === mediaId) setRemovingPerson("");
    }
  };
  useEffect(() => { setZoom(1); setMoreActions(false); }, [item.id]);
  const move = useCallback((delta: number) => {
    const next = Math.max(0, Math.min(items.length - 1, current + delta));
    if (browsing) setSelected(next);
    else setIndex(next);
  }, [browsing, current, items.length]);
  const adjacent = (offset: number) => {
    if (albumIndex < 0 || browsing) return null;
    const entry = albums[albumIndex + offset];
    if (!entry) return null;
    const label = offset < 0 ? "Previous" : "Up next";
    return <button className={`phStoryNeighbour ${offset < 0 ? "previous" : "next"}`} type="button"
      disabled={albumLoading} onClick={() => void switchAlbum(entry.trip_name)}
      aria-label={`${label}: ${cleanTrip(entry.trip_name)}`}>
      {entry.cover && <PhotoImage item={entry.cover} />}
      <span>{label}<strong>{cleanTrip(entry.trip_name)}</strong></span>
    </button>;
  };
  useEffect(() => {
    const previousFocus = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden"; ref.current?.focus();
    return () => { document.body.style.overflow = previousOverflow; previousFocus?.focus(); };
  }, []);
  useEffect(() => {
    const controller = new AbortController(); setDetail(null); setDetailError(""); setRemovingPerson(""); setPersonNotice(""); setPersonError("");
    fetchMedia(item.id, controller.signal).then((value) => { if (!controller.signal.aborted) setDetail(value); }).catch((error) => { if (!controller.signal.aborted) setDetailError(errorMessage(error)); });
    return () => controller.abort();
  }, [item.id]);
  useEffect(() => {
    if (current >= items.length - 5 && hasMorePhotos && !albumError) void loadMorePhotos();
  }, [current, items.length, hasMorePhotos, albumError, loadMorePhotos]);
  const clock = useRef({ id: "", left: 6000 });
  const nextAlbum = albumIndex >= 0 ? albums[albumIndex + 1]?.trip_name : undefined;
  useEffect(() => {
    if (clock.current.id !== items[index].id) clock.current = { id: items[index].id, left: 6000 };
    if (!playing || info || showTags || showOverview || browsing || item.media_type === "video") return;
    const start = performance.now();
    const timer = window.setTimeout(() => {
      if (index < items.length - 1) move(1);
      else if (hasMorePhotos && !albumError) return;
      else if (nextAlbum && !albumError) void switchAlbum(nextAlbum);
      else setPlaying(false);
    }, clock.current.left);
    return () => {
      window.clearTimeout(timer);
      clock.current.left = Math.max(0, clock.current.left - (performance.now() - start));
    };
  }, [playing, info, showTags, showOverview, browsing, item.media_type, index, items, move, hasMorePhotos, albumError, nextAlbum]);
  const inGrid = showOverview && !browsing;
  function renderStage() {
    return <div className="phViewerStage" onTouchStart={(event) => {
      if ((event.target as HTMLElement).closest("button")) { touchX.current = touchY.current = null; return; }
      touchX.current = event.touches[0].clientX;
      touchY.current = event.touches[0].clientY;
    }} onTouchEnd={(event) => {
      if (touchX.current === null) return;
      const touch = event.changedTouches[0];
      const dx = touch.clientX - (touchX.current ?? touch.clientX);
      const dy = touch.clientY - (touchY.current ?? touch.clientY);
      if (zoom === 1 && Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy)) move(dx < 0 ? 1 : -1);
      touchX.current = touchY.current = null;
    }}>
      {adjacent(-1)}
      <button className="phViewerArrow previous" type="button" disabled={current === 0} onClick={() => move(-1)} aria-label="Previous photo"><Icon name="left" /></button>
      <div className={`phViewerFrame ${zoom > 1 ? "phZoomed" : ""}`} style={{"--ph-zoom":zoom} as CSSProperties}><div className="phFrameCaption"><strong>{labelDate(item.date_taken)}</strong><span>{location(item)}</span></div>{item.media_type === "video" ? <video key={item.id} controls playsInline preload="metadata" src={mediaStreamUrl(item.id)} poster={item.thumbnail_url || mediaPreviewUrl(item.id)} /> : <FaceTaggedPhoto key={item.id} item={item} people={taggedPeople} showTags={showTags} disabled={Boolean(removingPerson) || inTrash} onRemove={(personId, name, faceId) => void removePersonTag(personId, name, faceId)} />}</div>
      {item.media_type === "image" && <div className="phFaceTagTools" onTouchStart={(event) => event.stopPropagation()} onTouchEnd={(event) => event.stopPropagation()}>
        <button className="phTextButton" type="button" aria-pressed={showTags} onClick={() => { setShowTags(!showTags); setPlaying(false); }}><Icon name="people" />{showTags ? "Hide tags" : "Show tags"}</button>
        {showTags && !taggedPeople.length && <p role="status">{detailError ? "Face tags could not be loaded." : !currentDetail ? "Loading tags…" : currentDetail.faces_processed_at ? "No face tags on this photo." : "Face analysis pending for this photo."}</p>}
        {personError ? <p role="alert">{personError}</p> : personNotice ? <p role="status">{personNotice}</p> : null}
      </div>}
      {currentDetail && item.media_type === "image" && <button className="phPhotoPeopleSummary" type="button" aria-label="View tagged people and manage tags" onClick={() => { setInfo(true); setPlaying(false); }}><Icon name="people" /><span>{taggedPeople.length ? taggedPeople.map((person) => person.name || "Unnamed person").join(", ") : currentDetail.faces_processed_at ? "People: no tags" : "People: analysis pending"}</span></button>}
      <button className="phViewerArrow next" type="button" disabled={current === items.length - 1} onClick={() => move(1)} aria-label="Next photo"><Icon name="right" /></button>
      {adjacent(1)}
    </div>;
  }
  return <div className={`phViewer ${(story || album) && !browsing ? "phStoryViewer" : ""} ${info ? "phViewerWithInfo" : ""}`} role="dialog" aria-modal="true" aria-label={title || "Photo viewer"} tabIndex={-1} ref={ref} onKeyDown={(event) => {
    if (event.key === "Escape") {
      event.stopPropagation();
      if (info) setInfo(false);
      else if (browsing) closePhoto();
      else if (showOverview) scrollToGrid(false);
      else onClose();
    }
    if (!(event.target as HTMLElement).closest("select,input,textarea,video")) {
      if (!browsing && !inGrid && event.key === "ArrowDown") { event.preventDefault(); scrollToGrid(true); }
      if (inGrid && event.key === "ArrowUp" && (scrollRef.current?.scrollTop ?? 0) <= (scrollRef.current?.clientHeight ?? 0) + 2) { event.preventDefault(); scrollToGrid(false); }
      if (!inGrid && ["ArrowLeft", "ArrowRight"].includes(event.key)) { event.preventDefault(); move(event.key === "ArrowLeft" ? -1 : 1); }
      if (!showOverview && event.key === " " && event.target === ref.current) { event.preventDefault(); setPlaying((v) => !v); }
    }
    if (event.key === "Tab") {
      const controls = Array.from(ref.current?.querySelectorAll<HTMLElement>('button:not(:disabled), a[href], select:not(:disabled), video[controls]') ?? []).filter((el) => el.getClientRects().length && !el.closest("[inert]"));
      const first = controls[0], last = controls[controls.length - 1];
      if (event.shiftKey && (document.activeElement === first || document.activeElement === ref.current)) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
    }
  }}>
    <header className="phViewerHeader"><button className="phIconButton" onClick={browsing ? closePhoto : onClose} aria-label={browsing ? "Back to overview" : "Close viewer"} type="button"><Icon name={browsing ? "left" : "close"} /></button><div className="phViewerTitle"><strong>{title || labelDate(item.date_taken)}</strong><small>{inGrid ? count.format(items.length) + " photos" : `${current + 1} / ${items.length}`}</small></div>
      {!browsing && <div className="phViewerPlayback" style={{display: showOverview ? "none" : undefined}}>
        <button className="phIconButton" aria-label={playing ? "Pause slideshow" : "Play slideshow"} aria-pressed={playing}
          onClick={() => { if (!playing && !clock.current.left) { setIndex(0); clock.current.left = 6000; } setPlaying(!playing); }} type="button">
          <Icon name={playing ? "pause" : "play"} />
        </button>
        <div className="phStoryProgress" aria-label={`Photo ${index + 1} of ${items.length}`}>
          {items.slice(index - index % 24, index - index % 24 + 24).map((photo, n) =>
            <span key={photo.id} className={n < index % 24 ? "passed" : ""}>
              {n === index % 24 && <i style={{ animationPlayState: playing && !info ? "running" : "paused" }} />}
            </span>)}
        </div>
      </div>}
      {!inGrid && <div className="phViewerActions"><button className="phIconButton phSecondaryAction" type="button" aria-label="Share photo" onClick={() => { setPlaying(false); onAction("share", [item]); }}><Icon name="share" /></button><button className="phIconButton" type="button" aria-label="Edit photo" disabled={item.media_type !== "image" || inTrash} onClick={() => { setPlaying(false); onEdit(item); }}><Icon name="edit" /></button><button className="phIconButton phSecondaryAction" type="button" aria-label={zoom > 1 ? "Reset zoom" : "Zoom photo"} disabled={item.media_type !== "image"} onClick={() => { setPlaying(false); setZoom(zoom > 1 ? 1 : 2); }}><Icon name="zoom" /></button><button className="phIconButton" type="button" aria-label={favourites.has(item.id) ? "Remove from favourites" : "Add to favourites"} aria-pressed={favourites.has(item.id)} onClick={() => onFavourite(item)}><Icon name="star" filled={favourites.has(item.id)} /></button><a className="phIconButton" href={mediaStreamUrl(item.id)} download={item.filename} aria-label="Download original"><Icon name="download" /></a><button className="phIconButton" type="button" aria-label="Photo information" aria-pressed={info} onClick={() => setInfo((v) => !v)}><Icon name="info" /></button><button className="phIconButton" type="button" aria-label={inTrash ? "Restore photo" : "Move photo to Bin"} onClick={() => { setPlaying(false); onAction(inTrash ? "restore" : "trash", [item]); }}><Icon name={inTrash ? "undo" : "trash"} /></button><button className="phIconButton" type="button" aria-label="More photo actions" aria-expanded={moreActions} onClick={() => { setPlaying(false); setMoreActions(!moreActions); }}><Icon name="more" /></button>{moreActions && <div className="phPhotoMore"><button type="button" onClick={() => { onSelect(item); setMoreActions(false); }}>Select photo</button><button type="button" onClick={() => onAction("share", [item])}>Share</button>{!inTrash && <button type="button" onClick={() => onAction("album", [item])}>Add to album</button>}<button type="button" disabled={item.media_type !== "image"} onClick={() => setZoom(zoom > 1 ? 1 : 2)}>{zoom > 1 ? "Reset zoom" : "Zoom photo"}</button><button type="button" onClick={() => window.print()}>Print</button></div>}</div>}
    </header>
    <div className="phAlbumScroll" ref={scrollRef} inert={browsing} onScroll={(event) => {
      const panel = event.currentTarget;
      const grid = panel.scrollTop > panel.clientHeight / 2;
      if (grid !== showOverview) {
        if (grid) { resume.current = playing; setPlaying(false); setInfo(false); }
        else setPlaying(resume.current);
        setShowOverview(grid);
      }
      if (grid && panel.scrollHeight - panel.scrollTop - panel.clientHeight < 500 && hasMorePhotos && !albumError) void loadMorePhotos();
    }}>
      <div className="phSlidePage" inert={showOverview}>
        {!browsing && renderStage()}
        <button className="phRevealAlbum" type="button" aria-label="View grid" onClick={() => scrollToGrid(true)}><Icon name="right" /></button>
      </div>
      <section className="phAlbumOverview" inert={!showOverview} aria-label="Photo overview">
        <PhotoMosaic items={items} compact={false} favourites={favourites} onOpen={openGridPhoto} onFavourite={onFavourite} selectedIds={selectedIds} onSelect={onSelect} />
        {hasMorePhotos && <div className="phLoadMore"><button type="button" className="phTextButton" disabled={albumLoading} onClick={() => void loadMorePhotos()}>{albumLoading ? "Loading photos…" : "Load more album photos"}</button></div>}
      </section>
    </div>
    {browsing && renderStage()}
    {albumError && <div role="alert" className="phNotice"><span>{albumError}</span><button className="phTextButton" type="button" onClick={() => failedAlbum ? void switchAlbum(failedAlbum) : void loadMorePhotos()}>Retry</button></div>}
    {info ? <aside className="phViewerInfo"><h2>Photo details</h2>
      <section className="phPhotoPeople" aria-labelledby="ph-photo-people-title">
        <h3 id="ph-photo-people-title">People in this photo</h3>
        {!currentDetail && !detailError ? <p role="status">Loading people…</p> : currentDetail && !taggedPeople.length ? <p>{!currentDetail.faces_processed_at && item.media_type === "image" ? "Face analysis has not run for this photo yet. Names and Remove tag controls will appear after faces are detected and matched. Reopen this photo after analysis completes to refresh its tags." : "No people tagged in this photo. Remove tag is available only for existing people tags."}</p> : null}
        {taggedPeople.length > 0 && <><p>Remove a tag if someone was identified incorrectly. Only this photo is affected.</p><ul>{taggedPeople.map((person) => <li key={person.id}><Icon name="people" /><span>{person.name || "Unnamed person"}</span><button className="phTextButton" type="button" disabled={Boolean(removingPerson) || inTrash} aria-label={`Remove ${person.name || "unnamed person"} tag from this photo`} onClick={() => void removePersonTag(person.id, person.name || "Unnamed person")}>{removingPerson === person.id ? "Removing…" : "Remove tag"}</button></li>)}</ul></>}
        {personError && <p role="alert">{personError}</p>}
        {personNotice && <p role="status">{personNotice}</p>}
      </section>
      <p>{currentDetail?.caption_ai || currentDetail?.caption || item.caption}</p><dl><dt>Date</dt><dd>{labelDate(item.date_taken)}</dd>{location(item) ? <><dt>Place</dt><dd>{location(item)}</dd></> : null}<dt>Filename</dt><dd>{item.filename}</dd>{item.trip_name ? <><dt>Album</dt><dd>{cleanTrip(item.trip_name)}</dd></> : null}{currentDetail?.metadata_json?.camera_model ? <><dt>Camera</dt><dd>{String(currentDetail.metadata_json.camera_model)}</dd></> : null}</dl>{detailError ? <p role="alert">Details could not be loaded. {detailError}</p> : null}<div className="phTagList">{(currentDetail?.tags_json?.length ? currentDetail.tags_json : item.tags).slice(0, 18).map((tag) => <button type="button" key={tag} onClick={() => onSearchTag(tag)}>{tag}</button>)}</div></aside> : null}
    {!browsing && <footer className="phViewerFooter">
    <div className="phAlbumTools">
      <button className="phTextButton" type="button" aria-expanded={showOverview} onClick={() => { scrollToGrid(!showOverview); }}><Icon name={showOverview ? "play" : "grid"} />{showOverview ? "Back to slideshow" : "All album photos"}</button>
      {albums.length ? <div className="phAlbumJump"><button className="phIconButton" type="button" aria-label="Previous album" disabled={albumLoading || albumIndex <= 0} onClick={() => void switchAlbum(albums[albumIndex - 1].trip_name)}><Icon name="left" /></button><label><span className="srOnly">Jump to album</span><select aria-label="Jump to album" value={album} disabled={albumLoading} onChange={(event) => void switchAlbum(event.target.value)}><option value="" disabled>Jump to an album</option>{albums.map((entry) => <option value={entry.trip_name} key={entry.trip_name}>{cleanTrip(entry.trip_name)}</option>)}</select></label><button className="phIconButton" type="button" aria-label="Next album" disabled={albumLoading || albumIndex === albums.length - 1} onClick={() => void switchAlbum(albums[albumIndex + 1].trip_name)}><Icon name="right" /></button></div> : null}
    </div>
    </footer>}
  </div>;
}

export function PhotosLibrary({ initialSection = "photos", initialMediaType = "" }: { initialSection?: Section; initialMediaType?: string }) {
  const [authEnabled, setAuthEnabled] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    fetch("/auth/status", { signal: controller.signal }).then(r => r.ok ? r.json() : null)
      .then(status => setAuthEnabled(status?.enabled === true)).catch(() => {});
    return () => controller.abort();
  }, []);
  const [chosen, setChosen] = useState<MediaCard[]>([]);
  const chosenIds = useMemo(() => new Set(chosen.map(photo => photo.id)), [chosen]);
  const [actionDialog, setActionDialog] = useState<{action:PhotoAction;items:MediaCard[]} | null>(null);
  const [editing, setEditing] = useState<MediaCard | null>(null);
  const [actionNotice, setActionNotice] = useState("");
  const [undoIds, setUndoIds] = useState<string[]>([]);
  const [userAlbums, setUserAlbums] = useState<{id:string;name:string;count:number}[]>([]);
  const [userAlbum, setUserAlbum] = useState<{id:string;name:string} | null>(null);
  const selectionAnchor = useRef<string | null>(null);
  useEffect(() => {
    const id = new URLSearchParams(window.location.search).get("photo");
    if (id) { const controller = new AbortController(); fetchMedia(id, controller.signal).then(photo => setViewer({items:[photo], id:photo.id, story:false, title:"Shared photo"})).catch(e => { if (!controller.signal.aborted) setActionNotice(errorMessage(e)); }); return () => controller.abort(); }
  }, []);
  const [section, setSection] = useState<Section>(initialSection);
  useEffect(() => { setChosen([]); selectionAnchor.current = null; }, [section]);
  const [criteria, setCriteria] = useState<Criteria>({ ...initialCriteria, mediaType: initialMediaType });
  const [draft, setDraft] = useState("");
  const [items, setItems] = useState<MediaCard[]>([]);
  const [stats, setStats] = useState<LibraryStats | null>(null);
  const [years, setYears] = useState<LibraryYear[]>([]);
  const [albumLimit, setAlbumLimit] = useState(60);
  const [trips, setTrips] = useState<TripSummary[]>([]);
  const [words, setWords] = useState<WordCloudEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [hasMore, setHasMore] = useState(false);
  const [searchContext, setSearchContext] = useState<SearchContext | null>(null);
  const [interpretation, setInterpretation] = useState("");
  const [total, setTotal] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [metadataError, setMetadataError] = useState("");
  const [metadataLoading, setMetadataLoading] = useState(true);
  const [compact, setCompact] = useState(false);
  const [panel, setPanel] = useState<"nav" | "search" | "options" | null>(null);
  const [mobile, setMobile] = useState(false);
  const [timelineYear, setTimelineYear] = useState("");
  const [month, setMonth] = useState("");
  const [dragYear, setDragYear] = useState<number | null>(null);
  const hideMonth = useRef<number | undefined>(undefined);
  useEffect(() => {
    const query = matchMedia("(max-width: 700px)");
    const resize = () => { setMobile(query.matches); setPanel(null); };
    resize();
    query.addEventListener("change", resize);
    return () => { query.removeEventListener("change", resize); window.clearTimeout(hideMonth.current); };
  }, []);
  const [collapsed, setCollapsed] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [searchFocused, setSearchFocused] = useState(false);
  const [recentSearches, setRecentSearches] = useState<string[]>([]);
  const [favourites, setFavourites] = useState<MediaCard[]>([]);
  const [savedReady, setSavedReady] = useState(false);
  const [viewer, setViewer] = useState<{ items: MediaCard[]; id: string; story: boolean; title: string; tripName?: string } | null>(null);
  const [memoryLoading, setMemoryLoading] = useState("");
  const [retry, setRetry] = useState(0);
  const [scrubIndex, setScrubIndex] = useState(0);
  const searchRef = useRef<HTMLInputElement>(null);
  const sentinel = useRef<HTMLDivElement>(null);
  const albumSentinel = useRef<HTMLDivElement>(null);
  const storyRef = useRef<HTMLDivElement>(null);
  const mainRef = useRef<HTMLElement>(null);
  const memoryController = useRef<AbortController | null>(null);
  const favouriteIds = useMemo(() => new Set(favourites.map((item) => item.id)), [favourites]);
  const filtered = Boolean(criteria.query || criteria.personIds.length || criteria.mediaType || criteria.dateFrom || criteria.dateTo || criteria.country || criteria.trip);

  const historyReady = useRef(false);
  const restoringHistory = useRef(false);
  const [historyRevision, setHistoryRevision] = useState(0);
  useEffect(() => {
    const restore = (event: PopStateEvent) => {
      const saved = event.state?.photoLibrary;
      if (!saved) return;
      restoringHistory.current = true;
      setHistoryRevision(value => value + 1);
      setSection(saved.section);
      setCriteria(saved.criteria);
      setDraft(saved.criteria.query);
      setUserAlbum(saved.userAlbum);
      setViewer(null);
      setPanel(null);
      setFiltersOpen(false);
    };
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, []);
  useEffect(() => {
    if (restoringHistory.current) {
      restoringHistory.current = false;
      return;
    }
    const path = section === "photos"
      ? criteria.mediaType === "video" ? "/videos/" : "/"
      : section === "tags" ? "/explore/"
      : section === "custom" ? "/albums/" : `/${section}/`;
    const snapshot = { section, criteria, userAlbum };
    const state = { ...window.history.state, photoLibrary: snapshot };
    if (!historyReady.current) {
      historyReady.current = true;
      // Keep shared-photo and other query parameters on initial load.
      window.history.replaceState(state, "", window.location.href);
    } else if (window.location.pathname !== path) {
      window.history.pushState(state, "", path);
    } else {
      window.history.replaceState(state, "", window.location.href);
    }
  }, [section, criteria, userAlbum, historyRevision]);

  useEffect(() => {
    try {
      const searches: unknown = JSON.parse(localStorage.getItem("photohunting:recent-searches") || "[]");
      const saved: unknown = JSON.parse(localStorage.getItem("photohunting:favourites") || "[]");
      if (Array.isArray(searches)) setRecentSearches(searches.filter((value): value is string => typeof value === "string").slice(0, 6));
      if (Array.isArray(saved)) setFavourites(saved.filter((value): value is MediaCard => Boolean(value && typeof value.id === "string" && typeof value.filename === "string" && Array.isArray(value.tags))));
    } catch { /* Browser storage is optional. */ }
    setSavedReady(true);
    const shortcut = (event: KeyboardEvent) => {
      if (event.key === "Escape") setPanel(null);
      if (event.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes((event.target as HTMLElement).tagName) && !(event.target as HTMLElement).isContentEditable) { event.preventDefault(); if (matchMedia("(max-width: 700px)").matches) setPanel("search"); requestAnimationFrame(() => searchRef.current?.focus()); } };
    window.addEventListener("keydown", shortcut); return () => { window.removeEventListener("keydown", shortcut); memoryController.current?.abort(); };
  }, []);
  useEffect(() => { if (savedReady) try { localStorage.setItem("photohunting:favourites", JSON.stringify(favourites)); } catch { /* Browsing also works with storage disabled. */ } }, [favourites, savedReady]);
  useEffect(() => {
    const controller = new AbortController(); setMetadataLoading(true); setMetadataError("");
    Promise.allSettled([fetchLibraryStats(controller.signal), fetchMediaYears({}, controller.signal), fetchAllTripSummaries(controller.signal), fetchWordCloud({ limit: 12, mediaType: "image" }, controller.signal)]).then(([library, timeline, albums, tags]) => {
      if (controller.signal.aborted) return;
      if (library.status === "fulfilled") setStats(library.value);
      if (timeline.status === "fulfilled") setYears(timeline.value);
      if (albums.status === "fulfilled") setTrips(albums.value);
      else setMetadataError("Albums could not be loaded. Try again.");
      if (tags.status === "fulfilled") setWords(tags.value);
      setMetadataLoading(false);
    }); return () => controller.abort();
  }, [retry]);
  useEffect(() => {
    if (!["photos", "trash", "custom"].includes(section)) { setLoading(false); return; }
    const controller = new AbortController(); setLoading(true); setError("");
    if (!criteria.offset) { setItems([]); setTotal(null); setInterpretation(""); mainRef.current?.scrollTo({ top: 0 }); }
    const params = { limit: PAGE_SIZE, offset: criteria.offset, mediaType: criteria.mediaType || undefined, dateFrom: criteria.dateFrom || undefined, dateTo: criteria.dateTo || undefined, country: criteria.country || undefined, tripName: criteria.trip || undefined };
    const task = section === "trash" || section === "custom" ? photoOperation<MediaCard[]>(section === "trash" ? `trash?limit=${PAGE_SIZE}&offset=${criteria.offset}` : `albums/${userAlbum?.id}?limit=${PAGE_SIZE}&offset=${criteria.offset}`, undefined, controller.signal).then(photos => ({photos,total:null,context:null,interpretation:""})) : criteria.query || criteria.personIds.length ? searchMedia({ search_context: criteria.searchContext ?? null, query: criteria.query, person_ids: criteria.personIds.length ? criteria.personIds : undefined, sort: criteria.sort, limit: PAGE_SIZE, offset: criteria.offset, media_type: criteria.mediaType || null, date_from: criteria.dateFrom || null, date_to: criteria.dateTo || null, country: criteria.country || null, trip_name: criteria.trip || null }, controller.signal).then((result) => ({ photos: result.results, total: result.total_count, context: result.search_context ?? null, interpretation: result.interpretation ?? "" })) : fetchRecentMedia(params, controller.signal).then((photos) => ({ photos, total: null, context: null, interpretation: "" }));
    task.then(({ photos, total: found, context, interpretation: understood }) => {
      if (controller.signal.aborted) return;
      const real = photos.filter((item) => !item.filename.startsWith("._"));
      setItems((old) => criteria.offset ? [...new Map([...old, ...real].map((item) => [item.id, item])).values()] : real);
      setSearchContext(context); setInterpretation(understood);
      setTotal(found); setHasMore(found !== null ? criteria.offset + PAGE_SIZE < found : photos.length === PAGE_SIZE);
    }).catch((failure) => { if (!controller.signal.aborted) { setError(errorMessage(failure)); setHasMore(false); } }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [criteria, section, retry, userAlbum]);
  const loadMore = useCallback(() => { if (!loading && hasMore && !error) setCriteria((old) => ({ ...old, offset: old.offset + PAGE_SIZE })); }, [loading, hasMore, error]);
  useEffect(() => {
    if (!sentinel.current || loading || !hasMore || !["photos", "trash", "custom"].includes(section) || error) return;
    const observer = new IntersectionObserver(([entry]) => { if (entry.isIntersecting) loadMore(); }, { root: mainRef.current, rootMargin: "500px" });
    observer.observe(sentinel.current); return () => observer.disconnect();
  }, [loadMore, loading, hasMore, section, error]);
  useEffect(() => {
    if (!albumSentinel.current || metadataLoading || albumLimit >= trips.length || (section !== "albums" && section !== "memories")) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) return;
      observer.disconnect();
      setAlbumLimit((value) => Math.min(value + 60, trips.length));
    }, { root: mainRef.current, rootMargin: "500px" });
    observer.observe(albumSentinel.current);
    return () => observer.disconnect();
  }, [albumLimit, metadataLoading, section, trips.length]);
  const update = (patch: Partial<Criteria>) => { setSection("photos"); setCriteria((old) => ({ ...old, ...patch, offset: 0 })); };
  const reset = () => { setTimelineYear(""); setMonth(""); setPanel(null); mainRef.current?.scrollTo({top:0}); setSection("photos"); setDraft(""); setCriteria(initialCriteria); setFiltersOpen(false); };
  const runSearch = (value: string) => {
    setPanel(null); const query = value.trim(); setDraft(query); setSearchFocused(false); setFiltersOpen(false); searchRef.current?.blur(); update({ query, personIds: [], personLabel: "", searchContext: /^(only|just|now|instead|also|what about|how about|same|those|these|and)\b/i.test(query) ? searchContext : null });
    if (query) { const next = [query, ...recentSearches.filter((old) => old !== query)].slice(0, 6); setRecentSearches(next); try { localStorage.setItem("photohunting:recent-searches", JSON.stringify(next)); } catch { /* Optional. */ } }
  };
  const showPersonPhotos = (person: PersonSummary) => {
    const label = person.name || "Unnamed person";
    setPanel(null); setSection("photos"); setDraft(""); setTimelineYear(""); setMonth("");
    setCriteria({ ...initialCriteria, personIds: [person.id], personLabel: label, sort: "newest" });
    mainRef.current?.scrollTo({ top: 0 });
  };
  const toggleFavourite = (item: MediaCard) => setFavourites((old) => old.some((value) => value.id === item.id) ? old.filter((value) => value.id !== item.id) : [item, ...old]);
  const selectYear = (year: number) => { setTimelineYear(String(year)); setMonth(""); update({ dateFrom: `${year}-01-01`, dateTo: `${year}-12-31` }); };
  const visible = section === "favourites" ? favourites : items;
  const groups = useMemo(() => {
    const result: DayGroup[] = [];
    for (const item of visible) {
      const key = item.date_taken?.slice(0, 10) || "unknown";
      let group = result[result.length - 1];
      if (!group || group.key !== key) { group = { key, month: labelDate(item.date_taken, { month: "long", year: "numeric" }), label: labelDate(item.date_taken), place: location(item), items: [] }; result.push(group); }
      group.items.push(item);
    }
    return result;
  }, [visible]);
  const openMemory = async (trip: TripSummary) => {
    memoryController.current?.abort(); const controller = new AbortController(); memoryController.current = controller;
    setMemoryLoading(trip.trip_name); setError("");
    try { const photos = (await fetchRecentMedia({ tripName: trip.trip_name, mediaType: "image", limit: 100 }, controller.signal)).filter((item) => !item.filename.startsWith("._")); if (!controller.signal.aborted) { if (photos.length) setViewer({ items: photos, id: photos[0].id, story: true, title: cleanTrip(trip.trip_name), tripName: trip.trip_name }); else setError("No photos are available in this memory yet."); } }
    catch (failure) { if (!controller.signal.aborted) setError(errorMessage(failure)); }
    finally { if (!controller.signal.aborted) setMemoryLoading(""); }
  };
  useEffect(() => { const controller = new AbortController(); photoOperation<{id:string;name:string;count:number}[]>("albums", undefined, controller.signal).then(setUserAlbums).catch(() => {}); return () => controller.abort(); }, [retry]);
  const selectPhoto = (photo: MediaCard, range = false) => {
    const pool = viewer?.items || visible;
    const from = pool.findIndex(p => p.id === selectionAnchor.current), to = pool.findIndex(p => p.id === photo.id);
    const batch = range && from >= 0 && to >= 0 ? pool.slice(Math.min(from,to), Math.max(from,to)+1) : [photo];
    setChosen(old => {
      if (!range && old.some(p => p.id === photo.id)) return old.filter(p => p.id !== photo.id);
      const next = [...new Map([...old,...batch].map(p => [p.id,p])).values()];
      if (next.length > 200) return old;
      return next;
    });
    selectionAnchor.current = photo.id;
  };
  const completeAction = (action: PhotoAction, ids: string[]) => {
    if (action === "trash" || action === "restore" || action === "permanent_delete") {
      setItems(old => old.filter(p => !ids.includes(p.id))); setFavourites(old => old.filter(p => !ids.includes(p.id))); setViewer(null); setChosen([]);
      setUndoIds(action === "trash" ? ids : []);
      if (action === "permanent_delete") setCriteria(old => ({ ...old, offset: 0 }));
    }
    setActionNotice(action === "trash" ? "Moved to Bin" : action === "restore" ? "Restored to library" : action === "permanent_delete" ? `${ids.length} item${ids.length === 1 ? "" : "s"} permanently deleted from disk` : "Added to album");
    setRetry(n => n + 1);
  };
  const openItem = (item: MediaCard) => setViewer({ items: visible, id: item.id, story: false, title: criteria.trip ? cleanTrip(criteria.trip) : "" });
  const showCollection = section === "albums" || section === "memories";
  const pageTitle = section === "people" ? "People" : section === "trash" ? "Bin" : section === "custom" ? userAlbum?.name || "Album" : section === "tags" ? "Explore tags" : section === "favourites" ? "Favourites" : section === "albums" ? "Albums" : section === "memories" ? "Memories" : criteria.personLabel ? `Photos of ${criteria.personLabel}` : criteria.query ? `Results for “${criteria.query}”` : criteria.trip ? cleanTrip(criteria.trip) : criteria.mediaType === "video" ? "Videos" : "Photos";

  const home = section === "photos" && !filtered;
  const yearIndex = Math.max(0, years.findIndex(y => (timelineYear || criteria.dateFrom).startsWith(String(y.year))));
  const monthly = useMemo(() => {
    const covers = new Map<string, TripSummary>();
    if (mobile && home) for (const trip of trips.slice(2)) {
      const key = trip.latest_date?.slice(0, 7);
      if (key && trip.cover && trip.count >= 5 && !covers.has(key)) covers.set(key, trip);
    }
    return covers;
  }, [mobile, home, trips]);
  const onTimelineScroll = () => {
    const main = mainRef.current;
    if (!mobile || !main || criteria.query || criteria.personIds.length || section !== "photos") return;
    const top = main.getBoundingClientRect().top;
    const group = Array.from(main.querySelectorAll<HTMLElement>(".phDayGroup")).find(el => el.getBoundingClientRect().bottom > top);
    setTimelineYear(group?.dataset.year || "");
    setMonth(group?.dataset.month || "");
    window.clearTimeout(hideMonth.current);
    hideMonth.current = window.setTimeout(() => setMonth(""), 1300);
  };
  return <div className={`photosApp ${collapsed ? "phCollapsed" : ""}`}>
    <a className="phSkipLink" href="#photo-library">Skip to photos</a>
    <header className="phTopBar" inert={panel === "nav"}>
      <div className="phBrand"><button className="phIconButton" type="button" onClick={() => mobile ? setPanel("nav") : setCollapsed((value) => !value)} aria-label={mobile ? "Main menu" : collapsed ? "Expand navigation" : "Collapse navigation"} aria-expanded={mobile ? panel === "nav" : !collapsed}><Icon name="menu" /></button><button className="phWordmark" type="button" onClick={reset}><img src="/photohunting-badge.png" alt="" width="34" height="34" /><span>Photo <b>Hunting</b></span></button>
        <button type="button" className="phMobileTitle" onClick={reset}>{criteria.query && section === "photos" ? "Search" : pageTitle}</button>
      </div>
      <form className={`phSearch ${panel === "search" ? "open" : ""}`} role="search" onSubmit={(event) => { event.preventDefault(); runSearch(draft); }}>
        {mobile ? <button className="phIconButton" type="button" aria-label="Close search" onClick={() => { setPanel(null); setDraft(criteria.query); setFiltersOpen(false); }}><Icon name="left" /></button> :
        <button className="phIconButton" type="submit" aria-label="Search library"><Icon name="search" /></button>}
        <input type="search" enterKeyHint="search" ref={searchRef} aria-label="Search photos and videos" placeholder={mobile ? "Ask about your photos" : 'Show me cat photos in Cuba'} value={draft} onChange={(event) => setDraft(event.target.value)} onFocus={() => setSearchFocused(true)} onBlur={() => setSearchFocused(false)} onKeyDown={(event) => { if (event.key === "Escape") { setSearchFocused(false); searchRef.current?.blur(); } }} />{draft ? <button className="phIconButton" type="button" aria-label="Clear search" onClick={() => { setDraft(""); update({ query: "" }); searchRef.current?.focus(); }}><Icon name="close" /></button> : <kbd>/</kbd>}<button className={`phIconButton ${filtersOpen ? "phActive" : ""}`} type="button" aria-label="Search filters" aria-expanded={filtersOpen} onClick={() => { setFiltersOpen((value) => !value); setSearchFocused(false); mainRef.current?.scrollTo({top:0}); }}><Icon name="filter" /></button>
        {searchFocused && !filtersOpen ? <div className="phSearchSuggestions"><p>{draft ? "Search your library" : recentSearches.length ? "Recent searches" : "Explore your memories"}</p>{(draft ? [draft] : recentSearches.length ? recentSearches : ["Hiking", "Sailing", "Japan"]).map((term) => <button key={term} type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => runSearch(term)}><Icon name={recentSearches.includes(term) ? "clock" : "search"} /><span>{term}</span></button>)}</div> : null}
      </form>
      <div className="phTopActions">
        {mobile && <button className="phIconButton" aria-label="Search" onClick={() => { setPanel("search"); requestAnimationFrame(() => searchRef.current?.focus()); }}><Icon name="search" /></button>}
        <button className="phIconButton" type="button" title="Play a slideshow" aria-label="Play a slideshow of these photos" disabled={!visible.some((item) => item.media_type === "image") || showCollection || section === "tags" || section === "people"} onClick={() => setViewer({ items: visible.filter((item) => item.media_type === "image"), id: visible.find((item) => item.media_type === "image")?.id || "", story: true, title: "Spotlight" })}><Icon name="play" /></button>{!mobile && <a className="phIconButton" href="/tv" title="Open TV mode" aria-label="Open TV mode"><Icon name="tv" /></a>}{mobile && <button type="button" className="phIconButton" aria-label="More options" aria-expanded={panel === "options"} onClick={() => setPanel(panel === "options" ? null : "options")}><Icon name="more" /></button>}
        <span className="phProfile" title="Your local photo library">F</span></div>
    </header>
    {(panel === "nav" || panel === "options") && <button type="button" className="phShade" aria-label="Dismiss menu" onClick={() => setPanel(null)} />}
    {panel === "options" && <div className="phMore">
      {section === "photos" && years.length > 0 && <label><Icon name="clock" />Jump to year
        <select aria-label="Jump to year" value={criteria.dateFrom.slice(0,4)} onChange={e => {
          if (e.target.value) selectYear(Number(e.target.value));
          else update({ dateFrom: "", dateTo: "" });
          setPanel(null);
        }}>
          <option value="">All dates</option>
          {years.map(y => <option key={y.year} value={y.year}>{y.year}</option>)}
        </select>
      </label>}
      <button type="button" onClick={() => { setCompact(!compact); setPanel(null); }}><Icon name="grid" />{compact ? "Larger photos" : "Smaller photos"}</button>
      <button type="button" onClick={() => { setFiltersOpen(true); setPanel(null); mainRef.current?.scrollTo({top:0}); }}><Icon name="filter" />Search filters</button>
      <a href="/tv"><Icon name="tv" />TV slideshow</a>
    </div>}
    <aside className={`phSidebar ${panel === "nav" ? "open" : ""}`} aria-label="Library navigation">
      {mobile && <div className="phDrawerTitle">Photo Hunting<button className="phIconButton" aria-label="Close menu" onClick={() => setPanel(null)}><Icon name="close" /></button></div>}
      <nav onClick={(event) => { if ((event.target as HTMLElement).closest("button,a")) { setPanel(null); setFiltersOpen(false); mainRef.current?.scrollTo({top:0}); } }}>
        <button type="button" className={section === "photos" && !criteria.mediaType ? "phNavItem selected" : "phNavItem"} onClick={reset} title="Photos"><Icon name="photos" /><span>Photos</span></button>
        <button type="button" className={`phNavItem ${section === "memories" ? "selected" : ""}`} onClick={() => setSection("memories")} title="Memories"><Icon name="spark" /><span>Memories</span></button>
        <div className="phNavDivider" /><p className="phNavCaption">Collections</p>
        <button type="button" className={`phNavItem ${section === "albums" ? "selected" : ""}`} onClick={() => setSection("albums")} title="Albums"><Icon name="albums" /><span>Albums</span></button>
        <button type="button" className={`phNavItem ${section === "favourites" ? "selected" : ""}`} onClick={() => setSection("favourites")} title="Favourites saved in this browser"><Icon name="star" /><span>Favourites</span></button>
        <a className="phNavItem" href="/places/" title="Places"><Icon name="pin" /><span>Places</span></a>
        <button type="button" className={`phNavItem ${section === "photos" && criteria.mediaType === "video" ? "selected" : ""}`} onClick={() => { setDraft(""); setCriteria({ ...initialCriteria, mediaType: "video" }); setSection("photos"); }} title="Videos"><Icon name="play" /><span>Videos</span></button>
        <button type="button" className={`phNavItem ${section === "tags" ? "selected" : ""}`} onClick={() => setSection("tags")} title="Explore tags"><Icon name="search" /><span>Explore tags</span></button>
        <button type="button" className={`phNavItem ${section === "people" ? "selected" : ""}`} onClick={() => setSection("people")} title="People"><Icon name="people" /><span>People</span></button>
        <button type="button" className={`phNavItem ${section === "trash" ? "selected" : ""}`} onClick={() => { setItems([]); setLoading(true); setCriteria(initialCriteria); setSection("trash"); }} title="Bin"><Icon name="trash" /><span>Bin</span></button>
        <a className="phNavItem" href="/tv" title="TV slideshow"><Icon name="tv" /><span>TV slideshow</span></a>
        {authEnabled && <a className="phNavItem" href="/auth/account" title="Account security"><Icon name="info" /><span>Account & sign out</span></a>}
      </nav><div className="phLibraryFooter"><div className="phNavDivider" /><Icon name="photos" /><strong>{stats ? count.format(stats.indexed_media) : "Your"} memories</strong><span>On your own photo drives</span><a href="/advanced/">Open advanced explorer</a></div></aside>
    <main id="photo-library" className="phMain" inert={panel === "nav" || panel === "options"} onScroll={onTimelineScroll} ref={mainRef}>
      {filtersOpen ? <form className="phFilters" onSubmit={(event: FormEvent<HTMLFormElement>) => { event.preventDefault(); const values = new FormData(event.currentTarget); update({ mediaType: String(values.get("mediaType") || ""), dateFrom: String(values.get("dateFrom") || ""), dateTo: String(values.get("dateTo") || ""), country: String(values.get("country") || "") }); setFiltersOpen(false); setPanel(null); }}><h2>Find a memory</h2><div><label>Type<select name="mediaType" defaultValue={criteria.mediaType}><option value="">Photos & videos</option><option value="image">Photos</option><option value="video">Videos</option></select></label><label>From<input type="date" name="dateFrom" defaultValue={criteria.dateFrom} /></label><label>To<input type="date" name="dateTo" defaultValue={criteria.dateTo} /></label><label>Country<input name="country" placeholder="Any country" defaultValue={criteria.country} /></label></div><footer><button className="phTextButton" type="button" onClick={reset}>Reset filters</button><button className="phPrimaryButton" type="submit">Show results</button></footer></form> : null}
      {section === "photos" && !filtered && trips.length > 0 ? <section className="phMemories" aria-label="Featured memories"><div className="phMemoryTrack" ref={storyRef}>{trips.slice(0, 10).map((trip) => <button className="phMemoryCard" key={trip.trip_name} type="button" onClick={() => openMemory(trip)} aria-label={`Play memory: ${cleanTrip(trip.trip_name)}`} disabled={Boolean(memoryLoading)}>{trip.cover ? <PhotoImage item={trip.cover} eager /> : null}<span className="phMemoryGradient" /><span className="phMemoryText"><strong>{memoryLoading === trip.trip_name ? "Opening memory…" : cleanTrip(trip.trip_name)}</strong><small>{labelDate(trip.latest_date, { month: "long", year: "numeric" })}</small></span><span className="phMemoryPlay"><Icon name="play" /></span></button>)}</div><button className="phMemoryNext phIconButton" type="button" aria-label="More memories" onClick={() => storyRef.current?.scrollBy({ left: mobile ? (storyRef.current?.clientWidth || 0) + 16 : 580, behavior: "smooth" })}><Icon name="right" /></button></section> : null}
      <div className={`phLibraryHeading ${home ? "phHomeHeading" : ""}`}><div><h1>{pageTitle}</h1><p>{section === "people" ? "Name faces to search photos by person. Names stay on this device." : section === "trash" ? "Select items to restore them or permanently delete their originals from disk. Permanent deletion cannot be undone." : section === "custom" ? "Your selected moments, together" : section === "tags" ? "Discover the people, places and details in your photos" : section === "favourites" ? "Saved on this browser" : showCollection ? `${count.format(trips.length)} trips and moments from your library` : (criteria.query || criteria.personIds.length) && total !== null ? `${count.format(total)} matches` : criteria.trip ? "A little trip down memory lane" : stats ? `${count.format(stats.indexed_images)} photos · ${count.format(stats.indexed_videos)} videos` : "Your memories, together"}</p></div><div className="phViewOptions">{["photos","custom","trash","favourites"].includes(section) && <button className="phTextButton" type="button" onClick={() => { if (visible.length) setChosen(visible.slice(0,200)); }}>Select photos</button>}{filtered && section !== "tags" && section !== "people" ? <button className="phTextButton" type="button" onClick={reset}>Clear filters</button> : null}{!showCollection && !(["tags", "people", "trash", "custom"].includes(section)) ? <><button className="phIconButton" type="button" aria-label={compact ? "Larger photos" : "Smaller photos"} title={compact ? "Larger photos" : "Smaller photos"} aria-pressed={compact} onClick={() => setCompact((value) => !value)}><Icon name="grid" /></button>{(criteria.query || criteria.personIds.length) && section === "photos" ? <label className="phDateJump"><span className="srOnly">Sort search results</span><select aria-label="Sort search results" value={criteria.sort} onChange={(event) => update({ sort: event.target.value as Criteria["sort"] })}><option value="newest">Newest first</option><option value="oldest">Oldest first</option><option value="relevance">Relevance</option></select></label> : null}<label className="phDateJump"><Icon name="clock" /><span className="srOnly">Jump to year</span><select aria-label="Jump to year" value={criteria.dateFrom && criteria.dateFrom.slice(0, 4) === criteria.dateTo.slice(0, 4) ? criteria.dateFrom.slice(0, 4) : ""} onChange={(event) => { if (event.target.value) selectYear(Number(event.target.value)); else update({ dateFrom: "", dateTo: "" }); }}><option value="">All dates</option>{years.map((year) => <option key={year.year} value={year.year}>{year.year}</option>)}</select></label></> : null}</div></div>
      {filtered && section !== "tags" && section !== "people" ? <div className="phFilterChips">{criteria.query ? <button type="button" onClick={() => { setDraft(""); update({ query: "" }); }}>“{criteria.query}” <Icon name="close" /></button> : null}{criteria.personIds.length ? <button type="button" onClick={() => update({ personIds: [], personLabel: "" })}>{criteria.personLabel || "Person"} <Icon name="close" /></button> : null}{criteria.trip ? <button type="button" onClick={() => update({ trip: "" })}>{cleanTrip(criteria.trip)} <Icon name="close" /></button> : null}{criteria.dateFrom || criteria.dateTo ? <button type="button" onClick={() => update({ dateFrom: "", dateTo: "" })}>{criteria.dateFrom || "Any date"} – {criteria.dateTo || "Now"} <Icon name="close" /></button> : null}{criteria.country ? <button type="button" onClick={() => update({ country: "" })}>{criteria.country} <Icon name="close" /></button> : null}{criteria.mediaType ? <button type="button" onClick={() => update({ mediaType: "" })}>{criteria.mediaType === "image" ? "Photos" : "Videos"} <Icon name="close" /></button> : null}</div> : null}
      {error || (showCollection && metadataError) ? <div className="phNotice" role="alert"><Icon name="info" /><span>{error || metadataError}</span><button type="button" className="phTextButton" onClick={() => setRetry((n) => n + 1)}>Try again</button></div> : null}
      {section === "people" ? <PeopleExplorer onShowPhotos={showPersonPhotos} /> : section === "tags" ? <TagExplorer onSearch={word => { setCriteria(initialCriteria); runSearch(word); }} onOpen={(photo, photos) => setViewer({ items: photos, id: photo.id, story: false, title: "Explore tags" })} /> : showCollection ? <>{userAlbums.length > 0 && <section className="phUserAlbums" aria-label="Your albums"><h2>Your albums</h2>{userAlbums.map(album => <button className="phUserAlbum" key={album.id} type="button" onClick={() => { setItems([]); setLoading(true); setCriteria(initialCriteria); setUserAlbum(album); setSection("custom"); }}><Icon name="albums" /><strong>{album.name}</strong><span>{count.format(album.count)} items</span></button>)}</section>}<div className="phAlbumGrid">{metadataLoading ? Array.from({ length: 8 }, (_, n) => <div className="phAlbumSkeleton" key={n} />) : trips.slice(0, albumLimit).map((trip) => <article className="phAlbum" key={trip.trip_name}><button className="phAlbumCover" type="button" onClick={() => section === "memories" ? openMemory(trip) : update({ trip: trip.trip_name, query: "", dateFrom: "", dateTo: "" })}>{trip.cover ? <PhotoImage item={trip.cover} /> : <Icon name="albums" />}{section === "memories" ? <span className="phMemoryPlay"><Icon name="play" /></span> : null}</button><h2>{cleanTrip(trip.trip_name)}</h2><p>{count.format(trip.count)} photos · {labelDate(trip.latest_date, { month: "short", year: "numeric" })}</p><button className="phTextButton" type="button" disabled={Boolean(memoryLoading)} onClick={() => section === "memories" ? update({ trip: trip.trip_name, query: "", dateFrom: "", dateTo: "" }) : openMemory(trip)}>{memoryLoading === trip.trip_name ? "Opening…" : section === "memories" ? "Browse photos" : "Play memory"}</button></article>)}</div>{!metadataLoading ? <div className="phLoadMore" ref={albumSentinel} role="status"><span>{albumLimit < trips.length ? `Showing ${count.format(Math.min(albumLimit, trips.length))} of ${count.format(trips.length)} · Scroll for more` : `All ${count.format(trips.length)} albums shown`}</span></div> : null}</> : <>
      {interpretation && section === "photos" ? <p className="phSearchInterpretation" role="status">{interpretation}<span> · Try “only 2024” or “what about dogs”</span></p> : null}
        {loading && !items.length && section !== "favourites" ? <div className="phGridSkeleton" aria-label="Loading your photos" aria-busy="true">{Array.from({ length: 18 }, (_, n) => <div key={n} />)}</div> : null}
        {!visible.length && !loading && !error ? <div className="phEmpty"><Icon name={section === "favourites" ? "star" : "search"} /><h2>{section === "trash" ? "Bin is empty" : section === "favourites" ? "Keep your favourites close" : "No photos found"}</h2><p>{section === "trash" ? "Items you move to Bin will appear here and can be restored." : section === "favourites" ? "Tap the star on a photo to save it here. Favourites stay in this browser." : "Try another place, a broader date range, or a different description."}</p>{section !== "favourites" ? <button className="phPrimaryButton" type="button" onClick={reset}>Back to all photos</button> : null}</div> : null}
        {groups.map((group, n) => {
          const first = n === 0 || groups[n - 1].month !== group.month;
          const highlight = first && monthly.get(group.key.slice(0, 7));
          return <section className="phDayGroup" data-month={group.month} data-year={group.key.slice(0,4)} key={`${group.key}-${n}`} aria-label={group.label}>{first && !criteria.query ? <h2 className="phMonthHeading">{group.month}</h2> : null}
          {highlight && highlight.cover && <button className="phHighlight" type="button" onClick={() => openMemory(highlight)} disabled={!!memoryLoading}>
            <PhotoImage item={highlight.cover} />
            <span className="phMemoryGradient" />
            <span className="phMemoryText"><strong>{cleanTrip(highlight.trip_name)}</strong><small>{count.format(highlight.count)} photos</small></span>
          </button>}
          <div className="phDayHeading"><button className="phDaySelect" type="button" aria-label={`${group.items.every(photo => chosenIds.has(photo.id)) ? "Deselect" : "Select"} all photos from ${group.label}`} aria-pressed={group.items.every(photo => chosenIds.has(photo.id))} onClick={() => setChosen(old => { const ids = new Set(old.map(photo => photo.id)); const dayIds = new Set(group.items.map(photo => photo.id)); return group.items.every(photo => ids.has(photo.id)) ? old.filter(photo => !dayIds.has(photo.id)) : [...new Map([...old,...group.items].map(photo => [photo.id,photo])).values()].slice(0,200); })}><Icon name="check" /></button><h3>{group.label}</h3>{group.place ? <span>{group.place}</span> : null}</div><PhotoMosaic items={group.items} compact={compact} favourites={favouriteIds} onOpen={openItem} onFavourite={toggleFavourite} selectedIds={chosenIds} onSelect={selectPhoto} /></section>; })}
        {["photos", "trash", "custom"].includes(section) ? <div className="phLoadMore" ref={sentinel} aria-live="polite">{loading && items.length ? <span>Loading more memories…</span> : hasMore ? <button className="phTextButton" type="button" onClick={loadMore}>Load more photos</button> : visible.length ? <span>{filtered ? "You’re all caught up in this view" : "You’ve reached the beginning of your library"}</span> : null}</div> : null}
      </>}
      {!filtered && section === "photos" && words.length ? <div className="phExploreTags"><span>Explore your library</span>{words.slice(0, 8).map((word) => <button key={word.word} type="button" onClick={() => runSearch(word.word)}>{word.word}</button>)}</div> : null}
    </main>
    {section === "photos" && years.length > 0 && !criteria.query && !criteria.personIds.length ? <aside className="phTimelineRail" aria-label="Photo timeline"><span className="phRailCurrent">{criteria.dateFrom ? criteria.dateFrom.slice(0, 4) : "Timeline"}</span><div className="phYearLinks">{years.map((year) => <button className={criteria.dateFrom.startsWith(String(year.year)) ? "active" : ""} type="button" key={year.year} onClick={() => selectYear(year.year)} title={`${year.year} · ${count.format(year.count)} photos`}>{year.year}</button>)}</div><label className="phScrubber"><span className="srOnly">Scrub through years</span><input type="range" min="0" max={Math.max(0, years.length - 1)} value={scrubIndex} onChange={(event) => setScrubIndex(Number(event.target.value))} onPointerUp={() => { if (years[scrubIndex]) selectYear(years[scrubIndex].year); }} onKeyUp={(event) => { if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key) && years[scrubIndex]) selectYear(years[scrubIndex].year); }} aria-valuetext={String(years[scrubIndex]?.year || "")} title={String(years[scrubIndex]?.year || "")} /></label></aside> : null}
    {mobile && section === "photos" && !criteria.query && !criteria.personIds.length && years.length > 0 && !panel && !filtersOpen &&
      <aside className={`phMobileTimeline ${month || dragYear !== null ? "visible" : ""}`} aria-label="Jump through years">
        <output>{dragYear !== null ? years[dragYear]?.year : month}</output>
        <div aria-hidden="true">{years.filter((_,i) => i % Math.ceil(years.length / 8) === 0).map(y => <span key={y.year}>{y.year}</span>)}</div>
        <input type="range" aria-label="Jump to year" min={0} max={years.length - 1} value={dragYear ?? yearIndex}
          aria-valuetext={String(years[dragYear ?? yearIndex]?.year)}
          onChange={e => setDragYear(Number(e.target.value))}
          onPointerCancel={() => setDragYear(null)}
          onPointerDown={e => e.currentTarget.setPointerCapture(e.pointerId)}
          onPointerUp={e => { selectYear(years[Number(e.currentTarget.value)].year); setDragYear(null); }}
          onKeyUp={e => { if (dragYear !== null) { selectYear(years[dragYear].year); setDragYear(null); } }} />
      </aside>}
    {chosen.length > 0 && <div className="phSelectionBar" role="toolbar" aria-label="Selected photo actions">
      <button className="phIconButton" type="button" aria-label="Clear selection" onClick={() => setChosen([])}><Icon name="close" /></button>
      <strong>{chosen.length} selected</strong>
      <button className="phTextButton" type="button" onClick={() => setChosen([...new Map([...chosen,...visible].map(p => [p.id,p])).values()].slice(0,200))}>Select loaded</button>
      <span className="phSelectionSpacer" />
      {section !== "trash" && <button className="phIconButton" type="button" aria-label="Add selected photos to favourites" onClick={() => { setFavourites(old => [...new Map([...old,...chosen].map(p => [p.id,p])).values()]); setActionNotice("Added to favourites in this browser"); }}><Icon name="star" /></button>}
      {section !== "trash" && <button className="phIconButton" type="button" aria-label="Add selected photos to album" onClick={() => setActionDialog({action:"album",items:chosen})}><Icon name="plus" /></button>}
      <button className="phIconButton" type="button" aria-label="Share selected photos" onClick={() => setActionDialog({action:"share",items:chosen})}><Icon name="share" /></button>
      <a className="phIconButton" href={selectionDownloadUrl(chosen.map(p=>p.id))} download aria-label="Download selected originals"><Icon name="download" /></a>
      <button className="phIconButton" type="button" aria-label={section === "trash" ? "Restore selected photos" : "Move selected photos to Bin"} onClick={() => setActionDialog({action:section === "trash" ? "restore" : "trash",items:chosen})}><Icon name={section === "trash" ? "undo" : "trash"} /></button>
      {section === "trash" && <button className="phDangerButton" type="button" onClick={() => setActionDialog({action:"permanent_delete",items:chosen})}>Delete permanently</button>}
    </div>}
    {actionNotice && <div className="phActionToast" role="status"><span>{actionNotice}</span>{undoIds.length > 0 && <button className="phTextButton" type="button" onClick={async () => { try { await photoOperation("batch",{ids:undoIds,action:"restore"}); completeAction("restore",undoIds); } catch(e) { setActionNotice(errorMessage(e)); } }}>Undo</button>}<button className="phTextButton" type="button" aria-label="Dismiss notification" onClick={() => { setActionNotice(""); setUndoIds([]); }}>×</button></div>}
    {actionDialog && <PhotoActionDialog {...actionDialog} onClose={() => setActionDialog(null)} onDone={completeAction} />}
    {editing && <PhotoEditor item={editing} onClose={() => setEditing(null)} />}
    {viewer?.items.length ? <PhotoViewer key={viewer.id} {...viewer} initialId={viewer.id} albums={trips} selectedIds={chosenIds} onSelect={selectPhoto} inTrash={section === "trash"} onAction={(action,photos) => setActionDialog({action,items:photos})} onEdit={setEditing} favourites={favouriteIds} onFavourite={toggleFavourite} onClose={() => setViewer(null)} onSearchTag={(tag) => { setViewer(null); runSearch(tag); }} /> : null}
  </div>;
}
