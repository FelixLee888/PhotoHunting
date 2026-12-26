/** Original, non-musical noise synthesis. No recordings or music downloads. */
export function fireworkSoundProfile(size: number) {
  const weight = Number.isFinite(size) ? Math.max(0, Math.min(1, size)) : .5;
  return {
    // A perceptual 14 dB range, driven by the same normalized size as the visuals.
    boomGain: 10 ** ((-16 + weight * 14) / 20),
    boomHz: 220 - weight * 125,
    boomDecay: .75 + weight * 1.5,
    bodyGain: .055 + weight * .2,
    bodyHz: 720 - weight * 400,
    tailGain: .025 + weight * .16,
    tailDecay: .65 + weight * 1.85,
    crackleCount: Math.round(6 + weight * 20),
    crackleGain: .009 + weight * .026,
    launchGain: .045 + weight * .115,
    launchHz: 2100 - weight * 700,
  };
}

export class FireworkSound {
  private context: AudioContext | null = null;
  private gain: GainNode | null = null;
  private compressor: DynamicsCompressorNode | null = null;
  private noise: AudioBuffer | null = null;
  private sources = new Set<AudioBufferSourceNode>();
  private enabled = false;

  async setEnabled(enabled: boolean) {
    this.enabled = enabled;
    if (!enabled) {
      if (this.gain && this.context) this.gain.gain.setTargetAtTime(0, this.context.currentTime, .025);
      return;
    }
    this.context ??= new AudioContext();
    this.gain ??= this.context.createGain();
    if (!this.compressor) {
      this.compressor = this.context.createDynamicsCompressor();
      this.compressor.threshold.value = -15;
      this.compressor.ratio.value = 7;
      this.compressor.knee.value = 18;
      this.compressor.attack.value = .006;
      this.compressor.release.value = .3;
      this.gain.connect(this.compressor);
      this.compressor.connect(this.context.destination);
    }
    this.gain.gain.setTargetAtTime(.38, this.context.currentTime, .025);
    if (!this.noise) {
      this.noise = this.context.createBuffer(1, this.context.sampleRate * 4, this.context.sampleRate);
      const samples = this.noise.getChannelData(0);
      for (let i = 0; i < samples.length; i++) samples[i] = Math.random() * 2 - 1;
    }
    await this.context.resume();
  }

  private hiss(delay: number, duration: number, frequency: number, level: number, low = false) {
    const ctx = this.context;
    if (!ctx || !this.gain || !this.noise || !this.enabled || ctx.state !== "running") return;
    const source = ctx.createBufferSource();
    source.buffer = this.noise;
    const filter = ctx.createBiquadFilter();
    filter.type = low ? "lowpass" : "bandpass";
    filter.frequency.value = frequency;
    filter.Q.value = low ? .65 : 1.2;
    const envelope = ctx.createGain();
    const at = ctx.currentTime + delay;
    envelope.gain.setValueAtTime(.0001, at);
    envelope.gain.exponentialRampToValueAtTime(level, at + .015);
    envelope.gain.exponentialRampToValueAtTime(.0001, at + duration);
    source.connect(filter).connect(envelope).connect(this.gain);
    this.sources.add(source);
    source.onended = () => { this.sources.delete(source); source.disconnect(); filter.disconnect(); envelope.disconnect(); };
    source.start(at, Math.random() * .4, duration);
  }

  launch(weight: number) {
    const profile = fireworkSoundProfile(weight);
    this.hiss(0, .9, profile.launchHz, profile.launchGain);
  }
  burst(weight: number) {
    const profile = fireworkSoundProfile(weight);
    const variation = .94 + Math.random() * .12;
    // Small shells pop lightly; larger shells have a louder, deeper report,
    // a longer bass tail, and more falling crackles. Shared compression retains
    // headroom when 3–5 shells overlap, without normalizing away size differences.
    this.hiss(.08, profile.boomDecay, profile.boomHz, profile.boomGain * variation, true);
    this.hiss(.1, profile.boomDecay * .65, profile.bodyHz, profile.bodyGain * variation, true);
    this.hiss(.18, profile.tailDecay, 80, profile.tailGain, true);
    for (let i = 0; i < profile.crackleCount; i++) {
      this.hiss(.28 + Math.random() * profile.tailDecay, .045 + Math.random() * .1, 1800 + Math.random() * 3200, profile.crackleGain * (.75 + Math.random() * .25));
    }
  }
  async close() {
    this.enabled = false;
    for (const source of this.sources) { try { source.stop(); } catch { /* Already ended. */ } }
    this.sources.clear();
    await this.context?.close();
    this.gain?.disconnect(); this.compressor?.disconnect();
    this.gain = null; this.compressor = null; this.noise = null;
    this.context = null;
  }
}
