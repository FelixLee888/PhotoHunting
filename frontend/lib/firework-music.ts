import { shufflePeople } from "./firework";

// Existing, user-provided local TV library. Never fetch music externally.
export const FIREWORK_MUSIC_TRACKS = [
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
  "Hatsukoi Piano Strings.mp3",
  "kalaido - technicolor midnight.mp3",
  "Jose Gonzalez - Stay Alive.mp3",
  "Miki Matsubara - Stay With Me Night Tempo.mp3",
  "KIRINJI - killer tune kills me.mp3",
];

export class FireworkMusic {
  private queue: string[] = [];
  private failed = new Set<string>();
  private current = "";
  private playing = false;
  private disposed = false;
  private revision = 0;

  constructor(private audio: HTMLAudioElement, private hooks: { track: (title: string) => void; error: (message: string) => void }) {
    audio.volume = .18;
    audio.loop = false;
    audio.addEventListener("ended", this.ended);
    audio.addEventListener("error", this.failedTrack);
  }
  private ended = () => { if (this.playing) this.next(); };
  private failedTrack = () => {
    if (this.disposed || !this.current) return;
    this.failed.add(this.current);
    if (this.playing) this.next();
  };
  private resume() {
    const revision = ++this.revision;
    void this.audio.play().catch((error: unknown) => {
      if (this.disposed || !this.playing || revision !== this.revision) return;
      if (error instanceof Error && error.name === "AbortError") return;
      if (this.audio.error) return; // The error event advances past unreadable files.
      this.playing = false;
      this.hooks.error("Music could not start. Select Music on to retry.");
    });
  }
  setPlaying(value: boolean) {
    if (this.disposed) return;
    this.playing = value;
    if (!value) { this.revision++; this.audio.pause(); return; }
    if (!this.current || this.failed.has(this.current)) this.next();
    else this.resume();
  }
  next() {
    if (this.disposed) return;
    this.queue = this.queue.filter((track) => !this.failed.has(track));
    if (!this.queue.length) {
      this.queue = shufflePeople(FIREWORK_MUSIC_TRACKS.filter((track) => !this.failed.has(track)));
      if (this.queue.length > 1 && this.queue[0] === this.current) this.queue.push(this.queue.shift()!);
    }
    const next = this.queue.shift();
    if (!next) {
      this.playing = false; this.audio.pause();
      this.hooks.error("No playable local music tracks are available.");
      return;
    }
    this.current = next;
    this.audio.src = `/mp3/${encodeURIComponent(next)}`;
    this.audio.currentTime = 0;
    this.hooks.track(next.replace(/\.mp3$/i, ""));
    if (this.playing) this.resume();
  }
  dispose() {
    this.disposed = true; this.playing = false; this.revision++;
    this.audio.removeEventListener("ended", this.ended);
    this.audio.removeEventListener("error", this.failedTrack);
    this.audio.pause(); this.audio.removeAttribute("src"); this.audio.load();
  }
}
