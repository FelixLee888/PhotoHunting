"use client";
import { useEffect, useRef, useState } from "react";
import { photoOperation } from "../lib/api";
import type { MediaCard } from "../lib/types";

export type PhotoAction = "trash" | "restore" | "album" | "share";
export function PhotoActionDialog({ action, items, onClose, onDone }: { action: PhotoAction; items: MediaCard[]; onClose: () => void; onDone: (action: PhotoAction, ids: string[]) => void }) {
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const [name, setName] = useState("");
  const [albums, setAlbums] = useState<{id:string;name:string}[]>([]);
  const [notice, setNotice] = useState("");
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement;
    ref.current?.querySelector<HTMLElement>('input,button')?.focus();
    const controller = new AbortController();
    if (action === "album") photoOperation<{id:string;name:string}[]>("albums", undefined, controller.signal).then(setAlbums).catch(() => {});
    return () => { controller.abort(); previous?.focus(); };
  }, [action]);
  const perform = async () => {
    setBusy(true); setError("");
    try {
      const ids = items.map(item => item.id);
      if (action === "album") await photoOperation("albums", {ids, name});
      else await photoOperation("batch", {ids, action});
      onDone(action, ids); onClose();
    } catch (e) { setError(e instanceof Error ? e.message : "Could not complete the operation."); } finally { setBusy(false); }
  };
  const links = items.map(item => `${window.location.origin}/?photo=${encodeURIComponent(item.id)}`).join("\n");
  return <div className="phActionShade" onKeyDown={e => { e.stopPropagation(); if (e.key === "Escape" && !busy) onClose(); }}><section className="phActionDialog" ref={ref} role="dialog" aria-modal="true" aria-labelledby="phActionTitle" onKeyDown={e => {
    if (e.key !== "Tab") return;
    const elements = Array.from(e.currentTarget.querySelectorAll<HTMLElement>('button:not(:disabled),input,textarea,a[href]'));
    const first = elements[0], last = elements[elements.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
  }}><h2 id="phActionTitle">{action === "trash" ? `Move ${items.length} item${items.length === 1 ? "" : "s"} to Bin?` : action === "restore" ? "Restore from Bin?" : action === "album" ? "Add to album" : "Share photos"}</h2>
  {action === "trash" && <p>These items will be hidden from your library and map. You can restore them from Bin at any time. Original files stay on your photo drive.</p>}
  {action === "restore" && <p>The selected items will return to your library.</p>}
  {action === "album" && <label>Album name<input autoComplete="off" list="phAlbumNames" aria-label="Album name" value={name} maxLength={160} placeholder="Choose an existing album or create one" onChange={e => setName(e.target.value)} /><datalist id="phAlbumNames">{albums.map(album => <option key={album.id} value={album.name} />)}</datalist></label>}
  {action === "share" && <><p>Share links with people who can access your PhotoHunting site. They’ll need to sign in when protection is enabled.</p><textarea aria-label="Photo links" readOnly value={links} /><button className="phTextButton" type="button" onClick={async () => { try { await navigator.clipboard.writeText(links); setNotice("Links copied"); } catch { setNotice("Select and copy the links above."); } }}>Copy links</button>{typeof navigator.share === "function" && <button className="phTextButton" type="button" onClick={async () => { try { await navigator.share({title:"PhotoHunting",text:links}); } catch (e) { if (!(e instanceof DOMException && e.name === "AbortError")) setNotice("Select and copy the links above."); } }}>Share…</button>}<p role="status">{notice}</p></>}
  {error && <p role="alert" className="phNotice">{error}</p>}
  <footer><button className="phTextButton" type="button" onClick={onClose} disabled={busy}>{action === "share" ? "Done" : "Cancel"}</button>{action !== "share" && <button className={action === "trash" ? "phDangerButton" : "phPrimaryButton"} type="button" onClick={perform} disabled={busy || (action === "album" && !name.trim())}>{busy ? "Working…" : action === "trash" ? "Move to Bin" : action === "restore" ? "Restore" : "Add to album"}</button>}</footer>
  </section></div>;
}
