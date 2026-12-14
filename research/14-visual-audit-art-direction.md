# Research 14 — Visual Critique, Art Direction & Why AI Blender Renders Look Bad

> **Track:** 14/14 · **Scope:** The visual failure modes of agent-built Blender scenes, a pixel-level audit protocol a headless multimodal agent can run on its own renders, a symptom → root cause → fix table, and composition and scale rules for procedural scenes.
> **Target:** Blender 5.x primary and 4.2–4.5 compatible (see SPEC.md compat notes). Maps onto the SPEC tools `render_audit_views`, `render_motion_filmstrip`, `analyze_render_image`, `audit_materials`, `audit_geometry` and `check_ground_contact_and_clipping`.

---

## 0. Sources and confidence

| Source | What was taken | Status |
|---|---|---|
| TexelAtlas `guides/scene-audit.md` ("8-Point 3D Scene Visual Audit & Upgrade Protocol") | The 8 checkpoints, the ≥3-view capture rule (Hero, Close-Up, Grazing), "score against rendered pixels, not intended code", and "fix the 2–3 weakest, then re-capture" | Fetched 2026-12-14, paraphrased. The page has **no numeric thresholds**: it is engine-agnostic and points to technique entries. |
| TexelAtlas `guides/blender.md` ("Blender 3D Look-Dev Playbook") | **Quantitative Look-Dev Gates**: roughness span must reach **≤ 0.06** and **≥ 0.88** and never collapse to uniform **0.4–0.6**. Emissives at **HDR 1.5–4.5**, bloom threshold **≥ 0.92** (pipeline section says ≥ 0.9). Warm-vs-cool focal hierarchy. "No bare box primitives or unframed glowing rectangles." Add trim, bevels, conduits/cables and grounded props. Verify curved UV orientation. AgX Punchy/Medium High Contrast, or Khronos PBR Neutral for product color accuracy. HDRI or Nishita sky for world. Mandatory Phase-2 polish pass. | Fetched 2026-12-14. The page has **no** albedo ranges, bevel or scale guidance, camera guidance or sample counts. Those values below come from studio practice (marked **[studio]**). |
| TexelAtlas `api/v1/symptoms.json` | 16 symptom archetypes with culprits and remedies, plus quick checks (e.g. "raise roughness to 0.8 temporarily" for specular shimmer, GGX roughness clamp ≈ 0.03–0.045 for fireflies, white-furnace test for energy loss, ±0.5 LSB dither for banding) | Fetched. About 60% read verbatim, the rest from a summary. |
| `gokayfem/shader-skills` (`prompts/visual-review.md`, `references/shader-workflow.md`, `references/composition-and-debugging.md`, `SKILL.md` step 3) | The refinement loop: render a baseline with camera, resolution, exposure, seed and time frozen → inspect the largest visible error → rank problems by effect on the shot → name evidence + likely cause + a **diagnostic that separates it from another plausible cause** → fix the cause in source → re-render the **identical** view → challenge with a **second untuned angle, light or time** → repeat. Also: "proportion, clearance, contact and movement before polishing material", "a brighter highlight cannot recover missing geometry", "give each detail a physical or graphic reason and a scale", global→local refinement order, quality passes (shape → value → material → light → atmosphere → motion → performance), and debug-mode isolation (normals, IDs, masks, lighting terms). | Read from GitHub `main` via `gh api`. GLSL-targeted; translated to Blender below. |
| Studio art-direction practice (product viz, archviz, look-dev and animation fundamentals) | Bevel widths, segment counts, light ratios, lens choices, animation timing, metric scale table, composition rules | **[studio]**: established practice, not taken from a fetched page. Treat the numbers as calibrated defaults and tune them per shot. |

Blender API names below were written for 4.2+/5.x. Where an API changed between versions, the text says so. Implementers should still confirm each call against the target build (SPEC runtime: 5.3.1).

---

## 1. The 12 dead giveaways of AI Blender renders, and the fix for each

Each entry gives **Tell** (what the pixels show), **Why agents do it**, **Fix** (concrete Blender settings) and **Gate** (how to auto-detect it).

### 1. Bare, un-beveled primitives
- **Tell:** Box and cylinder edges are perfectly sharp, one pixel wide, and catch no highlight. Silhouettes read as "CG cube", and edges vanish wherever two faces share a value.
- **Why:** `primitive_cube_add()` and `primitive_cylinder_add()` followed by scaling is the shortest code path.
- **Fix:**
  - Bevel modifier: `limit_method='ANGLE'`, `angle_limit=radians(30)`, `segments=3`, `profile=0.5`, `harden_normals=True`, `use_clamp_overlap=True`.
  - Bevel width by real-world size **[studio]**: **0.5–2 mm** for handheld product parts, **2–5 mm** for furniture and appliances, **5–20 mm** for architectural trim and masonry. As a rule of thumb, width ≈ **0.5–2 % of the object's smallest dimension**.
  - Add a WeightedNormal modifier after the bevel: `mode='FACE_AREA'`, `weight=50`, `keep_sharp=True`.
  - **Apply object scale first** (`bpy.ops.object.transform_apply(scale=True)`). Otherwise the bevel width is skewed by the object's scale.
  - Hero cylinders: use SPEC `create_chamfered_cylinder(... bevel_width=0.015, bevel_segments=3, weighted_normals=True)`. Scale `bevel_width` to the object (0.015 m is right for a ~0.5 m radius object and too large for a 30 mm knob).
- **Gate:** `audit_geometry` flags `bare_unbeveled_box` (8 vertices, 6 faces, no Bevel modifier). In the **Close-Up** and **Grazing** views, every hard edge facing the key light should show a 1–3 px specular rim line.

### 2. Uniform mid-gray plastic roughness
- **Tell:** Every surface has the same soft, wide highlight. Metal, ceramic, rubber and wood are separable only by hue, and the image looks like a clay render with color.
- **Why:** Principled BSDF defaults to Roughness 0.5. Agents also tend to hedge with 0.4–0.6.
- **Fix:** Enforce the TexelAtlas gate: the scene must contain roughness **≤ 0.06** (glass, polished chrome, glaze, clearcoat, wet) **and ≥ 0.88** (plaster, fabric, unglazed clay, rubber, dry wood). Drive roughness from a texture, never a constant, using noise or Voronoi with a ±0.05–0.15 swing around the base value. Assign roles **[studio]**:

  | Material | Base roughness | Metallic | Notes |
  |---|---|---|---|
  | Polished chrome / steel | 0.03–0.12 | 1.0 | Add an anisotropic brushed variant (`Anisotropic` 0.5–0.8) |
  | Brushed aluminum | 0.25–0.4 | 1.0 | Anisotropy aligned to the machining direction |
  | Glossy ceramic glaze | 0.02–0.08 (Coat Weight 0.3–1) | 0 | Base roughness 0.3 under the coat |
  | Matte / bisque ceramic | 0.75–0.9 | 0 | |
  | Painted metal / plastic | 0.25–0.45 | 0 | One mid value is acceptable **if** neighbors contrast |
  | Rubber / silicone | 0.7–0.9 | 0 | Sheen 0.1–0.3 |
  | Fabric | 0.85–1.0 | 0 | Sheen Weight 0.3–1 |
  | Raw wood / plaster / concrete | 0.7–0.95 | 0 | |

  Metallic is **binary** (0 or 1). Intermediate values only belong in transition masks such as dirt over metal. `audit_materials` warns on them.
- **Gate:** `audit_materials`: `min_roughness <= 0.08 && max_roughness >= 0.80` (SPEC thresholds, slightly looser than TexelAtlas's 0.06/0.88). In the **Grazing** view at least one surface must show a sharp mirror-like reflection and at least one must read fully matte.

### 3. Floating or intersecting objects
- **Tell:** A cup hovers 2 mm above the counter with a light gap under its foot, or sinks into it. The shadow starts away from the object ("peter-panning"), or props clip through each other.
- **Why:** Objects are placed at `location=(x, y, 0)` using their **origin**, not their bounding-box bottom. Primitive origins sit at the center, so a 0.1 m-tall cylinder at z=0 is half-buried.
- **Fix:**
  - Snap to the support: `obj.location.z += support_top_z - min(world_bbox_z)`, computed from `obj.matrix_world @ Vector(corner)` over `obj.bound_box`. For irregular bottoms, ray-cast down with `scene.ray_cast`.
  - Leave a **0.0–0.5 mm** gap. Never go negative.
  - For contact shadows in EEVEE (4.2+), enable ray tracing (`scene.eevee.use_raytracing = True`) and keep light shadows on with jittered or soft shadows. Cycles handles contact natively.
  - Add an AO-driven contact darkening (Ambient Occlusion node, distance 0.02–0.1 m) for the crevice where the object meets the floor.
  - Add a soft fill so contact shadows are not pure black.
- **Gate:** `check_ground_contact_and_clipping(tolerance=0.005)`, plus an `audit_geometry` `min_z` check. Visually, the **Grazing** view at a low camera (elevation 3–8°) must show the shadow touching the object.

### 4. Flat single-color albedo
- **Tell:** Large surfaces are one RGB value edge to edge. There is no dirt in crevices, no edge wear and no tonal drift, so the result looks like a vector illustration with lighting.
- **Why:** `bsdf.inputs['Base Color'].default_value = (r, g, b, 1)` and done.
- **Fix:** Build three-frequency breakup **[studio]**. Each layer modulates albedo by only ±3–10 % luminance but changes roughness more (roughness variation sells realism more than color variation).
  - **Macro** (0.5–5 m scale; low-frequency Noise, Scale 0.2–1): tonal drift and large stains.
  - **Meso** (1–10 cm; Voronoi or Musgrave-style noise): grain, mottling, tile variation, wear patches.
  - **Micro** (sub-mm to mm; bump only, Strength 0.02–0.1, Distance ≈ 0.001 m): pores, brush marks, orange peel.
  - **Crevice AO:** Cycles `Ambient Occlusion` node (Distance 0.01–0.05 m, `only_local=True`) → ColorRamp → multiply into albedo at 10–30 % and push roughness up in crevices.
  - **Edge wear:** Geometry `Pointiness` (Cycles only) or a Bevel-node normal difference → mask → lighter or bare-metal albedo with lower roughness on exposed edges.
  - Keep albedo **physically plausible**: sRGB luminance **0.03–0.90** (charcoal ≈ 0.04, fresh snow ≈ 0.85–0.9). `audit_materials` flags `> 0.90` and `< 0.015`.
- **Gate:** In the **Close-Up** view, the per-material luminance standard deviation inside the material's screen mask should be **> 0.02** (proposed; computable via material-ID AOV or Cryptomatte). Otherwise the surface is flagged as flat.

### 5. Default gray world plus a single harsh default light
- **Tell:** A flat gray (0.05) background, one point light giving one hard shadow and a black unlit side, no reflections in glossy surfaces, and no color temperature contrast.
- **Why:** The scene inherits the factory world and a 1000 W point light.
- **Fix:**
  - **World:** an HDRI (studio softbox for product, outdoor for exteriors) or Nishita sky (`ShaderNodeTexSky`; the `sky_type` enum differs across 4.x/5.x, so check `bl_rna` before setting it), at strength 0.5–1.5. Optionally, a Light Path `Is Camera Ray` mix shows a clean backdrop to the camera while the HDRI still lights the scene and appears in reflections.
  - **Three-role lighting** **[studio]**:
    - **Key:** an area light, size **0.5–2× the subject's size** (larger is softer), at **30–60°** azimuth from the camera axis and **30–50°** elevation. Warm, around **4000–5000 K**, approximately RGB (1.0, 0.85, 0.72).
    - **Fill:** a large area light or the HDRI on the opposite side, **1–2 stops below** the key (key:fill **2:1 to 4:1**). Cool, around **6500–8000 K**, approximately RGB (0.85, 0.92, 1.0).
    - **Rim / kicker:** behind the subject, **0.5–1.5×** the key's intensity, grazing the silhouette to separate it from the background.
  - TexelAtlas: "clear warm-versus-cool focal hierarchy".
  - **Starting power** (Cycles and EEVEE, scene at metric scale, AgX, exposure 0) **[studio]**: tabletop product key 30–150 W area light at 0.5–1 m, interior key 200–1000 W area or a sun at 3–5 (W/m²) through a window, exterior sun 3–6 with sky strength 0.3–1. Tune with `scene.view_settings.exposure` (±1 stop), not by scaling every light.
- **Gate:** In `analyze_render_image`, hero frame luminance **p05 ≥ 0.02** (no dead black side) and **p95 − p05 ≥ 0.45** (enough contrast). Glossy objects must show at least one visible light-shape reflection (**Grazing** view).

### 6. Bad camera framing
- **Tell:** A 50 mm default camera at (7, −7, 5) looking at the origin. The subject is tiny in a void, or cropped at the joints. Verticals converge because the camera tilts down. Horizons are skewed, the background is empty gray, and nothing is in focus or everything is.
- **Why:** The default camera is never re-framed for the subject's bounding box.
- **Fix:**
  - **Lens by intent** **[studio]**:

    | Subject | Lens |
    |---|---|
    | Product hero | **85–135 mm** (compressed, flattering, low distortion) |
    | Tabletop vignette | 50–85 mm |
    | Interior | **24–35 mm** at eye height **1.2–1.6 m** |
    | Exterior / architecture | 24–35 mm at 1.6–1.7 m, with **pitch = 0 and `camera.data.shift_y`** for keystone-free verticals |
    | Macro detail | 100 mm and up |

  - Use SPEC `frame_subject(fill_ratio=0.6–0.75, azimuth_deg=30–45, elevation_deg=10–25)`. Never use 0°/90° "front/top" views for a hero shot.
  - Roll is always 0. Keep **≥ 5 % margin** between the subject's bounding box and the frame edge, or crop decisively (at least 15 % out of frame) and never at a joint.
  - **DOF:** real f-stop at real scale (product f/4–f/8 at 0.5–1 m; macro f/8–f/16). `dof.focus_object` = the hero.
  - **Background:** never empty. Use a seamless sweep (cyclorama: plane plus a bent backdrop with a radius of 0.3–1 m), a room corner, a gradient, or environment detail out of focus.
- **Gate:**
  - Hero bbox projected screen fill is **0.35–0.80** of frame area.
  - Hero centroid is within **±0.1** (normalized) of a third-line intersection, or centered by intent with symmetry.
  - For architecture, |camera pitch| < 2° or shift is used.
  - The background region has luminance std **> 0.01** (not a dead void).

### 7. Stretched or warped UVs and obvious tiling
- **Tell:** Wood grain smears around a vase. Brick on a cylinder is elongated on one side. A tiled floor repeats with an identical stain every meter, visible as a grid from the **Overview**.
- **Why:** Primitives keep their default UVs after non-uniform scale, revolves and lofts. Image textures run at `Scale=1` on every surface.
- **Fix:**
  - **Procedurals:** use `Texture Coordinate → Object` (or Generated) in **unscaled, applied** object space, not UV. Then no unwrap is needed.
  - **Image textures on complex meshes:** `ShaderNodeTexImage.projection='BOX'`, `projection_blend=0.15–0.3` (triplanar).
  - **Revolved/lofted forms:** `bpy.ops.uv.cylinder_project` or a Smart UV Project (angle 66°) + `uv.average_islands_scale` + `uv.pack_islands(margin=0.003–0.01)`. Keep consistent texel density (for example, 1024 px/m for props seen at 1–2 m).
  - **Grain direction:** follow the real direction (wood grain along a board's long axis, brushing along the machining path). TexelAtlas: "verify curved UV orientation".
  - **Anti-tiling:** a macro-variation mask (Noise at a scale 3–10× the tile size) mixing two texture variants. Per-tile random offset and rotation via Voronoi cell `Color` → vector math on UV ("hex-tiling" style). Also a large-scale roughness/dirt overlay that ignores tile boundaries.
- **Gate:** SPEC `uv_inspect.py` stretch metric (area/angle distortion per face). Visually, the **Overview** view must show no repeated landmark within one frame width. Recommended check: the image autocorrelation of the floor region has no secondary peak above 0.6 at a nonzero offset (proposed).

### 8. Clipped highlights, muddy shadows, milky bloom
- **Tell:** Specular hits and windows are flat white blobs with hue shifted to cyan or yellow. Shadows are a gray soup. The whole frame is low contrast and washed out, or bloom puts a milky haze over everything.
- **Why:**
  - The view transform is `Standard` (hard clip at 1.0), or Filmic with the wrong Look.
  - Lights are scaled up to compensate for a dark world.
  - A gray world adds an omnidirectional fill that lifts the blacks.
  - Glare/bloom has a low threshold and a high mix.
- **Fix:**
  - `scene.view_settings.view_transform='AgX'` (the 4.x+ default) with Look **Medium High Contrast** or **Punchy**. Use **Khronos PBR Neutral** for color-critical product renders.
  - Look enum strings differ by version (4.x uses prefixed names like `'AgX - Punchy'`), so resolve them via the available enum items.
  - Expose so the **hero's lit side sits at about 0.6–0.8 display value**, and keep only speculars and emitters above 0.95.
  - Emissive strength stays at **HDR 1.5–4.5** (TexelAtlas), not 50.
  - Bloom (removed from EEVEE in 4.2; now the compositor Glare node, type Bloom or Fog Glow): threshold **≥ 0.9–0.92**, small mix/strength, applied selectively to emitters.
  - Muddy shadows: lower world strength or use a darker, contrasted HDRI. Restore the key:fill ratio. Check that AO is not multiplied twice (AO node *and* the Cycles world AO setting). Check that the denoiser is not smearing (use the Albedo+Normal passes for OIDN).
- **Gate:** `analyze_render_image`, measured on display-referred values excluding emitter and specular masks where available:
  - clipped (any channel ≥ 0.99) **< 0.5 %** of pixels
  - crushed (luminance ≤ 0.01) **< 1 %**
  - p50 luminance **0.18–0.55**
  - RMS contrast **≥ 0.15**
  - mean saturation of the brightest 1 % below that of the midtones (hue skew check)

### 9. Lifeless, sterile geometry
- **Tell:** It is technically correct but reads as a 3D diagram. There are no screws, seams, gaskets, cables, labels, wear, dust, props, or anything that tells you the scale or that someone uses this object.
- **Why:** Agents model the noun ("espresso machine") and not its manufacturing or life.
- **Fix:** Apply a "manufacturing logic" pass **[studio]**. Every hero needs, at its real scale:
  - **Construction cues:** panel seams (0.3–1 mm grooves via a boolean or an inset+extrude of −0.5 mm), fasteners (M3–M5 screw heads, 5–8 mm), gaskets, chamfers, rubber feet, vents, embossed logos or text placeholders. Do not use real brand marks.
  - **Function cues:** cables with sag (a curve with bevel depth 2–4 mm, Catenary-like handles), hoses, switches, indicator LEDs (emissive 1.5–4.5), drip trays, handles worn shinier.
  - **Life cues:** storytelling props (a cup, beans, a cloth, a spoon, a plant) arranged in an asymmetric cluster, plus dust and fingerprints as roughness breakup.
  - **Scale cues:** at least one object of universally known size (a cup 8–9 cm, a door 2.0–2.1 m, a chair seat 0.45 m, a person at 1.7 m in archviz).
  - TexelAtlas: "add trim, bevels, conduits or cables, and grounded props". shader-skills: "give each detail a physical or graphic reason and a scale; follow machining direction, growth, erosion or wear", and "remove detail that weakens the silhouette."
- **Gate:** Close-Up edge energy (Laplacian variance) on the hero mask is above a scene-relative threshold. Human check in the **Close-Up** view: "name 3 construction details and 2 storytelling props." If the agent cannot, the scene fails.

### 10. Stiff, linear, robotic animation
- **Tell:** Objects slide at constant velocity, start and stop instantly, move in straight lines, and rotate on one axis. Everything moves at once with identical timing. Or there is the opposite generic look: everything eases with identical auto-clamped Bézier "float".
- **Why:** `keyframe_insert` at two frames, possibly with `interpolation='LINEAR'`, or `frame`-driven expressions.
- **Fix** **[studio]** (12 principles applied at 24/30 fps):
  - **Anticipation:** 3–6 frames of 5–10 % counter-motion before a major move.
  - **Ease:** slow-in and slow-out, with asymmetric handles (a fast departure and a long settle reads as mechanical precision; the reverse reads as heavy).
  - **Overshoot + settle:** 5–15 % past the target, then 1–2 decaying oscillations over 6–12 frames. Use `keyframe.interpolation='BACK'` (`back=1.0–1.7`) or `'ELASTIC'` with `easing='EASE_OUT'`, or explicit keys.
  - **Arcs:** move through a midpoint key offset from the straight line, or parent to a rotating empty. Organic and hand-driven motion is never a straight line.
  - **Overlapping action:** offset child or secondary parts by 2–4 frames. Lids, cables and liquids follow through.
  - **Holds:** 6–12 frame holds so the viewer can read the pose.
  - **Mechanical objects** (pistons, dials) may be linear *within* a stroke but still need accelerate and decelerate at the endpoints.
  - **Camera:** slow, eased moves (dolly or orbit ≤ 15–30° over 3–5 s), never constant-speed spins.
  - Use the 5.x slotted-action F-curve access from SPEC (`action.layers → strips → channelbag(slot).fcurves`) to edit handles and interpolation.
- **Gate:** `motion_audit` velocity profile per animated object: flag `LINEAR` interpolation on hero transforms, flag segments where speed is constant (coefficient of variation < 0.05) for more than 70 % of the duration, and flag a missing overshoot when a move ends at rest. Visually, the **filmstrip** (8 frames) should show uneven spacing (bunched at the extremes, spread mid-move).

### 11. Faceting and dark shading bands
- **Tell:** Cylinders and spheres have a polygonal silhouette. There are dark smears or stripes across flat faces next to a bevel, triangle-shaped shading blotches on booleans, and a "shadow terminator" stair-step on low-poly curves in Cycles.
- **Why:**
  - Low `vertices` counts (the default 32), smooth shading on n-gons with bad normals, and no custom normals.
  - Booleans leave long thin triangles.
  - Auto Smooth disappeared from mesh data in 4.1, so older code calling `mesh.use_auto_smooth` fails silently or errors.
- **Fix:**
  - **Segment counts** **[studio]**: angle per segment ≤ **7.5°** for a hero silhouette (≥ 48 segments, 64 for full-frame closeups) and ≤ 15° for background (24). Alternatively, Subdivision Surface (levels 2) over a cage with support loops.
  - **Smoothing by version:** 4.1+ uses `bpy.ops.object.shade_smooth_by_angle(angle=radians(30))` or the "Smooth by Angle" modifier (`bpy.ops.object.shade_auto_smooth()`); mesh-level `mesh.set_sharp_from_angle(angle=...)`. 4.0 and earlier use `mesh.use_auto_smooth=True`. Wrap these in `_compat.py`.
  - **Flat-face bands next to bevels:** Bevel `harden_normals=True` plus WeightedNormal (`keep_sharp=True`, `weight=50`).
  - **Boolean cuts:** triangulate cleanly or rebuild the face. Use a Data Transfer of custom normals from a clean proxy.
  - **Cycles terminator artifacts:** `obj.cycles.shadow_terminator_geometry_offset` (0.1–0.5) and `shadow_terminator_normal_offset` when needed. These are Object properties in 2.90+. Confirm the attribute location on 5.x.
- **Gate:**
  - `audit_geometry`: flag curved primitives with fewer than 48 segments when the projected size exceeds 25 % of frame height, flag flat-shaded meshes with curved silhouettes, and flag n-gons with more than 6 vertices that are smooth-shaded.
  - **Close-Up / Grazing:** check silhouette polygonization along a curved edge.
  - shader-skills debug method: render a **normals pass** (`view_layer.use_pass_normal`) to see seams, noise and flipped faces directly instead of guessing from the beauty pass.

### 12. Broken scale
- **Tell:**
  - DOF is either absent or turns everything into a miniature.
  - Light falloff is wrong: a 1000 W point light is blinding at 0.1 m and dim at 10 m.
  - Bevels are invisible (scene too large) or blobby (too small).
  - SSS turns a vase into jelly, or does nothing.
  - Fog and volumetrics are too thick or absent.
  - Noise texture features are the size of the object.
- **Why:** Agents mix "units": a 10 m-tall "vase", a 0.1-unit room, scale baked into the object transform instead of the mesh, or `unit_settings.scale_length ≠ 1`.
- **Fix:**
  - `scene.unit_settings.system='METRIC'`, `scale_length=1.0`. **Model at real meters** (Section 4.5 table). Apply scale before any modifier.
  - Physical values that depend on scale:
    - light inverse-square falloff (meters)
    - DOF (`focus_distance` in m, `fstop`)
    - Bevel width (m)
    - SSS radius × `Subsurface Scale` (m). Skin and wax use about **1–5 mm** mean free path, so `Subsurface Scale` is 0.001–0.01 at real scale. Porcelain uses a much smaller radius or none.
    - volume density (1/m)
    - Noise `Scale` (features/m in Object coordinates)
    - camera `clip_start` (0.01–0.05 m for product, 0.1 m for rooms)
- **Gate:** `audit_geometry` compares the hero's bbox against the expected-size table (± a factor of 2) and flags `obj.scale != (1, 1, 1)` and `scale_length != 1`. The scene report must state the hero height in meters.

---

## 2. The 8-point visual audit protocol for headless multimodal agents

This fuses TexelAtlas's 8 checkpoints and upgrade loop with shader-skills' review loop, adapted to what an agent can see: a **2×2 contact sheet** from SPEC `render_audit_views` plus numeric stats from `analyze_render_image`, and a **filmstrip** for motion.

### 2.1 The view rig (SPEC `render_audit_views`)

| Tile | Camera | Purpose | Checkpoints it answers |
|---|---|---|---|
| **Hero** | Delivery camera at delivery aspect | Composition, value hierarchy, focal contrast, overall mood | 1, 4, 8, plus composition (§4) |
| **Close-Up** | 100 mm at about 0.3–0.5× hero distance, aimed at the most detailed hero edge | Bevels, micro detail, normal and bump quality, seams, texel density | 3, 4, 5 |
| **Grazing** | Camera 3–8° above the support plane, looking across it toward the key light | Contact shadows, floating gaps, reflections, roughness contrast, facet bands, shadow acne | 2, 3, 4, 7 |
| **Overview** | Elevated 35–55°, wide, showing the whole set plus its surroundings | Scale plausibility, tiling, layout and empty voids, set dressing density | 6, 7, scale |

TexelAtlas mandates at least Hero, Close-Up and Grazing. The **Overview** is Blendy's addition, to catch tiling, scale and void problems that the other three hide.

**Fairness rule (shader-skills):** freeze camera, resolution, exposure, seed, samples and frame for every audit render, so before/after pairs differ only by the fix. Store these in the audit JSON.

**Resolution reality for vision models:** a 1920×1080 sheet with 960×540 tiles is downscaled by most VLMs. For close-up checks, also render a **100 % crop** (`render.use_border=True` with `use_crop_to_border=True`) of the hero's most detailed region at 512–768 px. Never judge bevels from a thumbnail.

### 2.2 Inspection order (global → local)

Before scoring anything, do the following:

1. **Thumbnail read:** view the Hero tile at about 256 px wide. What reads first? Is it the intended subject? shader-skills: "inspect the full composition at thumbnail size."
2. **Grayscale read:** desaturate (compute it). Does focal contrast survive? This is the value pass.
3. **Pass isolation:** when a term looks wrong, render the isolating pass instead of guessing from beauty. Normals (shading bugs), Mist or Z (depth layering), AO (contact), Cryptomatte / material index (lost assignments), Diffuse/Glossy Direct+Indirect (lighting balance), Emission (bloom sources). This is shader-skills' `DEBUG_MODE` ritual translated to Blender view-layer passes.

### 2.3 The 8 checkpoints with Blender gates

Score each checkpoint **0–3** (0 broken, 1 obvious amateur tell, 2 acceptable, 3 portfolio). Quantitative gates are hard requirements. The visual questions are what the VLM answers *from the pixels* (TexelAtlas: "score against the actual rendered pixels, not what the code was meant to draw").

| # | Checkpoint (TexelAtlas) | Look at | Visual question for the agent | Quantitative gate (Blendy proposal unless cited) |
|---|---|---|---|---|
| 1 | **Lighting hierarchy, IBL and contrast** | Hero (grayscale) | Is there one clear key direction? Is the subject's lit side the brightest large area? Warm key vs cool fill? Do glossy surfaces reflect a believable environment? | p95−p05 ≥ 0.45. Hero-mask mean luminance ≥ 1.3× background mean (or deliberately inverted for silhouette shots). Key:fill 2:1–4:1. World is an HDRI or sky, not a flat color. Warm-vs-cool hierarchy (TexelAtlas). |
| 2 | **Shadow crispness and grounding** | Grazing | Does every object's shadow start at its contact? Any gaps, light leaks under feet, or acne stripes? Do shadows sharpen near contact and soften with distance? | `check_ground_contact_and_clipping` passes (tol 0.005 m). Hero min_z − support_z ∈ [0, 0.0005] m. No peter-panning (TexelAtlas symptom). |
| 3 | **AO and crevice readability** | Close-Up | Do seams, joints and the object/floor junction darken softly? Any dark halos or muddy, over-dark crevices on light materials? | Crevice darkening of 10–30 % vs the adjacent flat face. No AO applied twice. |
| 4 | **Material separation and specular stability** | Grazing + Close-Up | Could you name each material in grayscale from highlight shape alone? Is anything plastic-uniform? Do metals tint their reflections and dielectrics reflect white? | `audit_materials`: min roughness ≤ 0.06–0.08 and max ≥ 0.80–0.88 (TexelAtlas/SPEC). Metallic ∈ {0, 1}. Albedo luminance 0.015–0.90. |
| 5 | **Close-up detail and silhouettes** | Close-Up (100 % crop) | Do hard edges catch a rim highlight? Are curved silhouettes smooth? Any facet bands or normal-map seams? Are there real construction details (seams, fasteners, trim)? | No bare boxes or under-segmented curves (`audit_geometry`). Bevel present on every hard edge the camera can see. Normal-pass check for seams. |
| 6 | **Macro variation and anti-tiling** | Overview | Any repeated landmark, stain or grid? Do large surfaces drift in tone, roughness and wear? | Every material covering > 15 % of the frame has a macro mask. UV stretch within limits. No visible repeat within one frame width. |
| 7 | **Reflections, cutouts and atmospheric depth** | Grazing + Overview | Reflections free of clipping or stripes? Foliage and fence cutouts clean? Does the background separate by value, saturation, DOF or haze? | Background has lower contrast and saturation than the foreground (≥ 20 % lower RMS contrast). Alpha cutouts use hashed/dithered blending in EEVEE. |
| 8 | **Highlight roll-off, bloom and anti-aliasing** | Hero (stats) | Do highlights roll off without hue skew? Is bloom limited to true emitters? Any jaggies, fireflies or banding in gradients? | AgX or Khronos PBR Neutral. Clipped < 0.5 %. Crushed < 1 %. Bloom threshold ≥ 0.92 (TexelAtlas). Emissive 1.5–4.5 (TexelAtlas). Fireflies: GGX roughness floor ≈ 0.03–0.045 plus clamp indirect (TexelAtlas symptoms). Banding: dither on, ±0.5 LSB. |

**Additional Blendy checkpoints, scored the same way:**
- **C – Composition and storytelling** (§4): focal point on a third, value grouping, FG/MG/BG layers, 70/20/10, no dead void.
- **S – Scale plausibility:** hero size vs the §4.5 table, DOF character, bevel visibility.
- **M – Motion** (filmstrip only): see §2.5.

**Pass bar:** every hard gate passes, **no checkpoint scores below 2**, and the hero total is **≥ 22/30** across the 10 visual checkpoints (8 + C + S). Anything less goes back into the loop.

### 2.4 The upgrade loop (merged TexelAtlas and shader-skills)

```
0. BASELINE: render_audit_views + analyze_render_image with frozen camera/res/exposure/seed/samples/frame.
1. INSPECT: thumbnail → grayscale → each tile → 100 % crop. Score 8 + C + S.
2. RANK: list visible problems by their effect on the shot (not by ease of fixing).
3. DIAGNOSE the top problem:
     evidence (which tile, where), likely root cause, and ONE diagnostic that separates it from
     the next most plausible cause (e.g. "object floats" vs "shadow bias": check bbox min_z
     before touching shadow settings). Render the isolating pass when needed.
4. FIX THE CAUSE, in this order of priority: proportion → clearance/contact → silhouette →
     value/lighting → material → detail → post. Never polish material on broken geometry
     ("a brighter highlight cannot recover missing geometry").
5. RE-RENDER the identical views. Compare before/after side by side.
6. CHALLENGE: render one view the fix was not tuned against (rotate the camera 30–60°, move the key
     light 45°, or pick another frame). Regressions → fix.
7. REPEAT on the next-weakest 2–3 checkpoints (TexelAtlas). Stop when all gates pass, or report
     the concrete limit.
8. DELIVER: final contact sheet, before/after pairs, JSON stats, and a short "what changed / what
     still needs checking" note.
```

Budget guidance **[studio]**: audit renders at 960×540 and 32 samples (EEVEE, or Cycles with OIDN) take seconds to tens of seconds on Apple Silicon. Allow up to **3–5 loop iterations** before final quality.

### 2.5 Filmstrip audit (motion), SPEC `render_motion_filmstrip`

Use 8 evenly spaced frames, plus 1 frame either side of every contact, reversal and loop boundary (shader-skills: "scrub the frames around contact, reversal, occlusion or the loop boundary").

| Check | Pass condition |
|---|---|
| Spacing | Positions bunch near the extremes and spread mid-move. Equal spacing is a linear tell. |
| Arc | The trajectory of the hero's leading point curves (the tracked centroid is not collinear across ≥ 4 frames, unless the move is mechanical by intent). |
| Anticipation / overshoot / settle | A counter-move before major moves, past-target and decay after them. |
| Contact | No frame shows a floating or penetrating object (`check_ground_contact_and_clipping` across all frames). |
| Overlap | Secondary parts lag the primary by 2–4 frames. |
| Camera | The subject stays inside the framing safe area (≥ 5 % margin) on every frame. There are no sudden reframes. |
| Loop | The first and last frames match in pose and velocity when a loop was requested. |
| Temporal stability | No shimmer, crawling speculars or sliding textures (detail anchored to the object's coordinates, not world/camera). |

---

## 3. Symptom → root cause → Blender fix

Ordered roughly by how often they appear in an agent's first render. "Separating test" is the shader-skills-style discriminator to run **before** fixing.

| # | Symptom (what the agent sees) | Likely root cause(s) | Separating test | Exact Blender fix |
|---|---|---|---|---|
| 1 | Entire frame near-black or very dark | Light power too low for scene scale. Lights hidden or excluded by a collection. World strength 0. Camera inside a mesh. | Render with world strength 1 and a single 1000 W area light at 2 m. Check `analyze_render_image` p50. | Fix scale first (§4.5). Then key 50–1000 W area depending on distance. Exposure ±1. Check `hide_render`. Set camera `clip_start` correctly. |
| 2 | Blown-out white blobs, cyan/yellow hue-skewed highlights | `view_transform='Standard'`. Emission 10–100. Lights oversized for scale. | Toggle the view transform to AgX. If clipping persists, it is a light or emission problem. | AgX + Medium High Contrast/Punchy (or Khronos PBR Neutral). Emission 1.5–4.5. Exposure down. |
| 3 | Washed-out, milky, low contrast | Gray world filling all shadows. Bloom with a low threshold. Look = None/Base. Fog too dense. | Render with world strength 0. If contrast returns, the world is the problem. | Use a contrasted HDRI or lower its strength to 0.3–0.7. Glare threshold ≥ 0.92, low mix. Look Medium High Contrast. |
| 4 | Objects float, or shadow detached from base | Origin-based placement. Shadow bias. Missing contact shadows (EEVEE). | Check the bbox `min_z` vs support. If the gap is 0, it is shadow/contact settings. | Snap bbox bottom to the support. EEVEE ray tracing on. AO contact. Cycles needs no bias fix. |
| 5 | Objects sink into floor or interpenetrate | Same as #4 with a negative offset. Scale applied after placement. Rigid-body settle not baked. | `check_ground_contact_and_clipping` / BVH overlap. | Re-snap after applying scale. Separate with explicit clearances. Bake simulation before rendering. |
| 6 | Everything looks like the same plastic | Constant roughness ≈ 0.5. No specular contrast. | `audit_materials` roughness span. | Roughness roles (§1.2). Texture-driven roughness. Include ≤ 0.06 and ≥ 0.88. Use Coat for glazes and paint. |
| 7 | Metals look dark or black | Metal with no environment to reflect (flat world). Or metal albedo too dark. | Swap to an HDRI world. If metals light up, it was the environment. | HDRI or reflection cards (emissive planes hidden from camera via ray visibility). Metal base color 0.55–0.95 luminance (aluminum ≈ 0.91, steel ≈ 0.56, gold ≈ (1.0, 0.77, 0.34)). |
| 8 | Hard edges invisible, CG cube look | No bevels. | Grazing view: a rim highlight is present or absent. | Bevel (angle 30°, 3 segments, harden normals) + WeightedNormal. Width per §1.1. |
| 9 | Polygonal silhouette on round objects | Too few segments. Flat shading. | Wireframe overlay or count `vertices`. | ≥ 48 segments for hero curves, or a SubD cage. Shade smooth by angle (4.1+ API). |
| 10 | Dark bands or smears on flat faces near bevels or booleans | Smooth-shaded n-gons or slivers without custom normals. | Render the Normal pass. Gradients across a flat face mean a normal problem. | Bevel `harden_normals`, WeightedNormal `keep_sharp`. Clean boolean topology. Data-transfer normals. |
| 11 | Stair-step shadow terminator on low-poly curves (Cycles) | Shading normal vs geometric normal mismatch. | Raise the segment count. If the steps shrink, it is the terminator. | `shadow_terminator_geometry_offset` 0.1–0.5 per object, plus more segments. |
| 12 | Stretched or smeared texture on curved forms | Default or broken UVs after non-uniform scale or revolve. | Assign a UV checker texture. | Object-coordinate procedurals, Box projection (blend 0.2), or cylinder project + average island scale. |
| 13 | Visible texture repetition / grid | One image tile with no macro variation. | Overview tile: look for repeated landmarks. | Macro noise mask mixing variants. Voronoi per-tile random offset and rotation. Dirt/roughness overlay at 3–10× tile scale. |
| 14 | Flat, single-color surfaces | Constant base color. | Close-Up luminance std in the material mask. | Macro/meso/micro breakup + crevice AO + edge wear (§1.4). |
| 15 | Fireflies / white speckle | Very low roughness on caustic paths. Small bright lights. Low samples. | Clamp indirect to 10. If the speckle disappears, it is caustic noise. | `cycles.sample_clamp_indirect=3–10`. Roughness floor 0.03–0.045 (TexelAtlas). `blur_glossy=0.5–1`. OIDN with albedo+normal passes. Larger lights. |
| 16 | Splotchy/blotchy noise in shadows (Cycles) or EEVEE GI shimmer | Too few samples. Denoiser without guides. Small light sources. | Double the samples. If it halves, it is sampling. | Adaptive sampling threshold 0.01–0.02. OIDN prefilter Accurate. Bigger area lights. EEVEE: raise ray-tracing resolution and denoise. |
| 17 | Color banding in gradients or fog | 8-bit output without dither. Over-strong look curve on a smooth gradient. | Export EXR or 16-bit PNG. If bands disappear, it is quantization. | `render.dither_intensity=1.0`. 16-bit PNG/EXR for intermediates. AgX roll-off. |
| 18 | Subject lost against background | Same value/saturation in subject and BG. No rim light. Busy BG. | Grayscale thumbnail: can the subject be found in 1 s? | Value separation (dark subject on light BG or vice versa). Rim light. DOF. Lower BG saturation and contrast. |
| 19 | Subject tiny in frame or cropped awkwardly | Default camera, no framing solve. | Projected bbox fill ratio. | `frame_subject(fill_ratio=0.6–0.75)`. Third-line placement. Margins ≥ 5 %. |
| 20 | Converging/tilted verticals in rooms or buildings | Camera pitched down or up. | Check `camera.rotation_euler.x` vs 90°. | Level the pitch (rotation x = 90°). Use `shift_y` for framing. |
| 21 | Miniature/tilt-shift look on a full-size scene | Scene built too small. f-stop too wide for the distance. | Compare hero bbox to the scale table. | Rebuild at metric scale. f/5.6–f/11 for room-scale DOF. |
| 22 | Fog or volumetrics a solid wall or invisible | Density units vs scene scale. | Halve or double the scale and see if the look flips. | Metric scale. Principled Volume density 0.001–0.05 for room haze. EEVEE volumetric tile size and samples. |
| 23 | SSS looks like jelly or glowing wax (ceramic, marble, plastic) | Subsurface Scale too large for the object size. | Set Subsurface Weight 0. If the look improves, it is the radius. | `Subsurface Scale` 0.001–0.01 at real scale. Weight 0.05–0.3 for marble/soap. 0 for porcelain glaze (use Coat). |
| 24 | Glass looks gray/black or like solid plastic | Transmission without a thickness model. Glass in front of a flat world. Too few transmission bounces. | Put an HDRI behind it. | `Transmission Weight=1`, IOR 1.45–1.52, roughness 0–0.05. Real wall thickness (2–4 mm). `cycles.transmission_bounces ≥ 8`. Something interesting to refract. |
| 25 | Robotic constant-speed motion | Linear interpolation. Two-key animation. | Filmstrip spacing equal. | Ease + anticipation + overshoot/settle + arcs + offsets (§1.10). BACK/ELASTIC easing for settles. |
| 26 | Shimmering/crawling texture or highlight in animation | Detail mapped in world/camera coordinates. Sub-pixel bump at distance. | Toggle bump off. Check the coordinates node. | Object/UV coordinates anchored to the moving mesh. Reduce micro-bump strength with distance. Raise roughness slightly (TexelAtlas quick check: temporarily set roughness to 0.8 to confirm specular aliasing). |

---

## 4. Composition and storytelling rules for procedural scenes

Every rule below is checkable on the **Hero** tile with simple image math or a VLM question.

### 4.1 Value grouping (dark / mid / light hierarchy) [studio]
- Before any hue decision, the frame should resolve into **3–4 value groups** in grayscale. Typical split for a product hero: **background mid-dark (~25–40 % of frame), subject mid with lit planes light (~30–45 %), deepest darks in contact shadows and crevices (~5–15 %), brightest lights in specular kicks only (~1–3 %)**.
- The **highest local contrast** (darkest dark against lightest light) belongs at the focal point and nowhere else (shader-skills: "reserve high contrast for the focal area").
- **Check:** blur the grayscale Hero image (σ ≈ 2 % of width) and posterize it to 4 levels. The subject should form one coherent mass that differs from the background's level.

### 4.2 Foreground / midground / background layering
- **FG:** optional framing element, out of focus or darker (a cup edge, a leaf, a door jamb). It covers ≤ 15 % of the frame and never overlaps the focal point.
- **MG:** the subject at full sharpness and full contrast.
- **BG:** context with **reduced contrast and saturation** (atmospheric perspective), DOF blur or light falloff. Avoid an empty void. A sweep gradient, a soft-focus room or sky gradient counts as designed BG.
- Separate the layers by **at least one of**: value, saturation, focus, haze (shader-skills: "separate FG/MG/BG by value and saturation; use atmosphere, scale and texture frequency to show depth").
- **Check:** the Mist pass splits into ≥ 2 distinct depth bands. BG RMS contrast is ≤ 0.8× MG.

### 4.3 Placement: thirds, leading lines, negative space
- **Rule of thirds:** the hero's visual center (or its most important detail, such as a portafilter spout or lamp bulb) sits within ±0.1 of a third-line intersection. **Exception:** deliberate symmetric/frontal compositions (architecture one-point perspective, iconic product front). Center **precisely** then, with symmetric lighting. Being nearly centered reads as an accident.
- **Leading lines:** counter edges, table grain, cables, floor joints, shadows and light shafts should point *into* the subject, not out of the frame. Diagonals beat horizontals for energy.
- **Negative space:** leave breathing room on the side the subject faces or moves toward (look room / lead room).
- **Horizon:** on a third line, never through the subject's neck or the middle of the frame. Keep it level.
- **Tangents to avoid:** an object edge that just touches the frame edge, another object's edge, or the horizon. Overlap clearly or separate clearly.
- **Odd groupings:** props in groups of 1, 3 or 5, with varied heights in a triangular arrangement. Repeated elements vary in size, angle and phase (shader-skills: "let repeated elements vary in size, color, angle, or phase").

### 4.4 The 70/20/10 balance
Apply the same split to color, detail and contrast:

| Share | Color | Detail density | Role |
|---|---|---|---|
| **70 %** | Dominant: usually a desaturated neutral or the environment color | **Rest areas**: calm, low-frequency surfaces (walls, sweep, large panels) | Gives the eye somewhere to rest. Makes detail elsewhere legible. |
| **20 %** | Secondary: a complementary or analogous supporting hue | Medium detail: props, secondary materials | Supports and frames the subject |
| **10 %** | **Accent**: the most saturated hue, the warm key spill, or an LED/emissive | Highest detail and contrast: the focal feature | Where the eye lands first |

- **Saturation budget:** no more than **one** fully saturated hue family per shot. Everything else sits at ≤ 40–60 % saturation.
- **Detail budget:** surfaces without detail are a feature (rest areas). Uniform detail everywhere reads as noise, which is "dead noise" in shader-skills' terms: high-frequency detail added before the large form works.
- **Check:** compute a hue histogram on non-neutral pixels (saturation > 0.15). The top hue cluster should hold ≥ 50 % of them and the accent cluster ≤ 15 %. Edge energy should concentrate within the hero mask: ≥ 40 % of total edge energy in ≤ 30 % of the frame area.

### 4.5 Real-world metric scale reference [studio]
Build at these sizes (meters, `scale_length=1`, applied transforms). Values are typical ranges.

| Object | Key dimensions (m) | Bevel width | Typical lens / distance | Notes |
|---|---|---|---|---|
| **Espresso machine** (home, single group) | W 0.25–0.40 × D 0.30–0.45 × H 0.32–0.45. Group head and portafilter basket Ø 0.058. Portafilter handle about 0.18 long. Drip tray about 0.02–0.04 tall. | 0.5–2 mm body edges. 0.3–0.5 mm on knobs. | 85–135 mm at 0.8–1.5 m | Stainless (rough 0.1–0.3, brushed anisotropy), black plastic 0.4–0.6 with texture, chrome accents 0.03–0.08, rubber feet 0.85 |
| **Espresso cup** (demitasse) | H 0.055–0.065, Ø 0.06–0.075. Saucer Ø 0.11–0.13. | 0.5–1 mm rims | — | Strong scale cue. Ceramic glaze with Coat. |
| **Ceramic vase** | H 0.20–0.40, Ø 0.10–0.20. Wall thickness 4–8 mm. | Rim 1–2 mm fillet | 85–100 mm at 0.7–1.2 m | Glazed: coat 0.02–0.08 over base roughness 0.3. Bisque: 0.75–0.9. Revolve profile with ≥ 64 segments. |
| **Table lamp** | H 0.45–0.70, shade Ø 0.30–0.45, base Ø 0.12–0.20. Cable Ø 0.004–0.006. | 1–2 mm | 50–85 mm at 1.2–2 m | Bulb emission 1.5–4.5 (TexelAtlas). Shade with translucency/transmission. Cable sag to the floor is a key "life" cue. |
| **Floor lamp** | H 1.5–1.8, shade Ø 0.40–0.50 | 2 mm | 35–50 mm | |
| **Dining table / desk** | H 0.72–0.76. Top thickness 0.02–0.04. Desk depth 0.6–0.8. | 2–3 mm | | |
| **Chair** | Seat H 0.43–0.48, total H 0.80–0.95 | 2–3 mm | | |
| **Kitchen counter** | H 0.90–0.92, depth 0.60–0.65. Backsplash 0.45–0.50 to the wall cabinets. | 2–3 mm (stone 1–5 mm) | | Typical espresso machine environment |
| **Room** (residential) | Ceiling H 2.4–2.7 (lofts 3–4). Room 3×4 to 5×6. Door 0.80–0.90 × 2.03–2.10. Window sill H 0.8–1.0. Baseboard H 0.07–0.12. | 3–5 mm trim | 24–35 mm at eye height 1.2–1.6 m, 1–3 m from the subject | Never a bare box room. Add baseboards, a ceiling cove, door and window casings, outlets. |
| **Courtyard** | 8–25 m across. Storey height 3.0–3.5 m (ground floor 3.5–4.5). Window H 1.2–1.8. Paving tiles 0.3–0.6 m. Curb or step riser 0.15–0.18. Tree canopy Ø 4–8 m. | 5–20 mm masonry | 24–35 mm at 1.6–1.7 m, pitch 0 with shift | Human figure at 1.65–1.80 as a scale cue. Sun 3–6 + sky. Atmospheric haze for depth. |
| **Human** (scale cue) | H 1.60–1.85, eye height 1.5–1.7, shoulder 0.40–0.50 | | | |

**Scale-dependent sanity checks** (fail the S checkpoint if violated):
- Bevel highlight invisible in the Close-Up → width too small for the distance. Blobby rounded look → too large.
- Noise in Object coordinates: features should be 1–10 cm on props and 0.3–3 m for macro variation on architecture. Features the size of the whole object mean wrong scale or wrong `Scale` value.
- DOF: at product distances, f/2.8 should blur the background noticeably but keep the subject's depth sharp at f/5.6–f/8. If f/8 still looks miniature, the scene is too small.

### 4.6 Storytelling checklist (Close-Up / Hero)
- **Who uses this and when?** Add one implied-human trace: a half-pulled shot, a spoon on the saucer, a lamp switched on at dusk, wet paving after rain.
- **Time of day and weather** are fixed and expressed in light color and angle: warm low sun means 15–25° sun elevation, overcast means a big soft sky and no hard shadows.
- **Wear follows use:** handles and edges are polished, crevices dirty, horizontal tops dusty, the bottoms of walls splashed. shader-skills: "weathering collects where water runs or settles."
- **One idea per shot.** If removing a prop doesn't hurt the story, remove it (shader-skills: "remove detail that weakens the silhouette or obscures the main action").

---

## 5. Summary: key frameworks and gates

**Frameworks:**
1. **TexelAtlas 8-point audit:** lighting hierarchy and IBL, shadow grounding, AO and crevices, material separation, close-up detail and silhouettes, macro variation and anti-tiling, reflections/cutouts/depth, highlight roll-off/bloom/AA. Scored on rendered pixels from **Hero / Close-Up / Grazing** (plus Blendy's **Overview**). Fix the **2–3 weakest**, then re-capture.
2. **shader-skills refinement loop:** frozen baseline → rank visible problems by impact → evidence + cause + **separating diagnostic** → fix the **cause** (proportion → contact → silhouette → value → material → detail) → re-render the identical view → **challenge with an untuned view** → repeat. Debug by isolating passes, not by staring at the beauty render.
3. **Quality pass order:** shape → value (grayscale) → material → light → atmosphere → motion → performance.
4. **Composition:** 3–4 value groups with max contrast only at the focal point, FG/MG/BG separated by value, saturation, focus or haze, thirds plus leading lines plus lead room, 70/20/10 color and detail with rest areas, one saturated accent.

**Hard gates** (auto-checkable via SPEC tools):

| Gate | Threshold | Source |
|---|---|---|
| Roughness span | min ≤ 0.06 (SPEC 0.08) and max ≥ 0.88 (SPEC 0.80). Never uniform 0.4–0.6. | TexelAtlas / SPEC |
| Emissive strength | HDR 1.5–4.5 | TexelAtlas |
| Bloom threshold | ≥ 0.92 | TexelAtlas |
| View transform | AgX (Punchy / Medium High Contrast) or Khronos PBR Neutral, never Standard | TexelAtlas |
| Albedo luminance | 0.015–0.90 | SPEC |
| Metallic | 0 or 1 (masks excepted) | studio |
| Clipped pixels | < 0.5 % | Blendy proposal |
| Crushed pixels | < 1 % | Blendy proposal |
| p50 luminance | 0.18–0.55 | Blendy proposal |
| p95 − p05 | ≥ 0.45 | Blendy proposal |
| RMS contrast | ≥ 0.15 | Blendy proposal |
| Contact | 0 ≤ gap ≤ 0.5 mm, no penetration (tol 5 mm in motion) | SPEC / studio |
| Framing | Hero fill 0.35–0.80. Margins ≥ 5 %. Roll 0. Architecture pitch 0 + shift. | studio |
| Geometry | No bare boxes. Bevels on visible hard edges. ≥ 48 segments on hero curves. Scale applied. Metric `scale_length=1`. | TexelAtlas / SPEC / studio |
| Motion | No LINEAR hero F-curves. No constant velocity over > 70 % of a move. Overshoot/settle on stops. Arcs. | studio |
| Pass bar | All hard gates pass. Every checkpoint ≥ 2/3. Total ≥ 22/30. | Blendy proposal |

**Open items for implementers:**
- The "Blendy proposal" thresholds are starting points. Calibrate them against the gallery once a few portfolio-grade reference renders exist.
- Confirm on 5.3.1 the exact enum strings for AgX looks, `sky_type`, the Glare node type and the location of shadow-terminator properties. Route them through `_compat.py`.
