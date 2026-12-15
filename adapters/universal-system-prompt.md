<!-- GENERATED from skills/blender-production/SKILL.md (sha256 5f89a3406d42) by scripts/generate_adapters.py. Do not edit: change SKILL.md and regenerate. -->

# System prompt: blender-production

Use these instructions when: Production-quality Blender 5.x work driven by headless Python — modeling, materials, lighting, cameras, rendering and animation. Use for ANY request to build, shade, light, render or animate a scene in Blender (product shots, architecture, look-dev, motion, VFX stills). Enforces a clay-first loop of numeric audits plus a contact sheet you must actually open, using the bundled `blenduh` toolkit (`import blenduh as B`) and `skills/blender-production/tools/blender_cli.py`.

The toolkit lives in `skills/blender-production/` of this repository.

> This host has no Stop hook. Nothing will stop you from ending the turn on an unviewed
> render, so the `accept` step is yours to enforce: open the sheet, read the token, list
> three defects, every pass.

# Blender Production

Agent renders look bad for one reason above all others: nobody looks at them. This skill is a
loop that makes you look. Follow it stage by stage; do not write one big script and ship it.

`cli` below means `python3 skills/blender-production/tools/blender_cli.py` (use the absolute path).
Every scene is a script that starts with `import blenduh as B` and is run with `cli run`.
Never call `blender` directly: plain `--python` exits 0 when your script crashes.

## The loop: clay first

| Stage | You do | Ends with | Passes when |
|---|---|---|---|
| **0 Brief** | Six comment lines at the top of the script: subject and hero feature · real-world size in metres · key-light direction and mood · three-colour palette · lens and angle · what the viewer notices first | nothing to run | The six lines are in the script header |
| **1 Clay blockout** | Geometry, `B.place` grounding, `B.backdrop`, `B.light_rig`, `B.camera` + `B.frame`. No materials. Tag your own mist / smoke / fog domains `obj["blenduh_volume"] = True` (`B.mist_volume` does it itself) so the CLAY panel and hero mask skip them | `cli run scene.py -- --out out/pass1 --clay` → script calls `B.review(out, clay=True, quality="draft")` | No `GEO_*`, `IMG_*` or `LIGHT_*` FAIL (`MAT_MISSING` is expected here); the silhouette reads in the CLAY panel |
| **2 Look-dev** | `B.material` presets with `wear` / `smudge` / `dust`, then the hero craft no preset makes (screens, legends, fasteners, interiors: see *Presets are the floor*), `B.compositor_post` | `B.review("out/pass2", quality="draft")` | 0 FAIL, and no geometry FAIL came back |
| **3 Polish** | Fix the single worst visible defect. One category per pass: form, light, material or camera | `B.review("out/pass3", quality="draft")` | That defect is gone and nothing regressed |
| **4 Deliver** | Nothing new. Final-quality render of the accepted scene | `B.deliver("out/final")` | 0 FAIL, and the last review was accepted |

After **every** review, in this order:

1. Read the verdict block. Each FAIL line ends with a literal fix (`-> B.place(knob, on=body)`). Apply it. Never "fix" a FAIL by deleting the ambitious part of the scene.
2. Open `out/passN/sheet.png` (HERO · CLAY · DETAIL 100% · OVERVIEW) and look at all four panels. Re-read the prompt and check every explicit requirement against the pixels, not against your script. Then ask four taste questions on the pixels: true material colour? strong value contrast? hero features visible from this camera angle (not hidden behind knobs/dials)? background mood intentional?
3. Prove it: `cli accept out/passN <TOKEN> --defects "1. ...; 2. ...; 3. ..."`. The 3-character token is burned into the sheet's corner and is printed nowhere. List three defects you can see, even when the audit says OK. Then fix defect 1 in the next pass.

- **Animation adds a motion gate after Stage 1, before any material work:** render `B.render_motion_filmstrip(scene, "out/motion.png")` and open it, then get zero `MOT_*` FAILs from `B.analyze_motion` on each mover, `B.check_joint_integrity` and `B.check_ground_contact_and_clipping`. (`include_motion=True` on `B.review` runs only `analyze_motion`; joints and contact are your calls.)
- **Slow geometry? Build once, polish many (optional).** When meshes take long to build (architecture, booleans, scatters, tree lines), run the geometry once, `cli run scene.py --save out/base.blend -- --stage geo`, then every look-dev and polish pass as `cli run scene.py --open out/base.blend -- --stage lookdev --out out/passN`. That stage skips `B.new_scene` (it wipes the file), fetches parts by name (`bpy.data.objects["Body"]`, `B.hero()`) and re-runs only materials, lights, camera and review. Rebuild the base only when the form changes.
- **Start from `skills/blender-production/templates/studio_hero.py` or `skills/blender-production/templates/exterior_arch.py`:** both show the brief header, the `--out` / `--clay` / `--deliver` flags and the review-then-deliver flow; `studio_hero.py` also shows `--stage geo|lookdev`.

## The 10 rules

1. **Scale.** Metres, Z up, real-world size. Everything rests on something: `B.place`, never Z arithmetic.
2. **No raw primitives.** Nothing from `bpy.ops.mesh.primitive_*` is visible. Every hard edge carries a bevel of 0.5–2% of the part size.
3. **Three levels of form.** Silhouette, then secondary breakup (seams, panels, insets), then tertiary detail (fasteners, grooves, text). Organic forms are multi-tier, asymmetric and noise-displaced: never stacked cones for a tree (`B.pine_tree`) or a lone sphere for a rock.
4. **Light in a hierarchy.** Large soft key, fill about two stops under, rim to separate. Never one bare point or sun. Give reflections an environment: `B.light_rig`.
5. **Materials have texture.** Roughness is always texture-driven; no flat colours; metallic is 0 or 1; albedo is never pure black or white.
6. **Texture scale is physical.** Feature size is in metres against the object (`scale_m=`), never a magic number.
7. **The lens is a decision.** 85–100 mm for products, 24–35 mm for architecture. Frame with `B.frame`; it derives the aperture from subject depth.
8. **Ground the subject.** Sweep, set or environment with a visible contact shadow: `B.backdrop`. No infinite-plane horizon.
9. **Motion has weight.** Offsets, eases, arcs and holds. Pivots sit at joints (`B.set_pivot`, `B.parent_at`). Nothing starts and stops on the same frames.
10. **View every render.** Fix the worst defect first. Change one category per pass.

## Presets are the floor, not the ceiling

`B.*` buys a clean foundation, framing and audits in a few lines. Spend the time it saves on what is specific to *this* subject: a scene made only of stock calls passes every audit and still loses to one with a point of view. A preset is a starting value. When the pixels disagree with the prompt (black glass rendering grey, milky glazing), override it: `color=`, `roughness=`, or your own nodes via `B.get_bsdf` and `B.set_bsdf_input`.

- **Author the hero's story.** In Stage 2, list five things a photograph of the real subject would show that no stock call makes, then build them with `bpy`, bmesh and your own node trees: a display bezel and what is on the screen, printed legends, speaker grille, ports, fasteners, seams. Architecture gets a furnished, lit interior behind clear glass. Dress every sightline the camera can see: if a window or glass wall shows the outside, place soft blurred foliage, trees and sky depth beyond it in Stage 1–2, never an empty green plane. Mist and smoke get noise-driven density, never a uniform box (`B.mist_volume`). Exteriors get rolling ground, a layered tree line and scattered ground cover (`B.terrain_patch`, `B.tree_line`, `B.scatter`), never a bare plane.
- **Shape every preset to the prompt's mood; never stamp a house look.** Rigs and presets are starting values: swing a key light whose glare off glossy tops lands in the lens, keep dusk skies from oversaturating (`blue_hour` takes `saturation=` / `horizon_warmth=`), and check `DETAIL 100%` for type a knob, rim or glare hides.
- **Graphics are decals, not geometry or hand-painted arrays** (Blender's Python has no PIL). Draw legends, tick rings, waveforms and screen content on `B.decal_canvas()`: anti-aliased, chainable, normalized 0–1 coordinates with y down (`cv.text(0.5, 0.2, "CUTOFF", align="center")` sets real vector type: Inter by default, `font="mono"` for serials and readouts, `"stroke"` for the legacy geometric font). `B.apply_decal(obj, cv)` prints it over the part's existing material in object space, masked to one facing side (`plane='XY'` is the `+Z` top, `'XZ'` the `-Y` front), so builder UV atlases never scatter it; a different `name=` stacks another decal. A supplied logo prints the same way: `B.apply_decal(obj, image_path="logo.png", region=(u0, u1, v0, v1))` keeps its aspect and alpha. `B.review` aims DETAIL 100% at the largest on-camera decal (or `detail_target=`). `emissive_strength=2`–`6` makes it a glowing OLED / LCD on dark glass; `use_uv=True` wraps a pattern through the UV map (lathed cups). Light ink on a dark ground. Read every legend in `hero.png` at 100%.

## CLI

```text
cli probe   [--refresh] [--json]                                   # engines, GPU, AgX looks (cached)
cli run     script.py [--open in.blend] [--save out.blend] [--verbose] [-- script args]
cli review  scene.blend --out DIR [--clay] [--quality draft] [--include-uv] [--include-motion]
cli deliver scene.blend --out DIR [--quality final] [--samples N] [--mp4] [--no-save-blend]   # exit 2 on any FAIL
cli accept  OUT_DIR TOKEN --defects "1. ...; 2. ...; 3. ..."      # token mismatch = exit 1
cli audit   scene.blend --out DIR [--quality draft]                # any .blend, even a foreign one
cli api     [--live]                                               # full live verb sheet
cli mcp     [--print-config | --serve]                             # opt-in MCP config + Blender launch line
```

`cli run` exits 3 on a Python exception. Script arguments go after `--`. Only when the user asks to drive an already-open Blender GUI session: `cli mcp --print-config` prints the opt-in MCP server config and the Blender launch one-liner (headless work never needs it).

## Verbs (`import blenduh as B`)

Signatures are live ones; trailing options are omitted. `cli api` prints all of them.

```python
# scene
B.new_scene(engine='CYCLES', look='AgX - Medium High Contrast', exposure=0.0, fps=24, frame_start=1, frame_end=120, quality='review')
B.hero()                                   # objects in the HERO collection; default target everywhere
# form: metres, bevelled, UV'd, origin='bottom' rests on z=0, reruns never make `.001`
B.rounded_box(name, size=(1.0, 1.0, 1.0), corner_radius=0.0, edge_bevel=0.01)
B.chamfered_cylinder(name, radius=0.5, depth=1.0, bevel_width=0.01, knurl=0)
B.lathe(name, profile_rz, segments=64, sharp_indices=(), thickness=0.0)    # (r, z) bottom -> top
B.loft(name, rings, cyclic_u=True, cap_ends=False)
B.extrude_profile(name, outline_xy, depth=0.1, bevel_width=0.002)
B.pipe(name, points, radius=0.01)
B.fuse_organic(name, objects, voxel_size=0.005, smooth_iterations=4)         # organic blends
B.boolean_cut(target, cutter, operation='DIFFERENCE', bevel_width=0.0)
B.emboss_text(name, text, size=0.01, extrude=0.0004)
B.array(obj, count=4, step=(0.1, 0.0, 0.0), radial_axis=None, radial_radius=0.0)
B.place(obj, on=None, align='center', at=None, gap=0.0, against=None, world=None)  # on='ground' | object; at=(dx, dy) offset; world=(x, y) absolute XY
B.add_edge_bevel_and_weighted_normals(obj, width=0.005, segments=3)          # for your own meshes
B.import_asset(path, target_size=None, ground=True, collection='HERO')       # .glb .obj .fbx .usd .stl .blend: grounded, scaled, audited
B.inspect_asset(target=None)                                                 # size, triangles, materials, UVs, audit of a staged asset
# look, light, camera
B.material(target, preset, color=None, roughness=None, wear=0.0, smudge=0.0, dust=0.0, scale_m=None, thin_wall=None, ior=None)  # clear_glass thin_wall=False, ior=1.52: solid lens / ice / bottle
B.light_rig(preset, subject=None, key_azimuth=40.0, key_fill_stops=2.0, exposure_offset=0.0, preserve_exposure=False)  # 'hdri': path=, strength=, rotation_deg=
B.backdrop(kind='sweep', size=None, subject=None, material_preset=None)      # + color='#14161a'
B.compositor_post(bloom=0.1, vignette=0.12, contrast=0.0, warm_highlights=False)
B.camera(name='HeroCamera', lens_mm=85.0, fstop=None, architectural_shift=False)
B.frame(cam, targets=None, azimuth_deg=35.0, elevation_deg=20.0, fill_ratio=0.72, rule_of_thirds=(0.0, 0.0), eye_height=None)  # fill= alias
B.animate_camera(cam, target=None, keys=None, orbit_sweep_deg=45.0, frame_start=1, frame_end=120)
# motion
B.set_pivot(obj, world_pos)
B.parent_at(child, parent, pivot=None, bone_name=None)
B.key(obj, prop, frame_values, ease='EASE_IN_OUT')                           # {frame: value}
B.key_with_overshoot(obj, prop, frame_start, frame_end, start_val, end_val, overshoot_pct=0.08)
B.stagger_keys(objs, prop, frame_values, offset_frames=3)
B.make_armature_chain(name, joints, bone_names=None, ik_target=None, pole_target=None)
B.analyze_motion(obj, loop=False, allow_constant_speed=False)
B.check_joint_integrity(joint_pairs, tolerance=0.002)
B.check_ground_contact_and_clipping(moving_objs, ground_z=0.0, static_objs=None, allow_pairs=None)
B.render_motion_filmstrip(scene, output_path, num_frames=8, quality='draft')
B.render_mp4(scene, output_path, quality='review', engine='AUTO', samples=None)  # AUTO = the scene's own engine
# graphics: legends, labels, panel art, screens
B.decal_canvas(width=1024, height=512, bg=(0, 0, 0, 0))  # .rect .rounded_rect .circle .line .tick_ring .waveform .grid .dot_grid .text .save
B.apply_decal(obj, canvas_or_path=None, plane='XY', side=None, use_uv=False, emissive_strength=0.0, image_path=None, region=None)
# environment: seeded set dressing in the SET collection
B.pine_tree(name, height=7.0, seed=42, detail='medium', openness=0.45)     # 0 dense .. 1 lacy
B.tree_line(name, count=8, arc_radius=24.0, arc_span_deg=110.0, seed=42)     # + ground=terrain
B.terrain_patch(name, size=(40.0, 40.0), relief=0.8, flat_radius=8.0)        # exactly z = 0 inside flat_radius
B.scatter(name, surface, assets, density=2.0, min_distance=0.4, max_slope_deg=30.0, avoid=None)  # avoid=[objects] keeps them clear
B.mist_volume(name, size=(24.0, 24.0, 2.2), density=0.035, height_falloff=1.2, exclude_box=None, edge_softness=0.45)  # soft walls; exclude_box kept clear
# UV: only matters for UV-driven patterns (uv_dot_grid), UV-mapped images and export
B.analyze_uvs(obj)
B.smart_unwrap_and_pack(obj, method='MINIMUM_STRETCH')
B.render_uv_diagnostic(obj, output_path)
# gates: UV FAILs fire only on hero meshes whose materials sample UVs, or tagged obj["blenduh_require_uv"] = True; include_uv=True audits all
B.review(out_dir, targets=None, clay=False, quality='review', include_uv=False, include_motion=False, allow_edge_touch=False, detail_target=None)
B.deliver(out_dir, targets=None, quality='final', save_blend=True, allow_edge_touch=False, render_mp4=False, include_uv=False, samples=None, resolution=None)
```

- **Materials** (`B.MATERIAL_PRESETS`): `anodized_aluminum` `brushed_steel` `aged_brass` `brushed_copper` `mirror_chrome` `painted_metal` `glazed_ceramic` `matte_plaster` `concrete` `weathered_stone` `walnut_wood` `linen_fabric` `plastic_matte` `plastic_gloss` `rubber_matte` `rubber_translucent` `obsidian_gloss` `clear_glass` `frosted_glass` `emissive` `obsidian_magma`
- **Patterns** (`pattern=` on `B.material`): `brushed_metal` `anodized_grain` `ceramic_glaze` `weathered_stone` `concrete` `wood_grain` `woven_fabric` `wet_surface` `frosted_glass` `obsidian_magma` `uv_dot_grid`
- **Light rigs**: `softbox_product` `dramatic_rim` `window_light` `daylight_arch` `golden_hour` `blue_hour` `night_practical` `hdri` (`B.light_rig("hdri", path="/abs/venue.exr")`; no path = packed studio fallback)
- **Backdrops**: `sweep` `table` `terrace` `ground` · **Camera presets** (`B.CAMERA_PRESETS`): `PRODUCT_HERO` `ARCHITECTURAL` `CINEMA_ESTABLISHING` `PORTRAIT_HERO` `MACRO_DETAIL` `STANDARD_50MM`
- **Verdict codes**: `GEO_*` form and grounding · `MAT_*` materials · `LIGHT_*` rig · `IMG_*` exposure and framing · `UV_*` · `MOT_*` motion. A typo in a preset or socket name raises and lists the valid names.

## Reference routing

Read **at most one** reference per task, picked from this table. The only exception: when you
are debugging a 5.x crash or a visual defect you cannot explain, also read `skills/blender-production/references/api-5x.md`.

| Task | Read | Light rig | Lens |
|---|---|---|---|
| Product or hard-surface hero, organic forms, UVs, imported assets | `skills/blender-production/references/modeling.md` | `softbox_product`, `dramatic_rim` | 85–100 mm |
| Surfaces look plastic, flat or wrongly scaled; glass, wear, labels, decals, screens | `skills/blender-production/references/materials.md` | `softbox_product` | 85–105 mm |
| Mood, exposure, flat or blown-out light, skies, interiors, HDRIs | `skills/blender-production/references/lighting.md` | `window_light`, `golden_hour`, `blue_hour`, `night_practical`, `hdri` | as the subject needs |
| Architecture, framing, depth of field, noise, compositor, colour | `skills/blender-production/references/camera-render.md` | `daylight_arch`, `golden_hour`, `blue_hour` | 24–35 mm + `architectural_shift=True` |
| Animation, rigs, mechanical or character motion | `skills/blender-production/references/animation-rigging.md` | `softbox_product` | 50 mm, wide enough for the whole move |
| Mist, god rays, water, embers, smoke, glow, physics; trees, terrain, scatter | `skills/blender-production/references/atmosphere-vfx.md` | `dramatic_rim`, `night_practical` | 50–85 mm |
| `AttributeError` / `TypeError` / enum crash, or symptom → cause lookup | `skills/blender-production/references/api-5x.md` | n/a | n/a |

## Top 10 Blender 5.x traps

Your training data is mostly Blender 2.8–4.x. These are dead in 5.3.1. Use the live form.

| Dead (crashes or silently does nothing) | Live in 5.3.1 |
|---|---|
| `render.engine = 'BLENDER_EEVEE_NEXT'` | `'BLENDER_EEVEE'`: `B.new_scene(engine=...)` |
| `action.fcurves`, `action.groups` | Slotted actions: `B.key(...)`, or `B.get_or_create_channelbag(obj).fcurves`. An action with no `action_slot` bound animates nothing |
| `scene.node_tree`, `scene.use_nodes`, `CompositorNodeComposite` | `scene.compositor_effects`: `B.compositor_post()` or `B.get_or_create_compositor_tree()` |
| `mesh.use_auto_smooth`, `auto_smooth_angle`, `calc_normals_split()` | `B.set_smooth_shading(obj, auto_smooth_angle_deg=30)` (`shade_smooth()` + `set_sharp_from_angle()`) |
| `mod["Socket_2"] = v`, `tree.inputs.new(...)` on Geometry Nodes | `B.set_gn_input(mod, name, v)` (`mod.properties.inputs.<id>.value`), `tree.interface.new_socket(...)` |
| `sky_type = 'NISHITA'`, `.dust_density` | `'MULTIPLE_SCATTERING'`, `.aerosol_density`: `B.light_rig('daylight_arch')` sets a calibrated exposure |
| `ShaderNodeTexMusgrave`, `ShaderNodeMixRGB` | `ShaderNodeTexNoise`; `B.new_mix_node` + `B.mix_socket(node, 'A_Color')`. Mix sockets share names, and `Factor` defaults to 1.0 |
| `mat.use_nodes = True`; Principled `'Specular'`, `'Transmission'`, `'Emission'`, `'Clearcoat'`, `'Subsurface'` | `B.ensure_material_nodes(mat)`; `B.set_bsdf_input(bsdf, 'Transmission Weight', v)` — also `'Specular IOR Level'`, `'Emission Color'`, `'Coat Weight'`, `'Subsurface Weight'` |
| `image_settings.file_format = 'FFMPEG'` | Set `media_type = 'VIDEO'` first: `B.deliver(out, render_mp4=True)` |
| `bpy.ops.x({'object': o})`, `BooleanModifier.solver = 'FAST'`, bare `blender -b -P` | `with bpy.context.temp_override(...)`; `B.boolean_cut` picks `EXACT` / `MANIFOLD`; `cli run` |

## Budgets and stopping

- Iterate at `quality="draft"` (640×360, seconds per sheet). `"review"` is 960×540, `"final"` is 1920×1080 at 128 samples. Only `B.deliver` renders final.
- **4–6** review passes is normal. Do not stop at pass 4 if an obvious visual flaw sits in the frame (unfinished background visible through a window, blown reflections, an unconvincing material, a broken prompt detail such as black glass rendering grey or an unreadable legend): fix it in passes 5–6, each aimed at one named flaw. A budget is never a reason to ship a visible prompt violation. After pass 6, deliver the best accepted pass and say what is still wrong, violations first.
- **Grain is a defect.** If glossy, transmissive or volumetric areas of `final.png` are noisy at 100%, deliver with more samples: `B.deliver("out/final", samples=256)` or `cli deliver scene.blend --out out/final --samples 256` (tens of seconds on a Metal GPU). `render_mp4=True` writes `animation.mp4` with the scene's own engine, so a Cycles scene keeps its glass, reflections and volumes, and `samples=` drives it too.
- **Never ship pass 1.** A first render with 0 FAIL has still not been improved once.
- Stop when a pass has 0 FAIL, is accepted, no explicit prompt requirement is visibly broken, and your three listed defects are all minor.
- **Numbers catch broken; eyes judge good.** A clean audit is the floor, not the goal. The sheet decides.
- **Trust your eyes on low-key scenes.** `IMG_LOW_KEY` WARN is normal for black glass, dark jade and moody scenes; only an unlit hero FAILs `IMG_SUBJECT_DARK`. Never flood a dark backdrop or slap bright caps onto a dark hero just to raise brightness stats.
