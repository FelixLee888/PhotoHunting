import { copyFile, mkdir, readdir } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const scriptDir = dirname(fileURLToPath(import.meta.url));
const frontendRoot = dirname(scriptDir);
const outDir = join(frontendRoot, "out");

await mkdir(join(outDir, "tv"), { recursive: true });
await copyFile(join(outDir, "tv.html"), join(outDir, "tv", "index.html"));
await mkdir(join(outDir, "tv", "firework"), { recursive: true });
await copyFile(join(outDir, "tv", "firework.html"), join(outDir, "tv", "firework", "index.html"));

try {
  await copyFile(join(outDir, "tv.txt"), join(outDir, "tv", "index.txt"));
} catch {
  // Text export is optional.
}

await mkdir(join(outDir, "explore"), { recursive: true });
await copyFile(join(outDir, "explore.html"), join(outDir, "explore", "index.html"));

await mkdir(join(outDir, "map"), { recursive: true });
await copyFile(join(outDir, "map.html"), join(outDir, "map", "index.html"));

await mkdir(join(outDir, "advanced"), { recursive: true });
await copyFile(join(outDir, "advanced.html"), join(outDir, "advanced", "index.html"));

// FastAPI's StaticFiles(html=True) resolves /people/ to people/index.html,
// while Next's default static export produces people.html.
for (const file of await readdir(outDir)) {
  if (!file.endsWith(".html") || file === "index.html" || file === "404.html") continue;
  const route = file.slice(0, -5);
  await mkdir(join(outDir, route), { recursive: true });
  await copyFile(join(outDir, file), join(outDir, route, "index.html"));
}
