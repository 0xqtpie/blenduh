# Blender 5.3.1 API Traps & Visual Audit

> **TL;DR**
> 1. Most LLM Blender priors are 3.6/4.x. The 25 traps below either crash or, worse, silently do nothing. Route around them with blenduh verbs, which already use the 5.3.1 paths.
> 2. Always run headless Blender with `--python-exit-code` (blender_cli does): without it a traceback exits 0 and a crashed build reads as success.
> 3. Never "fix" a crash by deleting the ambitious part. Look up the dead call here and use the live one.
> 4. Numbers catch broken; eyes judge good. Open `sheet.png`, name three visible defects, and fix the worst one per pass.
> 5. Fix order: **proportion → contact → silhouette → value/lighting → material → detail → post**. No material polish on broken geometry.

## 1. Dead legacy API → verified 5.3.1 API

| # | Dead (3.6 / 4.x) | Failure | Live in 5.3.1 |
|---|---|---|---|
| 1 | `render.engine = 'BLENDER_EEVEE_NEXT'` | `TypeError` | `'BLENDER_EEVEE'` (also `'CYCLES'`, `'BLENDER_WORKBENCH'`) |
| 2 | `eevee.use_bloom / use_gtao / use_ssr / use_soft_shadows / shadow_cube_size` | `AttributeError` | Glare in compositor (`B.compositor_post`), Fast GI, `eevee.use_raytracing = True` |
| 3 | `action.fcurves`, `action.groups`, `action.id_root` | `AttributeError` | `action.layers[0].strips[0].channelbag(slot).fcurves`; `B.get_or_create_channelbag(obj)` |
| 4 | `obj.animation_data.action = act` alone | **silent**: no animation | also `anim_data.action_slot = slot` (`B.key` does both) |
| 5 | `scene.node_tree`, `scene.use_nodes` | `AttributeError` / deprecated | `scene.compositor_effects.new(name)` + `CompositorNodeTree`; `B.get_or_create_compositor_tree()` |
| 6 | `CompositorNodeComposite`, `CompositorNodeMixRGB`, `Math`, `MapRange`, `ValToRGB`, `SunBeams` | "undefined" | `NodeGroupOutput` + `Image` interface socket; `ShaderNodeMix/Math/MapRange/ValToRGB`; Glare `Type="Sun Beams"` |
| 7 | `glare.glare_type = 'FOG_GLOW'`, `glare.mix`, `cb.correction_method` | `AttributeError` | input sockets with Title-Case menus: `inputs["Type"].default_value = "Fog Glow"`; Glare `Strength` 0–1 |
| 8 | `cb.inputs["Lift"]` on ColorBalance (also Mix, Glare kernels) | **silent**: scalar `Base Lift` | by identifier: `B.socket_by_id(cb, "Color Lift")` |
| 9 | `gn_mod["Socket_2"] = v` | `TypeError` (no IDProperties) | `mod.properties.inputs.<identifier>.value = v`; `B.set_gn_input(mod, "Name", v)` |
| 10 | `node_group.inputs.new(...)` | `AttributeError` | `ng.interface.new_socket(name, in_out="INPUT", socket_type="NodeSocketFloat")` |
| 11 | `ShaderNodeTexMusgrave` | "undefined" | `ShaderNodeTexNoise.noise_type = 'RIDGED_MULTIFRACTAL'` etc. |
| 12 | `ShaderNodeMixRGB`; Python-made `ShaderNodeMix` with default Factor | **silent**: Factor 1.0 = B only | `B.new_mix_node(tree, factor=0.5)`; sockets `Factor_Float`, `A_Color` via `B.mix_socket` |
| 13 | Principled `Specular`, `Clearcoat`, `Transmission`, `Sheen`, `Subsurface`, `Emission` | `KeyError` | `Specular IOR Level`, `Coat Weight`, `Transmission Weight`, `Sheen Weight`, `Subsurface Weight`, `Emission Color`; `Specular Tint`/`Sheen Tint` are RGBA |
| 14 | `bsdf.inputs["Subsurface IOR"]` | `KeyError` | `bsdf.subsurface_method = 'RANDOM_WALK_SKIN'` first |
| 15 | `mat.use_nodes = True`; `world/light.use_nodes` | DeprecationWarning (removed in 6.0) | node trees already exist: `B.ensure_material_nodes(mat)` |
| 16 | `mat.blend_method = 'CLIP'`, `mat.shadow_method` | **silent** dither / `AttributeError` | `mat.surface_render_method = 'DITHERED' \| 'BLENDED'`, `use_transparent_shadow`, `use_raytrace_refraction` |
| 17 | `sky.sky_type = 'NISHITA'`, `sky.dust_density` | `TypeError` / `AttributeError` | `'MULTIPLE_SCATTERING'`, `aerosol_density`; `B.light_rig("daylight_arch")` |
| 18 | `mesh.use_auto_smooth`, `auto_smooth_angle`, `calc_normals_split` | `AttributeError` | `mesh.set_sharp_from_angle(angle=rad)`; `B.set_smooth_shading(obj, auto_smooth_angle_deg=30)` |
| 19 | `bm.edges.layers.bevel_weight / crease` | `AttributeError` | `bm.edges.layers.float.get("bevel_weight_edge") or ...new(...)` (`crease_edge`) |
| 20 | `bm.loops.layers.uv.verify()`; `loop[uv].select` | **silent** layer named `Float2`; `AttributeError` | `uv.get("UVMap") or uv.new("UVMap")`; selection in `.uv_select_vert/edge/face` attributes |
| 21 | `boolean.solver = 'FAST'`; `bmesh.ops.bevel` without `affect` | `TypeError`; **silent** vertex bevel | `'EXACT' \| 'FLOAT' \| 'MANIFOLD'` (`B.boolean_cut(solver="AUTO")`); `affect='EDGES'` |
| 22 | `armature.layers`, `bone.layers`, `pose.bone_groups` | `AttributeError` | `arm.collections.new()`, `coll.assign(bone)`, `bone.color.palette` |
| 23 | `image_settings.file_format = 'FFMPEG'` | `TypeError` | `media_type = 'VIDEO'` **first**; `B.render_mp4` |
| 24 | `bpy.ops.x(ctx_dict, ...)`; `driver_add(path, index=2)` | `ValueError`; `TypeError` | `with bpy.context.temp_override(active_object=o, ...)`; `driver_add(path, 2)` positional |
| 25 | `import_scene.obj`, `import_mesh.stl/ply`, Collada; `cycles.feature_set`; `sequences`; `bgl` | `AttributeError` / `ModuleNotFoundError` | `wm.obj_import`, `wm.stl_import`, glTF/USD; Subsurf `use_adaptive_subdivision`; `.strips`; `gpu` |

**Also gone or misleading**
- `light.use_contact_shadow`; `obj.cycles_visibility.camera` (now `obj.visible_camera`); the `GPENCIL` type (now `GREASEPENCIL`).
- `hasattr(bpy.ops.import_scene, "obj")` lies: it returns True. Test with `"obj" in dir(bpy.ops.import_scene)` instead (False).
- Bundled Python 3.13 has `numpy` 2.x but **no** PIL, scipy, cv2 or matplotlib. Use `bpy.data.images` + numpy (blenduh's canvas helpers: `B.load_image_rgba_u8`, `B.save_rgba_u8_png`).
- Dynamic enums (`denoiser`, `look`, `compute_device_type`) under-report in `bl_rna`, so try-set instead of reading `enum_items`.
- `mat.blend_method` still exists and silently accepts `'CLIP'`. Only `surface_render_method` drives 5.x rendering.

**Introspect before guessing** (each line verified in 5.3.1):
```python
print(B.api_sheet())                                     # live blenduh signatures; CLI: blender_cli.py api
bpy.app.version                                          # (5, 3, 1)
"volume_bounces" in scene.cycles.bl_rna.properties       # does this property exist?
bpy.types.ShaderNodeTexNoise.bl_rna.properties["noise_type"].enum_items.keys()   # static enum values
[(s.identifier, s.name) for s in node.inputs]            # ColorBalance: ('Base Lift','Lift'), ('Color Lift','Lift')
"obj_import" in dir(bpy.ops.wm)                          # operator exists (never hasattr)
```
An unknown attribute raises `AttributeError` and an unknown enum raises `TypeError` listing the valid values. Read that list instead of guessing again.

## 2. Visual audit protocol

**The sheet** (`B.review(out_dir)` → `out_dir/sheet.png`):
- **HERO:** the delivery camera.
- **CLAY:** same camera, neutral override. Judges form, light and silhouette.
- **DETAIL:** 100 mm close-up of the top-front edge. Judges bevels and materials.
- **OVERVIEW:** 35 mm, 55° up. Judges grounding, scale, layout and tiling.
- The verdict block prints at most 15 lines (`FAIL CODE value (limit) -> fix`). The token appears only in the image.

**Inspection order, global to local:**
1. **Thumbnail read** of HERO at ~256 px. Does the intended subject read first?
2. **Grayscale read.** Does focal contrast survive without hue? Target 3–4 value groups: background mid-dark 25–40%, subject mid with light planes 30–45%, deepest darks 5–15% (contact, crevices), specular kicks 1–3%.
3. **Each tile** against the checkpoints below, then a 100% crop of the detail. Never judge bevels from a thumbnail.
4. List **three visible defects**, rank them by effect on the shot (not by ease of fixing), fix the worst **cause**, and change one category per pass.
5. Re-review with identical camera, exposure, seed and samples. Then do one **challenge view** the fix was not tuned on: orbit 30–60°, or move the key 45°.
6. `accept <token> --defects "1. ...; 2. ...; 3. ..."`, four passes normally (up to two extra targeted passes while any explicit prompt requirement stays broken), then `B.deliver`.

| Checkpoint | Tile | Pass when |
|---|---|---|
| Lighting hierarchy | HERO (grey) | one key direction; lit side is the brightest large area; key:fill 2:1–4:1; p95−p05 ≥ 0.45 |
| Grounding | OVERVIEW + CLAY | every shadow starts at its contact; no `GEO_FLOATING` / `GEO_BELOW_GROUND` |
| Edges and silhouette | DETAIL | every hard edge catches a highlight; curves are smooth, not faceted |
| Material separation | DETAIL + HERO | each material nameable in grayscale from highlight shape; metals tint, dielectrics reflect white |
| Macro variation | OVERVIEW | large surfaces drift in tone and roughness; no repeat within a frame width |
| Highlights | HERO stats | no hue-skewed clipping; bloom only on true emitters |
| Composition | HERO | focal detail on a third (or exactly centred); 70/20/10 colour; one saturated hue family |
| Scale | DETAIL + OVERVIEW | bevels, DOF and texture feature size match real size (`modeling.md` §1) |

## 3. Symptom → root cause → exact fix

| # | Seen in `sheet.png` | Root cause | Exact fix |
|---|---|---|---|
| 1 | Whole frame near-black, `IMG_SUBJECT_DARK` | lights too weak for the scene scale, world 0, scene built at wrong size | check scale; `B.light_rig(preset, subject=B.hero(), exposure_offset=+1.0)` |
| 2 | White blobs, cyan or yellow hue-skewed highlights, `IMG_HIGHLIGHTS_CLIPPED` | `Standard` view; emission 10–100; lights oversized | AgX + `AgX - Medium High Contrast`; effective emission 1.5–4.5; `exposure_offset=-0.5..-1` |
| 3 | Milky, washed out, low contrast | grey world filling shadows; Glare strength 1.0 or a low threshold | `light_rig` (dark backdrop, dim dome); `B.compositor_post(bloom=0.06..0.15, bloom_threshold>=0.95)` |
| 4 | Object floats, shadow detached, `GEO_FLOATING` | origin-based placement | `B.place(obj, on=support)` or `on="ground"` |
| 5 | Parts sink or interpenetrate, `GEO_INTERPENETRATION` | hand-typed coordinates; scale applied after placing | `B.place(obj, on=..., against=(other, "+X"), gap=0.002)`; declare real joints in `allow_pairs` |
| 6 | Everything the same plastic, `MAT_FLAT_ROUGHNESS` | constant roughness ≈ 0.5, one band | calibrated presets; one ≤ 0.08 and one ≥ 0.80 anchor; `wear/smudge/dust` |
| 7 | Metal reads dark or black | nothing to reflect (flat world); EEVEE without ray tracing | `light_rig("softbox_product")` (split dome) or a sky; `scene.eevee.use_raytracing = True`; F0 from `materials.md` |
| 8 | CG-cube edges, no catch-lights, `GEO_RAZOR_EDGES` / `GEO_PRIMITIVE_CUBE` | raw primitives | `B.rounded_box(..., edge_bevel=0.0015)`; `B.add_edge_bevel_and_weighted_normals(obj, width=0.002)` |
| 9 | Polygonal silhouette on round parts | too few segments, flat shading | ≥ 48–64 segments (`lathe(segments=64)`); `B.set_smooth_shading(obj, auto_smooth_angle_deg=30)` |
| 10 | Dark smears or bands on flat faces near bevels or booleans | smooth n-gons without weighted normals; boolean slivers | `B.add_edge_bevel_and_weighted_normals(obj)`; `B.boolean_cut` (welds and cleans); keep cuts ≥ 2.5 × bevel from edges |
| 11 | Oval dots, smeared stripes, `UV_ANGLE_STRETCH` | unapplied scale; naive or broken UVs; parts with different UV scale | `B.apply_scale(obj)`; `B.smart_unwrap_and_pack(obj)`; match texel density (`modeling.md` §5) |
| 12 | Texture features the size of the object, or sub-pixel noise | wrong `scale_m`; unapplied object scale | set `scale_m=` in metres (1–10 cm props, 0.3–3 m macro); `B.apply_scale` |
| 13 | Lava, LEDs or screens clipped to white | effective emission too high for AgX | lower `strength` until effective ≈ 2–6; keep the hue from a low Kelvin or ramp (`atmosphere-vfx.md` §5) |
| 14 | Fireflies, white speckle | sharp caustic paths, tiny bright lights, too few samples | `quality="final"`; `cycles.sample_clamp_indirect` 3–10; bigger area lights; roughness floor 0.03 |
| 15 | Subject lost in the background, `IMG_FLAT_SILHOUETTE` | same value as the background; no rim | value-separate the backdrop (`B.backdrop(color=...)`); rim via `dramatic_rim` or the softbox rim; raise `key_fill_stops` |
| 16 | Subject tiny or cropped, `IMG_HERO_TOO_SMALL` / `IMG_HERO_CROPPED` | default camera | `B.frame(cam, B.hero(), fill_ratio=0.65..0.78)`, after setting resolution |
| 17 | Converging or tilted verticals | pitched wide camera | `B.camera(lens_mm=24, architectural_shift=True)` + `B.frame(cam, eye_height=1.6)` |
| 18 | Miniature or toy look on a full-size scene | built too small; aperture too wide | rebuild at metric scale; let `frame(auto_dof=True)` choose f/5.6–f/16 |
| 19 | Glass grey, black or solid, `MAT_ZERO_THICK_GLASS` | zero-thickness glass; nothing behind it to refract; EEVEE without refraction | real 2–6 mm walls (`lathe(thickness=)`) or `thin_wall=True`; Cycles; put a backdrop or sky behind it |
| 20 | Black frame after adding fog, or fog a solid wall | World volume with a sky or sun; density not per metre | bounded domain, τ 0.3–1.0 (`atmosphere-vfx.md` §1); room 0.03–0.08 |

**Less common, same format:**

| Seen | Root cause | Exact fix |
|---|---|---|
| Stair-step shadow terminator on low-poly curves (Cycles) | shading normal vs geometric normal mismatch | more segments first; then `obj.shadow_terminator_geometry_offset = 0.1..0.5` (an Object property, not `obj.cycles`) |
| Same stain or grid repeating across the floor (OVERVIEW) | one tile, no macro variation | Object coords at real `scale_m`; a macro noise mask 3–10× the tile size; `B.add_imperfections(mat, dust=0.2, scale_m=1.0)` |
| Banding in fog or dark gradients | 8-bit PNG (dither already defaults to 1.0) | `image_settings.color_depth = '16'` or EXR for anything graded later |
| Blotchy shadow noise | too few samples; small lights | double `samples`: if the noise halves, it was sampling. Use larger area lights and `quality="final"` |
| Ceramic or marble looks like jelly or wax | `Subsurface Scale` too large for the real size | `Subsurface Scale` 0.001–0.01 at real scale, Weight 0.05–0.3 |
| Robotic motion, `MOT_LINEAR_KEYS` / `MOT_CONSTANT_SPEED` / `MOT_SIMULTANEOUS_KEYS` | two linear keys; every channel on the same frames | `B.key(..., ease="EASE_IN_OUT")`, `B.key_with_overshoot(..., anticipation_pct=0.1)`, `B.stagger_keys(..., offset_frames=3)` |
| Texture crawls or swims in animation | detail mapped in world or camera coordinates | `B.add_mapping_coords(mat, coord_type="OBJECT")` or UV; reduce micro-bump at distance |

**Before fixing, run one separating test.** World strength 0: if contrast returns, the world was washing it out. Swap in a sky: if metals light up, it was the environment. Check `min_z` against the support before touching shadow settings. Set Subsurface Weight 0: if ceramic stops looking like jelly, the SSS radius was too large. Clamp indirect to 10: if the speckle vanishes, it was caustic noise.
