/** Local, non-generative colour/tone adjustments. Values are -100..100. */
export type ToneSettings = { shadows:number; highlights:number; whites:number; blacks:number; warmth:number; tint:number; blue:number; skin:number; pop:number; vignette:number; hdr:number };
export const neutralTone: ToneSettings = {shadows:0,highlights:0,whites:0,blacks:0,warmth:0,tint:0,blue:0,skin:0,pop:0,vignette:0,hdr:0};
export function adjustPixels(data: Uint8ClampedArray, width:number, height:number, tone:ToneSettings): void {
  if (Object.values(tone).every(v => v === 0)) return;
  for (let i=0; i<data.length; i+=4) {
    let r=data[i], g=data[i+1], b=data[i+2];
    const y=(.2126*r+.7152*g+.0722*b)/255;
    const low=(1-y)*(1-y), high=y*y;
    const change=tone.shadows*.7*low + tone.highlights*.7*high + tone.whites*.45*Math.pow(y,4) + tone.blacks*.45*Math.pow(1-y,4) + tone.hdr*.35*(low-high);
    r+=change;g+=change;b+=change;
    // Warmth/tint are global white balance; blue/skin target broad colour ranges.
    const blueMask=Math.max(0,(b-Math.max(r,g))/255), skinMask=Math.max(0,Math.min(1,(r-b)/100))*Math.max(0,1-Math.abs(r-g-25)/100);
    r+=tone.warmth*.35+tone.tint*.12+tone.skin*.18*skinMask;
    g-=tone.tint*.2;
    b-=tone.warmth*.35; b+=tone.blue*.5*blueMask;
    const mid=(r+g+b)/3, saturation=1+tone.pop/180;
    r=mid+(r-mid)*saturation;g=mid+(g-mid)*saturation;b=mid+(b-mid)*saturation;
    const x=(i/4%width)/(Math.max(1,width-1))*2-1, py=Math.floor(i/4/width)/Math.max(1,height-1)*2-1;
    const factor=1-Math.max(0,tone.vignette)/100*.65*Math.min(1,(x*x+py*py)/2);
    data[i]=r*factor;data[i+1]=g*factor;data[i+2]=b*factor;
  }
}

export type PhotoFilter = "None" | "Vivid" | "Warm" | "Cool" | "Vintage" | "Sepia" | "Mono";
/** Apply actual image pixels rather than Canvas2D.filter (not available in all Safari versions). */
export function applyColourFilter(data: Uint8ClampedArray, filter: PhotoFilter, brightness = 100, contrast = 100, saturation = 100): void {
  if (filter === "None" && brightness === 100 && contrast === 100 && saturation === 100) return;
  const light = brightness / 100;
  const contrastFactor = contrast / 100 * (filter === "Vivid" ? 1.12 : filter === "Vintage" ? .9 : 1);
  const colour = saturation / 100 * (filter === "Vivid" ? 1.35 : filter === "Vintage" ? .8 : 1);
  for (let i = 0; i < data.length; i += 4) {
    let r = (data[i] * light - 127.5) * contrastFactor + 127.5;
    let g = (data[i + 1] * light - 127.5) * contrastFactor + 127.5;
    let b = (data[i + 2] * light - 127.5) * contrastFactor + 127.5;
    const luminance = .2126 * r + .7152 * g + .0722 * b;
    r = luminance + (r - luminance) * colour;
    g = luminance + (g - luminance) * colour;
    b = luminance + (b - luminance) * colour;
    if (filter === "Mono") r = g = b = luminance;
    else if (filter === "Warm") { r = r * 1.08 + 8; g *= 1.02; b *= .88; }
    else if (filter === "Cool") { r *= .88; g *= 1.02; b = b * 1.08 + 8; }
    else if (filter === "Sepia" || filter === "Vintage") {
      const amount = filter === "Sepia" ? .8 : .35;
      const sr = .393 * r + .769 * g + .189 * b;
      const sg = .349 * r + .686 * g + .168 * b;
      const sb = .272 * r + .534 * g + .131 * b;
      r += (sr - r) * amount; g += (sg - g) * amount; b += (sb - b) * amount;
    }
    data[i] = r; data[i + 1] = g; data[i + 2] = b;
  }
}
