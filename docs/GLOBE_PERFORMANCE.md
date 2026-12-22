# Globe rendering and zoom detail

The `/map/` globe uses two canvas layers: a cached surface containing geography, grid, city dots and labels, plus a small animated highlight layer. Camera/size/detail/data changes invalidate the surface. A stationary map no longer redraws all country boundaries and density glows every frame.

Unit-sphere vertices and grid lines are prepared once. Per-frame projection uses a rotation matrix; conservative three-dimensional bounds cull back-facing and off-screen rings, and tiny subpixel islands are skipped. Normal city glows use a shared sprite. Labels are measured only when rebuilding the stationary layer. ResizeObserver supplies dimensions without per-frame layout reads.

During drag, wheel, pinch and tour travel, rendering uses fewer geography/grid details and a lower pixel ratio. It restores sharper detail about 180 ms after interaction stops. Zoom UI updates are capped near eight per second; pointer handlers update camera refs without rerendering React for each move. Hidden tabs skip drawing. Samsung TV keeps its bounded pixel ratio and existing gradient/clip compatibility path.

## Zoom levels

- Below 1.8×: original lightweight world layer (9,925 source vertices).
- 1.8×–4×: regional Natural Earth 1:50m boundaries (60,406 simplified vertices).
- 4× and above: detailed Natural Earth 1:10m boundaries (237,162 simplified vertices).
- During movement: world geometry, or regional geometry above 4×; unloaded levels fall back to available lower detail.

The assets load lazily from this server and remain in memory for subsequent zooms. There are no runtime third-party tile or photo requests. Maximum manual zoom increased from 3.45× to 12×; city-tour focus stays 3.45×. The higher-resolution data improves coastlines, islands and country borders. It does not add street or satellite layers.

Sources and regeneration instructions: `frontend/public/data/README.md` and `scripts/prepare_globe_assets.py`. New assets are pinned to Natural Earth 5.1.2 and public domain.

## Validation

- Seven Node tests cover projection equivalence, poles/date line, visibility culling, detail switching, pixel budgets and existing pinch/pan/tap gesture behavior.
- Production Next build and type checking passed; exported `/map/` was checked live through browser tools.
- Browser testing used 961 city overlays and 92,012 mapped photos. Regional and detailed layers loaded correctly, wheel/drag worked, zoom-out restored the world layer, and 390×844 layout rendered correctly. Physical multi-touch automation was unavailable in the test browser; gesture continuity/limits are covered by unit tests.
- Sample stationary background draw submissions measured about 1–2 ms on this Mac. The background draw counter remained unchanged between interactions while the active highlight continued animating. These observations are not a cross-device FPS benchmark.
- No browser console errors were observed. Backend and analysis workers were not restarted.

For local diagnosis, the background canvas exposes `data-detail`, `data-vertices`, `data-draws` and `data-draw-ms`. These are diagnostics, not product controls. A paused, stationary map should keep `data-draws` stable.
