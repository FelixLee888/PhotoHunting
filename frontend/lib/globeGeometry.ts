/** Unit-sphere geometry: expensive trigonometry is done once, not per frame. */
export type GeoPoint = [number, number];
export type DetailLevel = "world" | "regional" | "detail";
export type PreparedRing = {
  name: string;
  vertices: Float32Array;
  bounds: [number, number, number, number, number, number];
};
export type Projection = {
  east: [number, number, number];
  north: [number, number, number];
  front: [number, number, number];
  centerX: number; centerY: number; radius: number;
};
const RAD = Math.PI / 180;

export function unitVector(longitude: number, latitude: number): [number, number, number] {
  const phi = latitude * RAD, lambda = longitude * RAD;
  return [Math.cos(phi) * Math.cos(lambda), Math.cos(phi) * Math.sin(lambda), Math.sin(phi)];
}

export function prepareRing(name: string, points: GeoPoint[]): PreparedRing {
  const vertices = new Float32Array(points.length * 3);
  const bounds: PreparedRing["bounds"] = [Infinity, -Infinity, Infinity, -Infinity, Infinity, -Infinity];
  points.forEach(([longitude, latitude], index) => {
    const vector = unitVector(longitude, latitude);
    for (let axis = 0; axis < 3; axis++) {
      vertices[index * 3 + axis] = vector[axis];
      bounds[axis * 2] = Math.min(bounds[axis * 2], vector[axis]);
      bounds[axis * 2 + 1] = Math.max(bounds[axis * 2 + 1], vector[axis]);
    }
  });
  return {name, vertices, bounds};
}

export function projection(longitude: number, latitude: number, centerX: number, centerY: number, radius: number): Projection {
  const sinLon = Math.sin(longitude * RAD), cosLon = Math.cos(longitude * RAD);
  const sinLat = Math.sin(latitude * RAD), cosLat = Math.cos(latitude * RAD);
  return {east: [-sinLon, cosLon, 0], north: [-sinLat * cosLon, -sinLat * sinLon, cosLat],
    front: [cosLat * cosLon, cosLat * sinLon, sinLat], centerX, centerY, radius};
}

export function projectVector(vector: ArrayLike<number>, view: Projection) {
  const [x, y, z] = [vector[0], vector[1], vector[2]];
  return {x: view.centerX + view.radius * (view.east[0] * x + view.east[1] * y),
    y: view.centerY - view.radius * (view.north[0] * x + view.north[1] * y + view.north[2] * z),
    depth: view.front[0] * x + view.front[1] * y + view.front[2] * z};
}

function range(bounds: PreparedRing["bounds"], axis: [number, number, number]): [number, number] {
  let min = 0, max = 0;
  for (let i = 0; i < 3; i++) {
    const a = bounds[i * 2] * axis[i], b = bounds[i * 2 + 1] * axis[i];
    min += Math.min(a, b); max += Math.max(a, b);
  }
  return [min, max];
}

/** Conservative box culling also skips off-screen islands at high zoom. */
export function ringVisible(ring: PreparedRing, view: Projection, width: number, height: number): boolean {
  if (range(ring.bounds, view.front)[1] <= .005) return false;
  const x = range(ring.bounds, view.east), y = range(ring.bounds, view.north);
  const left = view.centerX + view.radius * x[0], right = view.centerX + view.radius * x[1];
  const top = view.centerY - view.radius * y[1], bottom = view.centerY - view.radius * y[0];
  return right >= -2 && left <= width + 2 && bottom >= -2 && top <= height + 2
    && Math.max(right - left, bottom - top) >= .45;
}

export function traceRing(context: Pick<CanvasRenderingContext2D, "moveTo" | "lineTo">, ring: PreparedRing, view: Projection): number {
  let drawing = false, visible = 0;
  const v = ring.vertices, e = view.east, n = view.north, f = view.front;
  for (let i = 0; i < v.length; i += 3) {
    const x = v[i], y = v[i + 1], z = v[i + 2];
    if (f[0] * x + f[1] * y + f[2] * z <= .005) { drawing = false; continue; }
    const px = view.centerX + view.radius * (e[0] * x + e[1] * y);
    const py = view.centerY - view.radius * (n[0] * x + n[1] * y + n[2] * z);
    if (drawing) context.lineTo(px, py); else context.moveTo(px, py);
    drawing = true; visible++;
  }
  return visible;
}

export function detailLevel(zoom: number, moving: boolean): DetailLevel {
  if (moving) return zoom >= 4 ? "regional" : "world";
  return zoom >= 4 ? "detail" : zoom >= 1.8 ? "regional" : "world";
}

export function renderPixelRatio(deviceRatio: number, width: number, height: number, moving: boolean, tv: boolean): number {
  const target = moving || tv ? 1 : Math.min(deviceRatio || 1, 2);
  return Math.max(.5, Math.min(target, Math.sqrt(8_000_000 / Math.max(1, width * height))));
}

export function prepareGrid(step: number): PreparedRing[] {
  const lines: PreparedRing[] = [];
  for (let lat = -80; lat <= 80; lat += step) {
    const points: GeoPoint[] = [];
    for (let lon = -180; lon <= 180; lon += 3) points.push([lon, lat]);
    lines.push(prepareRing("grid", points));
  }
  for (let lon = -180; lon < 180; lon += step) {
    const points: GeoPoint[] = [];
    for (let lat = -88; lat <= 88; lat += 2) points.push([lon, lat]);
    lines.push(prepareRing("grid", points));
  }
  return lines;
}
