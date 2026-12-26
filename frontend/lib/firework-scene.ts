import * as THREE from "three";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/addons/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";
import { personPreviewUrl } from "./api";
import { FIREWORK_PATTERNS, fireworkCrowd, fireworkPosition, fireworkScale, moonRiseHeight, patternVelocity, photoTheme, shufflePeople } from "./firework";
import { createRisingMoon, MOON_RADIUS } from "./firework-moon";
import { createSailboat } from "./firework-boat";
import type { PersonSummary } from "./types";

const particleVertex = `
attribute vec3 velocity;
attribute float lag;
attribute float seed;
uniform float age;
uniform float duration;
uniform float pixelRatio;
uniform float gravity;
uniform float twist;
uniform float glitter;
uniform float motionScale;
varying float alpha;
varying float tint;
void main() {
  float t=max(0.,age-lag)*motionScale;
  float drag=(1.-exp(-.85*t))/.85;
  vec3 offset=velocity*drag;
  float turn=twist*t;
  offset.xy=mat2(cos(turn),-sin(turn),sin(turn),cos(turn))*offset.xy;
  vec3 p=position+offset;
  p.y-=gravity*t*t;
  vec4 mv=modelViewMatrix*vec4(p,1.);
  gl_Position=projectionMatrix*mv;
  float fade=1.-smoothstep(duration*.55,duration,age);
  float shimmer=mix(.78+.22*sin(t*16.+seed*90.),.25+.75*pow(.5+.5*sin(t*11.+seed*90.),3.),glitter);
  alpha=fade*shimmer*(1.-lag*.95)*smoothstep(0.,.06,age);
  tint=seed;
  gl_PointSize=clamp((2.2+seed*2.5)*pixelRatio*120./max(20.,-mv.z),1.,8.);
}`;
const particleFragment = `
uniform vec3 color;
uniform vec3 accent;
varying float alpha;
varying float tint;
void main() {
  float r=length(gl_PointCoord-.5)*2.;
  if(r>1.) discard;
  float glow=exp(-r*r*5.);
  vec3 c=mix(color,accent,smoothstep(.4,.8,tint));
  c=mix(c,vec3(1.,.92,.78),pow(tint,12.)*.8);
  gl_FragColor=vec4(c*1.8,glow*alpha);
}`;
const rocketVertex = `
attribute float trailFade;
attribute float pointSize;
varying float fade;
void main(){
  vec4 mv=modelViewMatrix*vec4(position,1.);
  gl_Position=projectionMatrix*mv;
  gl_PointSize=pointSize*min(1.5,120./max(20.,-mv.z));
  fade=trailFade;
}`;
const rocketFragment = `
varying float fade;
void main(){
  float r=length(gl_PointCoord-.5)*2.;
  if(r>1.) discard;
  float core=exp(-r*r*13.);
  float halo=exp(-r*r*3.);
  gl_FragColor=vec4(vec3(1.,.77,.4)*(halo*.7+core*1.8),fade*halo);
}`;
const oceanVertex = `
uniform float time;
varying vec3 world;
void main(){
  vec3 p=position;
  vec4 wp=modelMatrix*vec4(p,1.);
  wp.y+=sin(wp.x*.13+time*.7)*.12+sin(wp.z*.19-time*.6)*.13;
  world=wp.xyz;
  gl_Position=projectionMatrix*viewMatrix*wp;
}`;
const oceanFragment = `
uniform float time;
uniform vec3 bursts[5];
uniform vec3 burstColors[5];
uniform float brightness[5];
uniform vec3 moonPosition;
uniform float moonRadius;
varying vec3 world;
float hash(vec2 p){return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453);}
// Smooth, advected noise with analytic derivatives. Unlike frame-stepped hash
// or a single sine, this creates continuously moving, irregular wave facets.
vec3 waveNoise(vec2 p){
  vec2 i=floor(p),f=fract(p);
  vec2 u=f*f*(3.-2.*f),du=6.*f*(1.-f);
  float a=hash(i),b=hash(i+vec2(1,0)),c=hash(i+vec2(0,1)),d=hash(i+vec2(1,1));
  return vec3(mix(mix(a,b,u.x),mix(c,d,u.x),u.y),
    du.x*mix(b-a,d-c,u.y),du.y*mix(c-a,d-b,u.x));
}
void main(){
  vec2 p=world.xz;
  vec3 swell=waveNoise(p*vec2(.11,.82)+vec2(time*.06,-time*.22));
  vec3 chop=waveNoise(p*vec2(.37,1.9)+vec2(-time*.13,time*.31));
  vec2 slope=vec2(.0156*cos(p.x*.13+time*.7),.0247*cos(p.y*.19-time*.6));
  slope+=swell.yz*vec2(.075,.24)+chop.yz*vec2(.026,.065);
  vec3 normal=normalize(vec3(-slope.x,1.,-slope.y));
  vec3 view=normalize(cameraPosition-world);
  vec3 ray=reflect(-view,normal);
  float fresnel=.05+.5*pow(1.-max(0.,dot(normal,view)),4.);
  vec3 base=mix(vec3(.002,.007,.018),vec3(.012,.03,.06),fresnel);
  for(int i=0;i<5;i++){
    // A strict flat-water mirror of a high burst lands off the bottom of this
    // low camera view. Instead, lay each burst's light column along the camera
    // to burst ground line, then break it into irregular advected wave glints.
    vec2 rayXZ=bursts[i].xz-cameraPosition.xz;
    float burstDistance=max(1.,length(rayXZ));
    vec2 direction=rayXZ/burstDistance;
    vec2 fromCamera=p-cameraPosition.xz;
    float along=dot(fromCamera,direction);
    float across=dot(fromCamera,vec2(-direction.y,direction.x));
    across+=sin(along*.07+time*.9+float(i)*2.1)*1.5*smoothstep(35.,180.,along)
      +sin(along*.17-time*1.2+float(i)*3.7)*.55*smoothstep(35.,180.,along);
    // Keep an almost constant screen-space width along the whole column.
    float width=.8+max(0.,along)*.024;
    float envelope=exp(-across*across/(width*width*2.));
    envelope*=smoothstep(28.,78.,along)*(1.-smoothstep(315.,455.,along));
    // Two anisotropic noise layers form long, broken horizontal facets that
    // drift at different speeds; a third, finer layer adds crisp white glints.
    vec2 q=vec2(across,along);
    float n1=waveNoise(q*vec2(.32,1.5)+vec2(time*.22,-time*1.15)+float(i)*19.7).x;
    float n2=waveNoise(q*vec2(.82,3.6)+vec2(-time*.31,-time*1.85)+float(i)*7.3).x;
    float n3=waveNoise(q*vec2(1.45,7.2)+vec2(time*.4,-time*2.5)+float(i)*3.1).x;
    float facets=smoothstep(.38,.68,n1)*.68+smoothstep(.5,.78,n2)*.32;
    float glints=.17+1.15*facets;
    float sparkle=smoothstep(.58,.8,n3)*smoothstep(.3,.62,n1);
    float breakup=.62+.38*clamp(chop.x*.55+swell.x*.5,0.,1.);
    float reflection=envelope*glints*breakup;
    base+=burstColors[i]*reflection*brightness[i]*2.25;
    base+=mix(burstColors[i],vec3(1.,.95,.86),.6)*sparkle*envelope*brightness[i]*1.05;
  }
  // Reflect a finite spherical moon, not a painted vertical stripe. All three
  // ray components and the real moon position/radius determine the light path.
  vec3 toMoon=moonPosition-world;
  float distanceToMoon=length(toMoon);
  vec3 moon=toMoon/distanceToMoon;
  float angularRadius=asin(clamp(moonRadius/distanceToMoon,0.,.95));
  float alignment=dot(ray,moon);
  float edge=cos(angularRadius);
  float antialias=max(fwidth(alignment)*1.5,.0005);
  float disk=smoothstep(edge-antialias,edge+antialias,alignment);
  // Only the moon above the sea's horizon is visible to a reflective facet.
  disk*=smoothstep(0.,.018,ray.y);
  float fresnelMoon=.025+.975*pow(1.-max(0.,dot(normal,view)),5.);
  float scattered=exp(-(1.-alignment)/(.003+angularRadius*angularRadius*.6))*.045;
  vec3 moonlight=vec3(.32,.57,1.);
  base+=moonlight*(disk*(.22+.65*fresnelMoon)+scattered)*(.65+.35*swell.x);
  float horizon=1.-exp(-length(p-cameraPosition.xz)*.0018);
  base=mix(base,vec3(.004,.012,.032),horizon*.7);
  gl_FragColor=vec4(base,1.);
}`;

type Asset = { image: HTMLImageElement; theme: [number, number, number] };
type Hooks = {
  person: (person: PersonSummary) => void;
  launch: (weight: number) => void;
  burst: (weight: number) => void;
  error: (message: string) => void;
};

function portrait(asset: Asset, color: THREE.Color): THREE.CanvasTexture {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 512;
  const ctx = canvas.getContext("2d")!;
  const css = `#${color.getHexString()}`;
  const gradient = ctx.createRadialGradient(256, 256, 145, 256, 256, 250);
  gradient.addColorStop(0, `${css}55`); gradient.addColorStop(1, `${css}00`);
  ctx.fillStyle = gradient; ctx.fillRect(0, 0, 512, 512);
  ctx.save(); ctx.beginPath(); ctx.arc(256, 256, 178, 0, Math.PI * 2); ctx.clip();
  ctx.drawImage(asset.image, 78, 78, 356, 356); ctx.restore();
  ctx.strokeStyle = css; ctx.lineWidth = 5; ctx.shadowColor = css; ctx.shadowBlur = 20;
  ctx.beginPath(); ctx.arc(256, 256, 183, 0, Math.PI * 2); ctx.stroke();
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  return texture;
}

export function createFireworkScene(host: HTMLElement, hooks: Hooks) {
  const renderer = new THREE.WebGLRenderer({ antialias: false, powerPreference: "high-performance" });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.25));
  renderer.setClearColor("#020711");
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  host.appendChild(renderer.domElement);
  const scene = new THREE.Scene();
  const resources: Array<{ dispose: () => void }> = [];
  // Moonlit key + cool rim make the white hull read as a solid lit object,
  // with crisp self-shadows between cabin, boom, mast, deck and cockpit.
  const moonLight = new THREE.DirectionalLight("#d8e6ff", 3.2);
  moonLight.position.set(53, 72, -28);
  moonLight.target.position.set(18, 14, -36);
  moonLight.castShadow = true;
  moonLight.shadow.mapSize.set(2048, 2048);
  moonLight.shadow.camera.left = -48; moonLight.shadow.camera.right = 48;
  moonLight.shadow.camera.top = 48; moonLight.shadow.camera.bottom = -48;
  moonLight.shadow.camera.near = 6; moonLight.shadow.camera.far = 170;
  moonLight.shadow.bias = -.00045; moonLight.shadow.normalBias = .055;
  const seaFill = new THREE.HemisphereLight("#7f9fd9", "#040b16", .5);
  const rimLight = new THREE.DirectionalLight("#6da5ff", 1.25);
  rimLight.position.set(54, 36, -88); rimLight.target.position.set(18, 16, -36);
  // Soft front fill keeps the camera-facing topsides legible while the moon
  // key from behind casts mast, boom and rail shadows across the deck.
  const hullFill = new THREE.DirectionalLight("#c9d7ea", 1.25);
  hullFill.position.set(-14, 20, 95); hullFill.target.position.set(18, 10, -36);
  scene.add(moonLight, moonLight.target, seaFill, rimLight, rimLight.target, hullFill, hullFill.target);
  resources.push({
    dispose() { moonLight.dispose(); rimLight.dispose(); hullFill.dispose(); seaFill.dispose(); },
  });
  const camera = new THREE.PerspectiveCamera(48, 1, .1, 1800);
  camera.position.set(0, 25, 145); camera.lookAt(0, 34, -10);
  const composer = new EffectComposer(renderer);
  composer.addPass(new RenderPass(scene, camera));
  const bloom = new UnrealBloomPass(new THREE.Vector2(1, 1), .72, .6, .9);
  const output = new OutputPass();
  composer.addPass(bloom); composer.addPass(output);
  const skyMaterial = new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false,
    vertexShader: "varying vec3 direction;void main(){direction=position;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}",
    fragmentShader: "varying vec3 direction;void main(){float h=normalize(direction).y;vec3 c=mix(vec3(.004,.011,.029),vec3(.001,.003,.012),smoothstep(0.,.7,h));gl_FragColor=vec4(c,1.);}",
  });
  const skyGeometry = new THREE.SphereGeometry(1400, 24, 16);
  scene.add(new THREE.Mesh(skyGeometry, skyMaterial)); resources.push(skyGeometry, skyMaterial);
  const stars = new Float32Array(1000 * 3);
  for (let i = 0; i < 1000; i++) {
    const angle = Math.random() * Math.PI * 2, h = .08 + Math.random() * .9;
    stars.set([Math.cos(angle) * Math.sqrt(1 - h * h) * 1200, h * 1200, Math.sin(angle) * Math.sqrt(1 - h * h) * 1200], i * 3);
  }
  const starGeometry = new THREE.BufferGeometry();
  starGeometry.setAttribute("position", new THREE.BufferAttribute(stars, 3));
  const starMaterial = new THREE.PointsMaterial({ color: "#a9c7ee", size: .7, transparent: true, opacity: .55, depthWrite: false });
  scene.add(new THREE.Points(starGeometry, starMaterial)); resources.push(starGeometry, starMaterial);

  const moon = createRisingMoon(scene); resources.push(moon);
  const oceanMaterial = new THREE.ShaderMaterial({
    uniforms: {
      time: { value: 0 },
      bursts: { value: Array.from({ length: 5 }, () => new THREE.Vector3(0, 50, 0)) },
      burstColors: { value: Array.from({ length: 5 }, () => new THREE.Color("#a6d9ff")) },
      brightness: { value: [0, 0, 0, 0, 0] },
      moonPosition: { value: moon.position },
      moonRadius: { value: MOON_RADIUS },
    },
    vertexShader: oceanVertex, fragmentShader: oceanFragment,
  });
  const oceanGeometry = new THREE.PlaneGeometry(1800, 1800, 80, 80);
  const ocean = new THREE.Mesh(oceanGeometry, oceanMaterial); ocean.rotation.x = -Math.PI / 2; ocean.position.z = -300;
  scene.add(ocean); resources.push(oceanGeometry, oceanMaterial);
  const sailboat = createSailboat();
  scene.add(sailboat.group, sailboat.reflection, sailboat.shadow); resources.push(sailboat);

  // Render the boat from a camera mirrored below the sea into an offscreen
  // texture. The ocean overlay samples it projectively, so the reflection is
  // a single continuous mirrored image of the lit boat instead of painted
  // streaks or a misaligned shadow cut-out.
  const reflectionScene = new THREE.Scene();
  const reflectionBoat = sailboat.group.clone(true);
  // The radome's isolated white mirror blob reads as debris; the pole alone
  // gives the right stern silhouette in the water.
  reflectionBoat.traverse((object) => { if (object.userData.noReflect) object.visible = false; });
  reflectionScene.add(reflectionBoat);
  const reflectionKey = new THREE.DirectionalLight("#d8e6ff", 3.2);
  reflectionKey.position.copy(moonLight.position); reflectionKey.target.position.copy(moonLight.target.position);
  const reflectionSea = new THREE.HemisphereLight("#7f9fd9", "#040b16", .5);
  const reflectionRim = new THREE.DirectionalLight("#6da5ff", 1.25);
  reflectionRim.position.copy(rimLight.position); reflectionRim.target.position.copy(rimLight.target.position);
  const reflectionFill = new THREE.DirectionalLight("#c9d7ea", 1.25);
  reflectionFill.position.copy(hullFill.position); reflectionFill.target.position.copy(hullFill.target.position);
  reflectionScene.add(reflectionKey, reflectionKey.target, reflectionSea, reflectionRim, reflectionRim.target, reflectionFill, reflectionFill.target);
  const reflectionTarget = new THREE.WebGLRenderTarget(640, 400, {
    minFilter: THREE.LinearFilter, magFilter: THREE.LinearFilter, depthBuffer: true,
  });
  reflectionTarget.texture.generateMipmaps = false;
  const mirrorCamera = new THREE.PerspectiveCamera();
  const mirrorClip = new THREE.Plane(new THREE.Vector3(0, 1, 0), .02);
  const mirrorLook = new THREE.Vector3();
  const mirrorTextureMatrix = new THREE.Matrix4();
  sailboat.reflectionMaterial.uniforms.tReflection.value = reflectionTarget.texture;
  sailboat.reflectionMaterial.uniforms.uTextureMatrix.value = mirrorTextureMatrix;
  resources.push({
    dispose() {
      reflectionBoat.removeFromParent();
      reflectionKey.dispose(); reflectionRim.dispose(); reflectionFill.dispose(); reflectionSea.dispose();
      reflectionTarget.dispose();
    },
  });
  const updateMirrorCamera = () => {
    camera.updateMatrixWorld();
    mirrorCamera.position.set(camera.position.x, -camera.position.y, camera.position.z);
    mirrorCamera.projectionMatrix.copy(camera.projectionMatrix);
    mirrorCamera.projectionMatrixInverse.copy(camera.projectionMatrixInverse);
    mirrorCamera.up.set(0, -1, 0).applyQuaternion(camera.quaternion);
    mirrorLook.set(0, 0, -1).applyQuaternion(camera.quaternion).add(camera.position);
    mirrorLook.y = -mirrorLook.y;
    mirrorCamera.lookAt(mirrorLook);
    mirrorCamera.updateMatrixWorld(true);
    mirrorTextureMatrix.set(.5, 0, 0, .5, 0, .5, 0, .5, 0, 0, .5, .5, 0, 0, 0, 1);
    mirrorTextureMatrix.multiply(mirrorCamera.projectionMatrix);
    mirrorTextureMatrix.multiply(mirrorCamera.matrixWorldInverse);
  };

  let disposed = false, paused = false, running = false, frame = 0, last = 0, time = 0;
  let targetCount = 3, nextLaunchAt = 0, nextCountChange = 0;
  let patternQueue = shufflePeople(FIREWORK_PATTERNS.map((_, i) => i));
  let people: PersonSummary[] = [], queue: PersonSummary[] = [], lastPersonId = "";
  let preparing = false, next: { person: PersonSummary; asset: Asset } | null = null;
  const assets = new Map<string, Asset>();
  const pendingImages = new Set<HTMLImageElement>();
  const imageTimers = new Set<ReturnType<typeof setTimeout>>();
  type Burst = {
    points: THREE.Points<THREE.BufferGeometry, THREE.ShaderMaterial>;
    rocket: THREE.Points<THREE.BufferGeometry, THREE.ShaderMaterial>;
    sprite: THREE.Sprite; texture: THREE.Texture; duration: number; weight: number;
    center: THREE.Vector3; exploded: boolean; start: number; slot: number; person: PersonSummary;
    label: HTMLDivElement; portraitWidth: number; launchStart: THREE.Vector3; launchDrift: number; flight: number;
    flash: THREE.Sprite; flashMaterial: THREE.SpriteMaterial; flashTexture: THREE.CanvasTexture;
  };
  const bursts: Burst[] = [];
  const lastSlotPositions: Array<[number, number] | undefined> = [];
  const clearBurst = (burst: Burst) => {
    scene.remove(burst.points, burst.sprite, burst.rocket, burst.flash);
    burst.points.geometry.dispose(); burst.points.material.dispose();
    burst.rocket.geometry.dispose(); burst.rocket.material.dispose();
    burst.flashMaterial.dispose();
    burst.flashTexture.dispose();
    (burst.sprite.material as THREE.SpriteMaterial).dispose(); burst.texture.dispose();
    burst.label.remove();
    oceanMaterial.uniforms.brightness.value[burst.slot] = 0;
    bursts.splice(bursts.indexOf(burst), 1);
  };
  const loadAsset = (person: PersonSummary): Promise<Asset> => {
    const cached = assets.get(person.id);
    if (cached) return Promise.resolve(cached);
    return new Promise((resolve, reject) => {
      const image = new Image(); image.crossOrigin = "anonymous";
      pendingImages.add(image);
      const finish = () => { imageTimers.delete(timer); clearTimeout(timer); pendingImages.delete(image); image.onload = image.onerror = null; };
      const timer = setTimeout(() => { finish(); image.src = ""; reject(new Error("Face preview timed out.")); }, 15000);
      imageTimers.add(timer);
      image.onload = () => {
        finish();
        if (disposed) { reject(new Error("Closed")); return; }
        const canvas = document.createElement("canvas"); canvas.width = canvas.height = 32;
        let theme: [number, number, number] = [.3, .65, 1];
        try {
          const ctx = canvas.getContext("2d")!; ctx.drawImage(image, 0, 0, 32, 32);
          theme = photoTheme(ctx.getImageData(0, 0, 32, 32).data);
        } catch { /* Cross-origin previews keep a safe blue/gold palette. */ }
        const asset = { image, theme }; assets.set(person.id, asset);
        if (assets.size > 24) assets.delete(assets.keys().next().value!);
        resolve(asset);
      };
      image.onerror = () => { finish(); reject(new Error("A face preview could not be loaded.")); };
      image.src = personPreviewUrl(person.id);
    });
  };
  const prepareNext = () => {
    if (preparing || next || disposed || !people.length) return;
    if (!queue.length) {
      queue = shufflePeople(people);
      if (queue.length > 1 && queue[0].id === lastPersonId) queue.push(queue.shift()!);
    }
    const available = queue.findIndex((person) => !bursts.some((burst) => burst.person.id === person.id));
    if (available < 0) return;
    const person = queue.splice(available, 1)[0];
    preparing = true;
    loadAsset(person).then((asset) => { if (!disposed) next = { person, asset }; })
      .catch(() => { if (!disposed) hooks.error(`Could not load ${person.name}'s face. Skipping to the next person.`); })
      .finally(() => { preparing = false; });
  };
  const ignite = (person: PersonSummary, asset: Asset) => {
    const scale = fireworkScale(person.media_count, people.map((p) => p.media_count));
    if (!patternQueue.length) patternQueue = shufflePeople(FIREWORK_PATTERNS.map((_, i) => i));
    const patternIndex = patternQueue.shift()!;
    const pattern = FIREWORK_PATTERNS[patternIndex];
    const color = new THREE.Color(...asset.theme);
    const hsl = { h: 0, s: 0, l: 0 }; color.getHSL(hsl);
    // Pick a different analogous hue every launch, still drawn from this photo.
    color.setHSL((hsl.h + (Math.random() - .5) * .16 + 1) % 1, Math.max(.65, hsl.s), .48 + Math.random() * .1);
    const accent = color.clone();
    accent.offsetHSL(Math.random() > .5 ? .14 : -.14, -.04, .06);
    const slots = shufflePeople([0, 1, 2, 3, 4].filter((slot) => !bursts.some((burst) => burst.slot === slot)));
    const slot = slots[0];
    // Two staggered rows on TV, three compact rows on a portrait display.
    const layout = camera.aspect >= 1.2
      ? [[-62, 44], [-31, 67], [0, 44], [31, 67], [62, 44]]
      : [[-21, 69], [21, 69], [0, 46], [-21, 24], [21, 24]];
    const [centerX, centerY] = fireworkPosition(layout[slot][0], layout[slot][1], lastSlotPositions[slot]);
    lastSlotPositions[slot] = [centerX, centerY];
    const center = new THREE.Vector3(centerX, centerY, -10);
    const trails = pattern.trails;
    const positions = new Float32Array(scale.particles * trails * 3);
    const velocities = new Float32Array(positions.length), lags = new Float32Array(scale.particles * trails), seeds = new Float32Array(lags.length);
    for (let i = 0; i < scale.particles; i++) {
      const direction = patternVelocity(patternIndex, i, scale.particles);
      const v = new THREE.Vector3(...direction).multiplyScalar(scale.radius * .68);
      const tint = Math.random();
      for (let j = 0; j < trails; j++) {
        const index = i * trails + j; positions.set(center.toArray(), index * 3); velocities.set(v.toArray(), index * 3);
        lags[index] = j * .045; seeds[index] = tint;
      }
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geometry.setAttribute("velocity", new THREE.BufferAttribute(velocities, 3));
    geometry.setAttribute("lag", new THREE.BufferAttribute(lags, 1)); geometry.setAttribute("seed", new THREE.BufferAttribute(seeds, 1));
    const material = new THREE.ShaderMaterial({
      uniforms: {
        age: { value: 0 }, duration: { value: scale.duration }, color: { value: color }, accent: { value: accent },
        pixelRatio: { value: renderer.getPixelRatio() }, gravity: { value: pattern.gravity },
        twist: { value: pattern.twist }, glitter: { value: patternIndex === 8 ? 1 : 0 },
        motionScale: { value: scale.motionScale },
      },
      vertexShader: particleVertex, fragmentShader: particleFragment,
      transparent: true, blending: THREE.AdditiveBlending, depthWrite: false,
    });
    const points = new THREE.Points(geometry, material); points.frustumCulled = false; points.visible = false;
    const texture = portrait(asset, color);
    // Keep portrait whites below bloom threshold so the face stays photographic.
    const spriteMaterial = new THREE.SpriteMaterial({ map: texture, transparent: true, opacity: 0, depthTest: false, depthWrite: false, toneMapped: false });
    const sprite = new THREE.Sprite(spriteMaterial); sprite.position.copy(center); sprite.position.z += 3;
    const portraitWidth = 18 + scale.weight * 6; sprite.scale.set(portraitWidth, portraitWidth, 1); sprite.renderOrder = 5;
    // DOM text stays sharp and readable at TV distances, outside the bloom pass.
    const label = document.createElement("div"); label.className = "fwFaceLabel"; label.style.opacity = "0";
    const name = document.createElement("strong"); name.textContent = person.name;
    const count = document.createElement("span"); count.textContent = `${person.media_count.toLocaleString()} photos`;
    label.append(name, count); host.appendChild(label);
    const rocketGeometry = new THREE.BufferGeometry();
    rocketGeometry.setAttribute("position", new THREE.BufferAttribute(new Float32Array(80 * 3), 3));
    rocketGeometry.setAttribute("trailFade", new THREE.BufferAttribute(Float32Array.from({ length: 80 }, (_, i) => (1 - i / 80) ** 1.7), 1));
    rocketGeometry.setAttribute("pointSize", new THREE.BufferAttribute(Float32Array.from({ length: 80 }, (_, i) => i === 0 ? 8 : 3.2), 1));
    const rocketMaterial = new THREE.ShaderMaterial({
      vertexShader: rocketVertex, fragmentShader: rocketFragment,
      transparent: true, blending: THREE.AdditiveBlending, depthWrite: false,
    });
    const rocket = new THREE.Points(rocketGeometry, rocketMaterial); rocket.frustumCulled = false;
    const launchStart = new THREE.Vector3(center.x + (Math.random() - .5) * 7, 4 + Math.random() * 3, center.z + 7);
    const flight = .9 + Math.min(.65, center.y / 110);
    const launchDrift = (Math.random() - .5) * 8;
    const flashCanvas = document.createElement("canvas"); flashCanvas.width = flashCanvas.height = 128;
    const flashContext = flashCanvas.getContext("2d")!;
    const flashGradient = flashContext.createRadialGradient(64, 64, 0, 64, 64, 64);
    flashGradient.addColorStop(0, "rgba(255,255,255,1)");
    flashGradient.addColorStop(.12, "rgba(255,255,255,.95)");
    flashGradient.addColorStop(.38, "rgba(255,255,255,.35)");
    flashGradient.addColorStop(1, "rgba(255,255,255,0)");
    flashContext.fillStyle = flashGradient; flashContext.fillRect(0, 0, 128, 128);
    const flashTexture = new THREE.CanvasTexture(flashCanvas);
    const flashMaterial = new THREE.SpriteMaterial({ map: flashTexture, color, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, toneMapped: false });
    const flash = new THREE.Sprite(flashMaterial); flash.position.copy(center); flash.position.z += 5;
    flash.scale.set(2, 2, 1); flash.visible = false;
    scene.add(points, sprite, rocket, flash);
    bursts.push({ points, sprite, texture, rocket, flash, flashMaterial, flashTexture, duration: scale.duration, weight: scale.weight, center, exploded: false, start: time, slot, person, label, portraitWidth, launchStart, launchDrift, flight });
    oceanMaterial.uniforms.bursts.value[slot].copy(center); oceanMaterial.uniforms.burstColors.value[slot].copy(color);
    nextLaunchAt = time + .25 + Math.random() * .25;
    lastPersonId = person.id; hooks.person(person); hooks.launch(scale.weight);
    prepareNext();
  };
  const resize = () => {
    const width = host.clientWidth || 1, height = host.clientHeight || 1;
    camera.aspect = width / height;
    // A little wider on narrow screens, while TV remains cinematic.
    camera.fov = width < height ? 65 : 48; camera.updateProjectionMatrix();
    renderer.setSize(width, height); composer.setSize(width, height);
  };
  const observer = new ResizeObserver(resize); observer.observe(host); resize();
  const contextLost = (event: Event) => { event.preventDefault(); paused = true; hooks.error("Graphics context was lost. Reload this view to restart the show."); };
  renderer.domElement.addEventListener("webglcontextlost", contextLost);
  const render = (stamp: number) => {
    if (disposed) return;
    frame = requestAnimationFrame(render);
    const delta = last ? Math.min((stamp - last) / 1000, .15) : 0; last = stamp;
    if (paused || document.hidden) return;
    time += delta; oceanMaterial.uniforms.time.value = time;
    sailboat.update(time);
    moon.update(moonRiseHeight(time));
    if (time >= nextCountChange) {
      targetCount = fireworkCrowd(people.length);
      nextCountChange = time + 8 + Math.random() * 5;
    }
    if (running && bursts.length < targetCount && time >= nextLaunchAt) {
      prepareNext();
      if (next) { const ready = next; next = null; ignite(ready.person, ready.asset); }
    }
    for (const burst of [...bursts]) {
      const age = time - burst.start, flight = burst.flight;
      if (age < flight) {
        const rocketPositions = burst.rocket.geometry.attributes.position.array as Float32Array;
        const progress = Math.max(0, Math.min(1, age / flight));
        const headX = burst.launchStart.x + (burst.center.x - burst.launchStart.x) * progress + Math.sin(progress * Math.PI) * burst.launchDrift;
        const headY = burst.launchStart.y + (burst.center.y - burst.launchStart.y) * (1 - (1 - progress) ** 2);
        for (let i = 0; i < 80; i++) {
          const trailProgress = Math.max(0, progress - i * .012);
          const x = burst.launchStart.x + (burst.center.x - burst.launchStart.x) * trailProgress + Math.sin(trailProgress * Math.PI) * burst.launchDrift;
          const y = burst.launchStart.y + (burst.center.y - burst.launchStart.y) * (1 - (1 - trailProgress) ** 2);
          rocketPositions[i * 3] = x + (i ? Math.sin(time * 23 + i * 1.7) * .12 : 0);
          rocketPositions[i * 3 + 1] = y;
          rocketPositions[i * 3 + 2] = burst.launchStart.z + (burst.center.z - burst.launchStart.z) * trailProgress;
        }
        burst.rocket.geometry.attributes.position.needsUpdate = true;
        burst.rocket.visible = true;
      } else {
        if (!burst.exploded) { burst.exploded = true; burst.rocket.visible = false; burst.points.visible = true; burst.flash.visible = true; hooks.burst(burst.weight); }
        const elapsed = age - flight;
        burst.points.material.uniforms.age.value = elapsed;
        burst.flashMaterial.opacity = Math.exp(-elapsed * 13) * Math.min(1, elapsed * 35);
        const flashSize = 4 + Math.min(40, elapsed * 190);
        burst.flash.scale.set(flashSize, flashSize, 1);
        const faceFade = Math.min(1, elapsed / .3) * Math.max(0, Math.min(1, (burst.duration - elapsed) / .6));
        (burst.sprite.material as THREE.SpriteMaterial).opacity = faceFade;
        const anchor = burst.sprite.position.clone();
        anchor.y -= burst.portraitWidth * .42;
        anchor.project(camera);
        burst.label.style.left = `${(anchor.x * .5 + .5) * host.clientWidth}px`;
        burst.label.style.top = `${(-anchor.y * .5 + .5) * host.clientHeight}px`;
        burst.label.style.opacity = String(faceFade);
        oceanMaterial.uniforms.brightness.value[burst.slot] = Math.max(0, 1 - elapsed / burst.duration) * (1 + Math.exp(-elapsed * 6) * .14);
        if (elapsed > burst.duration + .45) clearBurst(burst);
      }
    }
    // Update and render the mirrored boat after all transforms for this frame.
    reflectionBoat.position.copy(sailboat.group.position);
    reflectionBoat.quaternion.copy(sailboat.group.quaternion);
    reflectionBoat.scale.copy(sailboat.group.scale);
    updateMirrorCamera();
    // Clip everything below the sea plane so submerged hull sections never
    // appear as a detached dark band above the reflected waterline.
    renderer.clippingPlanes = [mirrorClip];
    renderer.setRenderTarget(reflectionTarget);
    renderer.setClearColor(0x000000, 0);
    renderer.clear();
    renderer.render(reflectionScene, mirrorCamera);
    renderer.clippingPlanes = [];
    renderer.setRenderTarget(null);
    renderer.setClearColor("#020711", 1);
    composer.render();
  };
  frame = requestAnimationFrame(render);
  return {
    start(list: PersonSummary[]) { people = list; running = true; nextCountChange = 0; prepareNext(); },
    pause(value: boolean) { paused = value; last = 0; },
    skip() { for (const burst of [...bursts]) clearBurst(burst); nextLaunchAt = time; },
    dispose() {
      disposed = true; cancelAnimationFrame(frame); observer.disconnect();
      for (const burst of [...bursts]) clearBurst(burst);
      for (const timer of imageTimers) clearTimeout(timer);
      for (const image of pendingImages) { image.onload = image.onerror = null; image.src = ""; }
      assets.clear();
      renderer.domElement.removeEventListener("webglcontextlost", contextLost);
      for (const resource of resources) resource.dispose();
      bloom.dispose(); output.dispose(); composer.dispose(); renderer.dispose(); renderer.domElement.remove();
    },
  };
}
