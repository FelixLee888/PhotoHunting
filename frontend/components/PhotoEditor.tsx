"use client";
import { useEffect, useRef, useState } from "react";
import { mediaPreviewUrl, cinematicImageUrl, cinematicRequest, type CinematicJob } from "../lib/api";
import { adjustPixels, applyColourFilter, neutralTone, type ToneSettings, type PhotoFilter } from "../lib/photoAdjustments";
import type { MediaCard } from "../lib/types";

export function PhotoEditor({ item, onClose }: { item: MediaCard; onClose: () => void }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const image = useRef<HTMLImageElement | null>(null);
  const [cinematic, setCinematic] = useState<HTMLImageElement | null>(null);
  const [intensity, setIntensity] = useState(70);
  const [aiJob, setAiJob] = useState<CinematicJob | null>(null);
  const [aiStarting, setAiStarting] = useState(false);
  const [aiAvailable, setAiAvailable] = useState<boolean | null>(null);
  const aiBusy = aiStarting || !!(aiJob && !["completed", "failed"].includes(aiJob.state));
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [rotation, setRotation] = useState(0);
  const [flip, setFlip] = useState(false);
  const [brightness, setBrightness] = useState(100);
  const [contrast, setContrast] = useState(100);
  const [saturation, setSaturation] = useState(100);
  const [crop, setCrop] = useState("original");
  const [cropX, setCropX] = useState(50);
  const [cropY, setCropY] = useState(50);
  const [tone, setTone] = useState<ToneSettings>({...neutralTone});
  const [tab, setTab] = useState("suggestions");
  const [filter, setFilter] = useState<PhotoFilter>("None");
  const [straighten, setStraighten] = useState(0);
  const [cropWidth, setCropWidth] = useState(100);
  const [cropHeight, setCropHeight] = useState(100);
  const [comparing, setComparing] = useState(false);
  const [ink, setInk] = useState("#ff5757");
  const [penWidth, setPenWidth] = useState(5);
  const [strokes, setStrokes] = useState<{color:string;width:number;points:[number,number][]}[]>([]);
  const drawing = useRef(false);
  const [saving, setSaving] = useState(false);
  const close = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    try {
      const jobId = sessionStorage.getItem(`photohunting:cinematic:${item.id}`);
      if (jobId) setAiJob({id:jobId, media_id:item.id, state:"waiting", message:"Reconnecting to your cinematic effect…"});
    } catch { /* Storage can be disabled in private browsing. */ }
    const controller = new AbortController();
    cinematicRequest<{available:boolean}>(undefined, undefined, controller.signal).then(v => setAiAvailable(v.available)).catch(() => setAiAvailable(false));
    return () => controller.abort();
  }, [item.id]);
  useEffect(() => {
    if (!aiJob || aiJob.state === "failed") return;
    let stopped = false;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let resultImage: HTMLImageElement | null = null;
    const poll = async () => {
      try {
        const result = await cinematicRequest<CinematicJob>(aiJob.id, undefined, controller.signal);
        if (stopped) return;
        setError("");
        if (result.state === "completed") {
          setAiJob(result);
          resultImage = new Image(); resultImage.crossOrigin = "anonymous";
          resultImage.onload = () => { if (!stopped) { setCinematic(resultImage); setIntensity(70); setComparing(false); } };
          resultImage.onerror = () => { if (!stopped) setError("The cinematic preview could not load. Generate again to retry."); };
          resultImage.src = cinematicImageUrl(result.id);
        } else if (result.state === "failed") { setAiJob(result); setError(result.message); }
        else { setAiJob(result); timer = setTimeout(poll, 1200); }
      } catch (e) {
        if (!stopped) { setError("Connection interrupted. Retrying the AI effect status…"); timer = setTimeout(poll, 4000); }
      }
    };
    timer = setTimeout(poll, 300);
    return () => { stopped = true; clearTimeout(timer); controller.abort(); if (resultImage) { resultImage.onload = null; resultImage.onerror = null; } };
  }, [aiJob?.id]);
  const generateCinematic = async () => {
    setAiStarting(true); setError("");
    try {
      const job = await cinematicRequest<CinematicJob>(undefined, item.id);
      try { sessionStorage.setItem(`photohunting:cinematic:${item.id}`, job.id); } catch { /* Optional resume. */ }
      setAiJob(job);
    }
    catch (e) { setError(e instanceof Error ? e.message : "Could not start FLUX Cinematic."); }
    finally { setAiStarting(false); }
  };
  useEffect(() => {
    const previous = document.activeElement as HTMLElement; close.current?.focus();
    const img = new Image(); img.crossOrigin = "anonymous";
    img.onload = () => { image.current = img; setLoaded(true); };
    img.onerror = () => setError("This photo could not be loaded for editing. Reconnect its photo drive and retry.");
    img.src = mediaPreviewUrl(item.id, "tv");
    return () => { img.onload = null; img.onerror = null; previous?.focus(); };
  }, [item.id]);
  useEffect(() => {
    const source = image.current, target = canvas.current;
    if (!source || !target || !loaded) return;
    const sw = source.naturalWidth, sh = source.naturalHeight;
    if (comparing) { target.width = sw; target.height = sh; target.getContext("2d")?.drawImage(source,0,0); return; }
    let editedSource: CanvasImageSource = source;
    if (cinematic && intensity > 0) {
      const blend = document.createElement("canvas"); blend.width = sw; blend.height = sh;
      const blendContext = blend.getContext("2d");
      if (blendContext) {
        blendContext.drawImage(source, 0, 0);
        blendContext.globalAlpha = intensity / 100;
        blendContext.drawImage(cinematic, 0, 0, sw, sh);
        editedSource = blend;
      }
    }
    const ratio = crop === "free" ? (sw * cropWidth) / (sh * cropHeight) : crop === "original" ? sw / sh : Number(crop.split(":")[0]) / Number(crop.split(":")[1]);
    const cw = crop === "free" ? sw * cropWidth / 100 : Math.min(sw, sh * ratio), ch = crop === "free" ? sh * cropHeight / 100 : cw / ratio;
    const swapped = rotation % 180 !== 0;
    target.width = Math.round(swapped ? ch : cw); target.height = Math.round(swapped ? cw : ch);
    const ctx = target.getContext("2d"); if (!ctx) return;
    ctx.translate(target.width / 2, target.height / 2); ctx.rotate((rotation + straighten) * Math.PI / 180);
    const angle = Math.abs(straighten) * Math.PI / 180, cover = Math.cos(angle) + Math.sin(angle) * Math.max(cw / ch, ch / cw);
    ctx.scale((flip ? -1 : 1) * cover, cover);
    ctx.drawImage(editedSource, (sw - cw) * cropX / 100, (sh - ch) * cropY / 100, cw, ch, -cw / 2, -ch / 2, cw, ch);
    if (filter !== "None" || brightness !== 100 || contrast !== 100 || saturation !== 100 || Object.values(tone).some(v => v !== 0)) {
      const pixels = ctx.getImageData(0, 0, target.width, target.height);
      applyColourFilter(pixels.data, filter, brightness, contrast, saturation);
      adjustPixels(pixels.data, target.width, target.height, tone);
      ctx.putImageData(pixels, 0, 0);
    }
    ctx.setTransform(1,0,0,1,0,0);
    for (const stroke of strokes) { ctx.beginPath(); ctx.strokeStyle=stroke.color; ctx.lineWidth=stroke.width*target.width/1000; ctx.lineCap="round"; ctx.lineJoin="round"; stroke.points.forEach(([x,y],n)=>{ if(n)ctx.lineTo(x*target.width,y*target.height);else ctx.moveTo(x*target.width,y*target.height); });ctx.stroke(); }
  }, [cinematic, intensity, strokes, loaded, rotation, flip, brightness, contrast, saturation, crop, cropX, cropY, cropWidth, cropHeight, straighten, tone, filter, comparing]);
  const save = () => {
    setSaving(true); setError("");
    try { canvas.current?.toBlob(blob => {
      if (!blob) { setError("Could not create the edited copy."); setSaving(false); return; }
      const url = URL.createObjectURL(blob), link = document.createElement("a");
      link.href = url; link.download = `${item.filename.replace(/\.[^.]+$/, "")}${cinematic && intensity > 0 ? "-cinematic" : "-edited"}.jpg`; link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 60000); setSaving(false);
    }, "image/jpeg", .95); } catch { setError("Could not export this photo."); setSaving(false); }
  };
  return <div className="phActionShade" onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
    <section className="phEditor" role="dialog" aria-modal="true" aria-labelledby="phEditorTitle" onKeyDown={e => {
      if (e.key !== "Tab") return;
      const elements = Array.from(e.currentTarget.querySelectorAll<HTMLElement>('button:not(:disabled),input,select,a[href]'));
      const first = elements[0], last = elements[elements.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus(); }
    }}><header><button ref={close} className="phTextButton" type="button" onClick={onClose}>Cancel</button><h2 id="phEditorTitle">Edit photo</h2><button className="phPrimaryButton" type="button" onClick={save} disabled={!loaded || saving || comparing || aiBusy}>{saving ? "Saving…" : "Download edited copy"}</button></header>
    <div className="phEditStage">{!loaded && !error && <p role="status">Loading photo…</p>}<canvas ref={canvas} aria-label="Edited photo preview" style={{touchAction:tab === "markup" ? "none" : "auto",cursor:tab === "markup" ? "crosshair" : "default"}} onPointerDown={e=>{if(tab !== "markup" || strokes.length>=200)return;e.currentTarget.setPointerCapture(e.pointerId);drawing.current=true;const r=e.currentTarget.getBoundingClientRect();setStrokes(old=>[...old,{color:ink,width:penWidth,points:[[(e.clientX-r.left)/r.width,(e.clientY-r.top)/r.height]]}]);}} onPointerMove={e=>{if(!drawing.current)return;const r=e.currentTarget.getBoundingClientRect();setStrokes(old=>{const last=old[old.length-1];if(!last||last.points.length>=3000)return old;return [...old.slice(0,-1),{...last,points:[...last.points,[(e.clientX-r.left)/r.width,(e.clientY-r.top)/r.height] as [number,number]]}];});}} onPointerUp={()=>{drawing.current=false;}} onPointerCancel={()=>{drawing.current=false;}} /></div>
    <aside><p>The original stays unchanged. Your edited JPEG uses the preview resolution, up to 1920 pixels.</p><div className="phEditButtons"><button className="phTextButton" onClick={() => setRotation(n => (n + 90) % 360)} type="button">Rotate 90°</button><button className="phTextButton" aria-pressed={flip} onClick={() => setFlip(!flip)} type="button">Flip</button><button className="phTextButton" onClick={() => { setRotation(0); setFlip(false); setBrightness(100); setContrast(100); setSaturation(100); setCrop("original"); setCropX(50); setCropY(50); setCropWidth(100); setCropHeight(100); setStraighten(0); setFilter("None"); setTone({...neutralTone}); setStrokes([]); setIntensity(0); setComparing(false); }} type="button">Reset</button></div>
    <nav className="phEditTabs" aria-label="Editing tools">{["suggestions","crop","adjust","filters","ai effects","markup"].map(name => <button type="button" key={name} aria-pressed={tab === name} onClick={() => setTab(name)}>{name === "ai effects" ? "AI effects" : name[0].toUpperCase()+name.slice(1)}</button>)}</nav>
    <button type="button" className="phTextButton" aria-pressed={comparing} onClick={() => setComparing(!comparing)}>{comparing ? "Show edits" : "Compare original"}</button>
    {tab === "suggestions" && <div className="phPresetGrid">{["Enhance","Dynamic","Warm","Cool"].map(preset => <button type="button" key={preset} onClick={() => { setBrightness(103); setContrast(preset === "Dynamic" ? 116 : 106); setSaturation(108); setTone({...neutralTone,shadows:preset === "Dynamic" ? 20 : 8,warmth:preset === "Warm" ? 25 : preset === "Cool" ? -25 : 0,hdr:preset === "Dynamic" ? 20 : 0}); setFilter("None"); setComparing(false); }}>{preset}</button>)}<p>Local presets adjust light and colour without generating new content.</p></div>}
    {tab === "ai effects" && <div className="phCinematicTools">
      <h3>FLUX Cinematic</h3>
      <p>Warm lighting, rich colours and dramatic contrast. AI can change faces and fine details—compare before keeping your copy.</p>
      <button type="button" className="phPrimaryButton" disabled={!loaded || aiBusy || aiAvailable !== true} onClick={generateCinematic}>{aiBusy ? "Creating cinematic effect…" : cinematic ? "Generate again" : "Create cinematic effect"}</button>
      {aiAvailable === false && <p role="status">Local FLUX is unavailable on this server.</p>}
      {aiJob && <p role="status" aria-live="polite">{aiJob.message}</p>}
      {aiBusy && <p>You can close the editor while it runs. Florence resumes automatically afterward.</p>}
      {cinematic && <label>Cinematic intensity<output>{intensity}%</output><input type="range" aria-label="Cinematic intensity" min={0} max={100} value={intensity} onChange={e => {setIntensity(Number(e.target.value));setComparing(false);}} /></label>}
      <p>Generated from the original preview, up to 768 pixels. Crop, colour adjustments and drawings apply afterward. Download saves a separate JPEG.</p>
    </div>}
    {tab === "crop" && <><label>Aspect ratio<select aria-label="Crop aspect ratio" value={crop} onChange={e => setCrop(e.target.value)}>{[["free","Freeform"],["original","Original"],["16:9","16:9"],["9:16","9:16"],["5:4","5:4"],["4:5","4:5"],["4:3","4:3"],["3:4","3:4"],["3:2","3:2"],["2:3","2:3"],["1:1","Square"]].map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label>
    {[["Straighten",straighten,setStraighten,-45,45],...(crop !== "original" ? [["Crop horizontal",cropX,setCropX,0,100],["Crop vertical",cropY,setCropY,0,100]] : []),...(crop === "free" ? [["Crop width",cropWidth,setCropWidth,10,100],["Crop height",cropHeight,setCropHeight,10,100]] : [])].map(([label,value,setter,min,max])=><label key={String(label)}>{String(label)}<output>{Number(value)}</output><input type="range" aria-label={String(label)} min={Number(min)} max={Number(max)} value={Number(value)} onChange={e => { (setter as (n:number)=>void)(Number(e.target.value)); setComparing(false); }} /></label>)}</>}
    {tab === "adjust" && <>{[["Brightness",brightness,setBrightness],["Contrast",contrast,setContrast],["Saturation",saturation,setSaturation]].map(([label,value,setter])=><label key={String(label)}>{String(label)}<output>{Number(value)}%</output><input type="range" aria-label={String(label)} min={0} max={200} value={Number(value)} onChange={e => { (setter as (n:number)=>void)(Number(e.target.value)); setComparing(false); }} /></label>)}
    {([["hdr","HDR effect"],["shadows","Shadows"],["highlights","Highlights"],["whites","White point"],["blacks","Black point"],["warmth","Warmth"],["tint","Tint"],["skin","Skin tone"],["blue","Blue tone"],["pop","Pop"],["vignette","Vignette"]] as [keyof ToneSettings,string][]).map(([key,label])=><label key={key}>{label}<output>{tone[key]}</output><input type="range" aria-label={label} min={key === "vignette" || key === "hdr" ? 0 : -100} max={100} value={tone[key]} onChange={e=>{setTone(old=>({...old,[key]:Number(e.target.value)}));setComparing(false);}} /></label>)}</>}
    {tab === "filters" && <div className="phPresetGrid">{(["None","Vivid","Warm","Cool","Vintage","Sepia","Mono"] as PhotoFilter[]).map(name=><button key={name} type="button" aria-pressed={filter === name} onClick={()=>{setFilter(name);setComparing(false);}}>{name}</button>)}</div>}
    {tab === "markup" && <><p>Draw on the photo with your mouse or finger.</p><label>Pen colour<input type="color" aria-label="Pen colour" value={ink} onChange={e=>setInk(e.target.value)} /></label><label>Pen width<input type="range" aria-label="Pen width" min={2} max={20} value={penWidth} onChange={e=>setPenWidth(Number(e.target.value))} /></label><button type="button" className="phTextButton" disabled={!strokes.length} onClick={()=>setStrokes(old=>old.slice(0,-1))}>Undo stroke</button><button type="button" className="phTextButton" disabled={!strokes.length} onClick={()=>setStrokes([])}>Clear drawing</button></>}
    {error && <p className="phNotice" role="alert">{error}</p>}</aside></section>
  </div>;
}
