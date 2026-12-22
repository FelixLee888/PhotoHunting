type Point = { x: number; y: number };
type Camera = { longitude: number; latitude: number; zoom: number };
const clamp = (n: number, min: number, max: number) => Math.max(min, Math.min(max, n));
const center = (points: Point[]): Point => points.length > 1
  ? { x: (points[0].x + points[1].x) / 2, y: (points[0].y + points[1].y) / 2 }
  : points[0];
const distance = (points: Point[]) => points.length > 1
  ? Math.hypot(points[0].x - points[1].x, points[0].y - points[1].y) : 0;

/** Keeps the camera continuous as fingers enter and leave a map gesture. */
export class MapGestures {
  private pointers = new Map<number, Point>();
  private origin: Point = { x: 0, y: 0 };
  private camera: Camera = { longitude: 0, latitude: 0, zoom: 1 };
  private span = 0;
  private multiple = false;
  moved = false;
  get active() { return this.pointers.size > 0; }
  private rebase(camera: Camera) {
    const points = [...this.pointers.values()].slice(0, 2);
    if (points.length) this.origin = center(points);
    this.span = distance(points);
    this.camera = { ...camera };
  }
  start(id: number, point: Point, camera: Camera) {
    if (!this.active) { this.moved = false; this.multiple = false; }
    this.pointers.set(id, point);
    this.multiple ||= this.pointers.size > 1;
    this.rebase(camera);
  }
  move(id: number, point: Point, maxZoom: number): Camera | null {
    if (!this.pointers.has(id)) return null;
    this.pointers.set(id, point);
    const points = [...this.pointers.values()].slice(0, 2);
    const midpoint = center(points);
    const dx = midpoint.x - this.origin.x, dy = midpoint.y - this.origin.y;
    const span = distance(points);
    this.moved ||= Math.hypot(dx, dy) > 5 || Math.abs(span - this.span) > 5;
    const longitude = this.camera.longitude - dx * .28 / this.camera.zoom;
    return {
      longitude: ((longitude + 180) % 360 + 360) % 360 - 180,
      latitude: clamp(this.camera.latitude + dy * .2 / this.camera.zoom, -70, 70),
      zoom: this.span > 0 ? clamp(this.camera.zoom * span / this.span, .72, maxZoom) : this.camera.zoom,
    };
  }
  end(id: number, point: Point, camera: Camera, cancelled = false) {
    const previous = this.pointers.get(id);
    if (!previous) return false;
    const tap = !cancelled && !this.multiple && !this.moved
      && Math.hypot(point.x - this.origin.x, point.y - this.origin.y) <= 5;
    this.pointers.delete(id);
    this.rebase(camera);
    return tap;
  }
}
