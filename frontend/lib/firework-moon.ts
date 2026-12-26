import * as THREE from "three";

export const MOON_RADIUS = 76;

// Original procedural terrain: no stock photograph or external texture request.
const surfaceFragment = `
varying vec3 local;
varying vec3 world;
float hash(vec3 p){return fract(sin(dot(p,vec3(127.1,311.7,74.7)))*43758.5453);}
float noise(vec3 p){
  vec3 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);
  return mix(mix(mix(hash(i),hash(i+vec3(1,0,0)),f.x),
                 mix(hash(i+vec3(0,1,0)),hash(i+vec3(1,1,0)),f.x),f.y),
             mix(mix(hash(i+vec3(0,0,1)),hash(i+vec3(1,0,1)),f.x),
                 mix(hash(i+vec3(0,1,1)),hash(i+vec3(1,1,1)),f.x),f.y),f.z);
}
float fbm(vec3 p){
  float result=0.,amp=.5;
  for(int i=0;i<5;i++){result+=noise(p)*amp;p=p*2.04+vec3(7.1,3.7,11.3);amp*=.5;}
  return result;
}
float craters(vec2 p,float scale){
  p*=scale;vec2 cell=floor(p),f=fract(p);float result=0.;
  for(int x=-1;x<=1;x++)for(int y=-1;y<=1;y++){
    vec2 grid=cell+vec2(float(x),float(y));
    float seed=hash(vec3(grid,3.2));
    vec2 center=vec2(float(x),float(y))+.2+.6*vec2(seed,hash(vec3(grid,8.5)));
    float radius=.09+seed*.23;
    vec2 d=f-center;float dist=length(d);
    float rim=exp(-pow((dist-radius)*55.,2.));
    float bowl=1.-smoothstep(radius*.65,radius,dist);
    float wall=dot(normalize(d+vec2(.0001)),normalize(vec2(-.5,.7)));
    result+=rim*.35-bowl*.23+rim*wall*.16;
  }
  return result;
}
void main(){
  vec3 n=normalize(local);
  vec3 view=normalize(cameraPosition-world);
  float facing=max(0.,dot(n,view));
  float maria=smoothstep(.39,.65,fbm(n*4.8+vec3(1.,8.,3.)));
  float grain=fbm(n*95.);
  float terrain=craters(n.xy,9.)*.45+craters(n.xy,24.)*.28+craters(n.xy,62.)*.13;
  float albedo=clamp(.68-maria*.56+(grain-.5)*.28+terrain,.14,.9);
  float sunlight=.48+.52*max(0.,dot(n,normalize(vec3(-.4,.5,1.))));
  vec3 color=mix(vec3(.04,.15,.4),vec3(.78,1.13,1.75),albedo)*sunlight;
  float rim=pow(1.-facing,5.);
  color+=vec3(.14,.4,.95)*rim*.8;
  gl_FragColor=vec4(color,1.);
}`;

export function createRisingMoon(scene: THREE.Scene) {
  const position = new THREE.Vector3(0, 10, -570);
  const geometry = new THREE.SphereGeometry(MOON_RADIUS, 96, 64);
  const material = new THREE.ShaderMaterial({
    vertexShader: "varying vec3 local;varying vec3 world;void main(){local=normal;vec4 p=modelMatrix*vec4(position,1.);world=p.xyz;gl_Position=projectionMatrix*viewMatrix*p;}",
    fragmentShader: surfaceFragment,
  });
  const moon = new THREE.Mesh(geometry, material); moon.position.copy(position);
  scene.add(moon);

  const canvas = document.createElement("canvas"); canvas.width = canvas.height = 512;
  const ctx = canvas.getContext("2d")!;
  const halo = ctx.createRadialGradient(256, 256, 105, 256, 256, 255);
  halo.addColorStop(0, "#619fff00");
  halo.addColorStop(.25, "#619fff08");
  halo.addColorStop(.39, "#78b8ff30");
  halo.addColorStop(.55, "#418cff14");
  halo.addColorStop(1, "#145cff00");
  ctx.fillStyle = halo; ctx.fillRect(0, 0, 512, 512);
  const texture = new THREE.CanvasTexture(canvas); texture.colorSpace = THREE.SRGBColorSpace;
  const haloMaterial = new THREE.SpriteMaterial({ map: texture, transparent: true, blending: THREE.AdditiveBlending, depthWrite: false });
  const glow = new THREE.Sprite(haloMaterial); glow.scale.set(290, 290, 1);
  glow.position.copy(position); glow.position.z -= 15; scene.add(glow);

  // A restrained blue atmospheric line at the distant waterline.
  const hazeGeometry = new THREE.PlaneGeometry(1300, 6);
  const hazeMaterial = new THREE.ShaderMaterial({
    transparent: true, blending: THREE.AdditiveBlending, depthWrite: false,
    vertexShader: "varying vec2 uvPos;void main(){uvPos=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}",
    fragmentShader: "varying vec2 uvPos;void main(){float band=exp(-abs(uvPos.y-.5)*14.);float glow=exp(-pow((uvPos.x-.5)*3.,2.));gl_FragColor=vec4(.1,.35,1.,band*glow*.3);}",
  });
  const haze = new THREE.Mesh(hazeGeometry, hazeMaterial); haze.position.set(0, .9, -660);
  scene.add(haze);
  return {
    position,
    update(height: number) {
      position.y = height; moon.position.y = height; glow.position.y = height;
    },
    dispose() {
      scene.remove(moon, glow, haze);
      for (const resource of [geometry, material, texture, haloMaterial, hazeGeometry, hazeMaterial]) resource.dispose();
    },
  };
}
