"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { deletePerson, fetchPeople, personPreviewUrl, mergePeople, renamePerson } from "../lib/api";
import type { PersonSummary } from "../lib/types";

const PEOPLE_PAGE_SIZE = 120;
const count = new Intl.NumberFormat();
type Scope = "named" | "people" | "all";

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong. Please try again.";
}

function PersonFace({ person }: { person: PersonSummary }) {
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [person.id, person.updated_at]);
  if (!person.cover_media_id || failed) {
    return <span className="phPersonFace phPersonFaceEmpty" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M22 21v-2a4 4 0 0 0-3-3.87 M16 3.13a4 4 0 0 1 0 7.75" /></svg></span>;
  }
  return (
    <span className="phPersonFace" aria-hidden="true">
      <img src={`${personPreviewUrl(person.id)}?v=${encodeURIComponent(person.updated_at || "")}`} alt="" loading="lazy" decoding="async" onError={() => setFailed(true)} />
    </span>
  );
}

export function PeopleExplorer({ onShowPhotos }: { onShowPhotos: (person: PersonSummary) => void }) {
  const [people, setPeople] = useState<PersonSummary[]>([]);
  const loadedPeople = useRef(people);
  loadedPeople.current = people;
  const sectionRef = useRef<HTMLElement>(null);
  const scrollAnchor = useRef<{container: HTMLElement; scrollTop: number; id?: string; top?: number} | null>(null);
  const changedIds = useRef<string[]>([]);
  const [total, setTotal] = useState(0);
  const [namedTotal, setNamedTotal] = useState(0);
  const [unnamedTotal, setUnnamedTotal] = useState(0);
  const [scope, setScope] = useState<Scope>("people");
  const [namedSort, setNamedSort] = useState<"name" | "popularity">("popularity");
  const queryVersion = useRef(0);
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
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [deletingSelected, setDeletingSelected] = useState(false);
  const [deleteProgress, setDeleteProgress] = useState(0);

  const queryParams = useCallback((offset: number) => ({
    namedOnly: scope === "named",
    sort: scope === "named" ? namedSort : "name",
    minFaces: scope === "people" ? 2 : 1,
    q: appliedQuery || undefined,
    limit: PEOPLE_PAGE_SIZE,
    offset,
  }), [scope, appliedQuery, namedSort]);

  const previousQuery = useRef<typeof queryParams | null>(null);

  useLayoutEffect(() => {
    const anchor = scrollAnchor.current;
    scrollAnchor.current = null;
    if (!anchor || !anchor.container.isConnected) return;
    const card = Array.from(sectionRef.current?.querySelectorAll<HTMLElement>("[data-person-id]") || [])
      .find(element => element.dataset.personId === anchor.id);
    if (card && anchor.top !== undefined) {
      anchor.container.scrollTop += card.getBoundingClientRect().top - anchor.top;
    } else {
      anchor.container.scrollTop = anchor.scrollTop;
    }
  }, [people]);

  useEffect(() => {
    setSelectedIds(new Set());
  }, [queryParams]);

  useEffect(() => {
    const controller = new AbortController();
    const preserving = previousQuery.current === queryParams;
    previousQuery.current = queryParams;
    // Mutations must refresh the full loaded range, not collapse it to page one.
    const wanted = preserving ? Math.max(PEOPLE_PAGE_SIZE, loadedPeople.current.length) : PEOPLE_PAGE_SIZE;
    queryVersion.current += 1;
    setLoadingMore(false);
    setLoading(true);
    setError("");
    const refresh = async () => {
      const refreshed: PersonSummary[] = [];
      let payload: Awaited<ReturnType<typeof fetchPeople>>;
      do {
        const limit = Math.min(500, wanted - refreshed.length);
        payload = await fetchPeople({...queryParams(refreshed.length), limit}, controller.signal);
        if (controller.signal.aborted) return;
        refreshed.push(...payload.people);
        if (payload.people.length < limit || refreshed.length >= payload.total) break;
      } while (refreshed.length < wanted);
      if (controller.signal.aborted) return;
      if (preserving) {
        // Capture immediately before updating, so scrolling during the request is respected.
        const container = sectionRef.current?.closest<HTMLElement>(".phMain");
        if (container) {
          const top = container.getBoundingClientRect().top;
          const card = Array.from(sectionRef.current?.querySelectorAll<HTMLElement>("[data-person-id]") || [])
            .find(element => !changedIds.current.includes(element.dataset.personId || "") && element.getBoundingClientRect().bottom > top);
          scrollAnchor.current = {container, scrollTop: container.scrollTop,
            id: card?.dataset.personId, top: card?.getBoundingClientRect().top};
        }
      }
      setPeople([...new Map(refreshed.map(person => [person.id, person])).values()]);
      setTotal(payload!.total);
      setNamedTotal(payload!.named_total);
      setUnnamedTotal(payload!.unnamed_total);
    };
    refresh().catch(failure => {
      if (!controller.signal.aborted) setError(errorMessage(failure));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => { controller.abort(); queryVersion.current += 1; };
  }, [queryParams, reloading]);

  const reload = useCallback((affectedIds: string[] = []) => {
    changedIds.current = affectedIds;
    setSelectedIds(new Set());
    setReloading((value) => value + 1);
  }, []);

  const loadMore = async () => {
    if (loading || loadingMore || deletingSelected || people.length >= total) return;
    const version = queryVersion.current;
    setLoadingMore(true);
    setError("");
    try {
      const payload = await fetchPeople(queryParams(people.length));
      if (version !== queryVersion.current) return;
      setPeople((old) => [...new Map([...old, ...payload.people].map((person) => [person.id, person])).values()]);
      setTotal(payload.total);
      setNamedTotal(payload.named_total);
      setUnnamedTotal(payload.unnamed_total);
    } catch (failure) {
      if (version === queryVersion.current) setError(errorMessage(failure));
    } finally {
      if (version === queryVersion.current) setLoadingMore(false);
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
    if (busyId || deletingSelected) return;
    setBusyId(person.id);
    setActionError("");
    setNotice("");
    try {
      const cleaned = nameDraft.trim() || null;
      await renamePerson(person.id, cleaned);
      setEditingId(null);
      setNotice(cleaned ? `Named ${cleaned}` : `Removed name from ${person.name || "person"}`);
      reload([person.id]);
    } catch (failure) {
      setActionError(errorMessage(failure));
    } finally {
      setBusyId(null);
    }
  };

  const mergeInto = async (target: PersonSummary, source: PersonSummary) => {
    if (busyId || deletingSelected) return;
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
      reload([target.id, source.id]);
    } catch (failure) {
      setActionError(errorMessage(failure));
    } finally {
      setBusyId(null);
    }
  };

  const removePerson = async (person: PersonSummary) => {
    if (busyId || deletingSelected) return;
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
      reload([person.id]);
    } catch (failure) {
      setActionError(errorMessage(failure));
    } finally {
      setBusyId(null);
    }
  };

  const toggleSelection = (id: string) => {
    setSelectedIds((old) => {
      const next = new Set(old);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
    setEditingId(null);
    setMergeSource(null);
  };

  const removeSelected = async () => {
    if (busyId || deletingSelected || loading || loadingMore || !selectedIds.size) return;
    const ids = [...selectedIds];
    if (!window.confirm(`Delete ${count.format(ids.length)} selected ${ids.length === 1 ? "person" : "people"} and their face detections? Photos themselves are not deleted. This cannot be undone.`)) return;
    setDeletingSelected(true);
    setDeleteProgress(0);
    setEditingId(null);
    setMergeSource(null);
    setActionError("");
    setNotice("");
    const deleted = new Set<string>();
    let failureMessage = "";
    // Serialize writes to avoid overwhelming the SQLite writer.
    for (const id of ids) {
      try {
        await deletePerson(id);
        deleted.add(id);
      } catch (failure) {
        failureMessage = errorMessage(failure);
        break;
      }
      setDeleteProgress(deleted.size);
    }
    setSelectedIds(new Set(ids.filter((id) => !deleted.has(id))));
    setPeople((old) => old.filter((person) => !deleted.has(person.id)));
    setNotice(`Deleted ${count.format(deleted.size)} ${deleted.size === 1 ? "person" : "people"}. Photos were not deleted.`);
    setDeletingSelected(false);
    if (failureMessage) {
      // Keep the remaining loaded cards and selection available for retry.
      const deletedPeople = people.filter((person) => deleted.has(person.id));
      setTotal((old) => Math.max(0, old - deleted.size));
      setNamedTotal((old) => Math.max(0, old - deletedPeople.filter((person) => person.named).length));
      setUnnamedTotal((old) => Math.max(0, old - deletedPeople.filter((person) => !person.named).length));
      setActionError(`Deletion stopped. ${count.format(ids.length - deleted.size)} people remain selected; use Delete selected to retry. ${failureMessage}`);
    } else {
      reload([...deleted]);
    }
  };

  const scopeOptions: { id: Scope; label: string }[] = [
    { id: "people", label: "Suggested" },
    { id: "named", label: `Named (${count.format(namedTotal)})` },
    { id: "all", label: `All faces (${count.format(namedTotal + unnamedTotal)})` },
  ];

  return <section ref={sectionRef} className="phPeople" aria-label="People in your library">
    <fieldset className="phPeopleToolbar phPeopleControls" disabled={loading || deletingSelected || Boolean(busyId)}>
      <form className="phPersonSearch" onSubmit={applySearch} role="search">
        <input type="search" value={queryDraft} onChange={(event) => setQueryDraft(event.target.value)} placeholder="Search named people" aria-label="Search named people" />
        <button className="phPrimaryButton" type="submit">Search</button>
        {appliedQuery ? <button className="phTextButton" type="button" onClick={() => { setQueryDraft(""); setAppliedQuery(""); }}>Clear</button> : null}
      </form>
      {scope === "named" && <label className="phPeopleSort">Sort
        <select aria-label="Sort named people" value={namedSort} onChange={event => setNamedSort(event.target.value as "name" | "popularity")}>
          <option value="popularity">By Popularity (photo count)</option>
          <option value="name">By Name</option>
        </select>
      </label>}
      <div className="phPersonScopes" role="group" aria-label="People shown">
        {scopeOptions.map((option) => <button key={option.id} type="button" aria-pressed={scope === option.id} onClick={() => selectScope(option.id)}>{option.label}</button>)}
      </div>
    </fieldset>
    <p className="phPeopleHint">Faces are grouped locally on this Mac. Assign a name to make a person searchable in your photo search, or select a face to view that person’s photos. Names are never guessed automatically.</p>
    <div className="phPeopleSummary" aria-live="polite">
      <span>{loading ? "Loading people…" : `${count.format(total)} ${total === 1 ? "person" : "people"} shown`}</span>
      {namedTotal > 0 ? <span>{count.format(namedTotal)} named</span> : null}
      {scope === "people" ? <span>Includes everyone with 2 or more faces, plus all named people</span> : null}
    </div>
    {people.length > 0 ? <div className="phPeopleSelection" role="group" aria-label="Select people for deletion">
      <span role="status">{deletingSelected ? `Deleting ${count.format(deleteProgress)} of ${count.format(selectedIds.size)}…` : `${count.format(selectedIds.size)} selected`}</span>
      <button className="phTextButton" type="button" disabled={loading || loadingMore || deletingSelected || Boolean(busyId)} onClick={() => { setSelectedIds(new Set(people.map((person) => person.id))); setEditingId(null); setMergeSource(null); }}>Select all loaded ({count.format(people.length)})</button>
      <button className="phTextButton" type="button" disabled={!selectedIds.size || deletingSelected} onClick={() => setSelectedIds(new Set())}>Clear selection</button>
      <button className="phTextButton phPersonDanger" type="button" disabled={!selectedIds.size || loading || loadingMore || deletingSelected || Boolean(busyId)} onClick={removeSelected}>Delete selected{selectedIds.size ? ` (${count.format(selectedIds.size)})` : ""}</button>
      <small>Select all applies only to loaded cards, not the entire library.</small>
    </div> : null}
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
        const busy = busyId === person.id || deletingSelected;
        const isMergeSource = mergeSource?.id === person.id;
        return <article className={`phPersonCard ${isMergeSource ? "phPersonMergeSource" : ""} ${selectedIds.has(person.id) ? "phPersonSelected" : ""}`} key={person.id} data-person-id={person.id}>
          <label className="phPersonSelect">
            <input type="checkbox" checked={selectedIds.has(person.id)} disabled={loading || deletingSelected || Boolean(busyId)} onChange={() => toggleSelection(person.id)} aria-label={`Select ${person.name || "unnamed person"} (${count.format(person.media_count)} photos)`} />
            Select
          </label>
          <button className="phPersonCover" type="button" onClick={() => onShowPhotos(person)} disabled={editing || deletingSelected} aria-label={`View photos of ${person.name || "unnamed person"}`}>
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
              <fieldset className="phPersonActions phPeopleControls" disabled={loading || deletingSelected || Boolean(busyId)}>
                <button className="phTextButton" type="button" onClick={() => onShowPhotos(person)}>Photos</button>
                <button className="phTextButton" type="button" onClick={() => startEditing(person)}>{person.name ? "Rename" : "Name"}</button>
                {!mergeSource ? <button className="phTextButton" type="button" onClick={() => { setMergeSource(person); setEditingId(null); setActionError(""); setNotice(""); }}>Merge</button> : null}
                {mergeSource && !isMergeSource ? <button className="phTextButton phPersonMergeButton" type="button" disabled={Boolean(busyId)} onClick={() => mergeInto(person, mergeSource)}>{busy ? "Merging…" : "Merge into this"}</button> : null}
                <button className="phTextButton phPersonDanger" type="button" disabled={busy} onClick={() => removePerson(person)}>Delete</button>
              </fieldset>
            </>}
          </div>
        </article>;
      })}
    </div> : null}
    {people.length > 0 && people.length < total ? <div className="phLoadMore">
      <button className="phTextButton" type="button" disabled={loading || loadingMore || deletingSelected} onClick={loadMore}>{loadingMore ? "Loading people…" : `Show more people (${count.format(people.length)} of ${count.format(total)})`}</button>
    </div> : null}
  </section>;
}
