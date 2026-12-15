# Lighting, World & Exposure (Blender 5.3.1)

> **TL;DR**
> 1. Never ship one bare point light or sun in a flat grey world. Call `B.light_rig("<preset>", subject=B.hero())` after the geometry is final: sizes, distances and watts scale from the subject's evaluated bounds.
> 2. Build with ratios, then set the camera. Key 0 EV, fill −2 EV (`key_fill_stops`), rim +0.5–1 EV. Fix overall brightness with `scene.view_settings.exposure` (`exposure_offset=`), never with world strength.
> 3. Sky = `ShaderNodeTexSky` `MULTIPLE_SCATTERING` (there is no `'NISHITA'`). It is physically bright: −4.3 EV at midday, −3.0 at golden hour, +0.6 at blue hour (sun −5.5°).
> 4. Judge emissives after exposure: effective = strength × 2^exposure, kept at 1.5–4.5. Real lights do the illuminating.
> 5. 5.3.1 lights have native Kelvin (`use_temperature`, `temperature`), `exposure` and `normalize`. Light linking lives on the light **Object**. EEVEE ignores `spread`, gobos and portals.

## 1. `B.light_rig` presets (`B.LIGHT_RIG_PRESETS`)

| Preset | What it builds | World | View exposure | Use for |
|---|---|---|---|---|
| `softbox_product` | 4800 K key softbox (spread 75°), 7000 K fill `key_fill_stops` under, 6500 K rim strip light-linked to the hero, 5600 K soft radial-gradient **reflection (sheen) card** on the camera's mirror ray off flat top plates (hero light- + shadow-linked, so anodized / brushed tops read silver and the backdrop stays dark; `sheen_strength=`), black negative-fill card | split: dark camera backdrop + 0.2 vertical studio dome for reflections | 0 (rig carries a −1.5 EV studio gain) | products, props, look-dev |
| `dramatic_rim` | narrow teal RGB rim + 2200 K warm kicker grazing from behind (azimuth ±130°, elevation ~28°/22°, both hero-linked, spread 45°) + dim raking 4200 K key, all three **soft radial-gradient cards** (centre-to-edge SMOOTHSTEP falloff, +1.6× watts; no hard white rectangles in glossy black); −1.8 EV vs v1 | flat, strength 0.015 | 0 | moody, sci-fi, silhouettes; glossy black glass stays jet-black in the centre with rims on the silhouette. `split=False` gives neutral 6500 K rims |
| `window_light` | warm 4300 K raking sun (angle 2°), 6200 K window softbox, cool 7500 K bounce | flat interior (0.03) | 0 | still life, food, tabletop |
| `daylight_arch` | `MULTIPLE_SCATTERING` sky, sun 48°, disc on | sky | **−4.3** | architecture, exteriors |
| `golden_hour` | sky, sun 5°, air 1.2, aerosol 3.0, sun 0.8° | sky | **−3.0** | warm low-sun exteriors |
| `blue_hour` | sky, sun −5.5°, disc off, ozone 2.2, graded `saturation=0.72` + `horizon_warmth=0.20` | sky | **+0.6** | muted slate-indigo twilight with a faint peach horizon band; add warm 2700 K practicals |
| `night_practical` | 2700 K practical disk + 9000 K moon rim (hero-linked) | flat night blue (0.02, 0.028, 0.06) | 0 | night interiors, lamps |
| `hdri` | no lamps: image-based lighting from `path=` (`.exr` / `.hdr` linear, `.png` / `.jpg` sRGB), `strength=1.0`, `rotation_deg=0.0`; no `path` (or an unloadable one) → packed procedural `studio_soft` IBL whose key follows `key_azimuth` | Environment texture | 0 | matching a client / location HDRI, chrome and glass reflections, look-dev turntables |

```python
B.light_rig("softbox_product", subject=B.hero(), key_azimuth=40, key_fill_stops=2.0)
B.light_rig("golden_hour", subject=B.hero(), key_azimuth=-60)         # sun rotation follows the key
B.light_rig("daylight_arch", sun_rotation_deg=120, sun_elevation_deg=40, exposure_offset=0.3)
B.light_rig("softbox_product", dome_strength=0.3)                    # options: dome_strength, split, sun_*
B.light_rig("blue_hour", subject=B.hero(), saturation=0.6, horizon_warmth=0.3)  # 1.0 / 0.0 = raw physical sky
B.light_rig("hdri", path="/abs/venue_4k.exr", strength=1.0, rotation_deg=90.0)  # rotate the sun / key into place
B.light_rig("hdri", background_visible=False, background_color=(0.02, 0.02, 0.024))  # IBL lights, camera sees a studio grey
B.backdrop("sweep", color="#14161a", subject=B.hero())               # cyclorama, floor at z = 0
B.backdrop("table", material_preset="walnut_wood", subject=B.hero()) # thick beveled slab, top at z = 0
B.audit_lighting()
```

- **Subject scaling.** The numbers are authored for a 1 m bounding-box diagonal: sizes and distances × diag, watts × diag². `subject` may be an object, a list, or `None` (→ `B.hero_objects()` → 1 m cube). Rig **after** placing the geometry.
- `key_azimuth` is measured from the camera side (−Y) toward camera-left. 30–50° gives the classic 3/4 key. Side or back light reads as form; a light behind the camera flattens everything.
- Re-running replaces every `BlenduhLight_*` object. `light_rig` sets `scene.view_settings.exposure` (preset value + `exposure_offset`), so set exposure through `exposure_offset` or after the call. `preserve_exposure=True` keeps the scene's current exposure (+ `exposure_offset`) instead, e.g. when re-rigging a calibrated shot.
- Gradient cards are Cycles light node trees (`Geometry.Parametric` → radial SMOOTHSTEP → Emission Strength); EEVEE ignores light node trees and shows them as uniform cards.
- **`hdri` rig.** Options are exactly `path`, `strength`, `rotation_deg`, `background_visible`, `background_color`, `fallback` (anything else raises). `fallback="studio_soft"` is the default; `fallback=None` makes a missing file raise instead of printing a warning. The result's `"hdri"` entry reports the image, source and any load error. It builds no lamps, so `audit_lighting` warns `LIGHT_WORLD_ONLY`; that is fine for chrome and glass look-dev, but for a product hero add a shaped key (a hero-linked area light) or use `softbox_product`. Rotate with `rotation_deg` until the HDRI's brightest source rakes the hero from the side; never leave it behind the camera.
- **`blue_hour` grade.** The raw ozone-2.2 sky renders fully saturated cobalt (sRGB R ≈ 0), which reads as a cheap filter. Keep `saturation` 0.55–0.8 (default 0.72) and `horizon_warmth` 0.1–0.35 (default 0.2). Go higher only when the prompt asks for a vivid or neon dusk.
- **Key light vs camera: watch the specular angle.** A large key whose mirror reflection off a glossy top, screen or glass lands in the lens paints a blown white sheet over the very surface you want to read (legends, displays, glazes). The reflection angle equals the incidence angle: if `hero.png` shows a glare sheet, swing `key_azimuth` 15–30° or lower the camera's `elevation_deg` until the highlight slides to an edge, then check `DETAIL 100%` again. Keep a highlight on the bevels, never across the typography.
- **Backdrops** (`B.BACKDROP_KINDS`): `sweep` (cove radius about 1.5× subject), `table`, `terrace`, `ground`. All are solid slabs, never zero-thickness planes, and tagged as support surfaces for the geometry audit. Keep sweep albedo at 0.40–0.45 for high-key work and 0.05 for moody; never 0.9+ white, which clips and kills separation.
- `audit_lighting` codes: `LIGHT_NONE`, `LIGHT_WORLD_ONLY`, `LIGHT_DEFAULT_POINT` (factory 1000 W point), `LIGHT_HARD_ZERO_SIZE`, `LIGHT_WORLD_WASHOUT`, `LIGHT_FLAT_RATIO`, `LIGHT_EXPOSURE_SKY`, `LIGHT_EXPOSURE_EXTREME`.

## 2. Studio craft numbers

| Role | Size (× subject) | Ratio | Kelvin | Spread |
|---|---|---|---|---|
| Key | 1.4 × 1.0 softbox, 45° off axis, 30–40° up | 0 EV | 4500–5000 | 60–80° |
| Fill | 2.2 × 2.2, opposite side, low | −2 to −2.5 EV (products 4:1–6:1, beauty 2:1–3:1) | 6500–7500 | ~140° |
| Rim / kicker | 0.25 × 2.0 strip, behind and above | +0.5–1 EV, light-linked to hero | 6500 | 20–35° |
| Top bounce | 2.5 disk overhead | −1 EV | 5600 | ~90° |
| Negative fill | 1.6 × 2.0 card, albedo 0.004, camera-invisible | n/a | n/a | n/a |

A key about as large as its distance gives a soft but shaped terminator. Metals and glass need something to reflect: the studio dome, a sky, or cards. A flat world makes metal read black.

## 3. Physical sky (`ShaderNodeTexSky`, 5.3.1)

| Look | Elevation | Air | Aerosol | Ozone | Sun disc | Exposure | AgX look |
|---|---|---|---|---|---|---|---|
| Midday | 45–60° | 1.0 | 1.0 | 1.0 | on, 0.545° | **−4.3 EV** | Base Contrast |
| Hazy noon | 50° | 1.0 | 4–8 | 1.0 | on | ≈ −4.0 (untested) | Medium Low Contrast |
| Golden hour | 3–8° (5°) | 1.2 | 2–4 (3) | 1.0 | on, 0.8° | **−3.0 EV** | Punchy |
| Blue hour | −4 to −6° (−5.5°) | 1.0–1.2 | 1.5 | 2.0–2.4 (2.2) | off | **+0.6 EV** (graded: saturation 0.72, horizon warmth 0.2) | Medium High Contrast |
| Window interior (Cycles) | 15–25° | 1.0 | 2.0 | 1.0 | on | **−1.5 EV** | Medium High Contrast |

- `sky_type` ∈ `SINGLE_SCATTERING`, `MULTIPLE_SCATTERING` (default), `PREETHAM`, `HOSEK_WILKIE`. `'NISHITA'` raises. `dust_density` is now `aerosol_density`.
- Direction: `sun_rotation` 0 = sun toward +Y, 90° = +X; sun vector `(sin r·cos e, cos r·cos e, sin e)`. Preetham and Hosek-Wilkie ignore elevation and rotation and read `sun_direction`. They are also 5.6× and 32× dimmer, so their exposures differ.
- Keep sky strength 1.0 and use exposure. Lowering strength dims sun and sky together and flattens contrast.
- EEVEE extracts a shadow-casting sun from the world automatically (`world.sun_threshold`, `use_sun_shadow`).
- Matching Sun lamp: `sun.rotation_euler = d.to_track_quat('Z', 'Y').to_euler()` and `SunLight.angle = sky.sun_size`.
- Camera ≠ lighting: `Light Path.Is Camera Ray` → Mix Shader lets the camera see a dark backdrop while reflections see the dome. `softbox_product` builds this split.

## 4. Light API facts (5.3.1)

```python
L = bpy.data.lights.new("Key", "AREA"); L.shape = "RECTANGLE"; L.size, L.size_y = 1.4, 1.0
L.use_temperature = True; L.temperature = 4800      # 800-20000 K; luminance-normalised
L.exposure = -2.0                                   # power x 2^exposure (exactly 2x per +1)
L.normalize = True                                  # default: resizing changes softness only
L.spread = math.radians(60)                         # Cycles only; concentrates power
key_obj.light_linking.receiver_collection = hero_coll   # on the OBJECT, not bpy.types.Light
key_obj.light_linking.blocker_collection = blockers     # shadow linking (Cycles and EEVEE)
```

- `temperature_color` is normalised to unit Rec.709 luminance, so a warm-key/cool-fill split needs no energy compensation. Kelvin cannot make teal or magenta: set `use_temperature=False` and an RGB `color`.
- Kelvin guide: 1900 candle · 2700 tungsten practical · 3200 film tungsten · 4500–5000 product key · 5600 strobe · 6500 D65 · 7500 cool fill · 9000 overcast · 12000 deep blue sky.
- **Spread:** in Cycles, 180° → 40° raises the on-axis peak 15× (31× at 15°), so lower `energy` as you narrow it. **EEVEE ignores spread**: control spill with light linking, spot lights or flags.
- Linking measured: a hero-linked rim cut backdrop spill 0.33 → 0.25 (Cycles) and 0.51 → 0.17 (EEVEE). Light and shadow linking both work in EEVEE 5.3.1.
- New Point and Spot lights default to `shadow_soft_size = 0`, which gives hard CG shadows. Use 0.05–0.15 m.
- Gobos (light node trees) and portals (`light.cycles.is_portal = True`, energy 0, in the window facing inward) are Cycles-only.
- `light.use_nodes` and `world.use_nodes` emit DeprecationWarnings. New lights and worlds already have node trees (`B.ensure_light_nodes`, `B.ensure_world_nodes`).
- Light groups: `view_layer.lightgroups.add(name="key")`, then `obj.lightgroup = "key"`.

## 5. Emissive and practical discipline

- **Effective HDR = emission strength × 2^view_exposure.** Keep 1.5–4.5 for visible practicals. Measured: dusk windows at strength 3.0 with +2 EV (effective 12) clipped 12.6% of the frame; strength 0.6 (effective 2.4) clipped 0%.
- So under `blue_hour` (+0.6 EV), window and lamp emitters need strength ≈ 1.0–3.0 (the old −3° / +2 EV recipe read as a daytime-cyan sky and bleached practicals to white). Under `daylight_arch` (−4.3 EV) they need ≈ 30–90 to read at all.
- Colour emitters with Blackbody (`B.material(obj, "emissive", temp_k=2700, strength=...)`), not eyeballed RGB.
- A lamp = emissive shade at ~3 effective + a real 2700 K Point or Area inside (100 W, `shadow_soft_size` 0.08) doing the lighting.
- Bloom only above linear 1.0: compositor Glare threshold ≥ 0.95 (see `camera-render.md`).

## 6. EEVEE parity and interiors

- EEVEE metals reflect black in studio scenes unless `scene.eevee.use_raytracing = True` (blenduh's EEVEE tiers set it).
- **EEVEE interiors leak world light** (a blue wash; saturation 0.12 vs 0.59 in Cycles) unless a `VOLUME` irradiance probe encloses the whole room, walls included. Ray tracing alone does not fix it.

```python
bpy.ops.object.lightprobe_add(type="VOLUME", location=room_center)
pv = bpy.context.active_object
pv.scale = tuple(h + 0.4 for h in room_half_extents)                  # past the walls
pv.data.resolution_x, pv.data.resolution_y, pv.data.resolution_z = (
    max(4, int(2 * (h + 0.4) / 0.3)) for h in room_half_extents)      # ~0.3 m spacing
bpy.ops.object.lightprobe_cache_bake(subset="ALL")                    # {'FINISHED'} headless
```

An undersized probe still leaked; one slightly larger than the room matched Cycles (saturation 0.66). For interior volumetrics in EEVEE, also keep world strength ≈ 0.

## 7. Exposure calibration loop

1. Rig with ratios (`light_rig`), then `B.render(out, quality="draft")`. It runs `analyze_render_image`.
2. `IMG_SUBJECT_DARK` / `IMG_SUBJECT_BRIGHT`: move `exposure_offset` (±0.5–1.5 EV). `IMG_LOW_KEY` (WARN) on a dark hero whose highlights read is fine for black glass, dark jade or a moody scene — leave it. `IMG_HIGHLIGHTS_CLIPPED`: lower emissives or exposure. `IMG_LOW_CONTRAST`: dim the world or dome, raise `key_fill_stops`.
3. Only then adjust individual lights.

| Archetype | Display p50 target | Clipped max | Note |
|---|---|---|---|
| Studio product | 0.45–0.75 | 2% (speculars) | hero ≥ 1.1× backdrop luminance |
| Daylight architecture | 0.40–0.70 | 1% | visible cast shadows: p95 − p05 ≥ 0.45 |
| Golden hour | 0.25–0.50 | 1% | mean R > mean B |
| Blue hour | 0.30–0.60 | 1% | mean B > mean R; practicals p99 < 0.97 |
| Interior | 0.25–0.55 | 2% (windows) | sun patch present |
| Moody | 0.08–0.25 | 2% | crushed up to 12% is fine |
