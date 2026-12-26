import * as THREE from "three";
const isSamsungTV = typeof navigator !== 'undefined' && /SAMSUNG|SmartTv/i.test(navigator.userAgent);

const BOW_X = -9.4;
const STERN_X = 8.9;
const LOA = STERN_X - BOW_X;
const BASE_Y = .035;
const YAW = -.52;

const clamp01 = (value: number) => Math.min(1, Math.max(0, value));
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;
const smoothstep = (from: number, to: number, value: number) => {
  const t = clamp01((value - from) / (to - from));
  return t * t * (3 - 2 * t);
};
const stationU = (x: number) => clamp01((x - BOW_X) / LOA);

// Beam is measured from the centreline. The deck flares out broadly at the
// bow while the waterline entry stays fine, like the transom-stern sloop in
// the reference: long foredeck, roomy aft cockpit and a wide swim platform.
const deckBeamAt = (u: number) =>
  2.72 * Math.pow(Math.sin(Math.min(1, u / .68) * Math.PI / 2), .78) *
  (1 - .10 * smoothstep(.68, 1, u));
const waterBeamAt = (u: number) =>
  2.42 * Math.pow(Math.sin(Math.min(1, u / .80) * Math.PI / 2), 1.55) *
  (1 - .11 * smoothstep(.72, 1, u));
const sheerAt = (u: number) =>
  1.37 + .40 * Math.pow(1 - u, 2.2) + .04 * Math.pow(u, 2.5);
const keelAt = (u: number) =>
  -1.05 + 1.12 * Math.pow(1 - u, 3.5) + .15 * Math.pow(u, 4);

function hullHalfBeamAt(u: number, y: number) {
  const top = sheerAt(u), bottom = keelAt(u);
  const t = clamp01((y - bottom) / (top - bottom));
  const tWater = clamp01(-bottom / (top - bottom));
  if (t <= tWater) {
    return Math.max(.012, waterBeamAt(u) * Math.pow(t / Math.max(.0001, tWater), .55));
  }
  return Math.max(.012, waterBeamAt(u) + (deckBeamAt(u) - waterBeamAt(u)) *
    Math.pow((t - tWater) / Math.max(.0001, 1 - tWater), 1.15));
}
const hullSideAt = (x: number, y: number) => hullHalfBeamAt(stationU(x), y);
// Raked stem: the bow above the water is carried forward of the waterline
// entry, turning the old slab-sided end into a fine, lifted plumb bow.
const bowRakeAt = (u: number, t: number) =>
  1.3 * Math.pow(1 - u, 3) * Math.pow(1 - t, 1.35);
const hullXAt = (u: number, t: number) => lerp(BOW_X, STERN_X, u) + bowRakeAt(u, t);

function cabinBaseBeamAt(x: number) {
  return deckBeamAt(stationU(x)) * (.68 + .15 * smoothstep(-4.65, .8, x));
}
function cabinBaseYAt(x: number) {
  return sheerAt(stationU(x)) + .01;
}
function cabinRoofAt(x: number) {
  const deck = sheerAt(stationU(x)) + .02;
  if (x <= -2.35) return lerp(deck + .08, 2.11, smoothstep(-4.65, -2.35, x));
  if (x <= .55) return 2.11 + .03 * Math.sin(((x + 2.35) / 2.9) * Math.PI);
  return lerp(2.13, 1.93, smoothstep(.55, 1.38, x));
}
function cabinSideZAt(x: number, y: number) {
  const beam = cabinBaseBeamAt(x), roof = cabinRoofAt(x), base = cabinBaseYAt(x);
  const shoulderY = roof - .2;
  if (y <= shoulderY) {
    return lerp(beam, beam * .86, clamp01((y - base) / Math.max(.001, shoulderY - base)));
  }
  return lerp(beam * .86, beam * .7, clamp01((y - shoulderY) / Math.max(.001, roof - shoulderY)));
}

export function createSailboat() {
  const group = new THREE.Group();
  const basePosition = new THREE.Vector3(18, BASE_Y, -6);
  group.position.copy(basePosition);
  group.rotation.y = YAW;
  group.scale.setScalar(2.2);
  const geometries = new Set<THREE.BufferGeometry>();
  const materials = new Set<THREE.Material>();
  const v = (x: number, y: number, z = 0) => new THREE.Vector3(x, y, z);

  const mesh = (geometry: THREE.BufferGeometry, material: THREE.Material) => {
    geometries.add(geometry); materials.add(material);
    const object = new THREE.Mesh(geometry, material);
    object.castShadow = true; object.receiveShadow = true;
    group.add(object);
    return object;
  };
  const line = (points: THREE.Vector3[], material: THREE.LineBasicMaterial) => {
    const geometry = new THREE.BufferGeometry().setFromPoints(points);
    geometries.add(geometry); materials.add(material);
    const object = new THREE.Line(geometry, material);
    group.add(object);
    return object;
  };
  const rod = (a: THREE.Vector3, b: THREE.Vector3, radiusA: number, radiusB: number, material: THREE.Material, segments = 7) => {
    const direction = new THREE.Vector3().subVectors(b, a);
    const geometry = new THREE.CylinderGeometry(radiusB, radiusA, direction.length(), segments);
    geometries.add(geometry); materials.add(material);
    const object = new THREE.Mesh(geometry, material);
    object.position.copy(a).addScaledVector(direction, .5);
    object.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), direction.clone().normalize());
    object.castShadow = true; object.receiveShadow = true;
    group.add(object);
    return object;
  };
  const surface = (rows: THREE.Vector3[][], material: THREE.Material, colors?: number[][][]) => {
    const cols = rows[0].length, positions: number[] = [], tints: number[] = [], indices: number[] = [];
    rows.forEach((row, r) => row.forEach((point, c) => {
      positions.push(point.x, point.y, point.z);
      if (colors) tints.push(...colors[r][c]);
    }));
    for (let r = 0; r < rows.length - 1; r++) {
      for (let c = 0; c < cols - 1; c++) {
        const a = r * cols + c, b = (r + 1) * cols + c, d = r * cols + c + 1, e = (r + 1) * cols + c + 1;
        indices.push(a, b, d, b, e, d);
      }
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
    if (colors) geometry.setAttribute("color", new THREE.Float32BufferAttribute(tints, 3));
    geometry.setIndex(indices); geometry.computeVertexNormals();
    return mesh(geometry, material);
  };
  const quad = (points: THREE.Vector3[], material: THREE.Material) => {
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.Float32BufferAttribute(
      points.flatMap((point) => [point.x, point.y, point.z]), 3,
    ));
    geometry.setIndex([0, 1, 2, 0, 2, 3]); geometry.computeVertexNormals();
    return mesh(geometry, material);
  };
  const railBox = (a: THREE.Vector3, b: THREE.Vector3, height: number, width: number, material: THREE.Material) => {
    const dx = b.x - a.x, dz = b.z - a.z, length = Math.hypot(dx, dz);
    const object = mesh(new THREE.BoxGeometry(length, height, width), material);
    object.position.set((a.x + b.x) / 2, (a.y + b.y) / 2 + height / 2, (a.z + b.z) / 2);
    object.rotation.y = -Math.atan2(dz, dx);
    return object;
  };
  const lit = (color: string, roughness = .65, metalness = .03, side?: THREE.Side) =>
    new THREE.MeshStandardMaterial({ color, roughness, metalness, ...(side === undefined ? {} : { side }) });
  const doubleLit = (color: string, roughness = .65, metalness = .03) => lit(color, roughness, metalness, THREE.DoubleSide);

  const hullColorAt = (y: number, top: number): [number, number, number] => {
    const above = smoothstep(-.04, .30, y);
    const shade = .86 + .14 * Math.pow(clamp01(y / top), .6);
    return [lerp(.06, 1, above) * shade, lerp(.15, 1, above) * shade, lerp(.27, .99, above) * shade];
  };

  // Lofted round-bilge hull: a fine, flared bow curves into a beamy midbody
  // and ends in a broad, slightly raked transom instead of a squared-off box.
  const hullMaterial = new THREE.MeshStandardMaterial({
    color: "#f2f4f1", vertexColors: true, roughness: .42, metalness: .03, side: THREE.DoubleSide,
  });
  const hullStations = 32;
  const hullLevels = [0, .05, .12, .20, .30, .42, .54, .66, .77, .87, .94, .98, 1];
  const nearRows: THREE.Vector3[][] = [], farRows: THREE.Vector3[][] = [];
  const nearTints: number[][][] = [], farTints: number[][][] = [];
  for (let i = 0; i < hullStations; i++) {
    const u = Math.pow(i / (hullStations - 1), 1.38);
    const x = lerp(BOW_X, STERN_X, u), top = sheerAt(u), bottom = keelAt(u);
    const nearRow: THREE.Vector3[] = [], farRow: THREE.Vector3[] = [];
    const nearTint: number[][] = [], farTint: number[][] = [];
    for (const t of hullLevels) {
      const y = lerp(bottom, top, t), px = hullXAt(u, t);
      const halfBeam = hullHalfBeamAt(u, y), tint = hullColorAt(y, top);
      nearRow.push(v(px, y, halfBeam)); farRow.push(v(px, y, -halfBeam));
      nearTint.push(tint); farTint.push(tint);
    }
    nearRows.push(nearRow); farRows.push(farRow);
    nearTints.push(nearTint); farTints.push(farTint);
  }
  surface(nearRows, hullMaterial, nearTints);
  surface(farRows, hullMaterial, farTints);
  const transomRows: THREE.Vector3[][] = [], transomTints: number[][][] = [];
  for (const t of hullLevels) {
    const top = sheerAt(1), bottom = keelAt(1), y = lerp(bottom, top, t);
    const halfBeam = hullHalfBeamAt(1, y), x = STERN_X + .17 * t + .02;
    const row: THREE.Vector3[] = [], tintRow: number[][] = [];
    for (const s of [-1, -.55, 0, .55, 1]) {
      row.push(v(x, y, halfBeam * s)); tintRow.push(hullColorAt(y, top));
    }
    transomRows.push(row); transomTints.push(tintRow);
  }
  surface(transomRows, hullMaterial, transomTints);

  // Hull grid normals need a little help around the stem, where the stations
  // converge; the surface helper has already computed smooth vertex normals.

  // Thin navy cove stripe under the sheer and a crisp boot stripe at the
  // waterline. Both follow the flared hull surface rather than floating planes.
  const navy = doubleLit("#142f48", .42, .08);
  const bootNavy = doubleLit("#0e263b", .48, .06);
  const stripe = (low: (u: number) => number, high: (u: number) => number, offset: number, material: THREE.Material) => {
    for (const side of [1, -1]) {
      const rows: THREE.Vector3[][] = [];
      for (let i = 2; i < hullStations; i++) {
        const u = Math.pow(i / (hullStations - 1), 1.38);
        rows.push([low(u), high(u)].map((y) => {
          const t = (y - keelAt(u)) / Math.max(.001, sheerAt(u) - keelAt(u));
          return v(hullXAt(u, t), y, side * (hullHalfBeamAt(u, y) + offset));
        }));
      }
      surface(rows, material);
    }
  };
  stripe((u) => sheerAt(u) - .15, (u) => sheerAt(u) - .02, .034, navy);
  stripe(() => .14, () => .265, .03, bootNavy);

  // White deck, gently crowned across the beam and following the sheer line.
  const deckMaterial = doubleLit("#cbd5cf", .8, .01);
  const deckRows: THREE.Vector3[][] = [];
  for (let i = 0; i < hullStations; i++) {
    const u = Math.pow(i / (hullStations - 1), 1.38), x = lerp(BOW_X, STERN_X, u);
    const beam = deckBeamAt(u) * .99, y = sheerAt(u) + .012;
    deckRows.push([-1, -.7, -.4, -.15, .15, .4, .7, 1].map((s) =>
      v(x, y + .032 * (1 - s * s), beam * s)));
  }
  surface(deckRows, deckMaterial);

  // Low, sleek coachroof with tumblehome sides and a gently crowned roof.
  const cabinMaterial = doubleLit("#e1e7e2", .5, .03);
  const glassMaterial = doubleLit("#102b3e", .16, .45);
  const cabinXs = [-4.65, -4.38, -4.0, -3.5, -2.9, -2.2, -1.5, -.8, -.1, .55, 1.0, 1.38];
  const cabinRing = (x: number) => {
    const beam = cabinBaseBeamAt(x), roof = cabinRoofAt(x), base = cabinBaseYAt(x);
    const shoulderY = roof - .2, midY = lerp(base, roof, .48);
    return [
      v(x, base, -beam), v(x, midY, -beam * .995), v(x, shoulderY, -beam * .86), v(x, roof - .02, -beam * .7),
      v(x, roof + .055, 0),
      v(x, roof - .02, beam * .7), v(x, shoulderY, beam * .86), v(x, midY, beam * .995), v(x, base, beam),
    ];
  };
  const cabinRows = cabinXs.map((x) => cabinRing(x));
  surface(cabinRows, cabinMaterial);
  for (const x of [cabinXs[0], cabinXs[cabinXs.length - 1]]) {
    const ring = cabinRing(x);
    const center = v(x, (cabinBaseYAt(x) + cabinRoofAt(x)) / 2, 0);
    const positions: number[] = [];
    for (let i = 0; i < ring.length - 1; i++) {
      positions.push(center.x, center.y, center.z, ring[i].x, ring[i].y, ring[i].z, ring[i + 1].x, ring[i + 1].y, ring[i + 1].z);
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
    geometry.computeVertexNormals(); mesh(geometry, cabinMaterial);
  }

  // Long wraparound saloon windows: separate dark panes leave white mullions.
  const paneEdges = [-3.4, -2.46, -1.52, -.58, .26, 1.08];
  for (let i = 0; i < paneEdges.length - 1; i++) {
    const x0 = paneEdges[i] + .035, x1 = paneEdges[i + 1] - .035;
    for (const side of [1, -1]) {
      const topA = cabinRoofAt(x0) - .205, topB = cabinRoofAt(x1) - .205;
      const bottomA = Math.max(cabinBaseYAt(x0) + .085, topA - .33);
      const bottomB = Math.max(cabinBaseYAt(x1) + .085, topB - .33);
      quad([
        v(x0, topA, side * (cabinSideZAt(x0, topA) + .026)),
        v(x1, topB, side * (cabinSideZAt(x1, topB) + .026)),
        v(x1, bottomB, side * (cabinSideZAt(x1, bottomB) + .026)),
        v(x0, bottomA, side * (cabinSideZAt(x0, bottomA) + .026)),
      ], glassMaterial);
    }
  }
  // Raked front windscreen panes framed by the coachroof brow.
  for (const [z0, z1] of [[-.92, -.32], [-.28, .28], [.32, .92]]) {
    const top = cabinRoofAt(-4.18) - .16, bottom = top - .23;
    quad([
      v(-4.3, top, z0), v(-4.3, top, z1),
      v(-4.24, bottom, z1), v(-4.24, bottom, z0),
    ], glassMaterial);
  }

  // Deckhouse roof hatches, handrails and the dark companionway door.
  const hatchGlass = doubleLit("#122c3d", .18, .35);
  const hatchFrame = lit("#d4ddd8", .5, .05);
  const roofHatch = (x: number, width: number, depth: number) => {
    const roof = cabinRoofAt(x);
    const frame = mesh(new THREE.BoxGeometry(width + .16, .07, depth + .16), hatchFrame);
    frame.position.set(x, roof + .075, 0);
    const pane = mesh(new THREE.BoxGeometry(width, .055, depth), hatchGlass);
    pane.position.set(x, roof + .105, 0);
  };
  roofHatch(-3.0, .92, .72);
  roofHatch(.28, .78, .78);
  const roofRail = new THREE.LineBasicMaterial({ color: "#dce5df", transparent: true, opacity: .82 });
  const roofRailMetal = lit("#aab7b5", .32, .55);
  for (const side of [1, -1]) {
    const z = side * .56;
    line([v(-2.75, cabinRoofAt(-2.75) + .2, z), v(-1.75, cabinRoofAt(-1.75) + .2, z), v(-.75, cabinRoofAt(-.75) + .2, z)], roofRail);
    for (const x of [-2.68, -1.75, -.82]) {
      rod(v(x, cabinRoofAt(x) + .055, z), v(x, cabinRoofAt(x) + .2, z), .022, .022, roofRailMetal, 5);
    }
  }
  const companionway = mesh(new THREE.BoxGeometry(.04, .48, .72), glassMaterial);
  companionway.position.set(1.405, cabinBaseYAt(1.38) + .24, 0);
  companionway.rotation.z = .12;

  // Foredeck hatch, teak toe rail details and flush deck vents.
  const foreHatchFrame = mesh(new THREE.BoxGeometry(1.34, .075, .88), hatchFrame);
  foreHatchFrame.position.set(-6.15, sheerAt(stationU(-6.15)) + .09, .08);
  foreHatchFrame.rotation.z = -.055;
  const foreHatch = mesh(new THREE.BoxGeometry(1.08, .055, .64), hatchGlass);
  foreHatch.position.set(-6.15, sheerAt(stationU(-6.15)) + .135, .08);
  foreHatch.rotation.z = -.055;

  // Open aft cockpit with a teak sole, white coamings, benches, twin helm
  // wheels, cockpit table and the wide transom / swim platform behind it.
  const cockpitSole = doubleLit("#192e3b", .78, .02);
  const floorShape = new THREE.Shape();
  floorShape.moveTo(1.36, -1.36); floorShape.lineTo(7.64, -1.64);
  floorShape.lineTo(7.64, 1.64); floorShape.lineTo(1.36, 1.36); floorShape.closePath();
  const floorGeometry = new THREE.ShapeGeometry(floorShape);
  floorGeometry.rotateX(-Math.PI / 2);
  const cockpitFloor = mesh(floorGeometry, cockpitSole);
  cockpitFloor.position.y = 1.475;
  const coamingMaterial = lit("#d9e1dc", .52, .03);
  const benchMaterial = lit("#b3a58d", .72, .02);
  for (const side of [1, -1]) {
    railBox(v(1.3, 1.44, side * 1.36), v(7.62, 1.42, side * 1.64), .3, .13, coamingMaterial);
    const bench = mesh(new THREE.BoxGeometry(4.7, .1, .45), benchMaterial);
    bench.position.set(4.15, 1.61, side * 1.18);
    bench.rotation.y = -side * .043;
    const benchBack = mesh(new THREE.BoxGeometry(4.72, .28, .08), benchMaterial);
    benchBack.position.set(4.15, 1.73, side * 1.44);
    benchBack.rotation.y = -side * .043;
  }
  // Wet-bar / engine locker at the front of the cockpit.
  railBox(v(1.52, 1.45, -1.28), v(1.52, 1.45, 1.28), .36, .34, coamingMaterial);

  // Teak slats on the cockpit sole give it a warm, finished look.
  const slatMaterial = lit("#796856", .76, .02);
  for (const z of [-1.02, -.68, -.34, 0, .34, .68, 1.02]) {
    const slat = mesh(new THREE.BoxGeometry(5.8, .025, .055), slatMaterial);
    slat.position.set(4.5, 1.495, z);
  }

  // Twin helm pedestals with large wheels, visible from the stern quarter.
  const darkMetal = lit("#4f6270", .34, .55);
  const metalMaterial = lit("#a4b2b0", .3, .62);
  const wheelMaterial = lit("#c2cdca", .34, .5);
  for (const side of [1, -1]) {
    const wheelZ = side * 1.05;
    rod(v(6.38, 1.47, wheelZ), v(6.3, 2.22, wheelZ), .11, .075, darkMetal);
    const hub = mesh(new THREE.CylinderGeometry(.11, .11, .2, 12), darkMetal);
    hub.setRotationFromEuler(new THREE.Euler(0, 0, Math.PI / 2));
    hub.position.set(6.05, 2.26, wheelZ);
    const wheel = mesh(new THREE.TorusGeometry(.46, .05, 7, 28), wheelMaterial);
    wheel.position.set(6.05, 2.26, wheelZ); wheel.rotation.y = Math.PI / 2;
    for (const angle of [0, Math.PI / 3, 2 * Math.PI / 3]) {
      const dy = Math.sin(angle) * .41, dz = Math.cos(angle) * .41;
      rod(v(6.05, 2.26 - dy, wheelZ - dz), v(6.05, 2.26 + dy, wheelZ + dz), .018, .018, metalMaterial, 4);
    }
  }
  // Folded cockpit table on a central pedestal.
  rod(v(4.72, 1.48, 0), v(4.72, 2.02, 0), .075, .06, darkMetal);
  const tableTop = mesh(new THREE.BoxGeometry(1.35, .07, 1.05), lit("#d5dbd4", .5, .04));
  tableTop.position.set(4.72, 2.055, 0);
  const tableLeaf = mesh(new THREE.BoxGeometry(.34, .055, 1.0), benchMaterial);
  tableLeaf.position.set(5.46, 2.07, 0);

  // Swim platform and open transom rail across the broad stern.
  const platform = mesh(new THREE.BoxGeometry(.86, .12, 3.25), lit("#b9c3bd", .62, .02));
  platform.position.set(9.1, .52, 0);
  platform.rotation.z = -.06;
  const platformTeak = mesh(new THREE.BoxGeometry(.68, .035, 2.92), lit("#8d7961", .76, .02));
  platformTeak.position.set(9.08, .6, 0);
  platformTeak.rotation.z = -.06;
  for (const z of [-1.35, 1.35]) rod(v(8.72, .95, z), v(9.35, .95, z), .035, .035, metalMaterial, 5);
  rod(v(9.35, .95, -1.35), v(9.35, .95, 1.35), .035, .035, metalMaterial, 5);
  rod(v(9.35, .95, -1.35), v(9.35, .62, -1.35), .032, .032, metalMaterial, 5);
  rod(v(9.35, .95, 1.35), v(9.35, .62, 1.35), .032, .032, metalMaterial, 5);

  // Navy sprayhood over the companionway, with a glazed side panel and a pale
  // stainless frame. This is the strongest colour cue on the reference sloop.
  const dodgerXs = [1.18, 1.42, 2.0, 2.55, 2.88];
  const dodgerTops = [2.54, 2.61, 2.64, 2.57, 2.33];
  const dodgerHalf = [1.38, 1.44, 1.5, 1.52, 1.5];
  const dodgerArc = (i: number, s: number) => {
    const x = dodgerXs[i], half = dodgerHalf[i], base = 1.45, topY = dodgerTops[i];
    const z = half * s;
    const arch = Math.pow(Math.max(0, 1 - Math.pow(Math.abs(s), 2.25)), .56);
    return v(x, lerp(base, topY, arch), z);
  };
  const dodgerS = [-1, -.82, -.6, -.32, 0, .32, .6, .82, 1];
  const dodgerMaterial = doubleLit("#193b68", .62, .03);
  surface(dodgerXs.map((_, i) => dodgerS.map((s) => dodgerArc(i, s))), dodgerMaterial);
  // Glazed side lights set just proud of the canvas.
  const dodgerGlass = doubleLit("#34638f", .18, .25);
  for (const side of [1, -1]) {
    const s0 = side * .66, s1 = side * .9, s2 = side * .99;
    const rows: THREE.Vector3[][] = [1.52, 2.02, 2.48].map((x) => {
      const at = (s: number) => {
        const z = Math.abs(s) * 1.5, arch = Math.pow(Math.max(0, 1 - Math.pow(Math.abs(s), 2.25)), .56);
        const y = lerp(1.45, 2.61, arch);
        return v(x, y + .012, side * (z + .028));
      };
      return [at(s0), at(s1), at(s2)];
    });
    surface(rows, dodgerGlass);
  }
  const frameMaterial = lit("#c4d0cf", .3, .55);
  for (const i of [0, 3]) {
    const hoopPts = dodgerS.map((s) => dodgerArc(i, s));
    line(hoopPts, new THREE.LineBasicMaterial({ color: "#bccacb", transparent: true, opacity: .9 }));
    for (const s of [-.86, .86]) {
      const p = dodgerArc(i, s);
      rod(v(p.x, 1.43, p.z), p, .03, .03, frameMaterial, 5);
    }
  }
  for (const s of [-.45, 0, .45]) {
    line([dodgerArc(0, s), dodgerArc(1, s), dodgerArc(2, s), dodgerArc(3, s), dodgerArc(4, s)],
      new THREE.LineBasicMaterial({ color: "#9fb2bb", transparent: true, opacity: .55 }));
  }

  // Tall, aft-raked mast stepped on the coachroof. The boom now sweeps aft
  // over the cockpit with a long, tapered furled mainsail cover, so the bow
  // and stern silhouettes match a real cruising sloop.
  const mastBottom = v(-1.9, 2.08, .03), mastTop = v(-.95, 26.15, .03);
  const mastPoint = (t: number) => mastBottom.clone().lerp(mastTop, t);
  const mastMaterial = lit("#b8c3c5", .37, .4);
  rod(mastBottom, mastTop, .21, .115, mastMaterial, 10);
  rod(mastBottom, v(mastBottom.x, 2.42, mastBottom.z), .245, .225, darkMetal, 10);
  const mastHeadCap = mesh(new THREE.CylinderGeometry(.15, .15, .18, 10), darkMetal);
  mastHeadCap.position.set(mastTop.x, mastTop.y + .08, mastTop.z);

  const spreaders = [
    { t: .40, span: .98, sweep: .2 },
    { t: .66, span: .7, sweep: .17 },
  ];
  for (const spreader of spreaders) {
    const center = mastPoint(spreader.t);
    for (const side of [1, -1]) {
      rod(center, v(center.x + spreader.sweep, center.y, center.z + side * spreader.span), .055, .038, metalMaterial, 6);
    }
  }

  // Standing rigging: forestay with furled headsail, split backstay, cap and
  // lower shrouds led over both swept spreaders to chainplates on the deck.
  const rigMaterial = new THREE.LineBasicMaterial({ color: "#a4bbc5", transparent: true, opacity: .76 });
  const bowPoint = v(-9.38, 1.86, .03), mastHead = mastPoint(.988);
  line([bowPoint, mastHead], rigMaterial);
  for (const side of [1, -1]) {
    const sternQuarter = v(8.38, sheerAt(stationU(8.38)) + .08, side * 1.68);
    line([mastPoint(.985), sternQuarter], rigMaterial);
    const upperTip = v(mastPoint(.66).x + spreaders[1].sweep, mastPoint(.66).y, side * spreaders[1].span);
    const lowerTip = v(mastPoint(.40).x + spreaders[0].sweep, mastPoint(.40).y, side * spreaders[0].span);
    const capChain = v(-.62, sheerAt(stationU(-.62)) + .07, side * deckBeamAt(stationU(-.62)) * .93);
    const lowerChain = v(-2.28, sheerAt(stationU(-2.28)) + .07, side * deckBeamAt(stationU(-2.28)) * .93);
    line([v(mastPoint(.985).x, mastPoint(.985).y, side * .1), upperTip, capChain], rigMaterial);
    line([v(mastPoint(.73).x, mastPoint(.73).y, side * .12), lowerTip, lowerChain], rigMaterial);
  }
  const jibTop = bowPoint.clone().lerp(mastHead, .39);
  const jibFurl = lit("#cdd5cf", .8, .01);
  rod(bowPoint.clone().lerp(mastHead, .016), bowPoint.clone().lerp(mastHead, .045), .085, .07, metalMaterial, 8);
  rod(bowPoint.clone().lerp(mastHead, .05), jibTop, .095, .04, jibFurl, 9);

  // Boom, gooseneck, furled mainsail with lazy-jack ties and solid vang.
  const boomA = v(-1.62, 3.86, .03), boomB = v(5.95, 3.22, .03);
  rod(v(mastPoint(.077).x - .12, 3.86, .03), boomA, .075, .06, darkMetal, 8);
  const sailCoverMaterial = lit("#cbd5cf", .82, .01);
  rod(boomA, boomB, .4, .12, sailCoverMaterial, 12);
  const tieMaterial = lit("#40566a", .62, .08);
  const boomDirection = boomB.clone().sub(boomA).normalize();
  for (const t of [.16, .33, .5, .67, .84]) {
    const center = boomA.clone().lerp(boomB, t);
    const radius = .4 + (.12 - .4) * t + .028;
    rod(center.clone().addScaledVector(boomDirection, -.05), center.clone().addScaledVector(boomDirection, .05), radius, radius, tieMaterial, 10);
  }
  const coverSeam: THREE.Vector3[] = [];
  for (let i = 0; i <= 12; i++) {
    const t = lerp(.04, .96, i / 12), center = boomA.clone().lerp(boomB, t);
    coverSeam.push(v(center.x, center.y + .4 + (.12 - .4) * t + .012, center.z));
  }
  line(coverSeam, new THREE.LineBasicMaterial({ color: "#879ca5", transparent: true, opacity: .55 }));
  rod(v(-1.78, 2.38, .03), boomA.clone().lerp(boomB, .23).add(v(0, -.32, 0)), .055, .04, darkMetal, 8);
  line([mastPoint(.955), boomB.clone().lerp(boomA, .03)],
    new THREE.LineBasicMaterial({ color: "#b6c8cf", transparent: true, opacity: .62 }));
  // Mainsheet led from the boom down to a traveller at the cockpit front.
  const ropeMaterial = lit("#8494a0", .74, .02);
  rod(v(5.05, 1.62, 0), v(4.86, 2.16, 0), .022, .022, ropeMaterial, 5);
  rod(v(4.86, 2.16, 0), boomA.clone().lerp(boomB, .82).add(v(0, -.26, 0)), .022, .022, ropeMaterial, 5);
  const traveller = mesh(new THREE.BoxGeometry(.24, .07, 1.6), darkMetal);
  traveller.position.set(5.05, 1.57, 0);

  // Coachroof and cockpit winches, deck cleats and the bow anchor roller.
  for (const side of [1, -1]) {
    rod(v(.52, cabinRoofAt(.52) - .02, side * .92), v(.52, cabinRoofAt(.52) + .24, side * .92), .105, .095, metalMaterial, 12);
    rod(v(.52, cabinRoofAt(.52) + .24, side * .92), v(.52, cabinRoofAt(.52) + .28, side * .92), .075, .07, darkMetal, 10);
    rod(v(1.95, 1.7, side * 1.43), v(1.95, 1.94, side * 1.43), .11, .1, metalMaterial, 12);
  }
  rod(v(-9.36, 1.78, .03), v(-9.92, 1.84, .03), .055, .042, metalMaterial, 7);
  const anchorShank = rod(v(-9.82, 1.82, .03), v(-9.68, 1.65, .03), .035, .03, darkMetal, 6);
  anchorShank.castShadow = true;

  // Lifelines, stanchions, bow pulpit and stern pushpit follow the deck edge.
  const railMaterial = new THREE.LineBasicMaterial({ color: "#cbd8da", transparent: true, opacity: .8 });
  const stanchionMaterial = lit("#b3c1c1", .3, .6);
  const edgeAt = (u: number, side: number, height: number) =>
    v(lerp(BOW_X, STERN_X, u), sheerAt(u) + height, side * deckBeamAt(u) * .93);
  const railUs = [.048, .095, .17, .26, .36, .47, .58, .69, .80, .90, .982];
  const bowTopY = sheerAt(.048) + .95;
  for (const side of [1, -1]) {
    line(railUs.map((u) => edgeAt(u, side, .93)), railMaterial);
    line(railUs.map((u) => edgeAt(u, side, .5)), railMaterial);
    for (const u of railUs.slice(1)) {
      const point = edgeAt(u, side, .06);
      rod(point, edgeAt(u, side, .93), .03, .028, stanchionMaterial, 5);
    }
    // Bow pulpit sweep to the stem and down to the foredeck.
    const bowStart = edgeAt(.048, side, .93);
    line([
      bowStart, v(-9.28, bowTopY, side * .54), v(-9.66, bowTopY + .02, side * .22),
      v(-9.72, bowTopY + .02, 0),
    ], railMaterial);
    rod(v(-9.18, sheerAt(stationU(-9.18)) + .07, side * .5), v(-9.28, bowTopY, side * .54), .032, .03, stanchionMaterial, 5);
    line([
      edgeAt(.048, side, .5), v(-9.25, bowTopY - .43, side * .5), v(-9.64, bowTopY - .41, side * .22),
      v(-9.7, bowTopY - .41, 0),
    ], railMaterial);
    // Stern pushpit wraps around the transom and swim platform.
    const railEnd = edgeAt(.982, side, .93);
    const pushpitTop = [
      railEnd, v(8.86, railEnd.y + .02, side * 1.86), v(9.2, railEnd.y, side * 1.42), v(9.28, railEnd.y - .03, side * .55),
    ];
    line(pushpitTop, railMaterial);
    const railLow = edgeAt(.982, side, .5);
    line([railLow, v(8.9, railLow.y, side * 1.82), v(9.22, railLow.y - .08, side * 1.38)], railMaterial);
    for (const [x, z, lowY] of [[9.2, side * 1.42, .56], [9.28, side * .55, .58]]) {
      rod(v(x, lowY, z), v(x, railEnd.y, z), .032, .03, stanchionMaterial, 5);
    }
  }
  line([v(-9.72, bowTopY + .02, 0), v(-9.7, bowTopY - .41, 0)], railMaterial);
  line([v(9.28, sheerAt(1) + .92, -.55), v(9.28, sheerAt(1) + .92, .55)], railMaterial);
  line([v(9.22, sheerAt(1) + .42, -.55), v(9.22, sheerAt(1) + .42, .55)], railMaterial);

  // Radar pole with white radome and the warm masthead, bow and stern lights.
  const sternDeckY = sheerAt(1) + .02;
  rod(v(8.42, sternDeckY, -.2), v(8.42, 5.08, -.2), .07, .045, metalMaterial, 7);
  const radome = mesh(new THREE.SphereGeometry(.62, isSamsungTV?10:16, isSamsungTV?6:8), lit("#e6ece8", .45, .05));
  radome.position.set(8.42, 5.25, -.2); radome.scale.set(1, .58, 1.12);
  radome.userData.noReflect = true;
  const radomeBase = mesh(new THREE.CylinderGeometry(.2, .23, .16, 12), darkMetal);
  radomeBase.position.set(8.42, 4.94, -.2); radomeBase.userData.noReflect = true;
  const mastLight = mesh(new THREE.SphereGeometry(.2, isSamsungTV?4:6, isSamsungTV?2:4), new THREE.MeshBasicMaterial({ color: "#ffdca0" }));
  mastLight.position.set(mastTop.x, mastTop.y + .34, mastTop.z);
  const sternLight = mesh(new THREE.SphereGeometry(.12, 9, 7), new THREE.MeshBasicMaterial({ color: "#ffbd72" }));
  sternLight.position.set(8.86, sheerAt(1) + 1.05, 1.78);
  const bowLight = mesh(new THREE.SphereGeometry(.1, 8, 6), new THREE.MeshBasicMaterial({ color: "#ffdca0" }));
  bowLight.position.set(-9.48, sheerAt(0) + .14, 0);
  line([v(mastTop.x, mastTop.y + .55, mastTop.z), v(mastTop.x - .68, mastTop.y + .48, mastTop.z + .28),
    v(mastTop.x - .27, mastTop.y + .38, mastTop.z + .16)], rigMaterial);

  // Warm cockpit lamp tucked under the sprayhood and gentle fill lights.
  const cockpitLamp = new THREE.PointLight("#ffc27d", 42, 24, 2);
  cockpitLamp.position.set(2.35, 2.34, .2);
  group.add(cockpitLamp);

  // HASSLE nameplate: raised navy script with a fine gold underline, placed
  // high on the white topside band between the cove stripe and boot stripe.
  const nameCanvas = document.createElement("canvas");
  nameCanvas.width = 512; nameCanvas.height = 160;
  const nameCtx = nameCanvas.getContext("2d")!;
  const nameWord = "HASSLE";
  // Keep the script word comfortably inside the 512×160 plate with clear
  // margins on every side so the swashes and final letter are never clipped.
  const nameFont = `italic 700 100px "Apple Chancery", "Snell Roundhand", "Segoe Script", "Brush Script MT", "Iowan Old Style", Georgia, serif`;
  nameCtx.clearRect(0, 0, nameCanvas.width, nameCanvas.height);
  nameCtx.font = nameFont;
  nameCtx.textAlign = "center"; nameCtx.textBaseline = "middle";
  const nameWidth = nameCtx.measureText(nameWord).width;
  const nameStretch = Math.min(1, 360 / Math.max(1, nameWidth));
  nameCtx.save();
  // Shift left slightly to balance Apple Chancery's italic right overhang.
  nameCtx.translate(241, 72); nameCtx.scale(nameStretch, 1);
  const nameGradient = nameCtx.createLinearGradient(0, -55, 0, 60);
  nameGradient.addColorStop(0, "#0a2033");
  nameGradient.addColorStop(.5, "#1b4564");
  nameGradient.addColorStop(1, "#0a2338");
  nameCtx.lineJoin = "round";
  nameCtx.lineWidth = 5;
  nameCtx.strokeStyle = "rgba(8, 25, 40, .68)";
  nameCtx.shadowColor = "rgba(224, 243, 255, .52)";
  nameCtx.shadowBlur = 3; nameCtx.shadowOffsetY = 2;
  nameCtx.strokeText(nameWord, 0, 0);
  nameCtx.shadowColor = "transparent";
  nameCtx.fillStyle = nameGradient;
  nameCtx.fillText(nameWord, 0, 0);
  nameCtx.restore();
  nameCtx.strokeStyle = "rgba(190, 155, 92, .96)";
  nameCtx.lineWidth = 4; nameCtx.lineCap = "round";
  nameCtx.beginPath(); nameCtx.moveTo(86, 134);
  nameCtx.quadraticCurveTo(256, 138, 426, 134); nameCtx.stroke();
  nameCtx.fillStyle = "rgba(190, 155, 92, .96)";
  for (const [x, y] of [[78, 134], [434, 134]]) {
    nameCtx.beginPath(); nameCtx.arc(x, y, 4.5, 0, Math.PI * 2); nameCtx.fill();
  }
  const nameTexture = new THREE.CanvasTexture(nameCanvas);
  nameTexture.colorSpace = THREE.SRGBColorSpace;
  nameTexture.anisotropy = 1;
  const nameMaterial = new THREE.MeshBasicMaterial({
    map: nameTexture, transparent: true, depthWrite: false, toneMapped: false,
  });
  // Sit the plate a little lower on the topside and tilt it to the hull's
  // flare so the entire script word, including the tall swashes above H and
  // the gold rule, stays proud of the white hull rather than sinking into it.
  const nameX = 3.2, nameY = .6;
  const nameSlope = (hullSideAt(nameX, nameY + .01) - hullSideAt(nameX, nameY - .01)) / .02;
  const nameZ = hullSideAt(nameX, nameY) + .07;
  const namePlateWidth = 3.8;
  const nameGeometry = new THREE.PlaneGeometry(namePlateWidth, namePlateWidth * 320 / 1024);
  const namePlate = mesh(nameGeometry, nameMaterial);
  namePlate.castShadow = false;
  namePlate.position.set(nameX, nameY, nameZ);
  namePlate.rotation.x = Math.atan(nameSlope);

  // Soft, wave-broken contact shadow under the hull. It follows the same low
  // swell as the sea and is drawn before the planar reflection.
  const waveChunk = `
    vec3 seaPoint(vec3 p, float time){
      p.y += sin(p.x * .13 + time * .7) * .12 + sin(p.z * .19 - time * .6) * .13;
      return p;
    }`;
  const shadowMaterial = new THREE.ShaderMaterial({
    uniforms: { uTime: { value: 0 } },
    vertexShader: `
      uniform float uTime; varying vec3 vWorld; varying vec2 vUv;
      ${waveChunk}
      void main(){
        vUv = uv;
        vec3 world = seaPoint((modelMatrix * vec4(position, 1.)).xyz, uTime);
        world.y += .018; vWorld = world;
        gl_Position = projectionMatrix * viewMatrix * vec4(world, 1.);
      }`,
    fragmentShader: `
      uniform float uTime; varying vec3 vWorld; varying vec2 vUv;
      void main(){
        vec2 d = (vUv - .5) / vec2(.385, .31);
        float r = length(d);
        float soft = 1. - smoothstep(.18, 1., r);
        float ripple = .7 + .3 * smoothstep(-.35, .55, sin(vWorld.z * 5.6 + vWorld.x * 1.4 + uTime * 2.4));
        float alpha = soft * ripple * .62;
        gl_FragColor = vec4(.002, .005, .013, alpha);
      }`,
    transparent: true, depthWrite: false, depthTest: true, side: THREE.DoubleSide,
  });
  const shadowGeometry = new THREE.PlaneGeometry(31, 15);
  shadowGeometry.rotateX(-Math.PI / 2);
  const shadowMesh = new THREE.Mesh(shadowGeometry, shadowMaterial);
  shadowMesh.position.set(17.72, .004, -5.86); shadowMesh.rotation.y = YAW;
  shadowMesh.renderOrder = 1;

  // Planar reflection: the boat is rendered from a camera mirrored below the
  // water into a texture, then sampled by this wave-following sheet. That
  // keeps hull, mast, rigging and hull name in one continuous, coherent
  // reflection, with ripple distortion and gaps replacing the old painted
  // streaks and misaligned shadow cards.
  const reflectionMaterial = new THREE.ShaderMaterial({
    uniforms: {
      tReflection: { value: null },
      uTextureMatrix: { value: new THREE.Matrix4() },
      uTime: { value: 0 },
    },
    vertexShader: `
      uniform float uTime; uniform mat4 uTextureMatrix;
      varying vec3 vWorld; varying vec2 vUv; varying vec4 vReflect;
      ${waveChunk}
      void main(){
        vUv = uv;
        vec3 base = (modelMatrix * vec4(position, 1.)).xyz;
        vec3 world = seaPoint(base, uTime);
        world.y += .042; vWorld = world;
        vReflect = uTextureMatrix * vec4(world.x, 0., world.z, 1.);
        gl_Position = projectionMatrix * viewMatrix * vec4(world, 1.);
      }`,
    fragmentShader: `
      uniform sampler2D tReflection; uniform float uTime;
      varying vec3 vWorld; varying vec2 vUv; varying vec4 vReflect;
      void main(){
        vec2 uv = vReflect.xy / max(.0001, vReflect.w);
        if (uv.x < .002 || uv.x > .998 || uv.y < .002 || uv.y > .998) discard;
        float wx = vWorld.x, wz = vWorld.z;
        float slow = sin(wz * 1.25 + uTime * 1.35 + sin(wx * .45 + uTime * .6) * 1.15);
        float mid = sin(wz * 2.85 - uTime * 2.05 + wx * .8);
        float fine = sin(wz * 6.7 + uTime * 3.25 + wx * 1.6);
        vec2 distort = vec2(slow * .0038 + mid * .0022 + fine * .001, mid * .0016 + slow * .001 + fine * .0005);
        vec2 ruv = clamp(uv + distort, vec2(.002), vec2(.998));
        vec4 refl = texture2D(tReflection, ruv) * .56;
        refl += texture2D(tReflection, clamp(ruv + vec2(0., .0026), .002, .998)) * .24;
        refl += texture2D(tReflection, clamp(ruv - vec2(0., .0026), .002, .998)) * .20;
        float ripple = .5 + .5 * sin(wz * 8.2 + wx * 1.6 + uTime * 3.7 + slow * 1.35);
        float broken = mix(.44, 1., smoothstep(.16, .82, ripple));
        float swell = .5 + .5 * (slow * .55 + mid * .45);
        float glass = mix(.5, .79, smoothstep(-.45, .7, swell));
        float edge = smoothstep(0., .12, vUv.x) * (1. - smoothstep(.88, 1., vUv.x))
          * smoothstep(0., .1, vUv.y) * (1. - smoothstep(.9, 1., vUv.y));
        float alpha = clamp(refl.a, 0., 1.) * broken * glass * edge;
        if (alpha < .003) discard;
        vec3 tint = vec3(.75, .87, 1.01);
        gl_FragColor = vec4(refl.rgb * tint + vec3(.012, .028, .05) * refl.a, alpha);
      }`,
    transparent: true, depthWrite: false, depthTest: true, side: THREE.DoubleSide,
  });
  // The sheet reaches almost to the camera: the tall mast's mirror image
  // lands far down-screen on a calm plane, not just beside the hull.
  const reflectionGeometry = new THREE.PlaneGeometry(220, 220, 120, 120);
  reflectionGeometry.rotateX(-Math.PI / 2);
  const reflectionMesh = new THREE.Mesh(reflectionGeometry, reflectionMaterial);
  reflectionMesh.position.set(5, .008, 20);
  reflectionMesh.renderOrder = 2;

  return {
    group,
    reflection: reflectionMesh,
    shadow: shadowMesh,
    reflectionMaterial,
    update(time: number) {
      group.position.copy(basePosition);
      group.position.y += Math.sin(time * .72) * .055;
      group.rotation.z = Math.sin(time * .31) * .006;
      group.rotation.y = YAW + Math.sin(time * .19) * .01;
      reflectionMaterial.uniforms.uTime.value = time;
      shadowMaterial.uniforms.uTime.value = time;
    },
    dispose() {
      group.removeFromParent(); reflectionMesh.removeFromParent(); shadowMesh.removeFromParent();
      for (const geometry of geometries) geometry.dispose();
      for (const material of materials) material.dispose();
      reflectionGeometry.dispose(); reflectionMaterial.dispose();
      shadowGeometry.dispose(); shadowMaterial.dispose();
      nameTexture.dispose();
    },
  };
}
