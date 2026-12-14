# Blenduh — Production Blender 5.x Agent Skill Specification (v2)

> **Mission:** Eliminate mediocre, plastic, box-primitive AI Blender renders by giving coding agents a verified, production-grade Blender 5.x skill: distilled studio craft knowledge, 6 custom Blender Python tools behind one ergonomic `import blenduh as B` API, unavoidable visual/numeric verification loops, and an honest 5-challenge A/B evaluation suite.

## Verified Runtime & Hard Blender 5.3.1 Facts

Empirically verified against **Blender 5.3.1** (`6dba84d904e6`, Python 3.13.13, Apple M4 Pro 20-core Metal GPU):
- **Primary target:** Blender 5.0+ (verified on 5.3.1). Fail loudly on `< 5.0` rather than shipping untested 4.x fallbacks.
- **Engines:** `'CYCLES'` (default for final/review; must call `prefs.refresh_devices()`, set `compute_device_type='METAL'` on macOS, `scene.cycles.device='GPU'`, `denoising_use_gpu=True`, `use_light_tree=True`, `use_adaptive_sampling=True`) and `'BLENDER_EEVEE'` (headless macOS Metal verified; `'BLENDER_EEVEE_NEXT'` is removed).
- **Sky texture:** `ShaderNodeTexSky.sky_type` ∈ `('MULTIPLE_SCATTERING', 'SINGLE_SCATTERING', 'PREETHAM', 'HOSEK_WILKIE')`; `'NISHITA'` and `.dust_density` are removed (use `.aerosol_density`). Calibrated exposure for scattering skies: midday `-4.3 EV`, golden hour (sun 5°) `-3.0 EV`, blue hour (sun -3°) `+2.0 EV`.
- **Compositor:** `scene.node_tree` and `CompositorNodeComposite` are removed; `scene.compositing_node_group` and `scene.use_nodes` emit 6.0 deprecation warnings. Use `scene.render.use_compositing = True` + `eff = scene.compositor_effects.new("BlenduhPost")` with `NodeGroupInput`/`NodeGroupOutput`, `ShaderNodeMix` (socket IDs `'Factor_Float'`, `'A_Color'`, `'B_Color'`, `'Result_Color'`), `CompositorNodeGlare` (socketized `Type='Bloom'`, `Strength=0.08–0.15`, `Threshold >= 0.95`), `CompositorNodeColorBalance` (socket IDs `'Color Lift'`/`'Color Offset'` etc.), `CompositorNodeImageCoordinates` (resolution-independent vignette).
- **Animation:** `action.fcurves` is removed. Use `bpy_extras.anim_utils.action_ensure_channelbag_for_slot(action, slot)` and ALWAYS bind `anim_data.action_slot = slot`. Batch all `keyframe_points.insert(...)` BEFORE modifying handles/interpolation (reallocation invalidates references).
- **Shader nodes:** `ShaderNodeTexMusgrave` is removed (`ShaderNodeTexNoise` replaces it); `Material.use_nodes` / `World.use_nodes` / `Light.use_nodes` emit deprecation warnings (new datablocks already have `node_tree`); `Principled BSDF` `Subsurface IOR` is unavailable unless `subsurface_method = 'RANDOM_WALK_SKIN'` is set first; `ShaderNodeMix` defaults `Factor = 1.0`.
- **Mesh / UV / GeoNodes:** `mesh.use_auto_smooth` is removed (use `mesh.shade_smooth()`, `mesh.set_sharp_from_angle()`, `Bevel(face_strength_mode='FSTR_AFFECTED')` + `WeightedNormal(keep_sharp=True, use_face_influence=True)`); `BooleanModifier.solver` ∈ `('EXACT', 'FLOAT', 'MANIFOLD')` (`MANIFOLD` outputs 0 faces on open shells!); `bm.loops.layers.uv.verify()` names `'Float2'` (always create `'UVMap'` explicitly); `bpy.ops.uv.cube_project` flips 50% of faces (use analytic right-handed box UV); `bpy.ops.uv.unwrap(method='MINIMUM_STRETCH')` (SLIM) is built in; `mesh.color_attributes` requires `'CORNER'` + `'FLOAT_COLOR'`; GeoNodes modifier inputs use `getattr(mod.properties.inputs, sock.identifier).value = val`; `transform_apply` requires explicit `location=False, rotation=False, scale=True`.
- **Headless CLI & Images:** Always pass `--background --factory-startup --python-exit-code 3` (plain `--python` exits 0 on exceptions!). Never use `img.save_render()` on already-sRGB tiles (double-applies AgX!). Composite contact sheets in `numpy` (top-down, flipped vertically `canvas[::-1]` into `bpy.data.images` + `img.filepath_raw` + `img.save()`), with a zero-dependency 5×7 bitmap font (OpenImageIO lacks FreeType, PIL is not bundled).

## Package Layout

```text
skills/blender-production/
├── SKILL.md                          # ~150-line crisp workflow, 10 hard rules, 5.x traps, routing table
├── references/                       # 7 focused, zero-fluff guides compiled from the 14 research tracks
│   ├── modeling.md                   # Form, topology, bevels, GeoNodes, UV-preserving sweeps
│   ├── materials.md                  # OpenPBR presets, procedural textures, weathering, roughness contrast
│   ├── lighting.md                   # Studio softboxes, scattering skies, exposure, light linking, EEVEE probes
│   ├── camera-render.md              # Lenses, framing, DOF, Cycles Metal / EEVEE, compositor & AgX
│   ├── animation-rigging.md          # Armatures, IK/poles, slotted actions, 12 principles, motion QA
│   ├── atmosphere-vfx.md             # Bounded volumes, god rays, water/puddles, physics, caustics, magma/glow
│   └── api-5x.md                     # Blender 5.x breaking changes & visual audit symptom matrix
├── tools/
│   ├── blender_cli.py                # Stdlib CLI: probe, run, review, deliver, accept, audit, api
│   └── blenduh/                      # One clean Python package: `import blenduh as B`
│       ├── __init__.py               # Flat ergonomic verb exports
│       ├── _compat.py                # Shared 5.3.1 runtime, verdicts, idempotency, numpy bitmap-font canvas
│       ├── geometry.py               # Tool 1: Smooth geometry, placement, arrays, organic fusion, geometry audit
│       ├── textures.py               # Tool 2: Metre-scaled procedural PBR patterns, wear/smudge/dust, UV grids
│       ├── materials.py              # Tool 3: Calibrated OpenPBR presets, lighting rigs, backdrops, compositor, audits
│       ├── uv_inspect.py             # Tool 4: Jacobian UV stretch/overlap/texel analyzer, SLIM unwrap, heatmaps
│       ├── camera.py                 # Tool 5: Auto-framing, tilt-shift, camera arcs, unified render/review/deliver
│       └── motion.py                 # Tool 6: Pivots, rigging, slotted-action authoring, motion/joint/BVH QA, filmstrips
└── templates/                        # Minimal, clean starter scripts (clearly disclosed in evals)
```

## Shared Verdict & Audit Contract

Every audit function (`audit_geometry`, `audit_materials`, `audit_lighting`, `analyze_uvs`, `analyze_motion`, `check_joint_integrity`, `check_ground_contact_and_clipping`, `analyze_render_image`) returns:

```python
{
    "ok": bool,          # True iff len(fails) == 0
    "fails": [           # Hard failures (non-zero exit in deliver)
        {"code": "GEO_FLOATING", "object": "Knob.003", "value": 0.0041, "limit": 0.001, "fix": "B.place(knob, on=body)"}
    ],
    "warns": [           # Actionable warnings
        {"code": "MAT_FLAT_ROUGHNESS", "object": "Body", "value": 0.50, "limit": "textured", "fix": "Add wear/roughness variation"}
    ],
    "stats": {...},      # Detailed numeric diagnostics (saved in report.json, NOT dumped to stdout)
}
```

### Stdout Verdict Block (`format_verdict_block`, ≤ 15 lines)
Printed at the end of every `review()` and `deliver()`:
```text
BLENDUH REVIEW out/pass1   2 FAIL  1 WARN   sheet: out/pass1/sheet.png
  FAIL GEO_FLOATING        Knob.003: 4.1 mm above Body (limit <= 1.0 mm) -> B.place(knob, on=body)
  FAIL IMG_SUBJECT_DARK    HERO p50 lum 0.07 (want 0.18..0.60)           -> increase key +1.5 stops
  WARN MAT_FLAT_ROUGHNESS  Body: constant roughness 0.50                 -> B.material(body, ..., wear=0.15)
NEXT: open out/pass1/sheet.png, read the 3-char token in the corner, then run:
      blender_cli.py accept out/pass1 <TOKEN> --defects "1. ...; 2. ...; 3. ..."
```

## Exact Module Interfaces (Contracts for Parallel Builders)

### `blenduh/_compat.py` (Foundation — built & verified first)
- `BLENDER_MIN_VERSION = (5, 0, 0)` + `check_blender_version()`
- `ensure_collection(name, parent=None) -> bpy.types.Collection`
- `remove_if_exists(name, kind="OBJECT"|"MESH"|"MATERIAL"|"LIGHT"|"CAMERA"|"ACTION"|"NODE_GROUP")` (idempotent reruns — never `.001`!)
- `link_to_collection(obj, collection_name="HERO")`
- `new_scene(engine="CYCLES", look="AgX - Medium High Contrast", exposure=0.0, fps=24, frame_start=1, frame_end=120, seed=42) -> dict` — wipes factory scene cleanly, sets metric units, creates `HERO`, `SET`, `LIGHTS`, `CAMERAS` collections, configures Cycles Metal/GPU + OIDN + Light Tree + AgX.
- `configure_render_engine(scene, engine="CYCLES", device="AUTO", quality="review", transparent=False) -> dict` — quality tiers: `"draft"` (`640x360`, 24 spp), `"review"` (`960x540`, 48 spp), `"final"` (`1920x1080`, 128 spp). Supports explicit overrides via optional `resolution=` / `samples=` kwargs only for internal/test harnesses.
- `configure_color_management(scene, view_transform="AgX", look="AgX - Medium High Contrast", exposure=0.0, gamma=1.0) -> dict`
- `ensure_material_nodes(mat) -> bpy.types.NodeTree` (zero deprecation warnings!)
- `get_bsdf(mat) -> bpy.types.ShaderNodeBsdfPrincipled`
- `set_bsdf_input(bsdf, name, value)` — raises `KeyError` with valid socket list on typo; warns/handles `Subsurface IOR` prerequisite!
- `mix_socket(mix_node, role)` — safe lookup for `ShaderNodeMix` (`'Factor_Float'`, `'A_Color'`, `'B_Color'`, `'Result_Color'`, `'A_Float'`, `'B_Float'`, `'Result_Float'`, `'A_Vector'`, `'B_Vector'`, `'Result_Vector'`). Always explicitly sets `Factor`!
- `set_gn_input(mod, socket_name, value)` — uses Blender 5.3.1 `getattr(mod.properties.inputs, sock.identifier).value = value`.
- `get_or_create_compositor_tree(scene, name="BlenduhPost") -> tuple[NodeTree, NodeGroupInput, NodeGroupOutput]` — uses zero-warning `scene.compositor_effects.new(name)` on 5.3+ (fallback `compositing_node_group` on 5.0–5.2).
- `get_or_create_channelbag(datablock, action_name=None)` — uses `bpy_extras.anim_utils.action_ensure_channelbag_for_slot`, explicitly assigns `action_slot`, reuses single layer/strip!
- `set_smooth_shading(obj, auto_smooth_angle_deg=None, weighted_normals=False)` — uses `mesh.shade_smooth()` / `mesh.set_sharp_from_angle(math.radians(...))` + `WeightedNormal` modifier.
- `apply_scale(obj)` — `transform_apply(location=False, rotation=False, scale=True, isolate_users=True)` via `temp_override`.
- `evaluated_world_bounds(objs) -> tuple[Vector, Vector]` — exact min/max world-space corners from evaluated depsgraph meshes!
- `parse_color(color) -> tuple[float, float, float, float]` — converts hex `#rrggbb` (sRGB → linear Rec.709!), 3-tuple or 4-tuple linear RGB into 4-tuple RGBA.
- **Verdict & Contact Sheet Helpers:**
  - `make_verdict(fails=None, warns=None, stats=None) -> dict`
  - `merge_verdicts(parts: dict[str, dict]) -> dict`
  - `format_verdict_block(title, verdict, sheet_path=None, token=None) -> str`
  - `generate_view_token(seed=None) -> str` (3 uppercase alphanumeric chars avoiding `0/O/1/I`)
  - `load_image_rgba_u8(path) -> np.ndarray` (top-down `(H, W, 4)` uint8 using `bpy.data.images` without double-AgX)
  - `save_rgba_u8_png(arr_u8, path)` (flips vertically `arr[::-1]`, converts to float `[0,1]`, saves via `img.filepath_raw` + `img.save()` — ZERO double-AgX!)
  - `draw_text_u8(canvas, text, x, y, color=(255,255,255,255), scale=2, bg=(0,0,0,190), pad=4)` (built-in pure-numpy 5×7 pixel bitmap font!)
  - `compose_grid(tiles, cols, tile_size=None, labels=None, token=None, header=None) -> np.ndarray`

### Tool 1: `blenduh/geometry.py`
- `rounded_box(name, size=(1,1,1), corner_radius=0.0, edge_bevel=0.01, bevel_segments=4, weighted_normals=True, collection="HERO")` (plus alias `create_beveled_box`)
- `chamfered_cylinder(name, radius=0.5, depth=1.0, segments=48, bevel_width=0.01, bevel_segments=3, knurl=0, knurl_depth=0.0008, weighted_normals=True, collection="HERO")`
- `lathe(name, profile_rz, segments=64, interpolate="CATMULL", samples_per_seg=8, sharp_indices=(), thickness=0.0, cap_bottom=True, cap_top=False, smooth=True, collection="HERO")` — Catmull-Rom spline resampling by arc length, watertight wall thickness, **arc-length parameterized UVs** (with clean seam at `u=0/1`, zero flipped faces, zero pole pinching), tagged `obj["blenduh_uv_authored"] = True`.
- `loft(name, rings, cyclic_u=True, cyclic_v=False, cap_ends=False, subdiv_levels=0, smooth=True, collection="HERO")` — arc-length UVs, tagged `blenduh_uv_authored = True`.
- `extrude_profile(name, outline_xy, depth=0.1, bevel_width=0.002, bevel_segments=3, weighted_normals=True, collection="HERO")`
- `pipe(name, points, radius=0.01, profile_segments=24, smooth_substeps=8, cap_ends=True, collection="HERO")` — Bishop rotation-minimizing frame sweep with **arc-length UVs** (zero twist, full `0..1` circumferential UV wrap!).
- `fuse_organic(name, objects, voxel_size=0.005, smooth_iterations=4, decimate_ratio=None, collection="HERO")` — voxel-remeshed smooth boolean union!
- `array(obj, count=4, step=(0.1, 0, 0), radial_axis=None, radial_radius=0.0, collection=None) -> list[Object]`
- `boolean_cut(target, cutter, operation="DIFFERENCE", solver="AUTO", bevel_width=0.0, apply=True, hide_cutter=True)` — auto-selects `'MANIFOLD'` only when both meshes are closed manifold solids, else `'EXACT'`!
- `place(obj, on=None, align="center", at=(0.0, 0.0), gap=0.0, against=None)` — exact evaluated world-space placement (`on="ground"` or `on=other_obj`) so parts rest cleanly with zero floating/clipping!
- `emboss_text(name, text, size=0.01, extrude=0.0004, bevel=0.0001, align_x="CENTER", align_y="CENTER", collection="HERO")`
- `add_edge_bevel_and_weighted_normals(obj, width=0.005, segments=3, angle_limit_deg=30.0)`
- `audit_geometry(targets=None, ground_z=0.0) -> dict` — structured verdict checking non-manifold, flipped normals, zero-area faces, unapplied/negative scale, razor-edge ratio (>30° unbeveled edges), primitive fingerprint, floating parts (`>1mm` above support/ground), and BVH interpenetration!

### Tool 2: `blenduh/textures.py`
- `add_mapping_coords(mat, coord_type="OBJECT", scale_m=0.1, rotation_deg=(0,0,0))` — takes `mat`, returns coordinate output socket (no node-editor x/y plumbing required!).
- `add_edge_wear_mask(mat, radius=0.015, ao_distance=0.12, noise_scale_m=0.05, strength=0.6)` — Cycles+EEVEE compatible `max(Bevel, AO_inside)` wear mask!
- `add_imperfections(mat, wear=0.0, smudge=0.0, dust=0.0, scale_m=0.1)` — universal procedural roughness smudges, edge wear, and top-facing Z-normal dust!
- `build_pbr_pattern(mat, pattern, **params)` — metre-calibrated multi-scale procedural PBR node networks:
  `brushed_metal`, `anodized_grain`, `ceramic_glaze`, `weathered_stone`, `concrete`, `wood_grain`, `woven_fabric`, `wet_surface`, `frosted_glass`, `obsidian_magma`, `uv_dot_grid`.

### Tool 3: `blenduh/materials.py` (Materials + Lighting + Backdrops + Compositor)
- `material(obj_or_name, preset, color=None, roughness=None, wear=0.0, smudge=0.0, dust=0.0, scale_m=None, **overrides) -> bpy.types.Material` (accepts either an Object/list-of-Objects to assign directly OR a material name string! Also provides `create_material(name, preset, **overrides)`).
  - Verified presets: `anodized_aluminum`, `brushed_steel`, `aged_brass`, `brushed_copper`, `mirror_chrome`, `painted_metal`, `glazed_ceramic`, `matte_plaster`, `concrete`, `weathered_stone`, `walnut_wood`, `linen_fabric`, `plastic_matte`, `plastic_gloss`, `rubber_matte`, `rubber_translucent`, `obsidian_gloss`, `clear_glass`, `frosted_glass`, `emissive`, `obsidian_magma`.
- `light_rig(preset, subject=None, key_azimuth=40.0, key_fill_stops=2.0, exposure_offset=0.0) -> dict` — presets: `softbox_product`, `dramatic_rim`, `window_light`, `daylight_arch`, `golden_hour`, `blue_hour`, `night_practical`. Auto-scales light sizes, distances, and wattages (`scale^2`) from `subject` bounds! Uses native 5.3.1 `use_temperature`/`temperature`, `obj.light_linking`, and calibrated scattering-sky exposures!
- `backdrop(kind="sweep", color="#14161a", size=None, subject=None, material_preset=None) -> bpy.types.Object` — curved studio cyclorama (`"sweep"`), `"table"`, `"terrace"`, `"ground"`.
- `compositor_post(scene=None, bloom=0.10, bloom_threshold=1.0, dispersion=0.002, vignette=0.12, contrast=0.0)` — zero-warning Blender 5.3.1 `scene.compositor_effects` post stack!
- `audit_materials(targets=None) -> dict` — per-material verdict (flat unmapped roughness on hero, illegal albedo bounds, intermediate metallic `0.1–0.9`, glass on zero-thickness mesh without `Thin Wall`, single-material hero warning).
- `audit_lighting(scene=None, subject=None) -> dict` — light count, zero-size hard-light warning, key/fill contrast check, exposure sanity.
- `render_calibration_sheet(preset_names, output_path, quality="review") -> dict` — CI/verification shaderball grid.

### Tool 4: `blenduh/uv_inspect.py`
- `analyze_uvs(obj, uv_layer=None, texture_size=2048, area_p95_limit=1.45, angle_p95_limit=1.45, overlap_pct_limit=1.0) -> dict` — vectorized 3×2 Jacobian singular values (`conformal` = $\sigma_{\max}/\sigma_{\min}$, `area_stretch` = $\max(r, 1/r)$, `blender_area_distortion` = $1 - \min(r, 1/r)$), flipped faces, zero-area faces, out-of-bounds `[0,1]`, numpy-rasterized overlap % & packing efficiency, texel density CV, structured `fails[]`/`warns[]`!
- `smart_unwrap_and_pack(obj, method="MINIMUM_STRETCH", angle_limit_deg=66.0, island_margin=0.015, respect_authored=True, iterations=10) -> dict` — applies scale safely, marks sharp-edge seams if none exist, runs SLIM `MINIMUM_STRETCH` (or `ANGLE_BASED` / `CONFORMAL` / `SMART_PROJECT`), packs + averages island scale, returns before/after metrics!
- `render_uv_diagnostic(obj, output_path, mode="BOTH", quality="draft", layout_2d_path=None) -> dict` — renders side-by-side **`COLOR_GRID`** checker + **`CORNER` `FLOAT_COLOR` Stretch Heatmap** (in `Standard` view transform, magenta = flipped/degenerate) + optional pure-numpy 2D UV layout PNG!

### Tool 5: `blenduh/camera.py` (Cinematography + Unified Render / Review / Deliver Owner)
- `camera(name="HeroCamera", lens_mm=85.0, fstop=None, sensor_width=36.0, architectural_shift=False)`
- `frame(cam, targets, azimuth_deg=35.0, elevation_deg=20.0, fill_ratio=0.72, rule_of_thirds=(0.0, 0.0), keep_above_ground=True, auto_dof=True, architectural_shift=False) -> dict` — aspect-exact `view_frame(scene)` FOV + 32-step monotonic bisection on evaluated vertices + safe thin-lens f-stop + optional 2-point vertical tilt-shift!
- `animate_camera(cam, target, keys=None, orbit_sweep_deg=None, elevation_deg=20.0, frame_start=1, frame_end=120, easing="EASE_IN_OUT", handheld=0.0)` — spherical-arc camera keyframes via Blender 5.3.1 slotted actions!
- `render(output_path, quality="review", camera=None, clay=False, engine=None, resolution=None, samples=None) -> dict` — single render owner returning render time + `analyze_render_image()` + hero mask metrics!
- `analyze_render_image(image_path, hero_mask_path=None) -> dict` — luminance percentiles (p05/p50/p95), clipped highlights %, crushed shadows %, saturation, contrast, hero fill ratio, border-touching check, hero-vs-background separation, structured verdict!
- `review(out_dir, targets=None, clay=False, quality="review", include_uv=False, include_motion=False) -> dict` — renders the **4-panel look-dev contact sheet** (Large Hero, Clay Hero, 100% Detail Crop, Elevated Overview) with burned-in labels + random **3-char view token**, runs geometry + material + lighting (+ optional UV/motion) + image audits, writes `out_dir/report.json`, prints the ≤ 15-line verdict block, returns full report!
- `deliver(out_dir, targets=None, quality="final", save_blend=True, render_mp4=False) -> dict` — renders final `final.png` (+ optional `animation.mp4`), saves `scene.blend`, runs full audit, writes `deliver_report.json`, prints verdict block!

### Tool 6: `blenduh/motion.py` (Rigging/Animation Authoring + Motion QA + Filmstrips)
- **Authoring:**
  - `set_pivot(obj, world_pos)`
  - `parent_at(child, parent, pivot=None, keep_transform=True)`
  - `key(obj, prop, frame_values, ease="EASE_IN_OUT", interpolation="BEZIER", index=-1)` (Blender 5.3.1 slotted action safe!)
  - `key_with_overshoot(obj, prop, frame_start, frame_end, start_val, end_val, overshoot_pct=0.08, settle_frames=8, index=-1)`
  - `stagger_keys(objs, prop, frame_values, offset_frames=3, ease="EASE_IN_OUT", index=-1)`
  - `make_armature_chain(name, joints, bone_names=None, ik_target=None, pole_target=None, collection="HERO")`
- **Auditing & Filmstrips:**
  - `analyze_motion(obj, frame_start=None, frame_end=None, fps=None) -> dict` — evaluated world-space speed, angular speed, acceleration, MAD-robust jerk pops, quaternion hemisphere continuity, rotation flips, constant-speed segments, dead frames, end-pose closure, simultaneous-key-ratio, structured verdicts!
  - `check_joint_integrity(joint_pairs, frame_start=None, frame_end=None, tolerance=0.002) -> dict` — verifies joint anchor distances remain constant across all frames!
  - `check_ground_contact_and_clipping(moving_objs, ground_z=0.0, static_objs=None, allow_pairs=None, frame_start=None, frame_end=None, tolerance=0.002) -> dict` — evaluated world-space vertices + world-space `BVHTree.FromPolygons` narrow-phase collision with adjacent-link allow-list!
  - `render_motion_filmstrip(scene, output_path, num_frames=8, frame_start=None, frame_end=None, focus_obj=None, quality="draft", include_sparkline=True) -> dict` — selects keyframes at speed extremes + beats, composites labeled filmstrip + pure-numpy speed sparkline + 3-char view token!
  - `render_mp4(scene, output_path, quality="review", frame_start=None, frame_end=None) -> dict` — sets `media_type='VIDEO'`, `file_format='FFMPEG'`, H.264/MPEG4 cleanly in Blender 5.3.1!

### Unified CLI: `skills/blender-production/tools/blender_cli.py`
Pure Python 3 stdlib CLI (auto-discovers `/Applications/Blender.app/Contents/MacOS/blender` or `blender` on `PATH`):
- `probe [--refresh]` — try-sets engines/view-transforms/Metal GPU, prints + caches environment JSON.
- `run <script.py> [--open in.blend] [--save out.blend] [-- ...script_args]` — runs with `--background --factory-startup --python-exit-code 3`, puts `tools/` on `PYTHONPATH`, filters noisy Blender startup lines while preserving `BLENDUH` verdict output & tracebacks.
- `review <scene.blend> --out <dir> [--clay] [--quality review]`
- `deliver <scene.blend> --out <dir> [--quality final]`
- `accept <out_dir> <token> --defects "1. ...; 2. ...; 3. ..."` — validates burned-in 3-char token against `report.json` and records 3 observed defects.
- `audit <scene.blend> --out <dir>` — runs full diagnostics on any arbitrary `.blend` scene.
- `api` — prints compact flat verb sheet generated directly from `blenduh` docstrings.
