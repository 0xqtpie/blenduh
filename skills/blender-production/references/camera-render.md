# Camera, Render, Review & Post (Blender 5.3.1)

> **TL;DR**
> 1. Pick the lens on purpose: 85–135 mm for products, 50 mm for still life, 24–35 mm for architecture with `architectural_shift=True` (pitch 0, vertical lines exactly parallel). Then `B.frame(cam)`. Never hand-place the camera.
> 2. `B.render(out, quality="draft"|"review"|"final")` owns engine, device, samples and image stats. Draft is 640×360 at 24 spp, review 960×540 at 48, final 1920×1080 at 128 (Metal GPU, GPU OIDN, light tree, adaptive sampling).
> 3. The loop is `B.review(out_dir, clay=True)` → fix → `B.review(out_dir)` → `B.deliver(out_dir)`. Open `sheet.png`, read the burned-in token, then `accept` it with three observed defects.
> 4. Cycles GPU for glass, refraction, interiors and hero stills. EEVEE (3–20× faster, headless on Metal) for drafts, turntables and animation previews without refractive heroes.
> 5. Post goes through `B.compositor_post()` on 5.3's `scene.compositor_effects`: Bloom strength 0.06–0.15, threshold ≥ 0.95. Never leave Glare at strength 1.0, and never tonemap twice.

## 1. Lens choice (36 mm full frame, `sensor_fit='AUTO'`)

| Focal | H-FOV (16:9) | Use | f-stop (blenduh `auto_dof` picks f/5.6–f/16) |
|---|---|---|---|
| 18–24 mm | 90–74° | architecture interiors and exteriors, cramped spaces | f/8–f/11 or DOF off; **pitch 0 + shift** |
| 28–35 mm | 65–54° | environments, room vignettes, establishing shots | f/4–f/8 |
| 50 mm | 39.6° | still life, tabletop, neutral inspection | f/4–f/8 |
| 85–105 mm | 24–20° | **hero products**, portraits, furniture | f/5.6–f/11 (tabletop at 0.8–2.5 m) |
| 100–135 mm | 20–15° | macro detail, watches, jewelry | f/8–f/16 below 0.5 m focus |
| 135–200 mm | 15–10° | compressed facades, automotive profiles | f/5.6–f/11 |

f/1.4–f/2.8 on architecture or a full-size room reads as a toy diorama. Audit and detail renders stay sharp (DOF off).

`B.CAMERA_PRESETS`: `PRODUCT_HERO` 85 mm, az 35°, el 18°, fill 0.72 · `ARCHITECTURAL` 24 mm, el 0°, fill 0.78, shift · `CINEMA_ESTABLISHING` 35 mm, el 14°, fill 0.65 · `PORTRAIT_HERO` 85 mm, el 8°, fill 0.74 · `MACRO_DETAIL` 105 mm, el 12°, fill 0.80 · `STANDARD_50MM` 50 mm, el 20°, fill 0.72.

## 2. Camera verbs

```python
cam = B.camera("HeroCamera", lens_mm=85)                    # becomes scene.camera; reruns reuse it
r = B.frame(cam, B.hero(), azimuth_deg=35, elevation_deg=18, fill_ratio=0.72,
            rule_of_thirds=(1/6, 0))                         # subject on the right third
print(r["fill_x"], r["clipped_edge"], r["fstop"], r["focus_distance"])
B.frame(cam, B.hero(), fill=0.68)                           # fill= is a short alias of fill_ratio=

arch = B.camera("ArchCam", lens_mm=24, architectural_shift=True)
B.frame(arch, [building], azimuth_deg=30, eye_height=1.6)   # level camera, shift_y frames the top

B.animate_camera(cam, orbit_sweep_deg=45, frame_start=1, frame_end=120)        # eased arc, not 360°
B.animate_camera(cam, keys=[{"frame": 1, "azimuth": 25, "elevation": 18, "distance": 0.6, "lens": 85},
                            {"frame": 96, "azimuth": 60, "elevation": 24, "lens": 100}],
                 handheld=0.3)                                # Noise F-modifier, blend_type ADD
```

- `frame()` reads the true FOV from `view_frame(scene)`, bisects the distance until the projected evaluated vertices fill `fill_ratio`, guards the clip planes, keeps the camera ≥ 2 cm above ground, and focuses on the subject centre. **Set render resolution and aspect before framing.**
- `fill_ratio` 0.6–0.78. Leave ≥ 5% margin and lead room on the side the subject faces. Put the focal detail within ±0.1 of a third, or centre it exactly for deliberately symmetric shots.
- Tilt-shift maths: `shift_y = Δz · f_mm / (d · sensor_w)` (horizontal fit). Real lenses stop around |shift| 0.35; beyond 0.45 the top stretches, so step back or go wider.
- Clip planes: macro (< 0.5 m) start 0.002–0.01; product and room 0.02–0.05, end 500; architecture 0.1–0.25, end 2500. Keep end/start ≤ 50,000 for EEVEE depth precision.

**Camera traps (5.3.1)**

| Trap | Fix |
|---|---|
| `cam.data.angle_x/angle_y` ignore render aspect (report 27° when 16:9 shows 22.9°) | derive FOV from `cam.data.view_frame(scene=scene)` (blenduh does) |
| `shift_x/shift_y` are normalised to the **fitted (longest)** dimension; +shift moves the subject left/down | `frame(..., rule_of_thirds=)` handles it |
| `dof.focus_object` silently overrides `focus_distance` | clear `focus_object = None` before animating rack focus |
| `FModifierNoise.blend_type` defaults to `'REPLACE'`, wiping the move | `'ADD'` (`animate_camera(handheld=)` sets it) |
| `TRACK_TO` defaults to `-Z`, `DAMPED_TRACK` to `TRACK_Y` | set `track_axis='TRACK_NEGATIVE_Z'`, `up_axis='UP_Y'` |
| `image.save_render()` applies AgX a second time | `img.filepath_raw = p; img.file_format = "PNG"; img.save()`; `bpy.data.images` rows run bottom-to-top |
| `aperture_ratio > 1` | vertical oval bokeh (2× anamorphic look) |

## 3. Render, review, deliver

```python
B.new_scene(engine="CYCLES", quality="review")        # wipes factory scene, metric units, AgX, collections
B.render("out/draft.png", quality="draft")            # + hero mask + analyze_render_image verdict
B.render("out/clay.png", clay=True)                    # neutral material_override, restored after
B.review("out/pass1", clay=True)                       # stage 1: form, light, framing
B.review("out/pass2")                                  # stage 2+: materials (include_motion=True for anim)
B.review("out/pass3", detail_target=screen)            # DETAIL 100% on an object, its name, or an (x, y, z) point
B.deliver("out/final")                                 # final.png 1920x1080/128, scene.blend, deliver_report.json
```

- **UV gating:** `review` / `deliver` run UV FAIL gates only on hero meshes whose materials sample UVs (Image Texture, Texture Coordinate `UV`, UV Map, tangent-space normal map) or are tagged `obj["blenduh_require_uv"] = True`. Object-space procedural parts (every `B.material` preset by default) are skipped and listed in `report["audits"]["uv_skipped_object_space"]`; `include_uv=True` audits every hero mesh.
- **Volumes in CLAY / masks:** volume-only objects (a `VOLUME` object, `obj["blenduh_volume"] = True`, or a mesh whose materials have a linked Volume and no Surface) are hidden in clay renders, the CLAY panel and `render_hero_mask`, so mist cubes never become opaque blocks or zero the hero mask.
- **`review` sheet:** HERO (scene camera) · CLAY (same camera, neutral override) · DETAIL 100% · OVERVIEW (35 mm, 55° elevation, for grounding and scale). It runs every audit, writes `report.json` with `accepted: False`, and prints a ≤ 15-line verdict. The token appears only in the image. `quality="draft"` renders CLAY and OVERVIEW at half resolution without the denoiser (same sample budget), so draft passes stay fast.
- **Decal-aware DETAIL:** first match wins: `detail_target=` (object, name or `(x, y, z)`) → the largest on-camera, camera-facing decal a hero carries (`B.apply_decal` tags `obj["blenduh_decal_regions"]`; a decal spanning more than half the frame is cropped to its densest ink) → a 100 mm close-up on the hero's top-front edge (DOF off). The first two render as an exact zoomed crop of the HERO camera, so the panel shows the same glare and the same knobs occluding a legend that the final shot will: if type is hidden or washed out there, move the key light or the camera, not the decal. `report["detail_target"]` records which target was used.
- CLI: `blender_cli.py review scene.blend --out DIR [--clay] [--include-uv] [--include-motion]`, `blender_cli.py accept DIR TOKEN --defects "1. ...; 2. ...; 3. ..."`, `blender_cli.py deliver scene.blend --out DIR [--mp4]` (exits 2 on any FAIL).
- Image codes: `IMG_SUBJECT_DARK` (FAIL, genuinely unlit: hero p50 < 0.025, or p50 < 0.14 with p95 < 0.24 — neither midtones nor highlights read), `IMG_LOW_KEY` (WARN, non-blocking: p50 < 0.14 but p95 ≥ 0.24 — a legitimate low-key hero such as black glass, obsidian, dark jade or espresso whose rim, glints or glow read; OK if intentionally dark, otherwise lift the key slightly; never flood the backdrop or add bright caps just to clear it), `IMG_SUBJECT_BRIGHT` (hero p50 > 0.72), `IMG_HIGHLIGHTS_CLIPPED` (> 3.5%), `IMG_SHADOWS_CRUSHED` (> 15%), `IMG_HERO_CROPPED`, `IMG_HERO_SMALL` (a studio-scale hero under 3 m that fills < 30 % of the frame span and < 4.5 % of the pixels FAILs, < 36 % / < 6 % WARNs; the fix line says `B.frame(cam, B.hero(), fill=0.68)` or a longer lens; architecture and environments are exempt), `IMG_HERO_TOO_SMALL`, `IMG_LOW_CONTRAST`, `IMG_FLAT_SILHOUETTE`, `IMG_SATURATED_HIGHLIGHTS`, `IMG_BLANK`.
- Budget: draft and review passes stay in one process (the first Cycles render of a process took 6.25 s vs 1.5 s later; a cold Metal kernel cache costs ~112 s once). Cap at four review passes. Never ship pass one.

## 4. Engine decision

| Situation | Engine | Why |
|---|---|---|
| Glass, liquids, dispersion, caustics | Cycles GPU | EEVEE refraction is screen-space only |
| Interiors lit by bounce, soft accurate shadows, hero stills | Cycles GPU | correct GI; Metal is 6.2× CPU at 1080p/128 |
| Look-dev iteration, contact sheets, turntables, long animation previews | EEVEE | 0.65 s per 1080p/64 frame vs 4.5 s Cycles |
| Volumetric god rays as the hero | Cycles + OIDN, ≥ 128 spp | EEVEE needs `use_volumetric_shadows` and a tight `volumetric_end` |
| Silhouette and composition checks only | Workbench, or `B.render(clay=True)` | ~1 s |

**Cycles settings blenduh applies** (`B.configure_render_engine`):
- `device='GPU'` after `refresh_devices()`, with a `has_active_device()` guard. Factory startup is CPU, and GPU with no device silently falls back to CPU.
- `denoiser='OPENIMAGEDENOISE'` with `RGB_ALBEDO_NORMAL` guides and `denoising_use_gpu=True` (the default False costs 1.7×).
- `use_light_tree=True` (off = 2.3× slower); adaptive threshold 0.05/0.02/0.01 per tier.
- Indirect clamp 10, direct clamp 0. Bounces: 8 max / 4 diffuse / 4 glossy / 8 transmission / 2 volume / 8 transparent.
- On macOS, only `'METAL'` and OIDN exist; CUDA/OptiX/HIP raise `TypeError`.

**EEVEE (5.3.1):**
- The engine id is `BLENDER_EEVEE` (`BLENDER_EEVEE_NEXT` raises). `use_raytracing` is off by default; blenduh turns it on.
- `use_gtao`, `use_bloom`, `use_ssr`, `use_soft_shadows`, `shadow_cube_size` and `eevee.use_motion_blur` are gone. Bloom is the compositor Glare node, AO is Fast GI, motion blur is `render.use_motion_blur`.
- Fast-GI enums differ by engine: Cycles `REPLACE`/`ADD`, EEVEE `AMBIENT_OCCLUSION_ONLY`/`GLOBAL_ILLUMINATION`.

## 5. Compositor post (zero-warning 5.3.1)

```python
B.compositor_post(bloom=0.10, bloom_threshold=1.0, dispersion=0.002, vignette=0.12)
B.compositor_post(bloom=0.12, contrast=0.2, warm_highlights=True)   # night or neon: wider halation
B.compositor_post(bloom=0.0, dispersion=0.0, vignette=0.08)         # brand-accurate product, no glow
```

Chain: Glare `Bloom` (Quality High, Highlights Smoothness 0.25, Clamp Highlights at 12) → Lens Distortion `Radial` (`Fit=True`) → optional FILMLIKE S-curve → optional Lift/Gamma/Gain split-tone → resolution-independent `ImageCoordinates` vignette. Reruns replace the `BlenduhPost` effect.

| Control | Range | Rule |
|---|---|---|
| Bloom `Strength` | 0.06–0.15 | default 1.0 adds 100% glare: a milky wash |
| `Highlights Threshold` | ≥ 0.95 (1.0 studio, 1.5–2.5 bright exteriors) | diffuse whites (albedo ≤ 0.85) must never bloom |
| Dispersion | 0.002–0.005 | never > 0.01 on photoreal frames |
| Vignette | 0.08–0.20 | centre untouched; corners about −17% at 0.28 |
| S-curve `contrast` | 0–0.3 | skip it under `AgX - Punchy` or High Contrast |

**5.3.1 compositor API:**
- `scene.node_tree` is gone; `scene.compositing_node_group` and `scene.use_nodes` are deprecated.
- Use `eff = scene.compositor_effects.new(name)` with `eff.node_group = bpy.data.node_groups.new(n, "CompositorNodeTree")` (`B.get_or_create_compositor_tree()`).
- `CompositorNodeComposite` is gone: output through `NodeGroupOutput` with an `Image` interface socket. `CompositorNodeMixRGB`, `Math`, `MapRange`, `ValToRGB` are replaced by `ShaderNode*`.
- Settings are input sockets with Title-Case menu strings: `inputs["Type"].default_value = "Bloom"`, never `glare.glare_type`.
- ColorBalance has duplicate names: `inputs["Lift"]` is the scalar `Base Lift`. Use identifiers (`Color Lift`, `Color Gain`, `Color Offset`, `Color Slope`) via `B.socket_by_id(node, "Color Gain")`.
- ASC-CDL split-tone: `Color Offset` (−0.004, −0.002, +0.005) for cool shadows, `Color Slope` (1.02, 1.005, 0.985) for warm highlights.

## 6. Colour management

| View transform + look | When |
|---|---|
| `AgX` + `AgX - Medium High Contrast` | default (blenduh `new_scene`); emissive orange stays orange |
| `AgX - Punchy` | moody product, golden hour |
| `AgX - Base Contrast` | daylight architecture, heavy grading later |
| `Khronos PBR Neutral` + `None` | brand-exact colours, e-commerce |
| `False Color` | exposure diagnosis only |
| `Standard` | never for photoreal (hard clip at 1.0); blenduh uses it only for UV diagnostics |

AgX looks need the `"AgX - "` prefix. Never use `view_settings.gamma` or a Tonemap node to fix darkness: correct exposure in linear. Use 16-bit PNG for dark gradients and fog (8-bit bands), `render.dither_intensity = 1.0`. Video: `image_settings.media_type = 'VIDEO'` **before** `file_format = 'FFMPEG'` (`B.render_mp4` does this).
