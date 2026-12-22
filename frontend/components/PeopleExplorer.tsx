"use client";

import { useCallback, useEffect, useState, type CSSProperties, type FormEvent } from "react";
import { deletePerson, fetchPeople, mediaPreviewUrl, mergePeople, renamePerson } from "../lib/api";
import type { PersonSummary } from "../lib/types";

const PEOPLE_PAGE_SIZE = 120;
const count = new Intl.NumberFormat();
type Scope = "named" | "people" | "all";

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong. Please try again.";
}

function expandedBbox(bbox: number[] | undefined): [number, number, number, number] | null {
  if (!bbox || bbox.length !== 4 || bbox.some((value) => !Number.isFinite(value))) return null;
  const [rawX, rawY, rawWidth, rawHeight] = bbox;
  if (rawWidth <= 0 || rawHeight <= 0) return null;
  const pad = Math.max(rawWidth, rawHeight) * 0.4;
  const left = Math.max(0, rawX - pad / 2);
  const top = Math.max(0, rawY - pad / 2);
  const right = Math.min(1, rawX + rawWidth + pad / 2);
  const bottom = Math.min(1, rawY + rawHeight + pad / 2);
  if (right <= left || bottom <= top) return null;
  return [left, top, right - left, bottom - top];
}

function personFaceStyle(person: PersonSummary): CSSProperties | undefined {
  if (!person.cover_media_id) return undefined;
  const bbox = expandedBbox(person.cover_bbox);
  if (!bbox) return undefined;
  const [x, y, width, height] = bbox;
  const safeWidth = Math.min(1, Math.max(0.02, width));
  const safeHeight = Math.min(1, Math.max(0.02, height));
  const positionX = safeWidth >= 0.999 ? 50 : Math.min(100, Math.max(0, (x / (1 - safeWidth)) * 100));
  const positionY = safeHeight >= 0.999 ? 50 : Math.min(100, Math.max(0, (y / (1 - safeHeight)) * 100));
  return {
    backgroundImage: `url(${mediaPreviewUrl(person.cover_media_id)})`,
    backgroundSize: `${100 / safeWidth}% ${100 / safeHeight}%`,
    backgroundPosition: `${positionX}% ${positionY}%`,
  };
}

function PersonFace({ person }: { person: PersonSummary }) {
  const [failed, setFailed] = useState(false);
  const style = personFaceStyle(person);
  useEffect(() => setFailed(false), [person.id, person.cover_media_id]);
  if (!person.cover_media_id || !style || failed) {
    return <span className="phPersonFace phPersonFaceEmpty" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M22 21v-2a4 4 0 0 0-3-3.87 M16 3.13a4 4 0 0 1 0 7.75" /></svg></span>;
  }
  return (
    <span className="phPersonFace" style={style} aria-hidden="true">
      <img src={mediaPreviewUrl(person.cover_media_id)} alt="" loading="lazy" decoding="async" onError={() => setFailed(true)} />
    </span>
  );
}

export function PeopleExplorer({ onShowPhotos }: { onShowPhotos: (person: PersonSummary) => void }) {
  const [people, setPeople] = useState<PersonSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [namedTotal, setNamedTotal] = useState(0);
  const [unnamedTotal, setUnnamedTotal] = useState(0);
  const [scope, setScope] = useState<Scope>("people");
  const [queryDraft, setQueryDraft] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [reloading, setReloading] = useState(0);
  const [error, setError] = useState("");
  const [actionError, setActionError] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [nameDraft, setNameDraft] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [mergeSource, setMergeSource] = useState<PersonSummary | null>(null);
  const [notice, setNotice] = useState("");

  const queryParams = useCallback((offset: number) => ({
    namedOnly: scope === "named",
    minFaces: scope === "people" ? 2 : 1,
    q: appliedQuery || undefined,
    limit: PEOPLE_PAGE_SIZE,
    offset,
  }), [scope, appliedQuery]);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    fetchPeople(queryParams(0), controller.signal)
      .then((payload) => {
        if (controller.signal.aborted) return;
        setPeople(payload.people);
        setTotal(payload.total);
        setNamedTotal(payload.named_total);
        setUnnamedTotal(payload.unnamed_total);
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setError(errorMessage(failure));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [queryParams, reloading]);

  const reload = useCallback(() => setReloading((value) => value + 1), []);

  const loadMore = async () => {
    if (loadingMore || people.length >= total) return;
    setLoadingMore(true);
    setError("");
    try {
      const payload = await fetchPeople(queryParams(people.length));
      setPeople((old) => [...new Map([...old, ...payload.people].map((person) => [person.id, person])).values()]);
      setTotal(payload.total);
      setNamedTotal(payload.named_total);
      setUnnamedTotal(payload.unnamed_total);
    } catch (failure) {
      setError(errorMessage(failure));
    } finally {
      setLoadingMore(false);
    }
  };

  const applySearch = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setAppliedQuery(queryDraft.trim());
    setMergeSource(null);
  };

  const selectScope = (next: Scope) => {
    setScope(next);
    setMergeSource(null);
    setEditingId(null);
    setActionError("");
  };

  const startEditing = (person: PersonSummary) => {
    setEditingId(person.id);
    setNameDraft(person.name || "");
    setActionError("");
    setNotice("");
    setMergeSource(null);
  };

  const submitName = async (event: FormEvent<HTMLFormElement>, person: PersonSummary) => {
    event.preventDefault();
    if (busyId) return;
    setBusyId(person.id);
    setActionError("");
    setNotice("");
    try {
      const cleaned = nameDraft.trim() || null;
      await renamePerson(person.id, cleaned);
      setEditingId(null);
      setNotice(cleaned ? `Named ${cleaned}` : `Removed name from ${person.name || "person"}`);
      reload();
    } catch (failure) {
      setActionError(errorMessage(failure));
    } finally {
      setBusyId(null);
    }
  };

  const mergeInto = async (target: PersonSummary, source: PersonSummary) => {
    if (busyId) return;
    const sourceLabel = source.name || "this unnamed person";
    const targetLabel = target.name || "this unnamed person";
    if (!window.confirm(`Merge ${sourceLabel} into ${targetLabel}? Their photos stay unchanged; duplicate face clusters are combined.`)) return;
    setBusyId(target.id);
    setActionError("");
    setNotice("");
    try {
      const merged = await mergePeople(target.id, source.id);
      setMergeSource(null);
      setEditingId(null);
      setNotice(`Merged ${sourceLabel} into ${merged.name || targetLabel}`);
      reload();
    } catch (failure) {
      setActionError(errorMessage(failure));
    } finally {
      setBusyId(null);
    }
  };

  const removePerson = async (person: PersonSummary) => {
    if (busyId) return;
    const label = person.name || "this unnamed person";
    if (!window.confirm(`Delete ${label}? The face detections in their ${count.format(person.media_count)} ${person.media_count === 1 ? "photo" : "photos"} will also be removed from People. Photos themselves are not deleted.`)) return;
    setBusyId(person.id);
    setActionError("");
    setNotice("");
    try {
      await deletePerson(person.id);
      if (mergeSource?.id === person.id) setMergeSource(null);
      if (editingId === person.id) setEditingId(null);
      setNotice(`Deleted ${label}`);
      reload();
    } catch (failure) {
      setActionError(errorMessage(failure));
    } finally {
      setBusyId(null);
    }
  };

  const scopeOptions: { id: Scope; label: string }[] = [
    { id: "people", label: "Suggested" },
    { id: "named", label: `Named (${count.format(namedTotal)})` },
    { id: "all", label: `All faces (${count.format(namedTotal + unnamedTotal)})` },
  ];

  return <section className="phPeople" aria-label="People in your library">
    <div className="phPeopleToolbar">
      <form className="phPersonSearch" onSubmit={applySearch} role="search">
        <input type="search" value={queryDraft} onChange={(event) => setQueryDraft(event.target.value)} placeholder="Search named people" aria-label="Search named people" />
        <button className="phPrimaryButton" type="submit">Search</button>
        {appliedQuery ? <button className="phTextButton" type="button" onClick={() => { setQueryDraft(""); setAppliedQuery(""); }}>Clear</button> : null}
      </form>
      <div className="phPersonScopes" role="group" aria-label="People shown">
        {scopeOptions.map((option) => <button key={option.id} type="button" aria-pressed={scope === option.id} onClick={() => selectScope(option.id)}>{option.label}</button>)}
      </div>
    </div>
    <p className="phPeopleHint">Faces are grouped locally on this Mac. Assign a name to make a person searchable in your photo search, or select a face to view that person’s photos. Names are never guessed automatically.</p>
    <div className="phPeopleSummary" aria-live="polite">
      <span>{loading ? "Loading people…" : `${count.format(total)} ${total === 1 ? "person" : "people"} shown`}</span>
      {namedTotal > 0 ? <span>{count.format(namedTotal)} named</span> : null}
      {scope === "people" ? <span>Includes everyone with 2 or more faces, plus all named people</span> : null}
    </div>
    {mergeSource ? <div className="phPeopleMergeBanner" role="status">
      <span>Merge <strong>{mergeSource.name || "unnamed person"}</strong> into another person. Choose “Merge into this” on the card that should keep the name.</span>
      <button className="phTextButton" type="button" onClick={() => setMergeSource(null)}>Cancel merge</button>
    </div> : null}
    {notice ? <div className="phPersonNotice" role="status">{notice}<button className="phTextButton" type="button" onClick={() => setNotice("")}>Dismiss</button></div> : null}
    {error || actionError ? <div className="phNotice" role="alert"><span>{actionError || error}</span><button className="phTextButton" type="button" onClick={() => { setError(""); setActionError(""); reload(); }}>Try again</button></div> : null}
    {loading && !people.length ? <div className="phPeopleGrid" aria-hidden="true">{Array.from({ length: 8 }, (_, index) => <div className="phPersonSkeleton" key={index} />)}</div> : null}
    {!loading && !error && !people.length ? <div className="phEmpty">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M22 21v-2a4 4 0 0 0-3-3.87 M16 3.13a4 4 0 0 1 0 7.75" /></svg>
      <h2>{appliedQuery ? "No named people match" : scope === "named" ? "No named people yet" : "No faces found yet"}</h2>
      <p>{appliedQuery ? "Try a different name, or clear the search to see everyone." : scope === "named" ? "Open Suggested or All faces, choose a person, and assign a name." : "People appear here after images are analyzed or the face backfill finishes."}</p>
      {scope === "named" && !appliedQuery ? <button className="phPrimaryButton" type="button" onClick={() => selectScope("people")}>Browse suggested people</button> : null}
    </div> : null}
    {people.length ? <div className="phPeopleGrid">
      {people.map((person) => {
        const editing = editingId === person.id;
        const busy = busyId === person.id;
        const isMergeSource = mergeSource?.id === person.id;
        return <article className={`phPersonCard ${isMergeSource ? "phPersonMergeSource" : ""}`} key={person.id}>
          <button className="phPersonCover" type="button" onClick={() => onShowPhotos(person)} disabled={editing} aria-label={`View photos of ${person.name || "unnamed person"}`}>
            <PersonFace person={person} />
          </button>
          <div className="phPersonBody">
            {editing ? <form className="phPersonNameForm" onSubmit={(event) => submitName(event, person)}>
              <input autoFocus value={nameDraft} onChange={(event) => setNameDraft(event.target.value)} maxLength={80} placeholder="Person’s name" aria-label={`Name for ${person.name || "unnamed person"}`} />
              <small>Leave empty and save to remove the name.</small>
              <div>
                <button className="phPrimaryButton" type="submit" disabled={busy}>{busy ? "Saving…" : "Save"}</button>
                <button className="phTextButton" type="button" disabled={busy} onClick={() => setEditingId(null)}>Cancel</button>
              </div>
            </form> : <>
              <h2>{person.name || <span className="phPersonUnnamed">Unnamed person</span>}</h2>
              <p>{count.format(person.face_count)} {person.face_count === 1 ? "face" : "faces"} · {count.format(person.media_count)} {person.media_count === 1 ? "photo" : "photos"}</p>
              <div className="phPersonActions">
                <button className="phTextButton" type="button" onClick={() => onShowPhotos(person)}>Photos</button>
                <button className="phTextButton" type="button" onClick={() => startEditing(person)}>{person.name ? "Rename" : "Name"}</button>
                {!mergeSource ? <button className="phTextButton" type="button" onClick={() => { setMergeSource(person); setEditingId(null); setActionError(""); setNotice(""); }}>Merge</button> : null}
                {mergeSource && !isMergeSource ? <button className="phTextButton phPersonMergeButton" type="button" disabled={Boolean(busyId)} onClick={() => mergeInto(person, mergeSource)}>{busy ? "Merging…" : "Merge into this"}</button> : null}
                <button className="phTextButton phPersonDanger" type="button" disabled={busy} onClick={() => removePerson(person)}>Delete</button>
              </div>
            </>}
          </div>
        </article>;
      })}
    </div> : null}
    {people.length > 0 && people.length < total ? <div className="phLoadMore">
      <button className="phTextButton" type="button" disabled={loadingMore} onClick={loadMore}>{loadingMore ? "Loading people…" : `Show more people (${count.format(people.length)} of ${count.format(total)})`}</button>
    </div> : null}
  </section>;
}
