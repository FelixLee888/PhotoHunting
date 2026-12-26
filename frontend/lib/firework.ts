/** Log scaling keeps smaller albums visible without hiding the difference in size. */
export function fireworkScale(count: number, counts: number[]) {
  const values = counts.filter((value) => Number.isFinite(value) && value > 0);
  const low = Math.log1p(Math.min(...values, Math.max(1, count)));
  const high = Math.log1p(Math.max(...values, Math.max(1, count)));
  const weight = high === low ? .5 : Math.max(0, Math.min(1, (Math.log1p(Math.max(1, count)) - low) / (high - low)));
  const duration = 3 + weight * 5;
  // A wider range makes the photo-count difference immediately legible:
  // compact albums stay tidy, while large albums get a substantially broader
  // burst. The scene converts this radius into particle velocity.
  return { weight, radius: 22 + weight * 34, duration, motionScale: (2 + weight * 3) / duration, particles: Math.round(850 + weight * 850) };
}

/** Ignore nearly black/white pixels and favor colorful photo tones over skin/gray. */
export function photoTheme(pixels: ArrayLike<number>): [number, number, number] {
  const bins = new Map<number, { score: number; rgb: [number, number, number] }>();
  for (let i = 0; i < pixels.length; i += 4) {
    const r = pixels[i], g = pixels[i + 1], b = pixels[i + 2];
    const hi = Math.max(r, g, b), lo = Math.min(r, g, b);
    if (hi < 35 || lo > 225 || (pixels[i + 3] ?? 255) < 128) continue;
    const key = (r >> 5) * 64 + (g >> 5) * 8 + (b >> 5);
    const score = .15 + (hi - lo) / 255;
    const previous = bins.get(key);
    if (previous) previous.score += score;
    else bins.set(key, { score, rgb: [r / 255, g / 255, b / 255] });
  }
  return [...bins.values()].sort((a, b) => b.score - a.score)[0]?.rgb ?? [.3, .65, 1];
}

export function shufflePeople<T>(people: T[], random = Math.random): T[] {
  const result = [...people];
  for (let i = result.length - 1; i > 0; i--) {
    const j = Math.floor(random() * (i + 1));
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}

/** Jitter a layout anchor, avoiding the same slot's previous burst location. */
export function fireworkPosition(
  x: number,
  y: number,
  previous?: [number, number],
  random = Math.random,
): [number, number] {
  let position: [number, number] = [x, y];
  for (let attempt = 0; attempt < 12; attempt++) {
    position = [x + (random() - .5) * 18, y + (random() - .5) * 14];
    if (!previous || Math.hypot(position[0] - previous[0], position[1] - previous[1]) >= 8) break;
  }
  return position;
}

export const FIREWORK_PATTERNS = [
  { name: "Chrysanthemum", trails: 6, gravity: 1.6, twist: 0 },
  { name: "Spiral", trails: 5, gravity: .25, twist: .4 },
  { name: "Pinwheel", trails: 7, gravity: .2, twist: -.65 },
  { name: "Triple ring", trails: 2, gravity: .3, twist: .08 },
  { name: "Palm", trails: 9, gravity: 3.2, twist: 0 },
  { name: "Golden willow", trails: 9, gravity: 3.5, twist: 0 },
  { name: "Starburst", trails: 5, gravity: .6, twist: 0 },
  { name: "Dahlia", trails: 4, gravity: .35, twist: .05 },
  { name: "Glitter", trails: 1, gravity: 1.5, twist: 0 },
  { name: "Heart", trails: 4, gravity: .45, twist: 0 },
  { name: "Saturn", trails: 5, gravity: .4, twist: .03 },
  { name: "Double helix", trails: 5, gravity: .55, twist: .12 },
  { name: "Peony", trails: 7, gravity: .85, twist: -.08 },
] as const;

export function fireworkCrowd(available: number, random = Math.random): number {
  return Math.max(0, Math.min(Math.floor(available), 3 + Math.floor(random() * 3)));
}

/** A slow rise that settles near the horizon, never turning into a high noon moon. */
export function moonRiseHeight(seconds: number): number {
  return 10 + 17 * (1 - Math.exp(-Math.max(0, seconds) / 150));
}

/** Shape velocities are independent of Three.js so distributions can be tested. */
export function patternVelocity(pattern: number, index: number, total: number, random = Math.random): [number, number, number] {
  const tau = Math.PI * 2;
  const sphere = () => {
    const y = random() * 2 - 1, angle = random() * tau;
    const r = Math.sqrt(1 - y * y);
    return [r * Math.cos(angle), y, r * Math.sin(angle)] as [number, number, number];
  };
  if (pattern === 0 || pattern === 8) {
    const [x, y, z] = sphere(), r = pattern === 8 ? .3 + Math.sqrt(random()) * .8 : .85 + random() * .2;
    return [x * r, y * r, z * r];
  }
  if (pattern === 1 || pattern === 2) {
    const arms = pattern === 1 ? 10 : 7, arm = index % arms;
    const u = Math.floor(index / arms) / Math.max(1, Math.ceil(total / arms) - 1);
    const angle = arm * tau / arms + u * (pattern === 1 ? 3.8 : 1.9);
    const radius = .16 + u * .95;
    return [Math.cos(angle) * radius, Math.sin(angle) * radius, (random() - .5) * .1];
  }
  if (pattern === 3) {
    const ring = index % 3, angle = Math.floor(index / 3) / Math.ceil(total / 3) * tau;
    const radius = .52 + ring * .27;
    return [Math.cos(angle) * radius, Math.sin(angle) * radius, Math.sin(angle) * .12];
  }
  if (pattern === 4) {
    const angle = .15 + (index % 11) / 10 * (Math.PI - .3);
    const radius = .78 + random() * .28;
    return [Math.cos(angle) * radius, Math.sin(angle) * radius, (random() - .5) * .15];
  }
  if (pattern === 5) {
    const [x, y, z] = sphere();
    return [x, Math.abs(y) * .8 + .3, z * .55];
  }
  if (pattern === 6) {
    const ray = index % 20, angle = ray * tau / 20;
    const radius = .18 + Math.floor(index / 20) / Math.max(1, Math.ceil(total / 20) - 1);
    return [Math.cos(angle) * radius, Math.sin(angle) * radius, (random() - .5) * .04];
  }
  if (pattern === 9) {
    const t = index / total * tau;
    const x = 16 * Math.sin(t) ** 3;
    const y = 13 * Math.cos(t) - 5 * Math.cos(2 * t) - 2 * Math.cos(3 * t) - Math.cos(4 * t);
    return [x / 17, y / 17, (random() - .5) * .12];
  }
  if (pattern === 10) {
    if (index % 5 === 0) {
      const [x, y, z] = sphere();
      return [x * .34, y * .34, z * .34];
    }
    const angle = index / total * tau * 3;
    const radius = .62 + random() * .25;
    return [Math.cos(angle) * radius, (random() - .5) * .045, Math.sin(angle) * radius];
  }
  if (pattern === 11) {
    const strand = index % 2, u = Math.floor(index / 2) / Math.max(1, Math.ceil(total / 2) - 1);
    const angle = u * tau * 2.5 + strand * Math.PI;
    const radius = .2 + u * .68;
    return [Math.cos(angle) * radius, (u - .5) * 1.6, Math.sin(angle) * radius];
  }
  if (pattern === 12) {
    const angle = index / total * tau;
    const petals = .76 + .24 * Math.cos(angle * 12);
    const radius = (.72 + random() * .22) * petals;
    const y = (random() * 2 - 1) * .78;
    const planar = Math.sqrt(1 - y * y) * radius;
    return [Math.cos(angle) * planar, y * radius, Math.sin(angle) * planar];
  }
  const angle = index / total * tau, radius = (.8 + Math.cos(angle * 12) * .25) * (.94 + random() * .06);
  return [Math.cos(angle) * radius, Math.sin(angle) * radius, (random() - .5) * .06];
}
