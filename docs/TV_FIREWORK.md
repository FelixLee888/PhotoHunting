# TV Firework

Open **Firework** from TV mode, or visit `/tv/firework/`. Choose **Start with
sound** (a click/remote gesture is required by browsers) or **Start silently**.
**Start with sound** enables original synthesized launch, boom, and crackle
effects plus shuffled background music from the existing local TV MP3 library.
Music plays at 18% volume and has independent **Music on/off** and **Next track**
controls. All tracks play once per shuffled round, without immediate repeats
between rounds. Unreadable files are skipped. No external music is fetched.
Firework effect volume follows visual size: small shells have a quiet pop;
large shells have a louder, deeper boom, longer rumble and more crackles.
The boom's pre-compression size range is 14 dB. Launch hiss also scales with
size. A shared soft-knee compressor controls overlapping shells, and effects
remain independent from music volume.

- Uses named People with at least one photo and a face cover, paginated through
  the existing People API. Identity labels come from the saved names, not AI.
- Three to five staggered rockets share the screen, with randomized occupied
  positions and a shuffled, non-weighted selection of people. If fewer than
  three people are available, the number is capped to avoid repeating a face.
- Each burst reveals a cropped face, name, and distinct photo count. Log-scaled
  counts control particle radius (22–56 scene units), particle count, and a
  3–8-second bloom.
  Higher photo counts stay longer. Particle motion is time-scaled so longer
  blooms do not simply fall below the sea before the face disappears.
- Colors are sampled from each face photo, then randomized within a neighboring
  hue range. Missing/unreadable face previews are skipped with a status message.
- Three.js GPU particle trails use drag, gravity, warm embers, additive glow and
  bloom. A shader sea has moving wave normals and five independent, restrained
  firework reflections. Moonlight and stars complete the night scene.
- The reference-inspired blue moon rises slowly at the waterline. Its spherical
  surface uses original procedural maria, multiscale craters, fine grain and
  limb lighting, with an atmospheric halo and a rippled blue reflection. The sea
  occludes the lower portion of the moon; no stock texture is downloaded.
- Moonlight uses full 3D reflected rays intersecting the moon's apparent disk,
  with its real radius, position and horizon occlusion. Smoothly advected
  anisotropic wave facets break the light into irregular horizontal glints;
  Fresnel response emphasizes distant grazing-angle reflections. There is no
  fixed painted reflection stripe, repeating sine ladder, or frame-stepped noise.
- Firework reflections project each active burst down its own camera-to-burst
  ground column, since a flat-water mirror of a high shell falls below the low
  camera view. Four moving anisotropic wave-noise layers break every column
  into long colored horizontal facets and crisp pale crest glints, kept to a
  roughly constant screen-space width. Peak brightness is capped so new bursts
  stay bright and saturated without blooming into solid white blobs.
- Thirteen reference-inspired patterns cycle in shuffled order, adding heart,
  Saturn, double helix, and peony shapes to the existing set. Each has
  its own particle distribution, trail length, fall rate,
  rotation, and photo-inspired two-tone colors.
- Rockets launch from varied points near the sea on curved, easing trajectories,
  with a bright head and tapered, sparkling trail. Bursts now open with a brief
  expanding radial flash before the colored particles and portrait appear.
- A reference-matched white-hulled cruising sloop sits lower and right of
  centre in a three-quarter bow-forward pose, with the bow to the left and the
  broad transom and swim platform to the right. It has lofted round-bilge
  topsides with navy cove and boot stripes, a long foredeck with flush hatch,
  raked bow and anchor roller, crowned coachroof with wraparound saloon windows
  and handrails, an open slatted cockpit with benches, twin helm wheels, table
  and navy sprayhood, plus lifelines, bow pulpit, stern pushpit, stanchions,
  deck winches and navigation lights. A tall, aft-raked mast forward of centre
  carries spreaders, split backstay, furled headsail, worked standing rigging,
  boom vang and a furled mainsail cover on a boom swept aft over the cockpit;
  a stern pole carries the radar dome. The near aft topside carries a raised
  Apple Chancery script **HASSLE** nameplate with gold rule, placed high
  between the sheer and boot stripes so the whole name stays above the
  waterline. The boat rocks gently, uses moonlit standard materials with a
  waterline occlusion gradient, a shadow-casting key light, cool rim and front
  fill, plus a warm cockpit lamp. A planar reflection renders the boat itself
  from a camera mirrored below the sea into an offscreen texture, clipped at
  the waterline, then projects it through a wave-following overlay with ripple
  distortion and gaps; a soft wave-following elliptical contact shadow sits
  beneath the hull aligned to its yaw.
- Portrait sprites are spaced in staggered rows, with each burst shifted within
  its layout area and kept at least 8 scene units from that slot's last position.
  Size/timing/color remain independent for each firework. A new randomized 3–5
  count is chosen periodically.
- **Pause**, **Next wave**, **Effects on/off**, **Music on/off**, **Next track**,
  **Fullscreen**, **Back to TV**. Pause/hidden tabs stop both effects and music;
  music resumes from its previous position. The current track is shown below.
  Arrow keys navigate focused controls; Space pauses when focus is on the page,
  Right skips a wave, M toggles firework effects, Escape/Back returns to TV.
- The show and audio pause in hidden tabs. Geometry, materials, textures,
  composers, observers, pending images, and audio sources are cleaned up on exit.
- Pixel ratio is capped at 1.25; the scene requires WebGL. Device performance
  varies, especially on older TVs. Bright-flash warning appears before starting.

Validation: `npm run test:firework` checks scaling, duration limits, palette
sampling and shuffling. `npm run build` type-checks and exports the nested route.
