import assert from "node:assert/strict";
import { access, readFile } from "node:fs/promises";
import ts from "typescript";

const source = await readFile(new URL("../lib/firework.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const helperURL = `data:text/javascript;base64,${Buffer.from(compiled).toString("base64")}`;
const { FIREWORK_PATTERNS, fireworkCrowd, fireworkPosition, moonRiseHeight, patternVelocity, fireworkScale, photoTheme, shufflePeople } = await import(helperURL);
const counts = [1, 10, 100, 1000, 20000];
const scales = counts.map((n) => fireworkScale(n, counts));
assert.equal(scales[0].duration, 3);
assert.equal(scales.at(-1).duration, 8);
for (const scale of scales) {
  assert.ok(Math.abs(scale.duration * scale.motionScale - (2 + scale.weight * 3)) < 1e-10);
}
for (let i = 1; i < scales.length; i++) {
  assert.ok(scales[i].duration > scales[i - 1].duration);
  assert.ok(scales[i].radius > scales[i - 1].radius);
  assert.ok(scales[i].particles > scales[i - 1].particles);
}
assert.equal(scales[0].radius, 22);
assert.equal(scales.at(-1).radius, 56);
for (const input of [[], [5], [5, 5]]) {
  const scale = fireworkScale(5, input);
  assert.ok(scale.duration >= 3 && scale.duration <= 8);
  assert.ok(Number.isFinite(scale.radius));
}
assert.deepEqual(photoTheme([]), [.3, .65, 1]);
assert.deepEqual(photoTheme([0, 0, 0, 255, 255, 255, 255, 255]), [.3, .65, 1]);
assert.deepEqual(photoTheme([10, 80, 220, 255, 10, 80, 220, 255]), [10 / 255, 80 / 255, 220 / 255]);
const original = [1, 2, 3, 4];
const shuffled = shufflePeople(original, () => .1);
assert.deepEqual(original, [1, 2, 3, 4]);
assert.deepEqual([...shuffled].sort(), original);
assert.notDeepEqual(shuffled, original);
assert.deepEqual(shufflePeople([]), []);
assert.deepEqual(shufflePeople([1]), [1]);
assert.equal(FIREWORK_PATTERNS.length, 13);
for (let pattern = 0; pattern < FIREWORK_PATTERNS.length; pattern++) {
  for (let i = 0; i < 800; i++) {
    const vector = patternVelocity(pattern, i, 800);
    assert.equal(vector.length, 3);
    assert.ok(vector.every(Number.isFinite));
    assert.ok(Math.hypot(...vector) < 1.8);
  }
}
assert.deepEqual(FIREWORK_PATTERNS.slice(9).map((pattern) => pattern.name), ["Heart", "Saturn", "Double helix", "Peony"]);
for (let i = 0, previous; i < 100; i++) {
  const position = fireworkPosition(31, 67, previous);
  assert.ok(Math.abs(position[0] - 31) <= 9 && Math.abs(position[1] - 67) <= 7);
  if (previous) assert.ok(Math.hypot(position[0] - previous[0], position[1] - previous[1]) >= 8);
  previous = position;
}
const heart = Array.from({ length: 800 }, (_, i) => patternVelocity(9, i, 800, () => .5));
assert.ok(Math.max(...heart.map(([x]) => x)) > .9 && Math.min(...heart.map(([x]) => x)) < -.9);
const saturn = Array.from({ length: 800 }, (_, i) => patternVelocity(10, i, 800, () => .5));
assert.ok(Math.max(...saturn.map(([, , z]) => Math.abs(z))) > .7);
const ring = Array.from({ length: 300 }, (_, i) => patternVelocity(3, i, 300, () => .5));
assert.equal(new Set(ring.map(([x, y]) => Math.hypot(x, y).toFixed(3))).size, 3);
const spiral = Array.from({ length: 800 }, (_, i) => patternVelocity(1, i, 800, () => .5));
assert.ok(Math.hypot(...spiral.at(-1)) > Math.hypot(...spiral[0]));
for (let i = 0; i < 100; i++) assert.ok(patternVelocity(4, i, 100)[1] > 0);
assert.equal(fireworkCrowd(227, () => 0), 3);
assert.equal(fireworkCrowd(227, () => .5), 4);
assert.equal(fireworkCrowd(227, () => .99), 5);
assert.equal(fireworkCrowd(2), 2);
assert.equal(fireworkCrowd(0), 0);
assert.equal(moonRiseHeight(-1), 10);
assert.equal(moonRiseHeight(0), 10);
assert.ok(moonRiseHeight(150) > moonRiseHeight(30));
assert.ok(moonRiseHeight(10000) <= 27);
console.log("Firework scaling, timing, palette, shuffle, moonrise, 3–5 crowd limits, and all 13 particle patterns passed.");

const musicSource = await readFile(new URL("../lib/firework-music.ts", import.meta.url), "utf8");
const musicCompiled = ts.transpileModule(musicSource, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText.replace('from "./firework"', `from "${helperURL}"`);
const { FireworkMusic, FIREWORK_MUSIC_TRACKS } = await import(`data:text/javascript;base64,${Buffer.from(musicCompiled).toString("base64")}`);
for (const file of FIREWORK_MUSIC_TRACKS) await access(new URL(`../public/mp3/${encodeURIComponent(file)}`, import.meta.url));
class FakeAudio extends EventTarget {
  src = ""; currentTime = 0; volume = 1; loop = true; paused = true; error = null;
  play() { this.paused = false; return Promise.resolve(); }
  pause() { this.paused = true; }
  removeAttribute(name) { if (name === "src") this.src = ""; }
  load() {}
}
const audio = new FakeAudio();
const errors = [];
const player = new FireworkMusic(audio, { track: () => {}, error: (message) => errors.push(message) });
assert.equal(audio.volume, .18);
assert.equal(audio.src, "");
player.setPlaying(true);
const played = [audio.src];
for (let i = 1; i < FIREWORK_MUSIC_TRACKS.length; i++) { audio.dispatchEvent(new Event("ended")); played.push(audio.src); }
assert.equal(new Set(played).size, FIREWORK_MUSIC_TRACKS.length);
const lastTrack = audio.src;
audio.dispatchEvent(new Event("ended"));
assert.notEqual(audio.src, lastTrack);
const pausedTrack = audio.src;
audio.currentTime = 42;
player.setPlaying(false);
audio.dispatchEvent(new Event("ended"));
assert.equal(audio.src, pausedTrack);
assert.equal(audio.paused, true);
player.setPlaying(true);
assert.equal(audio.currentTime, 42);
assert.equal(audio.paused, false);
audio.dispatchEvent(new Event("error"));
assert.notEqual(audio.src, pausedTrack);
assert.equal(errors.length, 0);
player.dispose();
assert.equal(audio.src, "");
assert.equal(audio.paused, true);
audio.dispatchEvent(new Event("ended"));
assert.equal(audio.src, "");
const failedAudio = new FakeAudio();
const allFailed = [];
const failedPlayer = new FireworkMusic(failedAudio, { track: () => {}, error: (message) => allFailed.push(message) });
failedPlayer.setPlaying(true);
for (let i = 0; i < FIREWORK_MUSIC_TRACKS.length; i++) failedAudio.dispatchEvent(new Event("error"));
assert.equal(allFailed.length, 1);
assert.equal(failedAudio.paused, true);
failedPlayer.dispose();
console.log("Local music files, randomized rounds, no-repeat, pause/resume, error skipping, and cleanup passed.");

const soundSource = await readFile(new URL("../lib/firework-sound.ts", import.meta.url), "utf8");
const soundCompiled = ts.transpileModule(soundSource, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const { FireworkSound, fireworkSoundProfile } = await import(`data:text/javascript;base64,${Buffer.from(soundCompiled).toString("base64")}`);
const profiles = [0, .25, .5, .75, 1].map(fireworkSoundProfile);
for (let i = 1; i < profiles.length; i++) {
  assert.ok(profiles[i].boomGain > profiles[i - 1].boomGain);
  assert.ok(profiles[i].launchGain > profiles[i - 1].launchGain);
  assert.ok(profiles[i].boomHz < profiles[i - 1].boomHz);
  assert.ok(profiles[i].boomDecay > profiles[i - 1].boomDecay);
  assert.ok(profiles[i].crackleCount > profiles[i - 1].crackleCount);
}
assert.ok(Math.abs(20 * Math.log10(profiles.at(-1).boomGain / profiles[0].boomGain) - 14) < 1e-10);
assert.deepEqual(fireworkSoundProfile(-5), profiles[0]);
assert.deepEqual(fireworkSoundProfile(50), profiles.at(-1));
assert.deepEqual(fireworkSoundProfile(NaN), profiles[2]);
class FakeParam {
  value = 0; events = [];
  setTargetAtTime(value, time) { this.events.push({ value, time }); }
  setValueAtTime(value, time) { this.events.push({ value, time }); }
  exponentialRampToValueAtTime(value, time) { this.events.push({ value, time }); }
}
class FakeNode {
  gain = new FakeParam(); frequency = new FakeParam(); Q = new FakeParam();
  threshold = new FakeParam(); ratio = new FakeParam(); knee = new FakeParam();
  attack = new FakeParam(); release = new FakeParam();
  connect(node) { return node; }
  disconnect() {}
  start() {}
  stop() { this.onended?.(); }
}
const contexts = [];
class FakeContext {
  currentTime = 0; sampleRate = 1000; state = "running"; destination = new FakeNode();
  gains = []; filters = []; sources = [];
  constructor() { contexts.push(this); }
  createGain() { const n = new FakeNode(); this.gains.push(n); return n; }
  createBiquadFilter() { const n = new FakeNode(); this.filters.push(n); return n; }
  createBufferSource() { const n = new FakeNode(); this.sources.push(n); return n; }
  createDynamicsCompressor() { return new FakeNode(); }
  createBuffer(channels, length) { return { getChannelData: () => new Float32Array(length) }; }
  resume() { return Promise.resolve(); }
  close() { this.state = "closed"; return Promise.resolve(); }
}
const originalContext = globalThis.AudioContext;
globalThis.AudioContext = FakeContext;
try {
  const peaks = [];
  for (const weight of [0, 1]) {
    const effects = new FireworkSound();
    await effects.setEnabled(true);
    const ctx = contexts.at(-1);
    effects.burst(weight);
    assert.equal(ctx.filters[0].frequency.value, fireworkSoundProfile(weight).boomHz);
    assert.equal(ctx.sources.length, 3 + fireworkSoundProfile(weight).crackleCount);
    peaks.push(Math.max(...ctx.gains[1].gain.events.map((event) => event.value)));
    effects.launch(weight);
    assert.equal(ctx.filters.at(-1).frequency.value, fireworkSoundProfile(weight).launchHz);
    const before = ctx.sources.length;
    await effects.setEnabled(false);
    effects.burst(weight); effects.launch(weight);
    assert.equal(ctx.sources.length, before);
    await effects.close();
    assert.equal(ctx.state, "closed");
  }
  assert.ok(peaks[1] > peaks[0] * 4);
} finally {
  if (originalContext === undefined) delete globalThis.AudioContext;
  else globalThis.AudioContext = originalContext;
}
console.log("Size-dependent sound gains, bass, decay, launch levels, mute, and audio cleanup passed.");
