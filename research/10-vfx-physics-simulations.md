# Research 10 — VFX, Volumetrics & Physics Simulations (Blender 5.3.1, headless `bpy`)

> **Scope:** atmospheric volumes (god-rays, height fog, dust), water (Ocean modifier, puddles, refractive liquids), headless physics (Rigid Body, Cloth, Geometry Nodes simulation zones), hero VFX shaders (crystal/energy, dispersion, shadow caustics).
> **Runtime:** Blender 5.3.1 (build 2026-12-08), macOS, Apple M4 Pro (Metal GPU, 20 cores), `--background --factory-startup`.
> **Method:** every API name, socket, enum and default below was printed from a live 5.3.1 process. Every recipe was run headless; render results are measured (mean luminance, a high-frequency noise proxy, wall time) and checked by eye on contact sheets.
> **Caveat on timings:** other research agents shared the GPU during these runs, so wall times are noisy (the first render in a process also pays Metal kernel compilation). Compare *quality* deltas; treat times as rough.

Legend: ✓ VERIFIED = printed or exercised in 5.3.1 · ? INFERRED = reasoned from docs/descriptions, not separately measured.

---

## 0. TL;DR — the rules that matter most

1. **Never put a Volume shader on the World when the World holds a sky or HDRI** (and above all not with a distant Sun). An unbounded world volume is an infinite medium: sky light *and* sun light from "infinity" are fully extinguished. Measured: a sky+sun scene went from mean luminance **0.85 → 0.0003 (a black frame)** with a World Volume Scatter of density 0.02 (§6.1). **Always use a bounded domain** (a cube scaled around the shot) with a volume-only material.
2. **Cycles 5.x volumes are *unbiased null-scattering* by default** (`scene.cycles.volume_biased = False`). In that mode `volume_step_rate`, the material `volume_step_rate` and `volume_max_steps` **do nothing**: renders were pixel-identical for step 0.25/1/4 on both homogeneous and noise-textured fog. Step controls only apply after `volume_biased = True` (ray marching). ✓
3. **God-rays = low density + strong key light + dark ambient + camera facing the light.** Density 0.1 m⁻¹ with sun 30 and world 0.05 gave readable shafts; 0.2 m⁻¹ darkened the room through extinction and *weakened* the shafts. Henyey-Greenstein anisotropy 0.6–0.85 only helps when the camera looks within ~30° of the light direction. At 60° off-axis, g=0.75 gives 0.6× isotropic, and g=0.85 at 45° gives 0.74× (full table in §6.2).
4. **EEVEE volumes receive unoccluded world lighting.** Inside a closed room, a 0.5-strength blue world flooded the whole fog volume (mean luminance 0.39 vs 0.012 with world 0). For interiors in EEVEE: world strength ≈ 0, or bake a Light Probe Volume.
5. **Volume noise in Cycles is severe without a denoiser.** At 64 spp undenoised the noise proxy was ~0.20, versus 0.010 at 128 spp with OIDN. Always denoise volumetric shots, and keep `volume_bounces` at 0–1 (factory default is **0**).
6. **Physics bakes work headless with no UI context**: `bpy.ops.ptcache.bake_all(bake=True)` (rigid body + cloth), and `bpy.ops.ptcache.bake(bake=True)` under `temp_override(point_cache=...)` for one cache. **`bpy.ops.rigidbody.bake_to_keyframes` crashes headless** (its inner `anim.keyframe_insert_by_name` fails `poll`). Use the manual matrix-recording loop in §3.1.
7. **Simulation zones only advance when frames are stepped one at a time.** `frame_set(40)` straight from frame 24 advanced *one* step (z = −5.1 instead of −13.3). Step every frame in order, or bake with `bpy.ops.object.simulation_nodes_cache_bake(selected=True)` (bake target defaults to `PACKED`).
8. **Rigid body explosions come from initial interpenetration** (measured 26 m/s ejection and bodies falling through the ground). Tiny objects (2 cm) tunneled through a zero-thickness plane with the default 0.04 margin even at 60 substeps, and results stayed chaotic at that scale. Use real-world scale ≥ ~5 cm, a thick `BOX` ground, `collision_margin` ≤ 10% of object size, and check for tunneling after baking.
9. **Disk caches need a saved .blend.** With `use_disk_cache=True` on an unsaved file the bake *silently* falls back to memory ("5 frames in memory"). Save first; the cache then lands in `//blendcache_<blendname>/*.bphys`.
10. **Renamed in 5.x:** Principled dispersion is now **`Transmission Dispersion Scale` + `Transmission Dispersion Abbe Number`** (there is no `Dispersion` socket). Sky Texture types are now **`SINGLE_SCATTERING` / `MULTIPLE_SCATTERING` / `PREETHAM` / `HOSEK_WILKIE`** (no `NISHITA`). `Material.use_nodes` / `Light.use_nodes` print a DeprecationWarning ("removed in 6.0"); new materials already have a `node_tree`, so don't set `use_nodes`.

---

## 1. Volumetrics & atmosphere

### 1.1 Verified volume shader nodes (5.3.1) ✓

| Node (`bl_idname`) | Inputs (name → default) | Enum props |
|---|---|---|
| `ShaderNodeVolumePrincipled` | `Color`, `Color Attribute` (str), `Density` 1.0, `Density Attribute` (str), **`Anisotropy` 0.0**, `Absorption Color`, `Emission Strength` 0.0, `Emission Color`, `Blackbody Intensity` 0.0, `Blackbody Tint`, `Temperature` 1000, `Temperature Attribute` (str), `Weight` (hidden) | — (always Henyey-Greenstein) |
| `ShaderNodeVolumeScatter` | `Color`, `Density` 1.0, `Anisotropy` 0.0, `IOR` 1.33, `Backscatter` 0.1, `Alpha` 0.5, `Diameter` 20.0, `Weight` | **`phase`**: `HENYEY_GREENSTEIN` (default), `FOURNIER_FORAND`, `DRAINE`, `RAYLEIGH`, `MIE` |
| `ShaderNodeVolumeAbsorption` | `Color`, `Density` 1.0 | — |
| `ShaderNodeVolumeCoefficients` | `Absorption Coefficients` (vec), `Scatter Coefficients` (vec), `Anisotropy`, `IOR`, `Backscatter`, `Alpha`, `Diameter`, `Emission Coefficients` (vec) | `phase` (same 5 items) |
| `ShaderNodeVolumeInfo` | outputs `Color`, `Density`, `Flame`, `Temperature` | — |

**`phase` → enabled sockets** (`socket.enabled` read after setting `phase`) ✓:

| phase | Enabled inputs | Use |
|---|---|---|
| `HENYEY_GREENSTEIN` | Color, Density, **Anisotropy** | Default; fog, god-rays (g 0.6–0.85), smoke (g 0–0.3) |
| `FOURNIER_FORAND` | Color, Density, **IOR**, **Backscatter** | Ocean water / particulate seawater |
| `DRAINE` | Color, Density, Anisotropy, **Alpha** | Interstellar or fine dust |
| `RAYLEIGH` | Color, Density | Clear-air blue scattering (no anisotropy) |
| `MIE` | Color, Density, **Diameter** (µm) | Physically based fog/cloud droplets (20 µm default) |

There is **no `phase` property on `ShaderNodeVolumePrincipled`**. Use `ShaderNodeVolumeScatter` (or `VolumeCoefficients`) for non-HG phase functions.

### 1.2 Verified render settings ✓

**Cycles (`scene.cycles`)** — factory defaults:

| Property | Default | Meaning / guidance |
|---|---|---|
| `volume_biased` | `False` | **False = null-scattering (unbiased, fewer artifacts, can be noisier). True = ray marching with step controls.** (RNA description, verbatim in spirit) |
| `volume_step_rate` | 1.0 | Biased mode only. Higher = faster, coarser |
| `volume_preview_step_rate` | 1.0 | Viewport equivalent |
| `volume_max_steps` | 1024 | Biased mode only. Cap per ray |
| `volume_bounces` | **0** | Multiple scattering inside volumes. 0 = single scatter (fast). 1–2 lifts the ambient glow (+17% mean luminance measured) |
| `use_guiding` / `use_volume_guiding` | False / True | Path guiding (CPU-only in Cycles, ? INFERRED); volume guiding is applied when guiding is on |
| `caustics_reflective`, `caustics_refractive` | True, True | Global "filter caustics" switches |
| `sample_clamp_indirect` | 10.0 | Keep (≈3–10) for fireflies in volumes or caustics |

**Cycles per-material (`material.cycles`)**: `volume_sampling` ∈ `DISTANCE | EQUIANGULAR | MULTIPLE_IMPORTANCE` (default MIS), `volume_interpolation` ∈ `LINEAR | CUBIC`, `volume_step_rate` (biased only). **Material**: `volume_intersection_method` ∈ `FAST | ACCURATE` (EEVEE).
**Cycles per-world (`world.cycles`)**: `volume_sampling` (default `EQUIANGULAR`), `volume_interpolation`, `volume_step_size`, `is_caustics_light`, `sampling_method`, `sample_map_resolution`.

**EEVEE (`scene.eevee`)** defaults: `volumetric_start` 0.1, `volumetric_end` 100, **`volumetric_tile_size` '8'** (enum `'1','2','4','8','16'`), `volumetric_samples` 64, `volumetric_sample_distribution` 0.8, `volumetric_ray_depth` 16 (for ACCURATE intersection), `volumetric_light_clamp` 0, **`use_volumetric_shadows` False**, `volumetric_shadow_samples` 16, `use_volume_custom_range` False, `clamp_volume_direct/indirect` 0.
Light datablock: `light.volume_factor` 1.0 (per-light volume contribution, EEVEE and Cycles), `light.cycles.is_caustics_light`.

**EEVEE froxel guidance (measured):** tile 8 → 2 gave the *same* mean luminance (0.3884 vs 0.3884) and noise in a large soft-fog room. Lower tiles only pay off for **thin, crisp shafts** near the camera. Set `volumetric_end` tightly around the shot (default 100 m spreads the froxels thin), set `use_volumetric_shadows=True` or god-rays won't appear in EEVEE, and keep `volumetric_samples` 64–128.

### 1.3 Bounded fog domain — the base recipe ✓

```python
import bpy
def make_fog_domain(name="FogDomain", center=(0,0,2.5), size=(10,12,5),
                    density=0.05, anisotropy=0.7, color=(0.9,0.9,0.92,1)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    dom = bpy.context.object; dom.name = name; dom.scale = size
    m = bpy.data.materials.new(name + "_Mat")         # node_tree exists; don't set use_nodes (deprecated)
    N, L = m.node_tree.nodes, m.node_tree.links
    N.remove(N["Principled BSDF"])                    # volume-only: surface output left empty
    pv = N.new("ShaderNodeVolumePrincipled")
    pv.inputs["Density"].default_value = density
    pv.inputs["Anisotropy"].default_value = anisotropy
    pv.inputs["Color"].default_value = color
    L.new(pv.outputs["Volume"], N["Material Output"].inputs["Volume"])
    dom.data.materials.append(m)
    dom.hide_select = True                            # keep it out of auto-framing and picking
    return dom, pv
```

Rules:
- The domain must be a **closed, manifold mesh with outward normals**. Scale it to just enclose the area the camera sees plus the light path. Inside a room, fit it to the room interior so no fog sits outside the walls catching extra light.
- **The camera may sit inside the domain.** Cycles handles it (verified: camera inside the room-sized domain rendered correctly).
- Exclude the domain from auto-framing and bounding-box QA tools (it dominates scene bounds).
- Density is **per metre**: optical depth = density × path length. Pick density so a typical camera ray through the domain has **τ ≈ 0.3–1.0**. A 12 m room → 0.03–0.08. Outdoor 100 m+ → 0.003–0.01.

### 1.4 God-rays / light shafts — measured tuning ✓

Test scene: closed room (10×12×5 m), 3×2.5 m window with mullions, sun outside, fog domain fitted to the interior, camera inside looking toward the window.

| Variant | Mean lum | Noise proxy | Visual |
|---|---|---|---|
| density 0.06, sun 6, world 0.5, g=0 | 0.065 | 0.082 | Shaft barely visible |
| same, g=0.75 | 0.065 | 0.089 | No gain: view ~30–60° off the light axis |
| density 0.2, sun 6 | 0.015 | 0.022 | Room crushed by extinction; shaft *weaker* |
| density 0.03, sun 20, world 0.15, OIDN | 0.15 | 0.011 | Visible soft shaft, clean |
| **density 0.1, sun 30, world 0.05, g=0.8, 128 spp + OIDN** | 0.093 | **0.010** | **Clear, cinematic shaft** ✓ best |
| same, undenoised 64 spp | 0.097 | 0.198 | Heavy speckle: always denoise volumes |
| `volume_bounces=2` | 0.183 | 0.011 | Brighter overall haze; shafts lose contrast |

Craft rules:
- **Backlight the fog.** Aim the camera within about 20–35° of the light's travel direction, toward the window or sun. HG phase at θ=30°, g=0.75 is ~3.2× isotropic; at θ=60° it is ~0.6× isotropic.
- **Contrast is everything.** Use a key 10–50× brighter than the ambient fill. A dim world keeps the unlit fog dark so the lit shafts read.
- **A sharp occluder makes sharp shafts.** Sun `angle` 0.5–1° and a spot `shadow_soft_size` ≤ 0.05.
- **Mild noise breaks the "solid slab" look:** density = Noise(Object coords, scale 1–2, detail 3–4) → Map Range(0.4..0.7 → 0.2×..1.8× base). This makes the volume heterogeneous; in unbiased mode it costs nothing extra in step settings.
- EEVEE equivalent: `use_volumetric_shadows=True`, `volumetric_tile_size='4'` (or `'2'` for close-up shafts), `volumetric_end` near the far wall, **world strength ≈ 0 indoors** (§1.5).

### 1.5 EEVEE pitfall — world light leaks into interior volumes ✓
With world strength 0.5 (blue), EEVEE rendered the closed room as uniform blue haze (mean lum 0.388). With world 0.0 the shaft stood out alone (mean lum 0.012). Cycles traces occlusion correctly, so the same scene stayed dark there. For interiors in EEVEE, either set world strength to 0 and light the room with area lights or emissive windows, or bake a Light Probe Volume (`bpy.ops.object.lightprobe_cache_bake` exists; not tested here, ? INFERRED).

### 1.6 Why world volume + sky/sun is forbidden ✓ (measured)
See §6 results table (`od_none` vs `od_worldvol`). An unbounded `World → Volume` scatter makes every ray that misses geometry travel an infinite distance through the medium, so the **background sky and all its fill light are extinguished**. Distant sun light is also attenuated over the whole path. Use a bounded domain (`od_box`) or height fog (`od_heightfog`) instead.

### 1.7 Exponential height fog (bounded) ✓

```python
geo = N.new("ShaderNodeNewGeometry")                 # Position is world space in shaders
sep = N.new("ShaderNodeSeparateXYZ"); L.new(geo.outputs["Position"], sep.inputs[0])
div = N.new("ShaderNodeMath"); div.operation = 'DIVIDE';   div.inputs[1].default_value = -H   # H = falloff height (m), 2–10
ex  = N.new("ShaderNodeMath"); ex.operation  = 'EXPONENT'
mul = N.new("ShaderNodeMath"); mul.operation = 'MULTIPLY'; mul.inputs[1].default_value = base_density  # at z=0
L.new(sep.outputs["Z"], div.inputs[0]); L.new(div.outputs[0], ex.inputs[0])
L.new(ex.outputs[0], mul.inputs[0]);    L.new(mul.outputs[0], pv.inputs["Density"])
```
- Use `Geometry.Position` (world space) so the fog stays put when the domain moves. Use `Texture Coordinate.Object` instead if the fog should travel with the domain.
- Clip the domain top at ~4–5 H. Above that density is under 1–2% of base, so the extra volume only adds cost.
- Add dust or mist detail by multiplying with a low-frequency Noise (scale 0.05–0.2 per m outdoors).

### 1.8 Noise-modulated dust / mist ✓ (built and rendered in the god-ray tests)
`Texture Coordinate.Object → Noise(Scale 1.5, Detail 4) → Map Range(From 0.4–0.7 → To 0.2·d–1.8·d) → Principled Volume.Density`. For floating dust motes, use real geometry (GN points instanced as tiny emissive or shaded spheres) rather than high-frequency volume noise. Volume noise at mote scale is extremely noisy to render.

---

## 2. Water & ocean

### 2.1 `OceanModifier` — verified properties (5.3.1) ✓

`obj.modifiers.new("Ocean", "OCEAN")`:

| Property | Default | Notes |
|---|---|---|
| `geometry_mode` | `GENERATE` | `GENERATE` (creates its own grid, `spatial_size`×`size` metres) \| `DISPLACE` (displaces the existing mesh; subdivide it first) |
| `resolution` / `viewport_resolution` | 7 / 7 | **Render** vs **viewport** grid. Measured GENERATE verts per side = **res² + 1** (res 4 → 17², 6 → 37², 10 → 101²) |
| `spatial_size` | 50 | Simulated patch size (m). Waves tile at this period |
| `size` | 1.0 | Scale multiplier on the generated patch |
| `repeat_x` / `repeat_y` | 1 | Tile the patch |
| `spectrum` | `PHILLIPS` | `PHILLIPS`, `PIERSON_MOSKOWITZ` (fully developed sea), `JONSWAP` (fetch-limited, peakier), `TEXEL_MARSEN_ARSLOE` (shallow water) |
| `wind_velocity` | 30.0 | m/s. 30 = storm. Calm sea 3–6, choppy 8–15 |
| `wave_scale`, `wave_scale_min` | 1.0, 0.01 | Amplitude; smallest wave cut-off |
| `choppiness` | 1.0 | Horizontal displacement (sharper crests). Above ~1.5 self-intersects |
| `wave_alignment`, `wave_direction` | 0, 0 | Directionality (0 = omnidirectional) |
| `damping` | 0.5 | Damps waves moving against the wind |
| `depth` | 200 | Water depth (m) |
| `fetch_jonswap`, `sharpen_peak_jonswap` | 120, 0 | JONSWAP only |
| `time` | 1.0 | **Animate it**: keyframe `time` linearly (1 s of sim per 24 frames) |
| `random_seed` | 0 | |
| `use_normals` | False | Stores normals |
| `use_foam`, `foam_layer_name`, `foam_coverage` | False, "", 0 | Foam written as a **mesh attribute** (verified: attribute `foam` appears on the evaluated mesh). Read it in a shader with `ShaderNodeAttribute(attribute_type='GEOMETRY')` |
| `use_spray`, `spray_layer_name`, `invert_spray` | | Spray direction attribute |
| `bake_foam_fade`, `frame_start/end`, `filepath`, `is_cached` | 0.98, 1, 250, tmp, False | Bake only |

Measured: GENERATE, res 10, `wind_velocity` 30 → z range −1.15…+1.22 m on a 50 m patch.

Animating `time` uses the 5.x slotted-action API ✓:
```python
oc.time = 1.0;              oc.keyframe_insert("time", frame=1)
oc.time = 1.0 + 240/24;     oc.keyframe_insert("time", frame=241)
act = obj.animation_data.action
cb  = act.layers[0].strips[0].channelbag(obj.animation_data.action_slot)
for fc in cb.fcurves:                     # data_path 'modifiers["Ocean"].time'
    for k in fc.keyframe_points: k.interpolation = 'LINEAR'
```

**Ocean bake headless ⚠️ (verified):** `bpy.ops.object.ocean_bake(modifier="Ocean")` returns `{'FINISHED'}` **immediately**. It is a background job; `is_cached` stays False and the EXR files (`disp_####.exr`, `normal_####.exr`, `foam_####.exr`) appear later (they existed after a 3 s wait). **Rendering does not need a bake**: the modifier evaluates the FFT per frame. Bake only for accumulated foam (`bake_foam_fade`). If you do bake, poll for the last `disp_<frame_end>.exr` before continuing or exiting.

**DISPLACE vs GENERATE:** `DISPLACE` on a 2 m plane with the default `spatial_size=50` sampled only a tiny part of the spectrum (dims 1.8×1.85×0.04 m). When using DISPLACE, set `spatial_size` close to the mesh size and subdivide the mesh enough (subsurf *before* Ocean in the stack).

### 2.2 Ocean shading recipe
- Principled: `Base Color` near-black teal (0, 0.03, 0.04), `Roughness` 0.02–0.06, `IOR` 1.333, `Transmission Weight` 1.0.
- Add a **`Volume Absorption`** (teal (0.1, 0.45, 0.42), density 1–3) on the Volume output so deep water darkens with depth instead of looking like clear glass. Alternatively use `ShaderNodeVolumeScatter(phase='FOURNIER_FORAND')` for murky seawater.
- Foam: `Attribute "foam" → Map Range(0.3..0.9) → Mix Shader(water, rough white Principled)`.
- Light with a low-elevation sun (5–15°) plus the Multiple-Scattering sky for the sun-glint path; the glint sells the scale.
- `shade_smooth()` the ocean object (faceted normals read as low-poly).

### 2.3 Calm ponds & puddles (no simulation)
Physical cues, in order of importance:
1. **Roughness contrast:** puddle 0.0–0.05 vs dry ground 0.6–0.85. This is 80% of the "wet" read.
2. **Darkened albedo under water:** multiply base color by 0.3–0.5 (water fills the micro-pores, so less diffuse scattering).
3. **Flattened normals:** inside the puddle, fade the grit bump to ~0, then add only micro-ripples (Wave RINGS or Noise, bump height ×0.03).
4. **Something bright to reflect:** emissive lamp, sky gradient, or a backlit object. A puddle with nothing to reflect reads as a dark stain.
5. **Low camera** (0.5–1.2 m) and grazing view angles. Fresnel does the rest.

Mask: `Noise(Object coords, scale 0.3–0.5) → Map Range(0.50→0.54)` (a narrow band gives crisp puddle edges). One mask drives albedo, roughness and the bump mix. See §6 for the measured render.

### 2.4 Refractive liquids (glass of water, bottles)
- Model the liquid as a **separate closed mesh** whose outer surface slightly overlaps (≈0.1 mm) the glass's inner wall. Don't leave an air gap and don't match the walls coplanar (z-fighting).
- Liquid IOR 1.33 (water), 1.36 (spirits), 1.47 (oil/glycerin). Color comes from `Volume Absorption` density on the Volume output, **not** from base color (base-colored glass tints surfaces, not depth).
- Cycles: `transmission_bounces` ≥ 8 (factory 12), `max_bounces` ≥ 12, `transparent_max_bounces` 8 is fine.
- EEVEE: material `use_raytrace_refraction=True` (5.x name ✓), `thickness_mode` `SPHERE`/`SLAB` ✓, and enable `scene.eevee.use_raytracing`.

---

## 3. Physics in headless `bpy`

### 3.1 Rigid Body ✓

Verified API:
- `bpy.ops.rigidbody.world_add()` → `scene.rigidbody_world` (`enabled`, `time_scale` 1.0, `substeps_per_frame` **10**, `solver_iterations` **10**, `use_split_impulse` False, `collection` (auto "RigidBodyWorld"), `constraints`, `point_cache`, `effector_weights`).
- `bpy.ops.rigidbody.object_add(type='ACTIVE'|'PASSIVE')` acts on the **active object** (no context override needed headless). `objects_add` acts on the **selection**.
- `obj.rigid_body`: `type`, `collision_shape` ∈ `BOX, SPHERE, CAPSULE, CYLINDER, CONE, CONVEX_HULL (default), MESH, COMPOUND`, `mesh_source` ∈ `BASE, DEFORM (default), FINAL`, `mass` 1.0, `friction` 0.5, `restitution` 0.0, `linear_damping` 0.04, `angular_damping` 0.1, `use_margin` False, `collision_margin` 0.04, `kinematic`, `use_deform`, `use_deactivation`, `use_start_deactivated`, `collision_collections`.
- Other ops ✓: `shape_change(type=...)`, `mass_calculate(material='Timber')` (material is an enum of names such as `'Timber'`, `'Concrete'`, `'Glass (Solid)'`, `'Steel'`, `'Rubber'`; **`'Wood'` is not valid**; a 0.5 m Timber cube came out at 76.25 kg = 610 kg/m³), `connect(con_type='FIXED', connection_pattern='CHAIN_DISTANCE')` (creates empties with `rigid_body_constraint`, `use_breaking` available), `constraint_add`, `object_settings_copy`, `world_remove`.
- Constraint types: `FIXED, POINT, HINGE, SLIDER, PISTON, GENERIC, GENERIC_SPRING, MOTOR`.
- Bake: `bpy.ops.ptcache.bake_all(bake=True)` → `{'FINISHED'}` headless, info "60 frames in memory (10 KiB)". After baking, `scene.frame_set(f)` reads cached transforms from `obj.matrix_world` (a cube dropped from z=4 → 1.346 at f20 → resting at 1.0 at f60).

**`bpy.ops.rigidbody.bake_to_keyframes` FAILS headless** (`anim.keyframe_insert_by_name.poll() failed, context is incorrect`). Verified replacement:
```python
mats = {o.name: [] for o in objs}
for f in range(f0, f1 + 1):
    scene.frame_set(f)
    for o in objs: mats[o.name].append(o.matrix_world.copy())
for o in objs:
    with bpy.context.temp_override(object=o, active_object=o, selected_objects=[o]):
        bpy.ops.rigidbody.object_remove()
    for f, M in enumerate(mats[o.name], start=f0):
        o.matrix_world = M
        o.keyframe_insert("location", frame=f); o.keyframe_insert("rotation_euler", frame=f)
# also delete constraint empties
```
(verified: z at f30 equals the cached value, 2.749 = 2.749).

**Stability matrix (measured, 20 cubes, 120 frames):**

| Setup | Max speed f2→3 | Final z min | Verdict |
|---|---|---|---|
| Clean stack, 1 m, CONVEX_HULL | 0.6 m/s | 0.50 | ✓ stable |
| **Overlapping start** | **26.4 m/s** | **−107.8** | ✗ explosion plus fall-through |
| Active `MESH` shape | 0.6 | 0.54 | OK, 3× slower bake, rests slightly high (margin) |
| 2 cm cubes, plane ground (BOX), default margin 0.04 | 0.6 | −112 | ✗ tunnels (margin 2× object size) |
| 2 cm, margin 0.001 | 0.6 | −82 | ✗ still tunnels |
| 2 cm, margin 0.001, substeps 60, iters 30 | 0.6 | 0.01 | ✓ |
| 2 cm, MESH ground, margin 0.001, 10 substeps | 0.6 | 0.05 | ✓ |
| 2 cm, MESH ground, margin 0.001, 60 substeps | 3.4 | −102 | ✗ (Bullet is chaotic at this scale) |

Guardrails:
1. **No interpenetration at frame 1.** Check pairwise bounding boxes before baking and space objects by at least the margin.
2. **Ground = thick BOX** (e.g. a 4 m cube with its top at z=0), not a zero-thickness plane.
3. **Scale:** keep simulated objects ≥ ~5–10 cm. For tabletop props, simulate at 10× scale and scale the result down, or raise substeps to 30–60 and lower the margin to ≤ 10% of the smallest dimension.
4. Use primitive shapes (`BOX`, `SPHERE`, `CYLINDER`) when the silhouette allows. `CONVEX_HULL` for rocks and props. `MESH` only for passive concave colliders (bowls, stairs).
5. **Post-bake QA:** for every active body, assert `min z ≥ ground_z − tolerance` across all frames, and max per-frame speed < ~20 m/s. Otherwise flag it as an explosion or tunneling.
6. Use `mass_calculate` or real densities: mass ratios > 1:100 between stacked bodies cause jitter.

### 3.2 Cloth ✓

Verified `ClothSettings` defaults (5.3.1): `quality` 5, `mass` 0.3 kg/vertex, `air_damping` 1.0, `tension/compression_stiffness` 15, `shear_stiffness` 5, `bending_stiffness` 0.5, `bending_model` `ANGULAR` (| `LINEAR`), `tension/compression/shear_damping` 5, `bending_damping` 0.5, `pin_stiffness` 1.0, **`vertex_group_mass`** (= *Pin group*), `shrink_min/max`, `use_sewing_springs`, `use_internal_springs`, `use_pressure`, `uniform_pressure_force`, `use_dynamic_mesh`, `rest_shape_key`, `effector_weights`, `gravity`, `time_scale`.
`ClothCollisionSettings`: `use_collision` True, `distance_min` 0.015, `friction` 5.0, `collision_quality` 2, `impulse_clamp` 0, `use_self_collision` **False**, `self_distance_min` 0.015, `self_friction` 5, `self_impulse_clamp`, `collection`, `vertex_group_self_collisions`, `vertex_group_object_collisions`.
Collider: `obj.modifiers.new("Collision","COLLISION")` → settings on **`obj.collision`** (`thickness_outer` 0.02, `thickness_inner` 0.2, `cloth_friction` 5, `damping` 0.1, `use_culling`, `use_normal`).

**Tablecloth (verified):** 60×60 grid, 3.2 m, over a 2×2×1 m box: `quality=8`, `mass=0.15`, self-collision on, `distance_min=0.005`. 40 frames: draped z range 0.20–1.025 (top sits on the box at 1.0). 5.1 MiB memory cache, ~2 s bake.

**Curtain with pinning + wind (verified):** a 40×60 grid rotated vertical. Pin every 4th top vertex via a vertex group, then `settings.vertex_group_mass="Pin"`. Wind: `bpy.ops.object.effector_add(type='WIND')` with `field.strength=200`, `field.noise=1`. After 40 frames the top row stayed at z=1.0 and the cloth billowed 0.39 m. Bake 5.3 s.

Baking:
```python
# one cache (context override is enough headless)
with bpy.context.temp_override(scene=sc, active_object=cloth, point_cache=cm.point_cache):
    bpy.ops.ptcache.bake(bake=True)            # -> {'FINISHED'}, is_baked True
# or every cache in the scene (rigid body + cloth + softbody):
bpy.ops.ptcache.bake_all(bake=True)
```
Stepping `frame_set(1..N)` in order also fills the cache (not marked `is_baked`, but it renders). Rendering a frame range from a script without baking only works if frames are evaluated in order.

Cloth guardrails:
- **Apply rotation and scale first** (`transform_apply(rotation=True, scale=True)`). Stiffness is per edge length.
- **Order the modifier stack:** Cloth before Subdivision. Simulate a 40–80-division grid, then subdivide.
- **Start the cloth ≥ `distance_min + thickness_outer` above colliders.** Starting inside a collider gives explosions or snagging (same rule as rigid body).
- Self-collision is expensive (~2×). Enable it only for folds or drapes that touch themselves.
- Use `quality` 5–10 for drapes and 10–15 for fast-moving cloth. Raise `collision_quality` for thin colliders.
- Fabric presets (Blender's own, ? INFERRED from the UI preset files, not re-read here): cotton mass 0.3 / tension 15 / bend 0.5; silk 0.15 / 5 / 0.05; leather 0.4 / 80 / 150; denim 1.0 / 40 / 10.

### 3.3 Point-cache paths ✓
- `point_cache.use_disk_cache=True` **on an unsaved file → silent fallback to memory** ("5 frames in memory", `is_baked` True).
- After `bpy.ops.wm.save_as_mainfile(filepath=".../scene.blend")`: cache files go to `<dir>/blendcache_<blendname>/<hex-name>_<frame:06d>_<index:02d>.bphys` (verified: `5461626C65636C6F7468_000001_00.bphys`, the hex of "Tablecloth"). "40 frames on disk".
- `use_external` + `filepath` reads an external cache. `use_library_path` default True.
- Memory caches are saved inside the .blend. Large cloth caches bloat files, so prefer disk caches for long shots.
- Render-farm and CI safety: always save the .blend to its final location **before** baking. Moving the .blend later breaks the relative `blendcache_` path.

### 3.4 Geometry Nodes simulation zones ✓

```python
ng = bpy.data.node_groups.new("FallSim", "GeometryNodeTree")
ng.interface.new_socket("Geometry", in_out='INPUT',  socket_type='NodeSocketGeometry')
ng.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
si = ng.nodes.new("GeometryNodeSimulationInput")
so = ng.nodes.new("GeometryNodeSimulationOutput")
si.pair_with_output(so)                          # -> True
so.state_items.new('FLOAT', "Velocity")          # adds socket on BOTH nodes
# si.outputs: ['Delta Time', 'Geometry', 'Velocity', '']   so.inputs: ['Skip', 'Geometry', 'Velocity', '']
```
- `state_items` API: `new(socket_type, name)`, `remove`, `move`, `clear`, `find`, `get`.
- **Frame stepping matters (measured):** stepping f1→24 in order gave z −4.70 (semi-implicit Euler; analytic −4.51). Jumping back to f10 read the cache (−0.77). **Jumping straight to unbaked f40 advanced one step only** (−5.11; the correct value is −13.28).
- Bake: `with temp_override(object=o, active_object=o, selected_objects=[o]): bpy.ops.object.simulation_nodes_cache_bake(selected=True)` → `{'FINISHED'}`. After baking, f40 = −13.28 ✓. `NodesModifier.bake_target` defaults to **`PACKED`** (stored in the .blend). Set it to `DISK` and set `bake_directory` for big sims. Per-bake settings live in `mod.bakes[i]` (`bake_target`, `directory`, `frame_start/end`, `use_custom_simulation_frame_range`, `use_custom_path`).
- Other ops: `simulation_nodes_cache_calculate_to_frame`, `simulation_nodes_cache_delete`, `geometry_node_bake_single`, `geometry_node_bake_delete_single`, `geometry_node_bake_pack_single/unpack_single`.
- Volume GN nodes available ✓: `GeometryNodeVolumeCube` (Density, Background, Min, Max, Resolution X/Y/Z), `GeometryNodeMeshToVolume`, `GeometryNodePointsToVolume`, `GeometryNodeVolumeToMesh`, `GeometryNodeDistributePointsInVolume`. Use them for procedural smoke puffs or clouds as real VDB volumes, with a Principled Volume reading `Density Attribute="density"`.

### 3.5 Other headless-relevant facts ✓
- `scene.use_gravity` True, `scene.gravity` (0, 0, −9.81).
- Force field types: `WIND, FORCE, TURBULENCE, VORTEX, DRAG, HARMONIC, CHARGE, LENNARDJ, MAGNET, TEXTURE, GUIDE, BOID, FLUID_FLOW`.
- Fluid (Mantaflow) modifier exists (`fluid_type` `DOMAIN|FLOW|EFFECTOR`), plus `bpy.ops.object.quick_smoke/quick_liquid/quick_explode`. Not benchmarked here: Mantaflow bakes are minutes to hours and out of scope for interactive agent loops.

---

## 4. Hero VFX shaders

### 4.1 Verified transmission and dispersion sockets (5.3.1) ✓
- `ShaderNodeBsdfPrincipled` inputs include: `Transmission Weight`, **`Transmission Dispersion Scale`**, **`Transmission Dispersion Abbe Number`**, `Thin Wall`, `Thin Film Thickness`, `Thin Film IOR`, `Coat Weight/Roughness/IOR/Tint/Normal`, `Emission Color/Strength`, `Diffuse Roughness`. *(No `Dispersion` socket: 4.2-era scripts break.)*
- `ShaderNodeBsdfGlass`: `Color, Roughness, Anisotropy, Rotation, IOR, Normal, Tangent, Thin Film Thickness, Thin Film IOR`. **No dispersion socket**, so use Principled for dispersion. `distribution` default `MULTI_GGX`.
- `ShaderNodeBsdfRefraction`: `Color, Roughness, IOR, Normal` (`BECKMANN` default).

Compatibility helper:
```python
def set_dispersion(bsdf, abbe=20.0, scale=1.0):
    if "Transmission Dispersion Abbe Number" in bsdf.inputs:          # 5.x
        bsdf.inputs["Transmission Dispersion Scale"].default_value = scale
        bsdf.inputs["Transmission Dispersion Abbe Number"].default_value = abbe
    elif "Dispersion" in bsdf.inputs:                                  # 4.2–4.5 (? INFERRED)
        bsdf.inputs["Dispersion"].default_value = 1.0 / max(abbe, 1e-3)
```
Abbe numbers: diamond 55, crown glass 58, flint glass 30–36, "stylised rainbow" 10–20. Lower = more dispersion. Dispersion is Cycles-only and needs many samples (spectral noise).

### 4.2 Crystal / energy core
1. Principled: `Transmission Weight` 1, `Roughness` 0–0.02, `IOR` 1.5–2.4, dispersion Abbe 20–40, faceted (flat-shaded) geometry so facets throw distinct refractions.
2. **Internal glow** without fake emission planes: put a Principled Volume on the **same material's Volume output** with `Density` 0–0.05, `Emission Strength` 0.3–2, `Emission Color` cyan or magenta. The glow is seen *through* the refraction and lights the surroundings in Cycles.
3. For an "energy" core, add a small emissive inner mesh (Emission 20–100) plus an outer Principled Volume halo domain (density 0.05, g 0.3) for bloom-like scattering. EEVEE uses the compositor Glare node (`CompositorNodeGlare` ✓ exists; `SceneEEVEE.use_bloom` ✓ absent in 5.3.1).
4. Rim pop: `Thin Film Thickness` 200–600 nm, `Thin Film IOR` 1.3–1.5 for iridescent edges.

### 4.3 Cycles shadow caustics (MNEE) ✓ property names
- Caster: `obj.cycles.is_caustics_caster = True` (refractive object).
- Receiver: `obj.cycles.is_caustics_receiver = True` (floor/table).
- Light: `light.cycles.is_caustics_light = True` (per light datablock). World: `world.cycles.is_caustics_light`.
- Scene: `scene.cycles.caustics_refractive` / `caustics_reflective` (the "Filter Caustics" switches).
- Measured (§6.4): spot light + smooth sphere → clean focused caustic. **Sun light → no MNEE caustic.** `caustics_refractive=False` **also kills MNEE caustics.** The first MNEE render in a process pays a long Metal kernel compile (~100 s here), and later renders cost ~20× a no-caustic render.
- ? INFERRED (Cycles design notes, not separately tested): the caster needs smooth normals and a refractive BSDF, MNEE solves a limited number of refractive interfaces per path, and the receiver should be diffuse.
- Cheap alternative for EEVEE or stills: a "fake caustic" gobo, i.e. a spot light with a Voronoi/Wave-textured light node, or an emissive decal plane under the crystal with Voronoi `DISTANCE_TO_EDGE` → color ramp.

### 4.4 Rain & wet surfaces
- Wet look = §2.3 (roughness contrast + darkened albedo + flattened normals).
- Running streaks on vertical surfaces: `Noise(Object coords scaled (20, 20, 1))` stretched along Z (scale the mapping X/Y ≫ Z) → Map Range → roughness and bump. Animate the mapping Z offset for flow.
- Falling rain: GN points → instance thin stretched cylinders (≈1 mm × 10–30 cm along velocity) with a glass or slightly emissive material, motion blur on (`render.use_motion_blur`). Don't use a volume for rain.
- Ripples on puddles: Wave `RINGS` or Voronoi with animated W into the puddle bump only.

---

## 5. Performance & quality guardrails (checklist)

| # | Guardrail | Why (evidence) |
|---|---|---|
| G1 | No `World.Volume` with sky/HDRI/sun. Use a bounded domain | §1.6, §6 measurement |
| G2 | Domain fits the shot; τ through the frame ≈ 0.3–1.0 | density 0.2 crushed the room (mean lum 0.015) |
| G3 | Cycles: keep `volume_biased=False` (default). Only set True when you need `volume_step_rate` speedups on huge heterogeneous volumes | step rate had no effect unbiased. Biased step 8 ran ~1.5× faster than step 1 with slightly brighter output (0.0981 vs 0.0955) |
| G4 | Always denoise volumetric renders (OIDN), ≥ 128 spp | noise proxy 0.20 → 0.010 |
| G5 | `volume_bounces` 0 (default) for shafts, 1–2 for thick clouds or smoke | +17% haze lowers shaft contrast |
| G6 | `sample_clamp_indirect` 3–10 with volumes, caustics or dispersion | fireflies |
| G7 | EEVEE: `use_volumetric_shadows=True`, tight `volumetric_end`, tile 4 (2 for close shafts), world ≈ 0 indoors | §1.2, §1.5 |
| G8 | Shafts need backlight: camera within ~30° of the light direction, g 0.6–0.85 | phase math + test |
| G9 | Rigid body: no initial overlap, thick BOX ground, scale ≥ 5 cm, post-bake z/velocity QA | §3.1 matrix |
| G10 | Cloth: apply transforms, Cloth before Subsurf, start clear of colliders, self-collision only when needed | §3.2 |
| G11 | Save .blend before disk caching; never move it after | §3.3 |
| G12 | Simulation zones: step frames sequentially or bake; never `frame_set` jump on unbaked sims | §3.4 |
| G13 | Ocean: don't bake for rendering; animate `time` linearly; match `spatial_size` to the scene | §2.1 |
| G14 | `rigidbody.bake_to_keyframes` is not headless-safe; use the matrix loop | §3.1 |
| G15 | Don't set `material.use_nodes` (deprecated in 5.x, removed in 6.0) | DeprecationWarning observed |
| G16 | Dispersion: use the Principled 5.x sockets; Glass BSDF has none | §4.1 |
| G17 | Exclude fog domains from bbox/auto-framing; set `hide_select` | practical |

---

## 6. Render experiments (Cycles Metal, 480×270)

All scenes were built from scratch in headless scripts (`--background --factory-startup`), rendered at 480×270 on Metal, and measured with numpy: mean Rec.709 luminance and a mean-|Laplacian| high-frequency noise proxy. Contact sheets were inspected by eye.

### 6.1 Infinite world volume vs bounded fog (outdoor: Multiple-Scattering sky 0.3 + sun 3, 64 spp)

| Render | Setup | Mean lum | Observation |
|---|---|---|---|
| `od_none` | no fog | 0.852 | Reference |
| `od_worldvol` | **World → Volume Scatter, density 0.02, g 0.7** | **0.0003** | **Frame is completely black.** Sky, sun and ground light all extinguished |
| `od_box` | bounded 120×120×20 m domain, Principled Volume 0.03 | 0.707 | Correct aerial perspective; sky still visible |
| `od_heightfog` | same domain, density 0.08·exp(−z/2.5) | 0.790 | Ground-hugging fog, clearer sky above, soft horizon ✓ |
| `od_heightfog_eevee` | same, EEVEE 32 spp | 0.840 | Works. Flatter, and fog stops at `volumetric_end` (100 m) |

### 6.2 God-rays: see the table in §1.4. Best recipe: density 0.1, g 0.8, sun 30, world 0.05, 128 spp + OIDN.

**Henyey-Greenstein gain vs isotropic** (computed, guides the choice of `Anisotropy` by view angle between camera and light direction):

| g | 0° | 15° | 30° | 45° | 60° | 90° | 180° |
|---|---|---|---|---|---|---|---|
| 0.60 | 10.0× | 7.1× | **3.5×** | 1.75× | 0.97× | 0.40× | 0.16× |
| 0.75 | 28.0× | 11.4× | 3.2× | 1.23× | 0.60× | 0.22× | 0.08× |
| 0.85 | 82.2× | **12.2×** | 2.2× | 0.74× | 0.34× | 0.12× | 0.04× |

→ Use **g ≈ 0.85 only when looking almost straight into the light (< 20°)**, g ≈ 0.6–0.7 at 25–45°, and g ≤ 0.3 for side-lit fog. High g does *not* brighten shafts seen from the side.

### 6.3 Volume step rate / biased mode (noise-textured fog, 64 spp, no denoise)

| Render | `volume_biased` | step | Mean lum | Noise | Time |
|---|---|---|---|---|---|
| `gr3_noise_step1` / `_step4` (unbiased) | False | 1 / 4 | 0.1585 / 0.1585 | identical | identical image: **step ignored** |
| `gr4_unbiased` | False | — | 0.0965 | 0.198 | 4.3 s |
| `gr4_b_step1` | True | 1 | 0.0955 | 0.219 | 3.7 s |
| `gr4_b_step8` | True | 8 | 0.0981 | 0.229 | 2.5 s |
| `gr4_b_max16` | True | 1, max_steps 16 | 0.0955 | 0.219 | same as step1 (cap not reached) |

→ Unbiased (default) was *less* noisy here. Biased + coarse steps is a speed knob for very large heterogeneous volumes (clouds/VDB), with a small energy shift.

### 6.4 Crystal caustics (smooth glass sphere IOR 1.55, spot light, 256 spp)

| Render | Flags | Time | Observation |
|---|---|---|---|
| `cr_nocaus` | none | 2.9 s | Path-traced caustic = **sparse speckle** in the shadow |
| `cr_mnee` | caster + receiver + `light.cycles.is_caustics_light` | 103 s (first run, includes **Metal MNEE kernel compile**) | **Clean, focused caustic hotspot** in the shadow ✓ |
| `cr_mnee_filter` | same, `caustics_refractive=caustics_reflective=False` | 36.5 s | Caustic **gone**: the filter switches also disable MNEE. Still pays MNEE cost |
| `cr_nocaus_filter` | filters off, no MNEE | 1.7 s | Clean dark shadow (cheapest) |
| `cr_mnee_sun` | MNEE flags with a **SUN** light | 42 s | **No focused caustic appeared**; only shadow speckle → use spot/point/area lights for MNEE |
| `cr_gem_disp` | faceted gem, Abbe 20 + internal emissive volume (0.6) | 2.7 s | Glowing gem reads well. Path-traced **rainbow-dispersed caustic is very noisy** at 256 spp |

→ MNEE costs ~**20× render time** (36.5 s vs 1.7 s) in this scene. Use it for hero stills of a glass/crystal on a diffuse surface. For animation or previews, disable caustics (`caustics_refractive=False`) for clean shadows, or fake them with a textured gobo or decal.

### 6.5 Water

| Render | Setup | Observation |
|---|---|---|
| `wt_puddle` | single noise mask → albedo ×0.35, roughness 0.75→0.02, grit bump fades to micro-ripples; low camera, low sun, emissive lamp | Sharp mirror reflections of posts and sky inside puddles; rough dry ground around them ✓. Low sun into the camera overexposed it (mean lum 0.79): reduce exposure by ~1 EV or lift the sun |
| `wt_ocean` | GENERATE res 14 (197² verts), 60 m patch, Pierson-Moskowitz, wind 10, choppy 1.0, teal absorption volume, foam attribute | Convincing choppy sea with sun glints. **The patch edge shows as a dark band at the horizon**: use `repeat_x/y`, a larger `size`, or frame the horizon out. Use res ≥ 12 for camera-near water |

### 6.6 Physics (CPU, no render): see §3.1 stability matrix, §3.2 tablecloth/curtain, §3.4 simulation-zone stepping.


---

## 7. Quick reference — exact identifiers (5.3.1) ✓

```text
Nodes:   ShaderNodeVolumePrincipled  ShaderNodeVolumeScatter(phase)  ShaderNodeVolumeAbsorption
         ShaderNodeVolumeCoefficients(phase)  ShaderNodeVolumeInfo  ShaderNodeTexSky(sky_type)
phase:   HENYEY_GREENSTEIN | FOURNIER_FORAND | DRAINE | RAYLEIGH | MIE
sky:     SINGLE_SCATTERING | MULTIPLE_SCATTERING (default) | PREETHAM | HOSEK_WILKIE
         props: sun_disc sun_size sun_intensity sun_elevation sun_rotation altitude air_density
                aerosol_density ozone_density sun_direction turbidity ground_albedo
Cycles:  scene.cycles.{volume_biased, volume_step_rate, volume_preview_step_rate, volume_max_steps,
         volume_bounces, caustics_reflective, caustics_refractive, sample_clamp_indirect,
         transmission_bounces, use_guiding, use_volume_guiding}
         material.cycles.{volume_sampling, volume_interpolation, volume_step_rate}
         world.cycles.{volume_sampling, volume_interpolation, volume_step_size, is_caustics_light}
         object.cycles.{is_caustics_caster, is_caustics_receiver}   light.cycles.is_caustics_light
EEVEE:   scene.eevee.{volumetric_start, volumetric_end, volumetric_tile_size('1'..'16'),
         volumetric_samples, volumetric_sample_distribution, volumetric_ray_depth,
         volumetric_light_clamp, use_volumetric_shadows, volumetric_shadow_samples,
         use_volume_custom_range, use_raytracing}
         material.{volume_intersection_method(FAST|ACCURATE), use_raytrace_refraction, thickness_mode}
         light.volume_factor
Ocean:   modifiers.new(..,'OCEAN'): geometry_mode resolution viewport_resolution spatial_size size
         spectrum(PHILLIPS|PIERSON_MOSKOWITZ|JONSWAP|TEXEL_MARSEN_ARSLOE) wind_velocity choppiness
         wave_scale wave_scale_min wave_alignment wave_direction damping depth time random_seed
         use_normals use_foam foam_layer_name foam_coverage use_spray spray_layer_name
         fetch_jonswap sharpen_peak_jonswap bake_foam_fade frame_start frame_end filepath is_cached
         op: bpy.ops.object.ocean_bake(modifier=name)   # async job
Cloth:   modifiers.new(..,'CLOTH') -> .settings (ClothSettings), .collision_settings, .point_cache
         pin: settings.vertex_group_mass ; collider: modifiers.new(..,'COLLISION') -> obj.collision
Rigid:   ops.rigidbody.{world_add, object_add(type), objects_add, shape_change, mass_calculate,
         connect, constraint_add, object_remove, bake_to_keyframes(UI-only!)}
         scene.rigidbody_world.{substeps_per_frame, solver_iterations, time_scale, point_cache,
         collection, use_split_impulse}
Caches:  ops.ptcache.{bake(bake=True), bake_all(bake=True), free_bake, free_bake_all, bake_from_cache}
GN sim:  GeometryNodeSimulationInput/Output, .pair_with_output(), .state_items.new(type,name)
         ops.object.{simulation_nodes_cache_bake(selected=True), simulation_nodes_cache_delete,
         simulation_nodes_cache_calculate_to_frame}; NodesModifier.bake_target (PACKED|DISK), .bakes
```
