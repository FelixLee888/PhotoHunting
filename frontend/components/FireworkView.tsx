"use client";

import { useEffect, useRef, useState } from "react";
import { fetchPeople } from "../lib/api";
import { FireworkSound } from "../lib/firework-sound";
import { FireworkMusic } from "../lib/firework-music";
import type { createFireworkScene } from "../lib/firework-scene";
import type { PersonSummary } from "../lib/types";

type Scene = ReturnType<typeof createFireworkScene>;

export function FireworkView() {
  const host = useRef<HTMLDivElement>(null);
  const engine = useRef<Scene | null>(null);
  const sound = useRef<FireworkSound | null>(null);
  const musicAudio = useRef<HTMLAudioElement>(null);
  const music = useRef<FireworkMusic | null>(null);
  const [people, setPeople] = useState<PersonSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [graphicsError, setGraphicsError] = useState("");
  const [notice, setNotice] = useState("");
  const [ready, setReady] = useState(false);
  const [started, setStarted] = useState(false);
  const [paused, setPaused] = useState(false);
  const [audible, setAudible] = useState(false);
  const [musicEnabled, setMusicEnabled] = useState(false);
  const [trackTitle, setTrackTitle] = useState("");
  const [musicNotice, setMusicNotice] = useState("");
  const [current, setCurrent] = useState<PersonSummary | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError("");
    (async () => {
      const result = new Map<string, PersonSummary>();
      for (let offset = 0; ; offset += 500) {
        const page = await fetchPeople({ namedOnly: true, limit: 500, offset }, controller.signal);
        for (const person of page.people) if (person.name && person.media_count > 0 && person.cover_media_id) result.set(person.id, person);
        if (page.people.length < 500 || offset + 500 >= page.total) break;
      }
      if (!controller.signal.aborted) setPeople([...result.values()]);
    })().catch((e) => { if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Could not load named people."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [reload]);

  useEffect(() => {
    let disposed = false;
    sound.current = new FireworkSound();
    import("../lib/firework-scene").then(({ createFireworkScene }) => {
      if (disposed || !host.current) return;
      try {
        engine.current = createFireworkScene(host.current, {
          person: (person) => { setCurrent(person); setNotice(""); },
          launch: (weight) => sound.current?.launch(weight),
          burst: (weight) => sound.current?.burst(weight),
          error: setNotice,
        });
        setReady(true);
      } catch {
        setGraphicsError("This display could not start WebGL. Try a WebGL-enabled browser or another TV device.");
      }
    }).catch(() => { if (!disposed) setGraphicsError("The 3D scene could not load. Reload the page to retry."); });
    return () => { disposed = true; engine.current?.dispose(); engine.current = null; void sound.current?.close(); sound.current = null; };
  }, []);

  useEffect(() => {
    if (!musicAudio.current) return;
    const player = new FireworkMusic(musicAudio.current, {
      track: (title) => { setTrackTitle(title); setMusicNotice(""); },
      error: (message) => { setMusicNotice(message); setMusicEnabled(false); },
    });
    music.current = player;
    return () => { player.dispose(); music.current = null; };
  }, []);
  useEffect(() => {
    const update = () => music.current?.setPlaying(started && musicEnabled && !paused && !document.hidden);
    update(); document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, [started, musicEnabled, paused]);

  useEffect(() => { if (ready && started && people.length) engine.current?.start(people); }, [ready, started, people]);
  useEffect(() => {
    const update = () => {
      engine.current?.pause(paused || document.hidden);
      void sound.current?.setEnabled(audible && !paused && !document.hidden).catch(() => { setAudible(false); setNotice("Sound was blocked. Select Enable sound to try again."); });
    };
    update(); document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, [paused, audible, ready]);
  const setSound = (value: boolean) => {
    // Called directly from a click/remote gesture to unlock browser audio.
    void sound.current?.setEnabled(value && !paused).catch(() => { setAudible(false); setNotice("Sound is unavailable on this browser. The visual show will continue."); });
    setAudible(value);
  };
  const setMusic = (value: boolean) => {
    setMusicNotice(""); setMusicEnabled(value);
    // Start directly inside the gesture, not just a later React effect.
    music.current?.setPlaying(value && !paused && !document.hidden);
  };
  const start = (withSound: boolean) => { setSound(withSound); setMusic(withSound); setStarted(true); };
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape" || event.key === "Backspace" || event.keyCode === 10009) { event.preventDefault(); window.location.assign("/tv/"); }
      const controls = Array.from(document.querySelectorAll<HTMLElement>(".fwView button,.fwView a"));
      const focused = controls.indexOf(document.activeElement as HTMLElement);
      if (focused >= 0 && ["ArrowRight", "ArrowDown", "ArrowLeft", "ArrowUp"].includes(event.key)) {
        event.preventDefault();
        const step = ["ArrowRight", "ArrowDown"].includes(event.key) ? 1 : -1;
        controls[(focused + step + controls.length) % controls.length]?.focus();
        return;
      }
      if (!started || (event.target as HTMLElement).closest("button,a")) return;
      if (event.key === " " || event.key === "MediaPlayPause") { event.preventDefault(); setPaused((value) => !value); }
      if (event.key === "ArrowRight") { event.preventDefault(); engine.current?.skip(); }
      if (event.key.toLowerCase() === "m") { event.preventDefault(); setSound(!audible); }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [started, audible, paused]);
  const fullscreen = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch { setNotice("Fullscreen is unavailable. Use your browser or TV fullscreen option."); }
  };

  return <main className="fwView" aria-label="People firework show">
    <audio ref={musicAudio} preload="none" />
    <div className="fwCanvas" ref={host} aria-hidden="true" />
    <header className="fwHeader">
      <div className="fwBrand"><strong>FIREWORK</strong><small>Photo Hunting · People</small></div>
      <nav className="fwControls" aria-label="Firework controls">
        {started && <>
          <button type="button" onClick={() => setPaused(!paused)} aria-pressed={paused}>{paused ? "Resume" : "Pause"}</button>
          <button type="button" onClick={() => engine.current?.skip()}>Next wave</button>
          <button type="button" onClick={() => setSound(!audible)} aria-pressed={audible} aria-label={audible ? "Mute firework sound effects" : "Enable firework sound effects"}>{audible ? "Effects on" : "Effects off"}</button>
          <button type="button" onClick={() => setMusic(!musicEnabled)} aria-pressed={musicEnabled}>{musicEnabled ? "Music off" : "Music on"}</button>
          <button type="button" onClick={() => music.current?.next()}>Next track</button>
        </>}
        <button type="button" onClick={() => void fullscreen()}>Fullscreen</button>
        <a href="/tv/">Back to TV</a>
      </nav>
    </header>
    {!started && <section className="fwIntro">
      <p className="fwEyebrow">Every face, a little wonder</p>
      <h1>A sky full<br />of your people.</h1>
      <p>Three to five named faces bloom together above a moonlit sea. More memories, bigger fireworks. Different people with every wave.</p>
      {graphicsError ? <p role="alert">{graphicsError}</p> : error ? <><p role="alert">{error}</p><button type="button" onClick={() => setReload((v) => v + 1)}>Retry loading people</button></> :
        loading || !ready ? <p role="status">{loading ? "Gathering your people…" : "Preparing the night sky…"}</p> :
          !people.length ? <p>Name someone in <a href="/people/">People</a> after face analysis to begin the show.</p> :
            <><p>{people.length.toLocaleString()} named people · 3–5 fireworks · 3–8 second blooms</p><div className="fwIntroActions"><button className="fwStart" type="button" autoFocus onClick={() => start(true)}>Start with sound</button><button type="button" onClick={() => start(false)}>Start silently</button></div><p>Includes bright flashes, firework effects, and shuffled music from your local library.</p></>}
    </section>}
    {notice && <div className="fwNotice" role="status">{notice}</div>}
    {musicNotice ? <div className="fwMusicNow" role="status">{musicNotice}</div> : started && musicEnabled && trackTitle ? <div className="fwMusicNow" role="status">♫ {trackTitle}{paused ? " · paused" : ""}</div> : null}
    <footer className="fwFooter">
      <span className="fwLive" role="status">{started ? paused ? "Show paused" : current ? `${current.name} · ${current.media_count.toLocaleString()} photos` : "Preparing the first face…" : "A celebration of your memories"}</span>
      <span>{started ? "SPACE · PAUSE     → · NEXT     M · EFFECTS     ESC · BACK" : "Made from your named People · No photo uploads"}</span>
    </footer>
  </main>;
}
