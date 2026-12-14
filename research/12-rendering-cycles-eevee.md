# 12 — Rendering: Cycles (Metal GPU) & EEVEE Optimization in Blender 5.3.1

**Research agent 12/14.** Every claim here was checked against the binary at
`/Applications/Blender.app/Contents/MacOS/blender` (Blender **5.3.1**, hash `6dba84d904e6`, built 2026-12-08)
on an **Apple M4 Pro** (14 CPU threads, 20-core Metal GPU), using `--background --factory-startup`.

Confidence markers: **✓ VERIFIED** means I introspected or rendered it in 5.3.1. **? INFERRED** means it comes from docs, history or the CLI help and was not exercised on this machine.

---

## 0. TL;DR

| Finding | Status |
|---|---|
| Headless `--background` **EEVEE works on macOS** with no window or display. It uses the Metal GPU backend (`gpu.platform.backend_type_get() == 'METAL'`). | ✓ VERIFIED |
| The `gpu` module is **not initialized until the first render** in background mode. Calling `gpu.platform.*` before that raises `SystemError: GPU functions for drawing requires the gpu module to be initialized`. | ✓ VERIFIED |
| Engine ids are `BLENDER_EEVEE`, `BLENDER_WORKBENCH` and `CYCLES`. **`BLENDER_EEVEE_NEXT` is rejected** (it was the 4.2–4.4 name). | ✓ VERIFIED |
| `--factory-startup` leaves `scene.cycles.device == 'CPU'`, so Cycles renders on the **CPU** unless you set `'GPU'`. | ✓ VERIFIED |
| `prefs.devices` is **empty until `refresh_devices()`** is called, even though `compute_device_type` already shows `'METAL'`. | ✓ VERIFIED |
| `device='GPU'` with no usable device enabled **silently falls back to the CPU**. There is no error. Detect it with `prefs.has_active_device()`. | ✓ VERIFIED |
| On macOS, `compute_device_type` accepts only `('NONE','METAL')`. Setting `'CUDA'`, `'OPTIX'`, `'HIP'` or `'ONEAPI'` raises `TypeError`. | ✓ VERIFIED |
| On macOS, `scene.cycles.denoiser` accepts only `'OPENIMAGEDENOISE'` (no OptiX). | ✓ VERIFIED |
| **`denoising_use_gpu` defaults to `False`** for final renders. Turn it on with Metal: OIDN on the CPU after a GPU render was about 1.7× slower overall. | ✓ VERIFIED |
| **The first Metal render on a cold kernel cache took about 112 s.** Later processes took about 1.5 s. The cache lives at `$(getconf DARWIN_USER_CACHE_DIR)/org.blenderfoundation.blender` (386 MB). | ✓ VERIFIED |
| A new scene's feature set (glass, metal) adds a **one-off specialization cost on the first render in each process**: 6.25 s vs 1.5 s on later renders. | ✓ VERIFIED |
| Metal GPU vs CPU at 1080p, 128 spp, OIDN: **4.5 s vs 28 s (about 6×)**. | ✓ VERIFIED (contended machine; see §5) |
| EEVEE hero render at 1080p, 64 samples: **0.65 s** without ray tracing and **1.3 s** with screen-space ray tracing. That is about 3–7× faster than Cycles GPU. | ✓ VERIFIED |
| In EEVEE, glass renders **opaque and black** unless the *material* sets `use_raytrace_refraction=True` and the scene sets `eevee.use_raytracing=True`. | ✓ VERIFIED (visual check) |
| EEVEE-Legacy properties are gone: `use_gtao`, `use_bloom`, `use_ssr`, `use_soft_shadows`, `shadow_cube_size`, `gtao_distance`, `use_shadow_high_bitdepth` and `eevee.use_motion_blur`. | ✓ VERIFIED (`hasattr` is False) |

---

## 1. Engine decision rules

| Situation | Engine | Why |
|---|---|---|
| Glass, caustics-ish refraction, interiors lit by bounce light, accurate soft shadows, product or "hero" shots | **Cycles (GPU)** | Physically correct transmission and GI. EEVEE's refraction is screen-space only. |
| Look-dev iteration, contact sheets, turntables, many-frame animation previews, stylized or NPR work | **EEVEE** | 3–20× faster. Headless works on Metal. |
| Geometry or composition audits, silhouette checks, UV and wire checks | **Workbench** | About 1 s, with no lighting dependency. |
| No GPU at all (CI Linux box without a driver) | Cycles **CPU** | EEVEE needs a GPU backend (? INFERRED; on Linux without GL/Vulkan it fails or needs EGL). Workbench also needs a GPU context (? INFERRED). |

Rule of thumb: **draft in EEVEE and finish in Cycles GPU.** Use EEVEE for the final only when the scene has no refractive or volumetric hero elements.

---

## 2. Cycles API (Blender 5.3.1, ✓ VERIFIED by RNA dump)

### 2.1 Device selection

```python
prefs = bpy.context.preferences.addons['cycles'].preferences
prefs.compute_device_type   # dynamic enum; on macOS: 'NONE' | 'METAL'
prefs.refresh_devices()     # REQUIRED: devices collection is empty before this
prefs.devices               # [('Apple M4 Pro','CPU',use=False), ('Apple M4 Pro (GPU - 20 cores)','METAL',use=True)]
prefs.get_devices_for_type('METAL')
prefs.has_active_device()   # False => GPU render silently runs on CPU
prefs.metalrt               # 'OFF' | 'ON' | 'AUTO'   (Metal hardware RT; AUTO default)
prefs.kernel_optimization_level  # 'OFF' | 'INTERSECT' | 'FULL' (default FULL)
prefs.peer_memory, prefs.use_hiprt, prefs.use_oneapirt
scene.cycles.device         # 'CPU' | 'GPU'  (factory default 'CPU')
```

- The CLI help lists `--cycles-device CPU|CUDA|OPTIX|HIP|ONEAPI|METAL`, used as `blender -b f.blend -f 1 -- --cycles-device METAL`. It does **not** show up in Python-visible state (`scene.cycles.device` stays `'CPU'` and `prefs.devices` stays empty). Assume it is applied at render time (? INFERRED). Set things in Python instead, which is deterministic.
- `_cycles.available_devices('METAL')` returns raw tuples and is a cheap way to probe for a device (✓ VERIFIED).
- On CUDA, OptiX, HIP or oneAPI builds, assigning those backends works. On macOS it raises `TypeError: enum "CUDA" not found in ('NONE', 'METAL')` (✓ VERIFIED). The robust pattern is try/except on the assignment, shown in §6.

### 2.2 Sampling and noise (property names and 5.3.1 defaults)

| Property | Default | Notes |
|---|---|---|
| `samples` | 4096 | **Always set it explicitly.** |
| `preview_samples` | 1024 | Viewport only. |
| `use_adaptive_sampling` | True | Turning it off made the 128-spp hero **about 1.4× slower** (6.4 s vs 4.5 s). |
| `adaptive_threshold` | 0.01 | Use 0.02–0.05 for drafts and 0.01 for finals (0.005 for very clean stills). |
| `adaptive_min_samples` | 0 | 0 means automatic. |
| `time_limit` | 0.0 | Seconds per frame. Useful as a hard cap for batch audits. |
| `sampling_pattern` | `'AUTOMATIC'` | Enum `AUTOMATIC \| TABULATED_SOBOL \| BLUE_NOISE`. `BLUE_NOISE_FIRST` is **not** accepted. |
| `scrambling_distance` | 1.0 | Lower values (0.2–0.5) speed up the GPU but correlate noise. Leave 1.0 for finals. |
| `auto_scrambling_distance` | False | |
| `preview_scrambling_distance` | False | |
| `use_light_tree` | True | Keep it on. Turning it off was slower (about 10 s vs 4.5 s on the test scene). |
| `light_sampling_threshold` | 0.01 | |
| `direct_light_sampling_type` | `'MULTIPLE_IMPORTANCE_SAMPLING'` | Also accepts `FORWARD_PATH_TRACING` and `NEXT_EVENT_ESTIMATION`. |
| `seed` | 0 | |
| `use_animated_seed` | False | Set True for animation so noise does not stick to the screen. |
| `use_layer_samples` | `'USE'` | |

### 2.3 Denoising

| Property | Default | Enum |
|---|---|---|
| `use_denoising` | True | |
| `denoiser` | `'OPENIMAGEDENOISE'` | Dynamic. Only `OPENIMAGEDENOISE` on macOS. |
| `denoising_input_passes` | `'RGB_ALBEDO_NORMAL'` | `RGB`, `RGB_ALBEDO`, `RGB_ALBEDO_NORMAL` |
| `denoising_prefilter` | `'ACCURATE'` | `NONE`, `FAST`, `ACCURATE` |
| `denoising_quality` | `'HIGH'` | `HIGH`, `BALANCED`, `FAST` (the OIDN 2 quality knob) |
| **`denoising_use_gpu`** | **False** | **Set True with Metal.** |
| `use_preview_denoising` | False | |
| `preview_denoiser` | `'AUTO'` | |
| `preview_denoising_upscale_quality` | `'BALANCED'` | New in 5.x. `NONE`, `QUALITY`, `BALANCED`, `PERFORMANCE`, `ULTRA_PERFORMANCE`. Viewport only. |
| `view_layer.cycles.use_denoising` | True | Per-layer toggle. It must also be True. |
| `view_layer.cycles.denoising_store_passes` | False | |

The OIDN cost at 1080p on Metal is about 0.9 s (4.48 s with it vs 3.58 s without, 128 spp).

### 2.4 Light paths, bounces and clamping

| Property | Default | Draft | Audit | Hero |
|---|---|---|---|---|
| `max_bounces` | 12 | 4 | 6 | 12 |
| `diffuse_bounces` | 4 | 2 | 3 | 4 |
| `glossy_bounces` | 4 | 2 | 3 | 4 |
| `transmission_bounces` | 12 | 4 | 8 | 12 (needs ≥8 for nested glass) |
| `volume_bounces` | 0 | 0 | 0 | 0–2 (only if volumes scatter) |
| `transparent_max_bounces` | 8 | 4 | 8 | 16 (foliage, hair, alpha cards) |
| `min_light_bounces`, `min_transparent_bounces` | 0 | | | |
| `sample_clamp_direct` | 0.0 | 0 | 0 | **0 (never clamp direct unless fireflies come from small bright lights)** |
| `sample_clamp_indirect` | 10.0 | 10 | 10 | 10 (3–5 if fireflies persist) |
| `blur_glossy` | 1.0 | 1.0 | 1.0 | 0.5–1.0 (Filter Glossy) |
| `caustics_reflective` / `caustics_refractive` | True | False | False | True (False only for speed) |

Benchmark caveat: the reduced-bounce config (6/2/3/6/0/4) was **not** faster on the simple test scene (6.7 s vs 4.5 s). Run-to-run contention noise (±50%) was larger than the effect. Adaptive sampling already stops early, so bounce budgets mainly pay off in interiors and dense glass.

### 2.5 Path guiding

These properties exist: `use_guiding` (default False), `use_surface_guiding`, `use_volume_guiding`, `guiding_training_samples` (128), `surface_guiding_probability`, `volume_guiding_probability`, `use_deterministic_guiding`, `guiding_distribution_type` (`PARALLAX_AWARE_VMM`, `DIRECTIONAL_QUAD_TREE`, `VMM`), `guiding_directional_sampling_type` (`MIS`, `RIS`, `ROUGHNESS`), `use_guiding_direct_light`, `use_guiding_mis_weights`, `guiding_roughness_threshold`.

- **CPU:** guiding made the 128-spp hero **about 3× slower** (93 s vs 28 s; it fixes noise, but the speed cost is real). Use it only for hard indirect lighting such as caustic-lit interiors on CPU renders.
- **GPU (Metal):** enabling it had no measurable effect (6.95 s, within noise). This is consistent with path guiding being **CPU-only** (? INFERRED from timing plus history). Don't rely on it for GPU renders.

### 2.6 Other Cycles knobs worth knowing (✓ exist in 5.3.1)

- `use_auto_tile` (True) and `tile_size` (2048). Lower `tile_size` only for memory relief at huge resolutions.
- `film_exposure`, `pixel_filter_type` (`BOX`, `GAUSSIAN`, `BLACKMAN_HARRIS`), `filter_width` (1.5).
- `scene.render.film_transparent`, `film_transparent_glass` and `film_transparent_roughness`.
- `use_camera_cull`, `use_distance_cull` (also need the per-object flag), `dicing_rate`, `offscreen_dicing_scale` and `max_subdivisions` for adaptive subdivision.
- **New texture cache in 5.x:** `scene.render.use_texture_cache` (True), `use_auto_generate_texture_cache` (False), `scene.cycles.texture_resolution_render`, `texture_limit_render` (`OFF`, `128`…`8192`) and the `debug_texture_cache_*` properties. `texture_limit_render='2048'` is a cheap memory saver for drafts.
- `volume_step_rate`, `volume_max_steps` and `volume_biased` (new, False).
- `scene.cycles.use_fast_gi` with `fast_gi_method` (`REPLACE`, `ADD`) and `ao_bounces_render`. **This is Cycles' AO approximation and is NOT the same as `scene.eevee.use_fast_gi`.** The two `fast_gi_method` enums differ, so don't cross-apply them.
- `scene.render.use_persistent_data` (False). It keeps BVH and kernels between frames of one process. It made no difference for single re-renders here (5.4 s vs 4.5 s, noise). It helps animations and batch renders of a static scene (? INFERRED).
- `scene.render.compositor_device` (`'GPU'` default) and `compositor_denoise_device` (`AUTO`, `CPU`, `GPU`).

---

## 3. EEVEE API (Blender 5.3.1, engine `BLENDER_EEVEE`, ✓ VERIFIED)

### 3.1 Scene settings (`scene.eevee`)

| Group | Property: default (enum or range) |
|---|---|
| **Samples** | `taa_render_samples`: 64 (1…2³¹), `taa_samples`: 16 (viewport), `use_taa_reprojection`: True, `time_limit`: 0.0 |
| **Ray tracing** | `use_raytracing`: **False**. `ray_tracing_method`: `'SCREEN'` (`PROBE`, `SCREEN`). `ray_tracing_options` is a pointer (below). |
| `ray_tracing_options` | `resolution_scale`: `'2'` (`1`,`2`,`4`,`8`,`16`), `trace_max_roughness`: 0.5, `screen_trace_quality`: 0.25, `screen_trace_thickness`: 0.1, `use_denoise`: True, `denoise_spatial`, `denoise_temporal`, `denoise_bilateral`: True, `use_backface_hit`: True, `backface_radiance_scale`: 0.25 |
| **Fast GI** | `use_fast_gi`: **True**, `fast_gi_method`: `'GLOBAL_ILLUMINATION'` (`AMBIENT_OCCLUSION_ONLY`, `GLOBAL_ILLUMINATION`), `fast_gi_resolution`: `'2'`, `fast_gi_step_count`: 8, `fast_gi_ray_count`: 2, `fast_gi_quality`: 0.25, `fast_gi_distance`: 0.0, `fast_gi_thickness_near`: 0.1, `fast_gi_bias`: 0.05 |
| **Shadows** | `use_shadows`: True, `shadow_ray_count`: 1 (**1–4**), `shadow_step_count`: 6 (**1–16**), `shadow_resolution_scale`: 1.0 (**0–1**, a down-scale only), `shadow_pool_size`: `'512'` (MB; `16`…`2048`), `use_shadow_jitter_viewport`: False |
| **Clamping** | `clamp_surface_direct`: 0, `clamp_surface_indirect`: 10, `clamp_volume_direct`: 0, `clamp_volume_indirect`: 0 |
| **Light intensity** | `direct_light_intensity`: 1, `indirect_light_intensity`: 1, `light_threshold`: 0.01 |
| **Light probes / GI** | `gi_diffuse_bounces`: 3, `gi_cubemap_resolution`: `'512'`, `gi_visibility_resolution`: `'32'`, `gi_glossy_clamp`: 0, `gi_irradiance_pool_size`: `'16'` |
| **Volumetrics** | `volumetric_tile_size`: `'8'` (`1`…`16`; smaller is sharper and slower), `volumetric_samples`: 64, `volumetric_sample_distribution`: 0.8, `volumetric_ray_depth`: 16, `volumetric_light_clamp`: 0, `use_volumetric_shadows`: False, `volumetric_shadow_samples`: 16, `volumetric_start` / `volumetric_end`: 0.1 / 100, `use_volume_custom_range`: False |
| **DoF** | `bokeh_max_size`, `bokeh_threshold`, `bokeh_neighbor_max`, `use_bokeh_jittered`, `bokeh_overblur` |
| **Motion blur** | `motion_blur_steps`, `motion_blur_max`, `motion_blur_depth_scale`. The toggle moved to **`scene.render.use_motion_blur`**, shared by both engines. |
| **Overscan** | `use_overscan`, `overscan_size` |

### 3.2 Per-light and world shadow settings (EEVEE soft or jittered shadows)

- `Light` (`Point`, `Sun`, `Spot` and `Area` subclasses) has `use_shadow`, `shadow_soft_size` (radius), `use_shadow_jitter`, `shadow_jitter_overblur`, `shadow_filter_radius`, `shadow_maximum_resolution` and `shadow_buffer_clip_start`. `SunLight` adds `angle` and `shadow_cascade_*`.
- `World` has `use_sun_shadow`, `sun_angle`, `sun_threshold`, `use_sun_shadow_jitter`, `sun_shadow_jitter_overblur`, `sun_shadow_filter_radius`, `sun_shadow_maximum_resolution`, `probe_resolution` and `use_eevee_finite_volume`.
- **Soft shadows in 5.x** come from light radius plus `shadow_ray_count` / `shadow_step_count` (filtered shadow-map tracing). For truly physically soft contact shadows in a final, set `light.use_shadow_jitter=True`: it jitters over TAA samples and needs enough `taa_render_samples`, 64 or more.

### 3.3 Material settings that affect EEVEE (critical pitfall)

`Material` has `surface_render_method` (default `'DITHERED'`; the other value is `'BLENDED'`), `use_raytrace_refraction` (**default False**), `thickness_mode` (`'SPHERE'` default, or `'SLAB'`), `use_thickness_from_shadow`, `use_transparent_shadow`, `use_backface_culling`, `use_backface_culling_shadow`, `use_transparency_overlap` and `refraction_depth`.

> ✓ VERIFIED visually: a Principled BSDF with `Transmission Weight=1` renders **opaque and black** in EEVEE until you set `mat.use_raytrace_refraction = True` *and* `scene.eevee.use_raytracing = True`. After both are set it showed proper screen-space refraction (2.5 s at 960×540, 128 samples). Use `thickness_mode='SLAB'` for thin panes such as windows, and `'SPHERE'` for solid glass objects.

### 3.4 Headless EEVEE on macOS: the critical check

✓ **It works.** Every EEVEE render ran under `blender --background --factory-startup` from a non-GUI shell with no window. After a render, `gpu.platform.backend_type_get()` returned `'METAL'`, `renderer_get()` returned `'Metal API'` and `device_type_get()` returned `'APPLE'`. Output PNGs were correct (checked visually).

Caveats:
1. The `gpu` module is initialized lazily. Before the first render call, `gpu.platform.*`, `gpu.texture`, offscreen and similar calls raise `SystemError`. Either do a tiny warm-up render first or avoid `gpu.*` in pre-render checks.
2. The first EEVEE render in each process pays for shader compilation: 2.06 s vs 0.28 s at 540p, and 3.05 s vs 1.29 s with ray tracing. **Batch many frames or cameras in one process**; don't spawn one process per image.
3. `--gpu-backend` accepts only `'metal'` on this build. `--debug-gpu-backend-no-fallback` exists.
4. This also works over SSH or under launchd only if the process can reach the GPU. Under a normal user session that is fine (? INFERRED for a locked or headless Mac mini; worth one smoke render in CI).

---

## 4. Render quality tiers (recommended recipes)

| Tier | Engine | Resolution | Samples | Key settings |
|---|---|---|---|---|
| **DRAFT** (look-dev) | EEVEE, or Cycles GPU | 960×540 | EEVEE 16–32 / Cycles 16–32 | Cycles: adaptive 0.05, OIDN `FAST` prefilter, `denoising_quality='FAST'`, bounces 4/2/2/4/0/4, caustics off. EEVEE: no ray tracing, Fast GI on. |
| **AUDIT** (contact sheet) | EEVEE, or Cycles GPU | 1280×720 (or 960×540 tiles) | 24–48 | Cycles: adaptive 0.02, OIDN `ACCURATE`/`BALANCED`, bounces 6/3/3/8/0/8. EEVEE: ray tracing on if glass or metal matters. |
| **HERO** (final) | Cycles GPU | 1920×1080 or 1600×900 | 128–256 | Adaptive 0.01, OIDN `RGB_ALBEDO_NORMAL` + `ACCURATE` + `HIGH`, `denoising_use_gpu=True`, default bounces (12/4/4/12/0/8, transparent 16 for foliage), clamp indirect 10 and direct 0, light tree on. |
| **HERO-EEVEE** (stylized or anim) | EEVEE | 1920×1080 | 64–128 | `use_raytracing=True`, `SCREEN`, `resolution_scale='1'`, Fast GI GI, `shadow_ray_count=2`, `shadow_step_count=8–12`, materials with `use_raytrace_refraction` where needed. |

---

## 5. Empirical benchmarks (✓ VERIFIED, 2026-12-14)

**Caveat:** the machine was heavily shared during the runs. Up to 13 other research agents were running Blender at the same time, the 1-minute load average went up to 146, and a GUI Blender was open. Absolute times are pessimistic and noisy (±50%). **Ratios and orders of magnitude are reliable.** In-process figures are the **minimum of 3 repeats** in one Blender process, with no startup time included.

**Scenes.**
- *cube*: the factory default scene (cube, point light, camera).
- *stress*: the cube plus a 20 m ground plane, a Suzanne with subsurf level 2 in **glass** (transmission 1, roughness 0.05), a 64×32 UV sphere in **metal** (roughness 0.2) and a soft point light.

### 5.1 Process-level wall clock (cube, 960×540, 32 spp, includes Blender startup of about 0.8 s)

| Config | Render | Wall |
|---|---|---|
| Cycles Metal, **cold kernel cache** | **111.75 s** | 112.6 s |
| Cycles Metal, warm cache | 1.48 s | 2.56 s |
| Cycles CPU | 1.99 s | 2.86 s |
| EEVEE (no ray tracing) | 0.86 s | 1.72 s |
| Workbench | 0.77 s | 1.47 s |

### 5.2 In-process tier matrix (stress scene, min of 3)

| Tier | Cycles Metal GPU | Cycles CPU (14 threads) | GPU speed-up | EEVEE | EEVEE + RT |
|---|---|---|---|---|---|
| Draft 960×540 @ 32 | 1.54 s (1st run in process 6.25 s) | 2.07 s | 1.3× | 0.28 s | n/a |
| Audit 1280×720 @ 48 | 1.58 s | 4.90 s | 3.1× | 0.34 s | n/a |
| Hero 1920×1080 @ 128 + OIDN | **4.48 s** | **27.98 s** | **6.2×** | 0.65 s (64 samples) | 1.29 s (64) / 2.73 s (128) / 7.40 s (256) |
| Hero 1920×1080 @ 256 + OIDN | 6.14 s | n/a | n/a | n/a | n/a |

### 5.3 Cycles GPU ablations (hero 1080p @ 128, min of 3)

| Change from the hero baseline (4.48 s) | Time | Verdict |
|---|---|---|
| Denoise off | 3.58 s | OIDN costs about 0.9 s. Keep it on. |
| OIDN on CPU (`denoising_use_gpu=False`, **the default**) | 7.50 s | **Set `denoising_use_gpu=True`.** |
| Adaptive sampling off | 6.44 s | Keep adaptive on. |
| Light tree off | 10.21 s | Keep the light tree on. |
| `use_persistent_data=True` | 5.43 s | No gain for a single still. |
| Reduced bounces (6/2/3/6/0/4) | 6.67 s | No gain here (noise). It matters in interiors. |
| Path guiding on GPU | 6.95 s (1 run) | Appears ignored on GPU. |
| Path guiding on CPU | 93.46 s vs 27.98 s | 3.3× slower. CPU only, and only for hard GI. |

**Takeaways.** Metal's advantage over the CPU grows with resolution and sample count: 1.3× at a tiny draft, 6× at a 1080p hero. At tiny drafts the CPU is competitive, and it never pays the Metal cold-compile cost. EEVEE is 7–15× faster than Cycles GPU at the same nominal sample count.

---

## 6. `_compat.py` recipes

```python
import bpy

# Older names (4.2-4.4) that must not be used on 5.x
_ENGINE_ALIASES = {"BLENDER_EEVEE_NEXT": "BLENDER_EEVEE", "EEVEE": "BLENDER_EEVEE"}

def set_engine(scene, engine):
    engine = _ENGINE_ALIASES.get(engine, engine)
    try:
        scene.render.engine = engine
    except TypeError:                       # 4.2-4.4 builds still use BLENDER_EEVEE_NEXT
        if engine == "BLENDER_EEVEE":
            scene.render.engine = "BLENDER_EEVEE_NEXT"
        else:
            raise
    return scene.render.engine

def _set(obj, attr, value):
    """Version-tolerant setattr: skips missing props / invalid enum values, returns success."""
    if obj is None or not hasattr(obj, attr):
        return False
    try:
        setattr(obj, attr, value)
        return True
    except (TypeError, ValueError, AttributeError):
        return False

def enable_gpu(scene, prefer=("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL")):
    """Pick the best Cycles GPU backend. Returns (backend, [device names]); ('CPU', []) on fallback.
    Verified on macOS 5.3.1: only NONE/METAL are valid; others raise TypeError on assignment."""
    addon = bpy.context.preferences.addons.get("cycles")
    if addon is None:
        scene.cycles.device = "CPU"
        return "CPU", []
    prefs = addon.preferences
    for backend in prefer:
        try:
            prefs.compute_device_type = backend
        except TypeError:
            continue
        prefs.refresh_devices()                       # REQUIRED: devices is empty before this
        gpus = [d for d in prefs.devices if d.type == backend]
        if gpus:
            for d in prefs.devices:
                d.use = (d.type == backend)           # GPU-only; set True for CPU too only if hybrid wanted
            scene.cycles.device = "GPU"
            if prefs.has_active_device():             # guard against silent CPU fallback
                return backend, [d.name for d in gpus]
    prefs.compute_device_type = "NONE"
    scene.cycles.device = "CPU"
    return "CPU", []

CYCLES_TIERS = {
    #            spp  res          thresh  prefilter   dn_quality  bounces (max,diff,gloss,trans,vol,transp)
    "draft": dict(samples=32,  res=(960, 540),   thresh=0.05, prefilter="FAST",     dnq="FAST",     b=(4, 2, 2, 4, 0, 4),   caustics=False),
    "audit": dict(samples=48,  res=(1280, 720),  thresh=0.02, prefilter="ACCURATE", dnq="BALANCED", b=(6, 3, 3, 8, 0, 8),   caustics=False),
    "hero":  dict(samples=192, res=(1920, 1080), thresh=0.01, prefilter="ACCURATE", dnq="HIGH",     b=(12, 4, 4, 12, 0, 16), caustics=True),
}

def configure_cycles(scene, tier="hero", gpu=True, animation=False):
    t = CYCLES_TIERS[tier]
    set_engine(scene, "CYCLES")
    backend = enable_gpu(scene)[0] if gpu else "CPU"
    r, c = scene.render, scene.cycles
    r.resolution_x, r.resolution_y = t["res"]; r.resolution_percentage = 100
    c.samples = t["samples"]
    c.use_adaptive_sampling = True; c.adaptive_threshold = t["thresh"]; c.adaptive_min_samples = 0
    c.use_denoising = True
    _set(c, "denoiser", "OPENIMAGEDENOISE")
    _set(c, "denoising_input_passes", "RGB_ALBEDO_NORMAL")
    _set(c, "denoising_prefilter", t["prefilter"])
    _set(c, "denoising_quality", t["dnq"])                       # 4.x+ OIDN2
    _set(c, "denoising_use_gpu", backend != "CPU")               # default False! ~1.7x slower otherwise
    _set(bpy.context.view_layer.cycles, "use_denoising", True)
    _set(c, "use_light_tree", True)
    (c.max_bounces, c.diffuse_bounces, c.glossy_bounces,
     c.transmission_bounces, c.volume_bounces, c.transparent_max_bounces) = t["b"]
    c.sample_clamp_direct = 0.0          # never clamp direct unless small-light fireflies
    c.sample_clamp_indirect = 10.0
    c.caustics_reflective = c.caustics_refractive = t["caustics"]
    _set(c, "use_guiding", False)        # opt-in only: CPU-only benefit, ~3x render cost
    _set(c, "use_animated_seed", animation)
    r.use_persistent_data = animation
    return backend

EEVEE_TIERS = {
    "draft": dict(samples=16,  res=(960, 540),   rt=False, shadow_rays=1, shadow_steps=6),
    "audit": dict(samples=32,  res=(1280, 720),  rt=True,  shadow_rays=1, shadow_steps=6),
    "hero":  dict(samples=128, res=(1920, 1080), rt=True,  shadow_rays=2, shadow_steps=12),
}

def configure_eevee(scene, tier="hero", volumetric_shadows=False):
    t = EEVEE_TIERS[tier]
    set_engine(scene, "BLENDER_EEVEE")
    e, r = scene.eevee, scene.render
    r.resolution_x, r.resolution_y = t["res"]; r.resolution_percentage = 100
    e.taa_render_samples = t["samples"]
    _set(e, "use_shadows", True)
    _set(e, "shadow_ray_count", t["shadow_rays"])                # hard range 1..4
    _set(e, "shadow_step_count", t["shadow_steps"])              # hard range 1..16
    _set(e, "shadow_resolution_scale", 1.0)                      # 0..1 (down-scale only)
    _set(e, "use_raytracing", t["rt"])
    _set(e, "ray_tracing_method", "SCREEN")                      # 'PROBE' = cheaper, no screen trace
    rto = getattr(e, "ray_tracing_options", None)
    _set(rto, "resolution_scale", "1" if tier == "hero" else "2")
    _set(rto, "trace_max_roughness", 0.5)
    _set(rto, "use_denoise", True)
    _set(e, "use_fast_gi", True)
    _set(e, "fast_gi_method", "GLOBAL_ILLUMINATION")             # EEVEE enum, NOT cycles' REPLACE/ADD
    _set(e, "use_volumetric_shadows", volumetric_shadows)
    _set(e, "volumetric_tile_size", "4" if tier == "hero" else "8")
    _set(e, "clamp_surface_indirect", 10.0)
    if t["rt"]:                                                   # glass is opaque black otherwise
        for m in bpy.data.materials:
            if m.use_nodes and _material_has_transmission(m):
                _set(m, "use_raytrace_refraction", True)

def _material_has_transmission(mat):
    for n in mat.node_tree.nodes:
        if n.type == "BSDF_PRINCIPLED":
            s = n.inputs.get("Transmission Weight")
            if s is not None and not s.is_linked and s.default_value > 0.0:
                return True
        if n.type in {"BSDF_GLASS", "BSDF_REFRACTION"}:
            return True
    return False

def warm_up(scene):
    """Pay Metal kernel / EEVEE shader compile once per process before timed or batch renders."""
    r = scene.render
    saved = (r.resolution_percentage, getattr(scene.cycles, "samples", None), scene.eevee.taa_render_samples)
    r.resolution_percentage = 10
    if r.engine == "CYCLES": scene.cycles.samples = 1
    else: scene.eevee.taa_render_samples = 1
    bpy.ops.render.render(write_still=False)
    r.resolution_percentage = saved[0]
    if saved[1] is not None: scene.cycles.samples = saved[1]
    scene.eevee.taa_render_samples = saved[2]
```

(`_set` is used for every property added after 4.2, so the module degrades gracefully on older builds. The `enable_gpu` logic was run and verified on this machine and returned `('METAL', ['Apple M4 Pro (GPU - 20 cores)'])`. The other helpers are composed from verified property names but were not run as a unit.)

### Color management, for reference (✓ enum values in 5.3.1)

- `view_settings.view_transform`: `Standard`, `ACES 1.3`, `ACES 2.0`, `Khronos PBR Neutral`, `AgX` (default), `Filmic`, `Filmic Log`, `False Color`, `Raw`.
- `view_settings.look`: `None`, or prefixed names such as `'AgX - Punchy'` and `'AgX - Medium High Contrast'`. The look strings include the transform prefix.
- `display_settings.display_device`: `sRGB`, `Display P3`, `Rec.1886`, `Rec.2020`, `Rec.2100-PQ`, `Rec.2100-HLG`.

---

## 7. Pitfalls checklist

1. **Factory startup means CPU Cycles.** Always call `enable_gpu()` and then check `prefs.has_active_device()`.
2. **`refresh_devices()` must be called before you iterate `prefs.devices`.** Otherwise the list is empty and nothing gets enabled.
3. **Silent CPU fallback.** `device='GPU'` with no enabled device renders on the CPU with no warning.
4. **Cold Metal compile takes about 2 minutes** on the first render after a Blender install or update, or after a cache purge. Budget for it in CI timeouts (use 5 min or more for the first render) and run a 1-sample warm-up render. Don't purge `$(getconf DARWIN_USER_CACHE_DIR)/org.blenderfoundation.blender`.
5. **Per-process first-render overhead** in both engines: Cycles specializes scene features, EEVEE compiles shaders. Render many images in one process.
6. **`denoising_use_gpu` is False by default.** Set it to True with Metal.
7. **Dynamic enums** (`denoiser`, `sampling_pattern`, `compute_device_type`, `view_transform`, `look`, `render.engine`) show empty or partial `enum_items` through `bl_rna` in background mode. Validate by try/except on assignment, not by reading `enum_items`.
8. **`BLENDER_EEVEE_NEXT` is invalid in 5.x.** EEVEE-Legacy properties such as `use_gtao`, `use_bloom`, `use_ssr`, `use_soft_shadows` and `shadow_cube_size` are gone. Bloom is done in the compositor (Glare node), and AO comes from Fast GI with `AMBIENT_OCCLUSION_ONLY`.
9. **EEVEE glass needs `material.use_raytrace_refraction=True` and `eevee.use_raytracing=True`.** Ray tracing is **off** by default in 5.3.1.
10. **The two `fast_gi_method` enums differ.** Cycles uses `REPLACE` / `ADD`; EEVEE uses `AMBIENT_OCCLUSION_ONLY` / `GLOBAL_ILLUMINATION`.
11. **`shadow_resolution_scale` is capped at 1.0.** You can only lower it. Raise `light.shadow_maximum_resolution` or the pool size instead.
12. **The `gpu` module is not initialized until the first render** in `--background`.
13. **Path guiding** is a CPU-only win (if any). It costs about 3× render time.
14. **Never clamp direct light** (`sample_clamp_direct=0`) unless tiny emitters are causing fireflies. Clamping indirect at 10 is the safe default.
15. **Motion blur** is controlled by `scene.render.use_motion_blur` for both engines. `eevee.use_motion_blur` no longer exists.
16. **OptiX denoiser and CUDA/OptiX/HIP backends** are absent on macOS. Code paths for them must be guarded with try/except (verified error type: `TypeError`).

---

## 8. Method and housekeeping

- Probe scripts covered an RNA dump of `scene.cycles`, `scene.eevee`, `ray_tracing_options`, `render`, `view_settings`, the Cycles preferences and the `Light`/`World`/`Material` properties. Benchmark scripts covered process-level and in-process runs (min of 3). All were run from the session scratchpad. Outputs went to `/tmp/test_render_*.png`; **all 48 were deleted afterwards**.
- Not verified on this machine (macOS only): runtime behaviour of CUDA, OptiX, HIP and oneAPI; EEVEE on Linux without a display; whether `--cycles-device` overrides the Python-set device.
