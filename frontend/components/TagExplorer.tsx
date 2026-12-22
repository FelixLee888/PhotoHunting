"use client";

import dynamic from "next/dynamic";
import { useEffect, useMemo, useRef, useState } from "react";
import { fetchWordCloud, mediaPreviewUrl, searchMedia } from "../lib/api";
import type { MediaCard, WordCloudEntry } from "../lib/types";

const TagConstellation = dynamic(() => import("./TagConstellation"), { ssr: false, loading: () => <p className="phTagCanvasLoading">Preparing your tag cloud…</p> });
const number = new Intl.NumberFormat();

export function TagExplorer({ onSearch, onOpen }: { onSearch: (word: string) => void; onOpen: (photo: MediaCard, items: MediaCard[]) => void }) {
  const previewRef = useRef<HTMLElement>(null);
  const selectTag = (word: string) => {
    setSelected(word);
    requestAnimationFrame(() => {
      const preview = previewRef.current;
      if (!preview) return;
      const bounds = preview.getBoundingClientRect();
      if (bounds.top < 80 || bounds.bottom > window.innerHeight) preview.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
    });
  };
  const [words, setWords] = useState<WordCloudEntry[]>([]);
  const [filter, setFilter] = useState("");
  const [selected, setSelected] = useState("");
  const [photos, setPhotos] = useState<MediaCard[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [error, setError] = useState("");
  const [previewError, setPreviewError] = useState("");
  const [retry, setRetry] = useState(0);
  const [view, setView] = useState<"cloud" | "list">("cloud");
  const [reset, setReset] = useState(0);
  useEffect(() => {
    const controller = new AbortController(); setLoading(true); setError("");
    fetchWordCloud({ limit: 300, mediaType: "image" }, controller.signal).then(setWords)
      .catch(e => { if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Tags could not be loaded."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [retry]);
  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController(); setPreviewLoading(true); setPreviewError(""); setPhotos([]);
    searchMedia({ query: selected, media_type: "image", sort: "newest", limit: 8, offset: 0 }, controller.signal)
      .then(result => { if (!controller.signal.aborted) { setPhotos(result.results); setTotal(result.total_count); } })
      .catch(e => { if (!controller.signal.aborted) setPreviewError(e instanceof Error ? e.message : "Preview could not be loaded."); })
      .finally(() => { if (!controller.signal.aborted) setPreviewLoading(false); });
    return () => controller.abort();
  }, [selected, retry]);
  const filtered = useMemo(() => words.filter(entry => entry.word.toLocaleLowerCase().includes(filter.trim().toLocaleLowerCase())), [words, filter]);
  const cloudWords = useMemo(() => filtered.slice(0, 64), [filtered]);
  return <section className="phTagExplorer" aria-label="Tag explorer">
    <div className="phTagToolbar"><label className="phTagSearch"><span className="srOnly">Find a tag</span><input type="search" placeholder="Find a tag…" aria-label="Find a tag" value={filter} onChange={e => setFilter(e.target.value)} /></label><div className="phTagView" aria-label="Tag display"><button type="button" aria-pressed={view === "cloud"} onClick={() => setView("cloud")}>3D cloud</button><button type="button" aria-pressed={view === "list"} onClick={() => setView("list")}>List</button></div></div>
    {loading ? <div className="phTagMessage" role="status">Loading tags from your photos…</div> : error ? <div className="phNotice" role="alert">{error}<button type="button" className="phTextButton" onClick={() => setRetry(n => n + 1)}>Try again</button></div> : !filtered.length ? <div className="phTagMessage">{words.length ? "No tags match. Try another word." : "Tags will appear as your photos are analysed."}</div> : <>
      <div className={`phTagWorkspace ${view === "list" ? "listView" : ""}`}>
        {view === "cloud" && <div className="phTagUniverse"><div className="phTagUniverseHeading"><span>YOUR LIBRARY, CONNECTED</span><button className="phTextButton" type="button" onClick={() => setReset(n => n + 1)}>Reset view</button></div><TagConstellation words={cloudWords} selected={selected} onSelect={selectTag} reset={reset} /><div className="phTagLegend"><span>Drag to rotate · Pinch or scroll to zoom</span><small>Larger tags appear in more photos · Top {Math.min(64, filtered.length)} shown</small></div></div>}
        <aside ref={previewRef} className="phTagPreview" aria-label="Selected tag photos">{selected ? <><span className="phTagEyebrow">EXPLORE A LITTLE FURTHER</span><h2>{selected}</h2><p aria-live="polite">{previewLoading ? "Finding your photos…" : previewError ? "Preview unavailable" : `${number.format(total)} matches · newest first`}</p>{previewError ? <div role="alert">{previewError}<button className="phTextButton" type="button" onClick={() => setRetry(n => n + 1)}>Retry preview</button></div> : <div className="phTagPhotoGrid">{photos.map(photo => <button type="button" key={photo.id} aria-label={`Open ${photo.filename}`} onClick={() => onOpen(photo, photos)}><img src={photo.thumbnail_url || mediaPreviewUrl(photo.id)} alt={photo.caption || photo.filename} loading="lazy" onError={e => { e.currentTarget.style.visibility = "hidden"; }} /></button>)}</div>}<button type="button" className="phPrimaryButton" onClick={() => onSearch(selected)}>View all photos</button></> : <div className="phTagInvitation"><span aria-hidden="true">✧</span><h2>Follow your curiosity</h2><p>Select a tag to preview the moments behind it.</p><div>{words.slice(0, 4).map(word => <button className="phTextButton" key={word.word} type="button" onClick={() => selectTag(word.word)}>{word.word} ↗</button>)}</div></div>}</aside>
      </div>
      <div className="phTagDirectory"><div><h2>{filter ? "Matching tags" : "Browse tags"}</h2><p>{number.format(filtered.length)} of the most frequent words from tags, objects and photo descriptions</p></div><div className="phTagChips">{filtered.map(word => <button type="button" key={word.word} aria-pressed={selected === word.word} onClick={() => { selectTag(word.word); }}><span>{word.word}</span><small>{number.format(word.count)}</small></button>)}</div></div>
    </>}
  </section>;
}
