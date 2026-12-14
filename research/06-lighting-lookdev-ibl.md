# Research Report 06: Lighting, Look-Dev & IBL in Blender 5.3.1

> **Research Track:** 06/14 — Studio, architectural and cinematic lighting; physical sky; world/IBL tricks; light and shadow linking; gobos; practicals; exposure calibration.
> **Verified Runtime:** Blender `5.3.1` (`hash 6dba84d904e6`, built `2026-12-08`), macOS Apple Silicon, Cycles on Metal GPU and EEVEE. Every API claim marked ✓ was checked by running `blender --background --factory-startup` and reading the RNA, or by rendering a test scene and measuring the pixels.
> **Downstream Consumers:** `skills/blender-production/tools/materials.py` (`create_lookdev_studio`), `skills/blender-production/tools/_compat.py`, `skills/blender-production/references/06-lighting-lookdev-ibl.md`, and the audit gates in `motion_audit.analyze_render_image`.
> **Confidence markers:** ✓ VERIFIED (probed or rendered in 5.3.1) · ? INFERRED (studio practice or memory, not tested here) · ✗ UNCERTAIN.

---

## Executive Summary of Critical Findings

1. **There is no `'NISHITA'` sky in Blender 5.3.1.** ✓ `ShaderNodeTexSky.sky_type` only accepts `'SINGLE_SCATTERING'`, `'MULTIPLE_SCATTERING'` (the default), `'PREETHAM'` and `'HOSEK_WILKIE'`. Assigning `'NISHITA'` raises `enum "NISHITA" not found`. The density parameter is now **`aerosol_density`**, where 4.x had `dust_density`. The SPEC mode names `NISHITA_DAY`, `NISHITA_GOLDEN` and `NISHITA_DUSK` should become `SKY_DAY`, `SKY_GOLDEN` and `SKY_DUSK`, with the old names kept as aliases. On 4.x, `_compat.py` must map them to `'NISHITA'`. The TexelAtlas playbook still says "Nishita Sky Texture", which is out of date for 5.x.
2. **Sky sun direction convention** ✓ (measured by rendering): for the scattering skies, `sun_rotation = 0` puts the sun toward **+Y** and `90°` toward **+X**, so the sun vector is `(sin(rot)·cos(el), cos(rot)·cos(el), sin(el))`. **`PREETHAM` and `HOSEK_WILKIE` ignore `sun_elevation`/`sun_rotation`** and read `sun_direction` (a 3-vector) instead.
3. **The scattering skies are physically bright.** ✓ With strength 1.0, a clear midday sky needs view **exposure ≈ −4.3 EV**, golden hour **≈ −3.0 EV**, and blue hour (sun at −3°) **≈ +2.0 EV**. That is about 6.3 stops between noon and blue hour. Preetham is about 5.6× dimmer than `MULTIPLE_SCATTERING` and Hosek–Wilkie about 32× dimmer, so their exposures are not interchangeable.
4. **Light data in 5.3.1** ✓ carries `use_temperature` + `temperature` (800–20000 K, default 6500), read-only `temperature_color`, `exposure` (power × 2^exposure, verified exactly 2.0× at +1), `normalize` (default `True`), and per-ray-type factors (`diffuse_factor`, `specular_factor`, `transmission_factor`, `volume_factor`). **`temperature_color` is normalised to unit Rec.709 luminance**, so changing Kelvin does not change brightness (6500 K vs. plain white measured 1.02×). `color` multiplies the temperature colour.
5. **`light_linking` lives on the Object, not on the Light.** ✓ It is `obj.light_linking.receiver_collection` / `.blocker_collection` (`ObjectLightLinking`), and the per-member state is `collection.collection_objects[i].light_linking.link_state` (`'INCLUDE'`/`'EXCLUDE'`). **Light linking and shadow linking both work in Cycles *and* EEVEE in 5.3.1** ✓. A rim light linked to the hero cut backdrop spill from 0.33 to 0.25 luminance in Cycles and from 0.51 to 0.17 in EEVEE. Removing the sphere as a shadow blocker raised the shadowed floor from 0.165 to 0.541 in Cycles and from 0.159 to 0.529 in EEVEE.
6. **Area-light `spread` keeps total power the same and concentrates it** ✓. In Cycles, going from 180° to 40° raised the on-axis peak about **15×** (7.85 → 121) and to 15° about **31×**. **EEVEE ignores `spread` entirely** ✓ (identical images at 180°, 40° and 15°). A rig tuned in Cycles with a narrow spread will spill much more in EEVEE.
7. **`normalize=True`** ✓ keeps total power constant as the light is resized; a 0.5 m and a 2 m light give almost the same irradiance (0.99 vs 0.91). **`normalize=False`** makes `energy` per unit area: 0.25 at 0.5 m vs 3.66 at 2 m, which tracks the 16× area change. Leave it `True` for lookdev.
8. **Light node trees (gobos) are Cycles-only** ✓. A Spot gobo using `TexCoord.Normal` with XY ÷ Z projected crisp blinds in Cycles. EEVEE rendered a plain spot. In 5.x every new Light and World **already has a node tree**: Emission + Light Output, or Background + World Output. Setting `use_nodes` on either emits a `DeprecationWarning` (removal is planned for 6.0).
9. **EEVEE interiors leak world light unless an irradiance volume (`VOLUME` light probe) encloses the whole room, walls included.** ✓ Raytracing alone did not fix the blue wash (mean saturation 0.12 vs. 0.59 in Cycles). An undersized probe (scale 3.0×2.5×1.5, 12×10×6) still leaked. A probe slightly *larger* than the room (3.4×2.9×1.8, 20×16×10, about 0.3 m spacing), baked with `bpy.ops.object.lightprobe_cache_bake(subset='ALL')`, came close to Cycles (mean saturation 0.66).
10. **Practical emissive discipline:** the TexelAtlas rule "HDR 1.5–4.5" applies to the **effective** strength, `strength × 2^view_exposure`. ✓ Dusk windows at strength 3.0 with exposure +2 (effective 12) clipped **12.6%** of the frame. At strength 0.6 (effective 2.4) they clipped **0%** with p99 = 0.90.

---

## 1. Verified Blender 5.3.1 Light API

### 1.1 `bpy.types.Light` (shared by all types) ✓

| Property | Type / range | Default | Notes |
|---|---|---|---|
| `type` | `'POINT'`, `'SUN'`, `'SPOT'`, `'AREA'` | `POINT` | |
| `color` | RGB ≥ 0 | (1,1,1) | Multiplies `temperature_color` when `use_temperature=True` |
| `use_temperature` | bool | `False` | Physical blackbody colour on the light |
| `temperature` | 800 – 20000 K, subtype `COLOR_TEMPERATURE` | 6500 | |
| `temperature_color` | RGB, **read-only** | — | Unit Rec.709 luminance (see §2.4) |
| `exposure` | −32 … 32 (soft −10 … 10) | 0.0 | Power × 2^exposure (measured exactly 2.0× at +1) |
| `normalize` | bool | `True` | "Normalize intensity by light area, for consistent total light output regardless of size and shape" |
| `diffuse_factor` / `specular_factor` / `transmission_factor` / `volume_factor` | ≥ 0 | 1.0 | Per-ray contribution; `specular_factor=0` gives a "diffuse-only fill" |
| `use_shadow` | bool | `True` | |
| `use_custom_distance`, `cutoff_distance` | bool, metres | False, 40 | EEVEE light culling distance |
| `node_tree`, `use_nodes` | ShaderNodeTree, bool | tree present, `True` | `use_nodes` is **deprecated** (warning: removal in 6.0) |
| `cycles` | `CyclesLightSettings` | — | `max_bounces` (1024), `use_multiple_importance_sampling` (True), `is_portal` (False), `is_caustics_light` (False) |

`energy` is defined per subtype (`PointLight.energy`, `AreaLight.energy` and so on). It is watts for Point, Spot and Area and W/m² irradiance for Sun (soft max 10).

### 1.2 Per-type properties ✓

| Type | Properties (besides `energy` and the EEVEE shadow tuning `shadow_buffer_clip_start`, `shadow_filter_radius`, `shadow_maximum_resolution`, `use_shadow_jitter`, `shadow_jitter_overblur`) |
|---|---|
| `PointLight` | `shadow_soft_size` (radius, default **0.0** in 5.3.1 — set it!), `use_soft_falloff` (True), `use_absolute_resolution` |
| `SpotLight` | `shadow_soft_size`, `spot_size` (1°–180°, default 45°), `spot_blend` (0.15), `use_square`, `show_cone`, `use_soft_falloff` |
| `AreaLight` | `shape` (`'SQUARE'`, `'RECTANGLE'`, `'DISK'`, `'ELLIPSE'`), `size` (0.25), `size_y` (0.25), **`spread`** (0–π, default π = 180°, "as in the case of a gridded softbox") |
| `SunLight` | **`angle`** (angular diameter, default 0.00918 rad ≈ 0.526°), `shadow_cascade_max_distance` (200), `shadow_cascade_count` (4), `shadow_cascade_exponent` (0.8), `shadow_cascade_fade` (0.1) |

> ⚠️ ✓ Every light created with `bpy.data.lights.new` in 5.3.1 starts with `shadow_soft_size = 0.0` (razor-sharp, CG-looking shadows from Point and Spot) and `energy = 10.0`, **including Sun** (10 W/m², which is very bright). Always set `shadow_soft_size` to 0.05–0.25 m for practicals, and set Sun energy explicitly (about 2–5 W/m² for a stand-alone key sun with no physical sky; ? INFERRED).

### 1.3 Light and shadow linking ✓

```python
obj.light_linking.receiver_collection   # Collection | None  -> what this light (or emissive object) illuminates
obj.light_linking.blocker_collection    # Collection | None  -> what casts shadows from this light
col.collection_objects[i].light_linking.link_state   # 'INCLUDE' | 'EXCLUDE'
col.collection_children[i].light_linking.link_state  # same, for nested collections
```
Operators exist for the UI: `object.light_linking_receiver_collection_new`, `light_linking_receivers_link`, `light_linking_blocker_collection_new`, `light_linking_blockers_link`, `light_linking_unlink_from_collection`, and `*_select`. In headless code, prefer setting the collections directly. **Light linking is not a `Light` property**: `bpy.types.Light` has no `light_linking`. Emissive *mesh* objects can be linked the same way (? INFERRED from the Object-level API).

Measured results:
- **Light linking (rim ×4, other lights off, backdrop corner luminance):** Cycles unlinked 0.330 → linked 0.249; EEVEE unlinked 0.510 → linked 0.170. In the unlinked Cycles render the sweep washed to near white. ✓
- **Shadow linking (sun, sphere excluded as blocker, shadow region):** Cycles 0.165 → 0.541; EEVEE 0.159 → 0.529. ✓ (In 4.x, shadow linking was Cycles-only, ? INFERRED.)

### 1.4 Light groups ✓ (API only)

`view_layer.lightgroups.add(name='key')`, then `obj.lightgroup = 'key'` (and `world.lightgroup`). Both ran without error. Light-group AOV passes for relighting in the compositor were not rendered here (? INFERRED to work as in 3.2+).

---

## 2. Empirical Behaviour (renders measured with numpy)

### 2.1 `normalize` ✓
Area light at 2 m height, 100 W, Cycles, mean irradiance on a plane (linear EXR):

| normalize | size 0.5 m | size 2.0 m |
|---|---|---|
| `True` | 0.988 | 0.915 |
| `False` | 0.247 | 3.658 |

→ Use `normalize=True` (the default) so resizing a softbox changes only softness, not exposure.

### 2.2 `exposure` ✓
`light.exposure = 1.0` gives exactly 2.000× the irradiance. Use it for whole-stop ratio work (fill = key − 2 EV) instead of multiplying watts.

### 2.3 `spread` ✓ (Cycles) / ✗ ignored (EEVEE)

| Engine | spread 180° | 40° | 15° |
|---|---|---|---|
| Cycles, peak on-axis | 7.85 | 121.2 | 241.0 |
| Cycles, area lit above 10% of peak | 16.6% | 1.2% | 0.6% |
| EEVEE, peak | 7.84 | 7.84 | 7.84 |

Rules: (a) narrowing `spread` **concentrates** power, so drop `energy` as you narrow it, or the hero hot-spots; (b) in EEVEE, control spill with light linking, `spot` lights or flags instead; (c) gridded-softbox values: rim strips 20–35°, key softboxes 50–80°, big fills and top bounces 90–140°.

### 2.4 Kelvin ✓
`temperature_color` (read-only) is Rec.709-luminance-normalised. For example 1900 K = (2.639, 0.614, 0.000): 0.2126·2.639 + 0.7152·0.614 ≈ 1.00.

| K | `temperature_color` (linear) | Typical use |
|---|---|---|
| 1900 | (2.639, 0.614, 0.000) | candle, flame |
| 2200 | — | sodium / sci-fi orange kicker (used in the moody rig) |
| 2700 | (1.935, 0.804, 0.192) | tungsten household practical |
| 3200 | (1.679, 0.866, 0.326) | film tungsten / warm key |
| 4000 | (1.414, 0.924, 0.534) | warm-neutral key |
| 4500 | (1.301, 0.946, 0.653) | product key (SPEC default) |
| 5000 | (1.213, 0.961, 0.762) | D50 |
| 5600 | (1.132, 0.973, 0.881) | daylight-balanced studio strobe |
| 6500 | (1.043, 0.984, 1.035) | D65 neutral |
| 7500 | (0.974, 0.990, 1.176) | cool fill (SPEC default) / shade |
| 9000 | (0.904, 0.994, 1.343) | overcast / north sky |
| 12000 | (0.826, 0.995, 1.566) | deep blue-hour skylight |

Because brightness stays the same across temperatures, a warm-key/cool-fill split needs **no** energy compensation. Kelvin cannot produce teal, magenta or green. For those, set `use_temperature=False` and an RGB `color`. For emissive surfaces use `ShaderNodeBlackbody` (input `Temperature`, default 6500) → Emission `Color` ✓ (whether its normalisation matches `temperature_color` was not checked; ? INFERRED).

### 2.5 Physical sky ✓

`ShaderNodeTexSky` (5.3.1) properties:

| Property | Range | Default | Applies to |
|---|---|---|---|
| `sky_type` | `SINGLE_SCATTERING`, `MULTIPLE_SCATTERING`, `PREETHAM`, `HOSEK_WILKIE` | `MULTIPLE_SCATTERING` | — |
| `sun_elevation` | angle (unbounded; negative works for twilight ✓) | 15° (0.2618) | scattering |
| `sun_rotation` | angle | 0 | scattering |
| `altitude` | 0 – 100 000 m | **100 m** | scattering |
| `air_density` | 0 – 1000 | 1.0 | scattering (Rayleigh) |
| `aerosol_density` | 0 – 1000 | 1.0 | scattering (Mie / haze; **was `dust_density` in 4.x**) |
| `ozone_density` | 0 – 1000 | 1.0 | scattering (deepens blue-hour blues) |
| `sun_disc` | bool | True | scattering |
| `sun_size` | 0 – 90° | 0.545° (0.00951 rad) | scattering |
| `sun_intensity` | 0 – 1000 | 1.0 | scattering |
| `sun_direction` | 3-vector | (0,0,1) | **Preetham / Hosek–Wilkie only** |
| `turbidity` | 1 – 10 | 2.2 | Preetham / Hosek–Wilkie |
| `ground_albedo` | 0 – 1 | 0.3 | Hosek–Wilkie |

Input `Vector`, output `Color` only.

Direction test (diffuse sphere seen from above, centroid of the lit side):

| sky_type | rot 0° | rot 90° | Sphere mean @ −6 EV, Standard |
|---|---|---|---|
| MULTIPLE_SCATTERING | +Y | +X | 0.424 |
| SINGLE_SCATTERING | +Y | +X | 0.390 |
| PREETHAM (`sun_direction`) | follows vector | follows vector | 0.075 |
| HOSEK_WILKIE (`sun_direction`) | follows vector | follows vector | 0.013 |

**Aligning a Sun lamp to the sky** (for example to give EEVEE a crisper or tunable shadow): `d = (sin r·cos e, cos r·cos e, sin e)` and `sun_obj.rotation_euler = d.to_track_quat('Z','Y').to_euler()`. The lamp shines down its local −Z, so local +Z must point at the sun. Set `SunLight.angle = sky.sun_size` so the penumbrae match.

EEVEE extracts a shadow-casting sun from the world automatically: `world.sun_threshold` (default 10), `world.sun_angle`, `world.use_sun_shadow` (True), and so on ✓. The daylight and golden EEVEE renders showed correct cast shadows from the sky alone.

### 2.6 World data ✓
`World` has `use_nodes` (deprecated), `node_tree`, `color`, `light_settings` (`WorldLighting`: `ao_factor`, `distance`), `mist_settings`, `lightgroup`, `probe_resolution` (`'128'`…`'4096'`, default 1024), the sun-extraction properties above, `use_eevee_finite_volume`, `cycles` (`sampling_method` `NONE`/`AUTOMATIC`/`MANUAL`, `sample_map_resolution` 1024, `max_bounces`, `volume_sampling`, `use_shadows`, `is_caustics_light`) and `cycles_visibility`.
`ShaderNodeLightPath` outputs ✓: `Is Camera Ray`, `Is Shadow Ray`, `Is Diffuse Ray`, `Is Glossy Ray`, `Is Singular Ray`, `Is Reflection Ray`, `Is Transmission Ray`, `Is Volume Scatter Ray`, `Ray Length`, `Ray Depth`, `Diffuse Depth`, `Glossy Depth`, `Transparent Depth`, `Transmission Depth`, `Portal Depth`.

### 2.7 Colour management (strings) ✓
- `view_transform`: `'Standard'`, `'ACES 1.3'`, `'ACES 2.0'`, `'Khronos PBR Neutral'`, `'AgX'`, `'Filmic'`, `'Filmic Log'`, `'False Color'`, `'Raw'`.
- AgX `look` strings are **prefixed**: `'None'`, `'AgX - Punchy'`, `'AgX - Greyscale'`, `'AgX - Very High Contrast'`, `'AgX - High Contrast'`, `'AgX - Medium High Contrast'`, `'AgX - Base Contrast'`, `'AgX - Medium Low Contrast'`, `'AgX - Low Contrast'`, `'AgX - Very Low Contrast'`.
- `display_device`: `'sRGB'`, `'Display P3'`, `'Rec.1886'`, `'Rec.2020'`, `'Rec.2100-PQ'`, `'Rec.2100-HLG'`.
- `view_settings` also has `exposure` (−32…32), `gamma`, `use_white_balance`, `white_balance_temperature` (default 6500, range 1800–100000), `white_balance_tint`, `use_curve_mapping`. **White balance in the view transform** is the right tool for "camera WB = 3200 K" interiors: keep lights physical and correct globally.

### 2.8 Render engine bits ✓
- `scene.render.engine` ∈ `'BLENDER_EEVEE'`, `'BLENDER_WORKBENCH'`, `'CYCLES'`.
- Cycles light sampling: `use_light_tree=True`, `light_sampling_threshold=0.01`, `sample_clamp_indirect=10`, `caustics_reflective/refractive=True`, path guiding (`use_guiding=False`), bounces 12 / diffuse 4 / glossy 4 / transmission 12 / volume 0, denoiser `OPENIMAGEDENOISE`.
- EEVEE: `use_raytracing` (default **False**), `ray_tracing_method` (`PROBE`/`SCREEN`), `ray_tracing_options.trace_max_roughness`, `use_fast_gi`, `fast_gi_method` (`AMBIENT_OCCLUSION_ONLY`/`GLOBAL_ILLUMINATION`), `use_shadows`, `shadow_ray_count`, `shadow_step_count`, `shadow_resolution_scale`, `light_threshold` (0.01), `clamp_surface_indirect` (10), `use_volumetric_shadows`, `volumetric_*`.
- Light probes: `bpy.ops.object.lightprobe_add(type='VOLUME'|'SPHERE'|'PLANE')`, `bpy.ops.object.lightprobe_cache_bake(subset='ALL')` (returned `{'FINISHED'}` headless ✓), `LightProbe.resolution_x/y/z`, `bake_samples`, `capture_world`, `capture_indirect`, `capture_emission`, `clamp_direct/indirect`, `surfel_density`.
- New 5.x shader nodes exist: `ShaderNodeLightInfo` (out `Color`, `Power`, `Position`), `ShaderNodeLightEvaluation`, `ShaderNodeLightAccumulation` (NPR light-loop nodes). `ShaderNodeAttribute.attribute_type` now includes `'LIGHT'`. These were not exercised here (✗ UNCERTAIN usage; out of scope).

---

## 3. Craft Principles (studio practice → Blendy defaults)

### 3.1 Studio product softbox rig (? INFERRED craft, ✓ numbers calibrated by render)
1. **Key:** a large rectangular softbox (1.4 × 1.0 × subject size) at about 45° off the camera axis and 30–40° up, 4500–5000 K, `spread` 60–80°. Size relative to distance sets shadow softness: a key about as large as its distance from the subject gives a soft but shaped terminator.
2. **Fill:** a very large source (2.2 × subject) on the opposite side, low, cooler at 6500–7500 K, about **2–2.5 stops under the key** (key:fill 4:1 to 6:1 for products; 2:1 to 3:1 for soft beauty). Wide spread (≈140°).
3. **Rim / kicker strips:** a thin strip (0.25 × 2.0) behind and above, about 6500 K, spread 25–35°, **light-linked to the hero** so it draws edge highlights on silhouettes and metal without washing out the backdrop.
4. **Overhead "gradient bounce":** a big disk overhead, 5600 K, spread about 90°, at roughly 0.4× key. It gives glossy tops a long falloff gradient, which is what makes product glass and lacquer read.
5. **Negative fill (black flag):** a near-black (albedo 0.004) card on the fill side, `visible_camera=False` with glossy visibility kept on, so it deepens the shadow side and puts a dark edge reflection on chrome. This is the cheapest "anti-flat" trick.
6. **Never a flat grey world.** Use a dim vertical studio dome for IBL (bright zenith, mid horizon, dark floor, strength 0.2) so glossy surfaces reflect a gradient, and a separate camera-visible backdrop (§3.3).
7. **Seamless cyclorama sweep** (floor → cove radius ≈ 1.5 × subject → wall), albedo 0.40–0.45 and roughness 0.55. Never white 0.9+: it clips and kills the subject's separation.

### 3.2 Physical sky recipes ✓ (5.3.1, strength 1.0, view exposure as listed)

| Look | sky_type | elevation | air | aerosol | ozone | sun_size | sun_disc | Exposure | Look |
|---|---|---|---|---|---|---|---|---|---|
| **Midday / architecture** | MULTIPLE_SCATTERING | 45–60° | 1.0 | 1.0 | 1.0 | 0.545° | on | **−4.3** | AgX - Base Contrast |
| **Hazy / overcast-ish noon** | MULTIPLE_SCATTERING | 50° | 1.0 | 4–8 | 1.0 | 0.545° | on | ≈ −4.0 (? untested) | AgX - Medium Low Contrast |
| **Golden hour** | MULTIPLE_SCATTERING | 3–8° (5°) | 1.2 | 2–4 (3) | 1.0 | 0.8° | on | **−3.0** | AgX - Punchy |
| **Blue hour / dusk** | MULTIPLE_SCATTERING | −2 to −5° (−3°) | 1.0 | 1.5 | 1.4–2.0 (1.6) | — | off | **+2.0** | AgX - Medium High Contrast |
| **Cosy window interior (low sun)** | MULTIPLE_SCATTERING | 15–25° (22°) | 1.0 | 2.0 | 1.0 | 0.545° | on | **−1.5** (Cycles) | AgX - Medium High Contrast |

- **Rotation:** choose a sun azimuth that **side-lights or back-lights** relative to the camera. A sun behind the camera (rotation pointing at the camera's own direction) gave a flat, shadowless architecture render in the first test pass ✓. For a camera looking along +Y, rotation 100–140° (sun camera-right) or 220–260° (camera-left) gives raking shadows.
- Altitude above 100 m thins the atmosphere (bluer, crisper). Keep 0–500 m for ground-level architecture (? INFERRED).
- If a background sky that is too bright in reflections fights the exposure, use `world_sky(camera_strength=…)` (§5) to decouple what the camera sees from what lights the scene.

### 3.3 World tricks ✓
- **Camera backdrop ≠ lighting IBL:** `Light Path.Is Camera Ray` → `Mix Shader.Fac`. Slot 1 (Fac=0) is the lighting dome; slot 2 (Fac=1) is the camera background. Verified in Cycles. EEVEE honours `Is Camera Ray` for the visible background, but metal in the EEVEE studio render reflected black until `use_raytracing=True` (§4.3).
- **Procedural studio dome:** `TexCoord.Generated` → `Separate XYZ.Z` → `Map Range (−1..1 → 0..1)` → `ColorRamp` (0.40 floor 0.04, 0.52 horizon 0.35, 0.95 zenith 0.9) → `Background` (strength 0.2–0.35).
- **HDRI usage** (? INFERRED): `ShaderNodeTexEnvironment` (`projection` `EQUIRECTANGULAR`/`MIRROR_BALL`, `interpolation` `Linear`/`Closest`/`Cubic`/`Smart` ✓). Rotate with a `Mapping` node on `TexCoord.Generated`. Use the same Is Camera Ray split to blur or darken the visible plate. Leave `world.cycles.sampling_method='AUTOMATIC'` so the bright sun in an HDRI gets importance sampled.

### 3.4 Practical and emissive discipline ✓
- **Effective HDR = Emission Strength × 2^(view exposure).** Keep it **1.5–4.5** for visible practicals (TexelAtlas), and let *real lights* do the illuminating: a lamp-shade emissive at 3.0 plus a 2700 K Point light at 100 W with `shadow_soft_size` 0.08 inside it.
- Measured: dusk windows at 3.0 with +2 EV clipped 12.6% of the frame; at 0.6 with +2 EV (effective 2.4) they clipped 0% ✓.
- Colour emissives with `ShaderNodeBlackbody` (2700–3000 K practicals, 1900 K candles) instead of eyeballed RGB.
- Bloom threshold ≥ 0.92 (TexelAtlas; the same page also says ≥ 0.9). See report 11 for the Glare node.

### 3.5 Exposure calibration workflow (recommended)
1. Build the rig with **ratios**, not absolute watts: key = 0 EV, fill = −2…−2.5 EV, rim = +0.5…+1 EV (it covers a small grazing area), top = −1 EV, IBL fill so the shadow side holds detail. Use `light.exposure` for these offsets.
2. Render a quick low-sample frame and measure with `analyze_render_image`. Adjust **`scene.view_settings.exposure`** (the "camera") until the median luminance falls in the archetype target band (§6).
3. Only then fix individual lights. Never brighten the whole image by raising the world strength (it flattens contrast) or by cranking emissives.
4. For sky-lit scenes, leave sky strength at 1.0 (physically consistent sun and sky) and use exposure. Lowering only `strength` scales sun and sky together anyway (2^−4.3 ≈ 0.05).

### 3.6 Gobos and textured lights ✓ (Cycles only)
- In the light's node tree (already present in 5.x): `TexCoord.Normal` (the ray direction in light space) → `Separate XYZ` → X/Z and Y/Z → `Combine XYZ` → a pattern (Wave BANDS for blinds, Noise + tight ColorRamp for leaves/dapple, an Image Texture for a real gobo) → `ColorRamp` → `Emission.Strength`.
- **EEVEE ignores light node trees** ✓. For EEVEE, use a physical cutter instead: a plane with holes or an alpha-masked card between the light and the subject, which works in both engines (? INFERRED).
- For "window light patterns" in interiors, the actual window geometry and mullions are the best gobo.

### 3.7 Light portals ✓
An Area light with `light.cycles.is_portal = True`, placed in the window opening and facing *into* the room, guides Cycles' sky sampling. The interior test used a 2.0 × 1.6 portal with zero energy (portals emit nothing themselves). EEVEE ignores portals and needs the irradiance volume (§4.3).

---

## 4. Archetype Recipes (tested)

All five were rendered headless at 480×270, Cycles Metal GPU, 64 spp with OIDN, 2–11 s per frame. Stats are display-referred (post-AgX) Rec.709 luminance. The contact sheets for review are listed in §8.

### 4.1 Measured results (Cycles)

| Archetype | Mean | p5 | p50 | p95 | p99 | Clipped % | Crushed % | RMS contrast | Mean sat |
|---|---|---|---|---|---|---|---|---|---|
| Studio Product | 0.642 | 0.270 | 0.692 | 0.856 | 0.887 | 1.50 | 0.00 | 0.189 | 0.107 |
| Daylight Architecture | 0.556 | 0.221 | 0.627 | 0.709 | 0.722 | 0.00 | 0.00 | 0.148 | 0.168 |
| Golden Hour Exterior | 0.322 | 0.056 | 0.385 | 0.553 | 0.608 | 0.00 | 0.17 | 0.164 | 0.316 |
| Blue Hour / Dusk Exterior | 0.490 | 0.246 | 0.537 | 0.901 | 0.901 | 0.00 | 0.00 | 0.206 | 0.361 |
| Cozy Window Interior | 0.426 | 0.158 | 0.371 | 0.894 | 0.987 | 0.62 | 0.00 | 0.214 | 0.590 |
| Dramatic Moody / Sci-Fi Rim | 0.206 | 0.007 | 0.131 | 0.677 | 0.873 | 1.03 | 7.48 | 0.217 | 0.662 |

Calibration history: the first-pass studio rig (key 320 W, fill 110, rim 260, top 200, dome 0.3) clipped **8.2%** with mean 0.83. Scaling it down to the values below reached 1.5%. The first interior pass aimed the sun away from the window (mean 0.14, no sun patches). Turning it to rotation 25° (toward the +Y window wall) fixed it.

### 4.2 Recipe parameters (calibrated for a subject about 1 m across; watts scale with `radius²`)

**A. Studio Product** — `rig_studio_product`
| Light | Position (× radius, from centre) | Size | Energy | K | Spread | Notes |
|---|---|---|---|---|---|---|
| Key | (−2.2, −2.0, +1.6) | 1.4 × 1.0 RECT | 90 W | 4800 | 70° | camera-left 3/4 |
| Fill | (+2.8, −1.6, +0.3) | 2.2 × 2.2 | 25 W | 7000 | 140° | ≈ −1.85 EV vs key |
| Rim | (+1.6, +2.2, +1.4) | 0.25 × 2.0 strip | 160 W | 6500 | 35° | **light-linked to hero** |
| Top | (0, +0.2, +2.6) | 2.5 DISK | 40 W | 5600 | 90° | gradient on tops |
| NegFill | (−2.4, +0.6, +0.2) | 1.6 × 2.0 card | — | — | — | albedo 0.004, camera-invisible |
| World | split dome 0.2 / backdrop (0.18 grey) | | | | | AgX - Medium High Contrast, 0 EV |

**B. Daylight Architecture** — `MULTIPLE_SCATTERING`, elevation 48°, rotation 120° (camera-right raking), air/aerosol/ozone 1.0, sun disc on, **exposure −4.3**, AgX - Base Contrast. Optional: Khronos PBR Neutral for colour-critical arch-viz.

**C. Golden Hour Exterior** — elevation 5°, rotation 250° (camera-left, slightly behind), air 1.2, **aerosol 3.0**, ozone 1.0, sun_size 0.8°, **exposure −3.0**, AgX - Punchy.

**C′. Blue Hour / Dusk** — elevation **−3°**, sun disc off, aerosol 1.5, **ozone 1.6**, **exposure +2.0**, AgX - Medium High Contrast. Practicals: window glass emission from Blackbody 2900 K, strength **0.6** (effective 2.4).

**D. Cozy Window Interior** — sky elevation 22°, rotation 25° (sun pours through the window), aerosol 2.0; Cycles **portal** Area light in the opening (`is_portal=True`, energy 0); practical Point 100 W at 2700 K, `shadow_soft_size` 0.08, inside an emissive shade (Blackbody 2700 K, strength 3.0); **exposure −1.5**, AgX - Medium High Contrast. Warm plaster (0.62, 0.60, 0.56) plus oak floor bounce gives the amber fill. Optional: `view_settings.use_white_balance=True` at about 4500 K to cool it slightly.

**E. Dramatic Moody / Sci-Fi Rim** — near-black world (0.006, 0.008, 0.012); **teal rim** RGB (0.10, 0.75, 1.0) 500 W, 0.2 × 2.2 strip at (−1.8, +1.8, +1.0), spread 25°; **orange rim** 2200 K 450 W at (+1.8, +1.8, +0.8), spread 25°; low key 15 W at 4200 K from the front-low, spread 50°; dark sweep albedo 0.05; AgX - Punchy, 0 EV. Optional world volume `ShaderNodeVolumePrincipled` with density 0.01–0.03 for beams (✗ untested here; slow, so raise volume bounces and samples). The floor streaks from the rims are intended (they read as reflections on wet concrete). For a cleaner look, light-link the rims to the hero.

### 4.3 EEVEE parity ✓

| Archetype | EEVEE mean | Cycles mean | Verdict |
|---|---|---|---|
| Studio | 0.466 | 0.642 | Darker backdrop (less GI); **metal reflects black** without `use_raytracing=True`. With raytracing + fast GI the steel reads correctly ✓. Spread is ignored, so rim/key spill is wider. |
| Daylight | 0.529 | 0.556 | ✓ parity, crisp sky-sun shadows |
| Golden | 0.318 | 0.322 | ✓ parity |
| Dusk | 0.462 | 0.490 | ✓ close |
| Interior | 0.671 (no probe) → **0.266 (enclosing probe + RT)** | 0.426 | **Fails without an irradiance volume** (blue world leak). An enclosing probe brings the mood back (slightly darker; small leaks in corners). |
| Moody | 0.340 | 0.206 | Rims wash the backdrop (spread ignored). Use spot lights or light linking for EEVEE. |

EEVEE checklist for lookdev quality: `scene.eevee.use_raytracing=True`, `ray_tracing_method='SCREEN'`, `use_fast_gi=True`, `use_shadows=True`, `shadow_ray_count` 2–4 for soft area shadows (? tuning not tested), plus a `VOLUME` light probe enclosing every interior, baked with `lightprobe_cache_bake(subset='ALL')`.

---

## 5. Reference Implementation (tested module, ready to port into `materials.py`)

This is the exact code that produced §4. It is 5.x-first; 4.x branches are marked and untested on 4.x (? INFERRED).

```python
"""Blendy lighting recipes — tested headless in Blender 5.3.1 (Cycles/Metal + EEVEE)."""
import math
import bpy
from mathutils import Vector

IS_5X = bpy.app.version >= (5, 0, 0)

SKY_TYPE_PHYSICAL = 'MULTIPLE_SCATTERING' if IS_5X else 'NISHITA'      # 4.x had NISHITA
SKY_AEROSOL_ATTR = 'aerosol_density' if IS_5X else 'dust_density'      # renamed in 5.x


def sun_vector(elevation_deg, rotation_deg):
    """Scattering-sky convention (verified): rot 0 -> +Y, rot 90 -> +X."""
    el, rot = math.radians(elevation_deg), math.radians(rotation_deg)
    return Vector((math.sin(rot) * math.cos(el), math.cos(rot) * math.cos(el), math.sin(el)))


def aim(obj, target):
    """Point a light/camera's local -Z at target."""
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat('-Z', 'Y').to_euler()


def ensure_collection(name, scene=None):
    scene = scene or bpy.context.scene
    col = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    if col.name not in scene.collection.children:
        scene.collection.children.link(col)
    return col


def add_light(kind, name, location, target=None, energy=100.0, kelvin=None, color=None,
              collection=None, **props):
    ld = bpy.data.lights.new(name, kind)
    ld.energy = energy
    if kelvin is not None and hasattr(ld, 'use_temperature'):
        ld.use_temperature = True
        ld.temperature = kelvin
        ld.color = color or (1.0, 1.0, 1.0)          # multiplies temperature_color
    elif kelvin is not None:                          # 4.x fallback: approximate blackbody RGB table
        ld.color = kelvin_to_rgb_fallback(kelvin)
    elif color is not None:
        ld.color = color
    for k, v in props.items():
        setattr(ld, k, v)
    ob = bpy.data.objects.new(name, ld)
    (collection or bpy.context.scene.collection).objects.link(ob)
    ob.location = location
    if target is not None:
        aim(ob, target)
    return ob


# Luminance-normalised values measured from 5.3.1 Light.temperature_color (divide by max for 4.x .color)
_K_TABLE = {1900: (2.639, 0.614, 0.0), 2700: (1.935, 0.804, 0.192), 3200: (1.679, 0.866, 0.326),
            4000: (1.414, 0.924, 0.534), 4500: (1.301, 0.946, 0.653), 5000: (1.213, 0.961, 0.762),
            5600: (1.132, 0.973, 0.881), 6500: (1.043, 0.984, 1.035), 7500: (0.974, 0.990, 1.176),
            9000: (0.904, 0.994, 1.343), 12000: (0.826, 0.995, 1.566)}


def kelvin_to_rgb_fallback(k):
    ks = sorted(_K_TABLE)
    k = min(max(k, ks[0]), ks[-1])
    lo = max(x for x in ks if x <= k); hi = min(x for x in ks if x >= k)
    t = 0.0 if hi == lo else (k - lo) / (hi - lo)
    rgb = [a + (b - a) * t for a, b in zip(_K_TABLE[lo], _K_TABLE[hi])]
    m = max(rgb)
    return tuple(c / m for c in rgb)


def add_area(name, location, target, size=1.0, size_y=None, shape='RECTANGLE', energy=100.0,
             kelvin=None, color=None, spread_deg=180.0, collection=None, visible_camera=False):
    ob = add_light('AREA', name, location, target, energy, kelvin, color, collection,
                   shape=shape, size=size, size_y=size_y if size_y is not None else size,
                   spread=math.radians(spread_deg))      # NOTE: EEVEE ignores spread
    ob.visible_camera = visible_camera
    return ob


def set_color_management(scene, view='AgX', look='AgX - Medium High Contrast', exposure=0.0, gamma=1.0):
    vs = scene.view_settings
    vs.view_transform = view
    vs.look = look if view == 'AgX' else 'None'
    vs.exposure = exposure
    vs.gamma = gamma


def new_world(scene, name):
    w = bpy.data.worlds.new(name)
    if not IS_5X:
        w.use_nodes = True          # deprecated in 5.x: worlds are always node-based
    scene.world = w
    nt = w.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new('ShaderNodeOutputWorld'); out.location = (600, 0)
    return w, nt, out


def _ramp(nt, stops, loc):
    r = nt.nodes.new('ShaderNodeValToRGB'); r.location = loc
    els = r.color_ramp.elements
    while len(els) > 2:
        els.remove(els[-1])
    for i, (pos, col) in enumerate(stops):
        e = els[i] if i < 2 else els.new(pos)
        e.position = pos; e.color = (*col, 1.0)
    return r


def world_studio_split(scene, camera_color=(0.18, 0.18, 0.19), camera_strength=1.0,
                       dome_zenith=(0.9, 0.9, 0.92), dome_horizon=(0.35, 0.35, 0.37),
                       dome_floor=(0.04, 0.04, 0.04), light_strength=0.2):
    """Camera sees a neutral backdrop; lighting/reflections see a soft vertical studio dome."""
    w, nt, out = new_world(scene, 'Blendy_StudioWorld')
    tc = nt.nodes.new('ShaderNodeTexCoord')
    sep = nt.nodes.new('ShaderNodeSeparateXYZ')
    mr = nt.nodes.new('ShaderNodeMapRange')
    mr.inputs['From Min'].default_value = -1.0; mr.inputs['From Max'].default_value = 1.0
    ramp = _ramp(nt, [(0.40, dome_floor), (0.52, dome_horizon), (0.95, dome_zenith)], (-400, 0))
    bg_light = nt.nodes.new('ShaderNodeBackground'); bg_light.inputs['Strength'].default_value = light_strength
    bg_cam = nt.nodes.new('ShaderNodeBackground')
    bg_cam.inputs['Color'].default_value = (*camera_color, 1.0)
    bg_cam.inputs['Strength'].default_value = camera_strength
    lp = nt.nodes.new('ShaderNodeLightPath')
    mix = nt.nodes.new('ShaderNodeMixShader')
    L = nt.links.new
    L(tc.outputs['Generated'], sep.inputs[0]); L(sep.outputs['Z'], mr.inputs['Value'])
    L(mr.outputs['Result'], ramp.inputs['Fac']); L(ramp.outputs['Color'], bg_light.inputs['Color'])
    L(lp.outputs['Is Camera Ray'], mix.inputs['Fac'])
    L(bg_light.outputs[0], mix.inputs[1])     # Fac=0 -> lighting dome
    L(bg_cam.outputs[0], mix.inputs[2])       # Fac=1 -> camera backdrop
    L(mix.outputs[0], out.inputs['Surface'])
    return w


def world_sky(scene, sky_type=None, elevation_deg=45.0, rotation_deg=0.0, strength=1.0,
              altitude=100.0, air=1.0, aerosol=1.0, ozone=1.0, sun_disc=True, sun_size_deg=0.545,
              sun_intensity=1.0, camera_strength=None):
    sky_type = sky_type or SKY_TYPE_PHYSICAL
    w, nt, out = new_world(scene, 'Blendy_SkyWorld')
    sky = nt.nodes.new('ShaderNodeTexSky')
    sky.sky_type = sky_type
    if sky_type in ('SINGLE_SCATTERING', 'MULTIPLE_SCATTERING', 'NISHITA'):
        sky.sun_elevation = math.radians(elevation_deg)
        sky.sun_rotation = math.radians(rotation_deg)
        sky.altitude = altitude
        sky.air_density = air
        setattr(sky, SKY_AEROSOL_ATTR, aerosol)
        sky.ozone_density = ozone
        sky.sun_disc = sun_disc
        sky.sun_size = math.radians(sun_size_deg)
        sky.sun_intensity = sun_intensity
    else:                                   # PREETHAM / HOSEK_WILKIE use a direction vector
        sky.sun_direction = sun_vector(elevation_deg, rotation_deg)
        sky.turbidity = 2.5
        sky.ground_albedo = 0.3
    bg = nt.nodes.new('ShaderNodeBackground'); bg.inputs['Strength'].default_value = strength
    nt.links.new(sky.outputs['Color'], bg.inputs['Color'])
    if camera_strength is None:
        nt.links.new(bg.outputs[0], out.inputs['Surface'])
    else:                                   # decouple visible sky from lighting sky
        bgc = nt.nodes.new('ShaderNodeBackground'); bgc.inputs['Strength'].default_value = camera_strength
        nt.links.new(sky.outputs['Color'], bgc.inputs['Color'])
        lp = nt.nodes.new('ShaderNodeLightPath'); mix = nt.nodes.new('ShaderNodeMixShader')
        nt.links.new(lp.outputs['Is Camera Ray'], mix.inputs['Fac'])
        nt.links.new(bg.outputs[0], mix.inputs[1]); nt.links.new(bgc.outputs[0], mix.inputs[2])
        nt.links.new(mix.outputs[0], out.inputs['Surface'])
    return w, sky


def world_flat(scene, color=(0.006, 0.008, 0.012), strength=1.0):
    w, nt, out = new_world(scene, 'Blendy_NightWorld')
    bg = nt.nodes.new('ShaderNodeBackground')
    bg.inputs['Color'].default_value = (*color, 1.0); bg.inputs['Strength'].default_value = strength
    nt.links.new(bg.outputs[0], out.inputs['Surface'])
    return w


def add_cyclorama(name='Blendy_Cyclorama', width=8.0, depth=6.0, height=4.0, radius=1.5,
                  segments=16, back_y=3.0, albedo=(0.42, 0.42, 0.43), roughness=0.55):
    """Seamless infinity sweep: floor -> quarter-round cove -> wall at +Y."""
    import bmesh
    prof = [(-depth, 0.0)]
    y0 = back_y - radius
    for i in range(segments + 1):
        a = -math.pi / 2 + (math.pi / 2) * i / segments
        prof.append((y0 + radius * math.cos(a), radius + radius * math.sin(a)))
    prof.append((back_y, height))
    bm = bmesh.new()
    left = [bm.verts.new((-width / 2, y, z)) for y, z in prof]
    right = [bm.verts.new((width / 2, y, z)) for y, z in prof]
    for i in range(len(prof) - 1):
        bm.faces.new((left[i], right[i], right[i + 1], left[i + 1]))
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free()
    for p in me.polygons:
        p.use_smooth = True
    ob = bpy.data.objects.new(name, me); bpy.context.scene.collection.objects.link(ob)
    m = bpy.data.materials.new(name + '_Mat')
    bsdf = m.node_tree.nodes.get('Principled BSDF')
    bsdf.inputs['Base Color'].default_value = (*albedo, 1.0)
    bsdf.inputs['Roughness'].default_value = roughness
    me.materials.append(m)
    return ob


def add_negative_fill(name, location, target, size=(1.5, 2.0), collection=None):
    """Black flag; invisible to camera, still seen in glossy reflections."""
    me = bpy.data.meshes.new(name)
    me.from_pydata([(-.5, -.5, 0), (.5, -.5, 0), (.5, .5, 0), (-.5, .5, 0)], [], [(0, 1, 2, 3)])
    ob = bpy.data.objects.new(name, me)
    (collection or bpy.context.scene.collection).objects.link(ob)
    ob.location = location; ob.scale = (size[0], size[1], 1.0)
    ob.rotation_euler = (Vector(location) - Vector(target)).to_track_quat('Z', 'Y').to_euler()
    m = bpy.data.materials.new(name + '_Mat')
    bsdf = m.node_tree.nodes.get('Principled BSDF')
    bsdf.inputs['Base Color'].default_value = (0.004, 0.004, 0.004, 1.0)
    bsdf.inputs['Roughness'].default_value = 0.9
    me.materials.append(m)
    ob.visible_camera = False
    return ob


def link_light_to(light_obj, receivers, name=None, exclude=False):
    """Light linking (Cycles + EEVEE 5.x): restrict what light_obj illuminates."""
    col = bpy.data.collections.new(name or (light_obj.name + '_Receivers'))
    light_obj.light_linking.receiver_collection = col
    for r in receivers:
        (col.children if isinstance(r, bpy.types.Collection) else col.objects).link(r)
    state = 'EXCLUDE' if exclude else 'INCLUDE'
    for item in list(col.collection_objects) + list(col.collection_children):
        item.light_linking.link_state = state
    return col


def shadow_link(light_obj, blockers, name=None, exclude=True):
    """Shadow linking (Cycles + EEVEE 5.x): exclude=True -> these objects cast no shadow from light_obj."""
    col = bpy.data.collections.new(name or (light_obj.name + '_Blockers'))
    light_obj.light_linking.blocker_collection = col
    for b in blockers:
        col.objects.link(b)
    for item in col.collection_objects:
        item.light_linking.link_state = 'EXCLUDE' if exclude else 'INCLUDE'
    return col


def add_gobo_spot(name, location, target, energy=1500.0, kelvin=5200, spot_deg=40.0, scale=6.0,
                  pattern='BLINDS', collection=None):
    """Projected texture through a Spot light. CYCLES ONLY (EEVEE ignores light node trees)."""
    ob = add_light('SPOT', name, location, target, energy, kelvin, None, collection,
                   spot_size=math.radians(spot_deg), spot_blend=0.25, shadow_soft_size=0.02)
    nt = ob.data.node_tree
    if nt is None:                     # 4.x
        ob.data.use_nodes = True; nt = ob.data.node_tree
    em = next(n for n in nt.nodes if n.bl_idname == 'ShaderNodeEmission')
    tc = nt.nodes.new('ShaderNodeTexCoord'); sep = nt.nodes.new('ShaderNodeSeparateXYZ')
    dx = nt.nodes.new('ShaderNodeMath'); dx.operation = 'DIVIDE'
    dy = nt.nodes.new('ShaderNodeMath'); dy.operation = 'DIVIDE'
    comb = nt.nodes.new('ShaderNodeCombineXYZ')
    L = nt.links.new
    L(tc.outputs['Normal'], sep.inputs[0])
    L(sep.outputs['X'], dx.inputs[0]); L(sep.outputs['Z'], dx.inputs[1])
    L(sep.outputs['Y'], dy.inputs[0]); L(sep.outputs['Z'], dy.inputs[1])
    L(dx.outputs[0], comb.inputs['X']); L(dy.outputs[0], comb.inputs['Y'])
    if pattern == 'BLINDS':
        tex = nt.nodes.new('ShaderNodeTexWave'); tex.wave_type = 'BANDS'; tex.bands_direction = 'Y'
        tex.inputs['Scale'].default_value = scale; tex.inputs['Distortion'].default_value = 0.0
        lo, hi, out_sock = 0.45, 0.55, 'Fac'
    else:                              # 'LEAVES' dappled breakup
        tex = nt.nodes.new('ShaderNodeTexNoise')
        tex.inputs['Scale'].default_value = scale; tex.inputs['Detail'].default_value = 6.0
        lo, hi, out_sock = 0.48, 0.56, 'Fac'
    ramp = nt.nodes.new('ShaderNodeValToRGB')
    ramp.color_ramp.elements[0].position = lo; ramp.color_ramp.elements[1].position = hi
    L(comb.outputs[0], tex.inputs['Vector']); L(tex.outputs[out_sock], ramp.inputs['Fac'])
    L(ramp.outputs['Color'], em.inputs['Strength'])
    return ob


def emissive_material(name, kelvin=2700, strength=3.0):
    """Practical surface. Keep strength * 2**view_exposure within 1.5-4.5."""
    m = bpy.data.materials.new(name)
    nt = m.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new('ShaderNodeOutputMaterial'); em = nt.nodes.new('ShaderNodeEmission')
    bb = nt.nodes.new('ShaderNodeBlackbody'); bb.inputs['Temperature'].default_value = kelvin
    em.inputs['Strength'].default_value = strength
    nt.links.new(bb.outputs['Color'], em.inputs['Color']); nt.links.new(em.outputs[0], out.inputs['Surface'])
    return m


def configure_eevee_lookdev(scene):
    """EEVEE settings needed for glossy/metal reflections and soft GI (verified to fix black metal)."""
    e = scene.eevee
    e.use_raytracing = True
    e.ray_tracing_method = 'SCREEN'
    e.use_fast_gi = True
    e.use_shadows = True


def add_interior_probe(center, half_extents, spacing=0.3):
    """EEVEE irradiance volume that ENCLOSES the room (walls included) and bakes it."""
    bpy.ops.object.lightprobe_add(type='VOLUME', location=center)
    pv = bpy.context.active_object
    pv.scale = tuple(h + 0.4 for h in half_extents)            # slightly beyond the walls
    pv.data.resolution_x, pv.data.resolution_y, pv.data.resolution_z = (
        max(4, int(2 * (h + 0.4) / spacing)) for h in half_extents)
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.lightprobe_cache_bake(subset='ALL')
    return pv
```

The archetype builders `rig_studio_product`, `rig_daylight_architecture`, `rig_golden_dusk(mode='GOLDEN'|'DUSK')`, `rig_cozy_window_interior` and `rig_moody_scifi_rim` use exactly the parameters in §4.2. Their full source is in the test module (§8). Two notes for porting:
- `rig_cozy_window_interior(window_normal=…)` expects the window wall's **outward** normal. The portal goes 5 cm outside the opening and is aimed back into the room.
- Two deviations from the tested code: `add_negative_fill` here uses `from_pydata` instead of `bpy.ops.mesh.primitive_plane_add` (operator-free and safe headless), and `kelvin_to_rgb_fallback` is new for 4.x. Neither was rendered in this exact form (? INFERRED equivalent).

### 5.1 Proposed `create_lookdev_studio` mode map (SPEC update)

| SPEC mode | New canonical name | Builder | 5.x sky_type | 4.x sky_type |
|---|---|---|---|---|
| `STUDIO_SOFTBOX` | `STUDIO_SOFTBOX` | `rig_studio_product` | — | — |
| `NISHITA_DAY` | `SKY_DAY` (alias kept) | `rig_daylight_architecture` | MULTIPLE_SCATTERING | NISHITA |
| `NISHITA_GOLDEN` | `SKY_GOLDEN` (alias kept) | `rig_golden_dusk('GOLDEN')` | MULTIPLE_SCATTERING | NISHITA |
| `NISHITA_DUSK` | `SKY_DUSK` (alias kept) | `rig_golden_dusk('DUSK')` | MULTIPLE_SCATTERING | NISHITA (? may not do negative elevation as well) |
| `MOODY_RIM` / night | `MOODY_RIM` | `rig_moody_scifi_rim` | — | — |
| *(new)* | `INTERIOR_WINDOW` | `rig_cozy_window_interior` | MULTIPLE_SCATTERING | NISHITA |

SPEC signature defaults `key_temp_k=4500, fill_temp_k=7500` match the Kelvin table. `world_strength=0.6` is too high for the split dome: the tested value is **0.2**, and 0.6 flattens contrast (? INFERRED from the first-pass clipping at 0.3).

---

## 6. Proposed Lighting QA Gates (`analyze_render_image`, display-referred)

Bands are derived from the tested renders above, with margin.

| Archetype | p50 target | Clipped % max | Crushed % max | RMS contrast min | Other |
|---|---|---|---|---|---|
| Studio product (high-key) | 0.45–0.75 | 2.0 (speculars) | 1 | 0.15 | hero mean ≥ 1.1× backdrop or deliberate silhouette |
| Daylight architecture | 0.40–0.70 | 1.0 | 1 | 0.12 | visible cast shadows: p95 − p5 ≥ 0.45 |
| Golden hour | 0.25–0.50 | 1.0 | 3 | 0.14 | mean R > mean B (warm) |
| Blue hour / dusk | 0.30–0.60 | 1.0 | 3 | 0.15 | mean B > mean R; practicals p99 < 0.97 |
| Interior | 0.25–0.55 | 2.0 (windows) | 3 | 0.15 | sun patch present (p95 ≥ 0.8) |
| Moody / sci-fi | 0.08–0.25 | 2.0 | 12 | 0.18 | saturation ≥ 0.4 from coloured rims |

Universal fails: **clipped > 5%** (blown out); **p50 > 0.8** (washed out); **p50 < 0.08** outside moody (muddy); **RMS contrast < 0.10** (flat, the "uniform grey world" smell); **world is a single flat colour** in any non-moody archetype (static check on the world node tree).

---

## 7. Gotchas and Anti-Patterns (all ✓ unless marked)

1. `sky.sky_type = 'NISHITA'` → error in 5.x; `sky.dust_density` → AttributeError in 5.x (use `aerosol_density`).
2. Setting `sun_elevation`/`sun_rotation` on `PREETHAM`/`HOSEK_WILKIE` does nothing; use `sun_direction`.
3. Exposure is not shared across sky models (Hosek ≈ 5 stops dimmer than MULTIPLE_SCATTERING).
4. Looking for `light.light_linking` fails; it is `light_object.light_linking`.
5. AgX look names must include the `'AgX - '` prefix.
6. `world.use_nodes` / `light.use_nodes` emit `DeprecationWarning` in 5.x; new data already has node trees.
7. New Point/Spot lights default to `shadow_soft_size = 0` → hard CG shadows.
8. Narrow Area `spread` in Cycles concentrates power (15× at 40°). In EEVEE it does nothing.
9. Gobos and other light node trees, and light portals, are Cycles-only.
10. EEVEE interiors need an **enclosing**, adequately dense irradiance volume; raytracing alone does not stop world leakage.
11. EEVEE metals reflect black/void in studio scenes unless `use_raytracing=True` (no sphere probe captured the sweep).
12. A sun placed behind the camera gives flat, shadowless architecture renders. Rotate the sky so the light rakes.
13. Emissive strength must be judged *after* exposure. Strength 3 at +2 EV clipped 12.6% of the frame.
14. Studio energies from tutorials assume particular units and scales. Always calibrate with measured stats; our first pass clipped 8%.
15. Kelvin cannot make teal or magenta. Use RGB `color` with `use_temperature=False` for stylised kickers.

---

## 8. Reproduction Artifacts

Scratch scripts and renders from this session (temporary, not part of the repo):
- Recipe module: `/private/tmp/claude-501/-Users-qt-Documents-me-blendy/503ec195-4792-46d8-a959-1a3406767d06/scratchpad/blendy_lighting.py`
- Test harness (scenes, stats): `/private/tmp/claude-501/-Users-qt-Documents-me-blendy/503ec195-4792-46d8-a959-1a3406767d06/scratchpad/test_rigs.py`. Run with `blender -b --factory-startup --python test_rigs.py -- <studio|daylight|golden|dusk|interior|moody|studio_linktest|gobo|all> '{"engine":"BLENDER_EEVEE","eevee_rt":true,"probe":true,"samples":64}'`
- API probes: `probe1.py`–`probe5.py`, `skydir.py` (sky direction), `lightprops.py` (normalize/exposure/spread/temperature), `eevee_spread.py`, `shadowlink.py` (same directory).
- Contact sheets (Cycles finals, first pass, link/gobo, EEVEE, EEVEE fixes): `/private/tmp/claude-501/-Users-qt-Documents-me-blendy/503ec195-4792-46d8-a959-1a3406767d06/scratchpad/sheet_final.png`, `sheet1.png`, `sheet3.png`, `sheet4.png`, `sheet5.png`, `sheet6.png`.

---

## 9. Sources

- **Empirical:** Blender 5.3.1 RNA introspection (`bl_rna.properties`, enum error messages) and headless Cycles/EEVEE renders measured with numpy (this report).
- **TexelAtlas "Blender 3D Look-Dev Playbook"** (`https://texelatlas.wrong.systems/guides/blender.md`, fetched 2026-12-14): AgX Punchy / Medium High Contrast, or Khronos PBR Neutral for colour-exact product work; HDRI or "Nishita" sky world (outdated for 5.x, see finding 1); emissives at HDR 1.5–4.5; bloom threshold ≥ 0.92 (the page also says ≥ 0.9); a "clear warm-vs-cool focal hierarchy backed by prefiltered IBL + area lights"; EEVEE raytracing and jittered shadows. The page gives **no** wattages, Kelvin values, EV values, sky parameters or rig layouts. Every number of that kind here comes from the tests above or from studio practice (marked ? INFERRED).
- **Studio practice (? INFERRED):** key/fill/rim/negative-fill product photography conventions (key:fill 4:1–6:1 for products, gridded strip rims, overhead gradient scrim), and architectural-photography sun-angle practice (raking light, golden hour at about 0–10° elevation, blue hour at about −4° to −6°).
- Related Blendy reports: 03 (materials and albedo bounds), 11 (compositing, Glare, colour management), 14 (visual audit gates).
