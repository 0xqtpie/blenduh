# Modeling, Geometry Nodes & UVs (Blender 5.3.1)

> **TL;DR**
> 1. Build in metres at real size, Z up, scale `(1,1,1)`. Every part rests on something: `B.place(obj, on=...)`, never hand-typed Z.
> 2. No raw primitive in the hero. Every visible hard edge carries a bevel: 0.5–2 mm product, 2–5 mm furniture, 5–20 mm architecture.
> 3. Form in three passes: silhouette (lathe/loft/extrude), then secondary breakup (seams, insets, gaps), then tertiary detail (knurl, text, fasteners).
> 4. blenduh builders author distortion-free UVs and tag them `blenduh_uv_authored`. Don't re-unwrap them. Use UVs only for directional patterns, dots, labels and export.
> 5. GN inputs in 5.3: `mod.properties.inputs.<identifier>.value` or `B.set_gn_input(mod, "Name", v)`. `mod["Socket_2"]` raises `TypeError`.

## 1. Real-world scale (metres)

| Object | Key dimensions | Bevel | Lens / distance |
|---|---|---|---|
| Espresso cup | H 0.055–0.065, Ø 0.06–0.075; saucer Ø 0.11–0.13 | 0.5–1 mm rim | 85–135 mm |
| Espresso machine | W 0.25–0.40 × D 0.30–0.45 × H 0.32–0.45; portafilter Ø 0.058 | 0.5–2 mm body, 0.3–0.5 mm knobs | 85–135 mm @ 0.8–1.5 m |
| Ceramic vase / pitcher | H 0.20–0.40, Ø 0.10–0.20, wall 4–8 mm | 1–2 mm lip fillet | 85–100 mm @ 0.7–1.2 m |
| Handheld device | 0.24 × 0.09 × 0.022 slab, knobs Ø 0.018 | 0.8–2.5 mm | 85–100 mm |
| Table lamp | H 0.45–0.70, shade Ø 0.30–0.45, cable Ø 0.004–0.006 | 1–2 mm | 50–85 mm @ 1.2–2 m |
| Table / desk | H 0.72–0.76, top 0.02–0.04 thick | 2–3 mm | 35–50 mm |
| Chair | seat H 0.43–0.48, total 0.80–0.95 | 2–3 mm | 35–50 mm |
| Room | ceiling 2.4–2.7, door 0.80–0.90 × 2.03–2.10, sill 0.8–1.0, baseboard 0.07–0.12 | 3–5 mm trim | 24–35 mm @ eye 1.5 m |
| Building | storey 3.0–3.5 (ground 3.5–4.5), paving 0.3–0.6, step riser 0.15–0.18 | 5–20 mm masonry | 24–35 mm, pitch 0 + shift |
| Human (scale cue) | H 1.60–1.85, eye 1.5–1.7 | n/a | n/a |

Scale tells: a bevel highlight invisible in the close-up means the width is too small; a blobby look means it is too big. If f/8 still looks miniature, the scene is built too small.

## 2. Form discipline

1. **Silhouette first.** Judge the clay render only (`B.review(out, clay=True)`). Proportion errors cannot be fixed by materials.
2. **Secondary breakup.** Panel gaps 2–3 mm, door/drawer fronts 18–20 mm proud, architectural reveals 10–20 mm, toe-kicks 80–100 mm high. Never paint a line on one box: model separate parts.
3. **Tertiary detail.** Knurl, embossed text, fasteners, cable sag. Spend it on the focal 10% of the frame only.
4. Real thickness everywhere: glass 4–6 mm, vessel walls 4–8 mm, walls 0.15–0.30 m. A zero-thickness glass plane renders as a solid block.

## 3. Builders (all metres, idempotent by name, origin at the bottom unless stated)

```python
import blenduh as B
body = B.rounded_box("Body", size=(0.24, 0.09, 0.022), corner_radius=0.012, edge_bevel=0.0015)
knob = B.chamfered_cylinder("Knob", radius=0.009, depth=0.012, bevel_width=0.0006,
                            knurl=48, knurl_style="DIAMOND")       # or "STRAIGHT"; 0 = smooth
B.place(knob, on=body, at=(0.08, 0.02))                            # rests exactly on body.max_z
knobs = B.array(knob, count=4, step=(-0.028, 0, 0))                # [knob, Knob_01, ...]
vase = B.lathe("Vase", [(0.0, 0), (0.055, 0), (0.09, 0.09), (0.06, 0.21), (0.065, 0.27)],
               segments=64, thickness=0.005, sharp_indices=(1,))   # (r, z) bottom -> top
spout = B.loft("Spout", rings, cap_ends=False)                     # rings: lists of 3D points, same count
handle = B.pipe("Handle", [(0.11, 0, 0.18), (0.17, 0, 0.17), (0.19, 0, 0.11), (0.10, 0, 0.05)],
                radius=0.008)                                      # world-space points, Bishop frames
plate = B.extrude_profile("Plate", outline_xy, depth=0.003, bevel_width=0.0005)
blob = B.fuse_organic("Creature", [head, torso, arm], voxel_size=0.004, smooth_iterations=4)
B.boolean_cut(body, cutter, bevel_width=0.0008)                    # solver="AUTO"
label = B.emboss_text("Label", "BLENDUH", size=0.006, extrude=0.0003)
B.place(label, on=body, at=(-0.05, -0.03))
```

| Verb | Use for | Notes |
|---|---|---|
| `rounded_box` | casings, slabs, furniture panels | `corner_radius` (plan view) and `edge_bevel` (3D fillet) are different; most products need both |
| `chamfered_cylinder` | knobs, caps, feet, dials | `segments` rounds up to a multiple of 4: pure-quad caps, no pole |
| `lathe` | vessels, bottles, turned wood | Catmull-Rom through control points; `sharp_indices` keeps corners crisp (`corner_bevel` fillets them); `thickness` gives watertight walls and a rounded lip |
| `loft` | handles, spouts, organic arms | auto-reverses winding outward; `subdiv_levels` adds Subsurf |
| `pipe` | cables, tubes, loop handles | zero twist at inflections; `cap_ends` gives rounded rims |
| `fuse_organic` | creatures, blobs, soft unions | voxel remesh, auto-coarsened to ≤ 600 voxels across |
| `boolean_cut` | holes, slots, recesses | `MANIFOLD` only when both meshes are closed, else `EXACT`; never returns 0 faces |
| `place` | all positioning | `on=`, `at=(dx, dy)`, `gap=`, `against=(other, "+X")`; uses evaluated bounds |
| `array` | knob rows, radial bolts | `radial_axis="Z", radial_radius=r` faces each clone outward |
| `add_edge_bevel_and_weighted_normals` | imported or GN meshes | Bevel (30°, arc miters) → WeightedNormal; applies scale first |

**Hard-surface stack facts (5.3.1).** Bevel + WeightedNormal(`FACE_AREA`, `keep_sharp=True`, `use_face_influence=True`) with `face_strength_mode='FSTR_AFFECTED'` takes flat-face normal drift from 28.9° to 0.0°. Boolean solvers are `'EXACT' | 'FLOAT' | 'MANIFOLD'`; `'FAST'` is gone. `MANIFOLD` on an open shell returns an empty mesh. Put `Weld(merge_threshold=1e-4)` before Bevel after booleans, or one sliver clamps the whole bevel to 0. Subsurf creases: 0.65–0.85, never 1.0 on hero edges.

**Imported assets (`B.import_asset`, `B.inspect_asset`).** When the user supplies a model, stage it instead of rebuilding it:

```python
r = B.import_asset("/abs/chair.glb", name="Chair", target_size=0.92)   # largest axis -> 0.92 m, XY-centred, min z = 0
print(r["size"], r["triangles"], r["materials"], r["uv_layers"], r["audit"]["fails"])
B.place(r["root"], on=table, at=(0.1, 0.0))                             # single-mesh root: place it like any builder part
info = B.inspect_asset("Chair")                                          # object, list, collection or name (default HERO)
```

- `B.SUPPORTED_FORMATS`: `.glb` `.gltf` `.obj` `.stl` `.ply` `.usd` `.usda` `.usdc` `.usdz` `.fbx` `.blend` (a `.blend` appends its `HERO` collection if present, else every geometry object). Anything else raises with the list.
- Everything lands in `collection` (default `HERO`); hierarchies are kept and only the top-level roots move. `name=` renames a single root or wraps several in one parent empty, so `r["root"]` is the thing to move. `B.place` measures that one object, so use it on a single-mesh root; when `r["root"]` is an Empty over several parts, the asset is already grounded at z = 0, so lift the root by the support instead: `r["root"].location.z += B.evaluated_world_bounds(table)[1].z`. Childless helper empties (USD `_materials` scopes) are pruned.
- `target_size` is the real-world size in metres of the largest evaluated axis: downloaded assets arrive in centimetres, inches or arbitrary units, so always set it. `apply_scale=True` bakes the scale into mesh data when no shared mesh or armature makes that unsafe (`r["scale_skipped"]` says why it did not).
- `audit=True` (default) runs `audit_geometry` on the meshes. Read it before look-dev: imported meshes often fail `GEO_*` on open shells, zero-thickness glass or missing bevels. Fix with `B.add_edge_bevel_and_weighted_normals(obj)` and a solidify where needed, then re-shade with `B.material` presets; keep the asset's own textures only when they carry real detail.
- Print a supplied logo or label onto a part with `B.apply_decal(part, image_path="/abs/logo.png", region=(u0, u1, v0, v1))` (see `materials.md`); `B.review` crops DETAIL 100% onto it.

## 4. Geometry Nodes 5.3.1

```python
ng = bpy.data.node_groups.new("Scatter", "GeometryNodeTree"); ng.is_modifier = True
ng.interface.new_socket("Geometry", in_out="INPUT",  socket_type="NodeSocketGeometry")
ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
dmin = ng.interface.new_socket("Distance Min", in_out="INPUT", socket_type="NodeSocketFloat")
mod = obj.modifiers.new("GN", "NODES"); mod.node_group = ng
getattr(mod.properties.inputs, dmin.identifier).value = 0.6     # never hard-code Socket_N
B.set_gn_input(mod, "Distance Min", 0.6)                        # same, by name; KeyError lists names
print([(w.type, w.message) for w in mod.node_warnings])          # empty-result diagnosis
```

- `socket_type` must be a `NodeSocket*` idname. `"FLOAT"` is rejected.
- **Poisson scatter:** `distribute_method='POISSON'`. Measured minimum spacing = `Distance Min` exactly. Set `Distance Min ≥ 2 × max instance radius × Scale Max`. Drive `Density Max` × `Density Factor`; `Density` is disabled in Poisson mode. Masks go on `Selection` (slope `Normal.z ≥ cos(max)`, height `Position.z`); soft fall-off goes on `Density Factor`.
- Give each Random Value its own seed offset. Yaw randomly, then `AlignRotationToVector(axis='Z', Factor 0.2–0.4)` for trees.
- **UVs in GN:** Store Named Attribute `data_type='FLOAT2'`, `domain='CORNER'`, name `"UVMap"`. `FLOAT_VECTOR` is not a UV map, and GN primitives output a UV *field* that must be stored explicitly.
- Curve sweeps: capture `Spline Parameter.Length` on path (U) and profile (V) for world-scale UVs. A cyclic Curve Circle leaves a wrap seam; use an open 2π Arc plus Merge by Distance.
- Menu sockets take UI labels, case-sensitive: `node.inputs["Mode"].default_value = "Connected"`.
- Scatter sources: exclude the source collection from the view layer (`layer_collection.children[n].exclude = True`). `hide_render` does not hide the instances.
- Keep instances unrealized (623 instances vs 161k verts realized). `to_mesh()` skips unrealized instances; count them via `depsgraph.object_instances`.
- Simulation zones only advance frame-by-frame. See `atmosphere-vfx.md` §5.

## 5. When UVs matter

| Case | Coordinates | Action |
|---|---|---|
| 3D procedural (noise, stone, wood, concrete) | `OBJECT` (blenduh default) | Ignore UVs. Apply scale so metres stay metres. |
| Directional pattern (brushed lines, weave on a curved part) | `UV` | Builder UVs or `smart_unwrap_and_pack` |
| Dots, grids, stripes, labels (`uv_dot_grid`) | `UV` | Must pass `analyze_uvs`; match texel density across parts |
| Bake / export / game asset | `UV` in `[0,1]` | Build with `uv_fit="ATLAS"` |

```python
v = B.analyze_uvs(obj)            # FAIL: angle or area stretch p95 > 1.45, any flipped tri, overlap > 1 %
B.smart_unwrap_and_pack(obj)      # default method="MINIMUM_STRETCH" (SLIM); skips passing authored UVs
B.render_uv_diagnostic(obj, "out/uv.png", mode="BOTH", layout_2d_path="out/uv_layout.png")
```

- **SLIM (`MINIMUM_STRETCH`)** halves area distortion vs `ANGLE_BASED` on organic shells (texel CV 21.4% → 9.4%). Use `ANGLE_BASED` / `CONFORMAL` for text and straight-line graphics. `UNWRAP_METHODS` = `MINIMUM_STRETCH, ANGLE_BASED, CONFORMAL, SMART_PROJECT`.
- Closed meshes with no seams: raw `bpy.ops.uv.unwrap` returns `{'FINISHED'}` and solves nothing. `smart_unwrap_and_pack` auto-marks seams first.
- Never use `bpy.ops.uv.cube_project`: it flips 50% of faces (−X, −Z, +Y). `smart_project(angle_limit=)` takes **radians**; 66.0 clamps to 90°.
- Unwraps ignore `obj.scale`: a `(4,1,1)` cube unwraps with 4× stretch. Apply scale first (`B.apply_scale`).
- Heatmap colours: 1.0 blue, 1.25 green, 1.6 yellow, ≥ 2.2 red, magenta = flipped or zero-area.

**Matching UV scale across parts (pitcher body + pipe handle).** `STRIP` layouts set 1 UV unit = the part's widest wrap circumference, so the same `repeat_u` gives a thin handle much smaller dots than the belly. Equalise dots per metre with texel density:

```python
td = lambda o: B.analyze_uvs(o)["stats"]["texel_density"]["median"]   # px/m
body_m = B.material(body, "glazed_ceramic", name="BodyGlaze")
B.build_pbr_pattern(body_m, "uv_dot_grid", repeat_u=12, repeat_v=12, dot_color="#1d3f9b")
k = round(12 * td(body) / td(handle))                                 # same dot pitch in metres
handle_m = B.material(handle, "glazed_ceramic", name="HandleGlaze")
B.build_pbr_pattern(handle_m, "uv_dot_grid", repeat_u=k, repeat_v=k, dot_color="#1d3f9b")
```

Keep `repeat_u` an integer so the dot row closes across the u = 0/1 seam. Check both parts in one `render_uv_diagnostic` sheet before look-dev.
