"use client";

import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { CSS2DObject, CSS2DRenderer } from "three/addons/renderers/CSS2DRenderer.js";
import type { WordCloudEntry } from "../lib/types";

export default function TagConstellation({ words, selected, onSelect, reset }: { words: WordCloudEntry[]; selected: string; onSelect: (word: string) => void; reset: number }) {
  const host = useRef<HTMLDivElement>(null);
  const callback = useRef(onSelect);
  callback.current = onSelect;
  const selection = useRef(selected);
  selection.current = selected;
  const draw = useRef<() => void>(() => {});
  const [failed, setFailed] = useState(false);
  useEffect(() => { draw.current(); }, [selected]);
  useEffect(() => {
    const container = host.current;
    if (!container) return;
    let renderer: THREE.WebGLRenderer;
    try { renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" }); }
    catch { setFailed(true); return; }
    setFailed(false);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    renderer.domElement.setAttribute("aria-hidden", "true");
    container.appendChild(renderer.domElement);
    const labels = new CSS2DRenderer();
    Object.assign(labels.domElement.style, { position: "absolute", inset: "0", pointerEvents: "none" });
    container.appendChild(labels.domElement);
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(42, 1, .1, 100);
    camera.position.set(0, 0, 10);
    const controls = new OrbitControls(camera, container);
    controls.enablePan = false; controls.enableDamping = false;
    controls.minDistance = 6; controls.maxDistance = 16;
    controls.rotateSpeed = .65; controls.zoomSpeed = .65;
    const wireGeometry = new THREE.SphereGeometry(2.75, 24, 12);
    const wireMaterial = new THREE.MeshBasicMaterial({ color: 0x647b97, wireframe: true, transparent: true, opacity: .075 });
    scene.add(new THREE.Mesh(wireGeometry, wireMaterial));
    const dotGeometry = new THREE.SphereGeometry(.025, 6, 4);
    const dotMaterial = new THREE.MeshBasicMaterial({ color: 0xa8c7fa });
    const buttons: { word: string; button: HTMLButtonElement; position: THREE.Vector3 }[] = [];
    const maximum = Math.max(1, ...words.map(word => word.count));
    words.forEach((entry, index) => {
      const y = 1 - 2 * (index + .5) / words.length;
      const angle = index * Math.PI * (3 - Math.sqrt(5));
      const r = Math.sqrt(1 - y * y);
      const position = words.length === 1 ? new THREE.Vector3() : new THREE.Vector3(Math.cos(angle) * r, y, Math.sin(angle) * r).multiplyScalar(2.75);
      const dot = new THREE.Mesh(dotGeometry, dotMaterial); dot.position.copy(position); scene.add(dot);
      const button = document.createElement("button");
      button.type = "button"; button.className = "phTagNode";
      button.textContent = entry.word;
      button.setAttribute("aria-label", `Explore tag ${entry.word}, ${entry.count.toLocaleString()} occurrences`);
      button.style.fontSize = `${12 + 10 * Math.sqrt(entry.count / maximum)}px`;
      button.style.pointerEvents = "auto";
      let startX = 0, startY = 0;
      button.addEventListener("pointerdown", event => { event.stopPropagation(); startX = event.clientX; startY = event.clientY; });
      button.addEventListener("click", event => { if (event.detail === 0 || Math.hypot(event.clientX - startX, event.clientY - startY) < 8) callback.current(entry.word); });
      const label = new CSS2DObject(button); label.position.copy(position); scene.add(label);
      buttons.push({ word: entry.word, button, position });
    });
    let frame = 0;
    const render = () => {
      frame = 0;
      renderer.render(scene, camera); labels.render(scene, camera);
      buttons.forEach(({ word, button, position }) => {
        const depth = position.clone().applyMatrix4(camera.matrixWorldInverse).z;
        const front = depth + camera.position.length();
        button.style.opacity = String(front > 0 ? 1 : .22);
        button.style.filter = front > 0 ? "none" : "blur(.35px)";
        button.setAttribute("aria-pressed", String(word === selection.current));
      });
    };
    const schedule = () => { if (!frame) frame = requestAnimationFrame(render); };
    draw.current = schedule;
    controls.addEventListener("change", schedule);
    const resize = new ResizeObserver(() => {
      const width = container.clientWidth, height = container.clientHeight;
      if (!width || !height) return;
      camera.aspect = width / height;
      camera.position.setLength(width < 500 ? 12 : 10);
      camera.updateProjectionMatrix(); renderer.setSize(width, height); labels.setSize(width, height); schedule();
    });
    resize.observe(container);
    const contextLost = (event: Event) => { event.preventDefault(); setFailed(true); };
    renderer.domElement.addEventListener("webglcontextlost", contextLost);
    return () => {
      draw.current = () => {}; resize.disconnect(); controls.dispose(); cancelAnimationFrame(frame);
      renderer.domElement.removeEventListener("webglcontextlost", contextLost);
      buttons.forEach(({ button }) => button.remove());
      wireGeometry.dispose(); wireMaterial.dispose(); dotGeometry.dispose(); dotMaterial.dispose(); renderer.dispose();
      renderer.domElement.remove(); labels.domElement.remove();
    };
  }, [words, reset]);
  return <div className="phTagCanvas" ref={host} aria-label="Interactive 3D tag cloud">{failed && <div className="phTagCanvasLoading">3D is unavailable in this browser. Choose a tag from the list below.</div>}</div>;
}
