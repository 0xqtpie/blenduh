# 00 — Architecture & Taste Blueprint

Critique of `SPEC.md` plus a blueprint for `SKILL.md`, the tools and the evals.
Confidence markers: ✓ = checked against the Blender 5.3.1 binary on this machine, ? = my inference, not checked.

## TL;DR

1. **The spec has no loop.** It promises a "mandatory visual look-dev audit loop" and then lists functions an agent can skip. Nothing is mandatory until output, exit codes and a view token make it so (§1.4).
2. **Lighting has no tool.** It is the largest single cause of bad renders and it is a `mode=` argument inside `materials.py`. Add `lighting.py`.
3. **Rendering has no owner.** Five functions each take their own `samples=` and `resolution=`. One `render(quality=)` should own engine, device, samples and image stats.
4. **Audits return numbers, not verdicts.** A 40-key dict gets skimmed. Return `fails[]` with a code, a measured value, a limit and a literal fix.
5. **The tools are a parts bin.** Missing: scene bootstrap, relational placement, sweeps, arrays, organic fusion, pivots and animation authoring. These decide whether an agent can compose a scene at all.
6. **Cut:** hex tiling, PBR baking, the calibration sheet as an agent step, `search`, `check`, vertigo zoom, 4.x compatibility, three of four adapters.
7. **Evals:** blind pairwise preference is the headline. Objective metrics are defect floors computed by code that lives in `evals/`, not by the skill's own audit. Every run is published.

## 0. What the 5.3.1 binary says

| Fact | Consequence |
|---|---|
| ✓ Sky texture types are `SINGLE_SCATTERING`, `MULTIPLE_SCATTERING` (default), `PREETHAM`, `HOSEK_WILKIE`. There is no Nishita. | `NISHITA_DAY/GOLDEN/DUSK` in the spec is stale naming. Name presets by mood (`golden_hour`, `blue_hour`). |
| ✓ Factory scene: one cube, one 1000 W point light, world grey 0.05, view transform already `AgX`, look `None`. | That is the baseline render. "Use AgX" is not a differentiator; look and exposure are. |
| ✓ `scene.node_tree` and `action.fcurves` do not exist. There is no `CompositorNodeComposite`. `mesh.use_auto_smooth` is gone. | The API-trap list is real and belongs in SKILL.md, ten lines. |
| ✓ `bpy_extras.anim_utils` ships `action_ensure_channelbag_for_slot`, `action_get_channelbag_for_slot`, `animdata_get_channelbag_for_assigned_slot`. | `_compat.get_action_fcurves` should wrap these, not hand-walk layers and strips. |
| ✓ RNA enum introspection returns `['BLENDER_EEVEE']` for engines, `['NONE']` for view transforms and `[]` for denoisers. Setting the values works. | `probe` must try-set values. Introspection under-reports. |
| ✓ Unwrap methods: `ANGLE_BASED`, `CONFORMAL`, `MINIMUM_STRETCH`. | The spec omits the best one for organic forms. |
| ✓ Lights have native `use_temperature`, `temperature`, `exposure`, `normalize`. | `key_temp_k` should set these. No hand-rolled blackbody. |
| ✓ A script exception under `blender --background --python` exits 0. With `--python-exit-code 3` it exits 3. | `run` must always pass the flag, or crashes read as success. |
| ✓ `blf.bind_imbuf` and `imbuf.write` work headless (wrote a PNG; I did not confirm the glyphs are legible). | Labelled contact sheets need no PIL. Keep a numpy bitmap font as fallback. |
| ✓ `view_layer.material_override`, object-index and cryptomatte passes exist. | Clay renders and hero masks are cheap. |
| ✓ `generated_type='COLOR_GRID'` images exist. | Use it for UV checks. A plain checker hides flips. |
| ✓ Timing, default cube, 960×540, 32 spp: EEVEE 4.8 s, Cycles CPU 2.0 s, Cycles Metal **84 s and 131 s on the first render of a process**, 2.3 s on the second render in the same process. | See caveat below. |

**Timing caveat.** Those numbers were taken while six other headless Blenders were running (load average 30–50), so the absolute values are unreliable. The 40–50× gap between first and second GPU render inside one process is the part to re-measure on a quiet machine. If it holds, `device="AUTO"` must not mean "GPU if present" for draft renders, and one process must do all renders for a pass.

## 1. SKILL.md

### 1.1 Why LLM renders look bad, ranked by how much fixing it helps

1. **Nobody looks.** The agent writes a script, renders once and reports success. Every item below survives because of this.
2. **Lighting.** One point light or sun, a flat grey world. No key/fill hierarchy, no large soft source, nothing for metal or glass to reflect.
3. **Form.** Raw primitives with razor edges, so no edge highlights. One level of detail. Parts float or interpenetrate because the agent did coordinate arithmetic by hand. Scale is arbitrary.
4. **Camera.** Default lens from an arbitrary spot. Subject small, cropped or centred with a visible infinite-plane horizon. Depth of field absent or absurd.
5. **Materials.** Principled BSDF with one colour and roughness 0.5. No variation, saturated albedo, texture scale unrelated to object size.
6. **Crash-driven simplification.** A hallucinated 4.x API throws, and the agent "fixes" it by deleting the ambitious part. Dead APIs cost quality, not just turns.
7. **Exposure.** Emission clipped to white, or the hero two stops under.
8. **Motion.** Everything starts and stops on the same frames at constant speed. Pivots are at object centres, so joints detach.

The skill should spend its words in that order. Most of the spec's text is on items 3 and 5.

### 1.2 Shape: 150 lines, 2k tokens

| Block | Lines | Content |
|---|---|---|
| Frontmatter | 5 | Trigger: any Blender scene, render, material or animation request. |
| The loop | 25 | Five stages, each ending in one command that prints a verdict. |
| Ten rules | 20 | §1.5. One line each. |
| Tool sheet | 40 | One line per verb with defaults. Generated from docstrings so it cannot drift. |
| Routing table | 15 | Task type → one reference file, one light rig, one lens. |
| 5.x traps | 10 | Dead API → live API. |
| Budgets | 5 | Draft resolution, pass cap, when to stop. |

Rules for keeping it that size:

- **A rule earns its line by ablation.** Remove it, rerun two dev prompts, and if the output does not change the rule goes.
- **Nothing a tool default already enforces gets a paragraph.** If `rounded_box` bevels by default, the bevel rule is one line.
- **No theory in SKILL.md.** Inverse-square law and microfacet models go in references or nowhere.
- **References: at most seven files, 150 lines each, each opening with a five-line TL;DR.** Suggested: `lighting`, `materials`, `modeling`, `camera`, `animation`, `atmosphere-vfx`, `api-5x`. "Compiled from 14 research tracks" is a count, not a virtue. Fourteen reports compile to seven files or the agent reads none.
- **The agent reads at most one reference per task**, chosen by the routing table.

### 1.3 The loop

Clay first. A grey-override render shows form, lighting and framing with no material noise, and it is where a studio would lock composition.

| Stage | Agent does | Gate command | Must pass |
|---|---|---|---|
| 0 Brief | Six lines before any code: subject and hero feature, real-world size, key direction and mood, three-colour palette, lens and angle, what the viewer should notice first. | none | Written into the script header. |
| 1 Blockout | Geometry, grounding, camera, light rig. | `review --clay` | Geometry audit clean, hero fill and crop in range, subject luminance in range. |
| 2 Look-dev | Materials, imperfections, labels. | `review` | Material audit clean, no new geometry fails. |
| 3 Polish | One or two passes on the top-ranked defect only. | `review` | Agent lists three visible defects and fixes the worst. |
| 4 Deliver | Final-quality render. | `deliver` | Zero FAILs, view token accepted. |

Animation adds a motion gate after stage 1 (filmstrip, trajectory plot, motion audit) before any material work.

Budgets: draft renders at 640×360, cap of four review passes, never ship pass one.

### 1.4 Making verification unavoidable

Text saying "you must look" does not work. Four mechanisms do:

1. **Output is the interface.** Every `run`, `review` and `deliver` ends with a verdict block of at most 15 lines on stdout. The agent cannot avoid reading its own tool result.

   ```
   BLENDY REVIEW pass2   2 FAIL  1 WARN    sheet: out/pass2/sheet.png
   FAIL IMG_SUBJECT_DARK   hero p50 luminance 0.07 (want 0.18-0.60)  -> key +1.5 stops
   FAIL GEO_FLOATING       Knob.003 is 4.1 mm above Body              -> B.place(knob, on=body)
   WARN MAT_FLAT_ROUGHNESS Body roughness is constant 0.50            -> B.material(body, ..., wear=0.2)
   NOT ACCEPTED: view the sheet, then `accept <token> --defects "..."`
   ```

2. **View token.** The sheet has a random three-character token burned into a corner. `accept` needs the token and a list of three observed defects. The token proves the image was opened; the defect list forces a critique. It is a gimmick and it works.
3. **Exit codes.** ✓ A script that raises exits **0** under plain `--python`, and exits 3 with `--python-exit-code 3`. Without the flag a crashed build looks like a success. `run` always passes it, and `deliver` exits non-zero on any FAIL.
4. **Stop hook in the Claude plugin.** `.claude-plugin/` can ship a hook that blocks ending the turn while the newest `report.json` has FAILs or is unaccepted. The other adapters only get the text.

State the limit in SKILL.md: numbers catch broken, eyes judge good. Passing the audit is the floor.

### 1.5 The ten rules

1. Metres, Z up, real-world size. Everything rests on something.
2. No raw primitive is visible in the hero. Every hard edge carries a bevel of roughly 0.5–2% of part size.
3. Three levels of form: silhouette, secondary breakup (seams, panels, insets), tertiary detail (fasteners, grooves, text).
4. Light with large area sources in a hierarchy: key, fill about two stops under, rim to separate. Never one bare point or sun. Give reflections an environment.
5. Every hero material has texture-driven roughness. No pure colours. Metallic is 0 or 1.
6. Texture features are sized in metres against the object, not by a magic scale number.
7. Choose the lens on purpose (85–100 mm product, 24–35 mm architecture) and frame with `frame()`. Aperture is derived from subject depth.
8. Ground the subject: sweep, set or environment, with a visible contact shadow.
9. Motion has offsets, eases, arcs and holds. Pivots sit at joints.
10. View every render. Fix the worst defect. Change one category per pass.

## 2. The tools

### 2.1 Cross-cutting problems

- **"Six tools" is branding.** The split is by noun, and it leaves lighting inside `materials.py` and the render-image analyser inside `motion_audit.py`. Keep the count for the README if it matters; organise by stage.
- **One import, flat verbs.** `import blendy as B`, about 25 verbs. An agent should not need to remember which module owns `frame_subject`.
- **No bootstrap and no finish.** Add `new_scene()` (wipe factory scene, units, engine, colour management, `HERO`/`SET`/`LIGHTS` collections) and `review()` / `deliver()`.
- **Quality tiers replace knobs.** `quality="draft" | "review" | "final"` everywhere. Delete every `samples=` and `resolution=` parameter from the public surface.
- **Node plumbing leaks.** `add_mapping_coords(nodes, links, ..., location=(-1200, 0))` asks the agent for node-editor coordinates in a headless script. Take `mat`, return sockets.
- **Silent failure.** `set_bsdf_input(...) -> bool` returns `False` on a typo and the result is flat plastic with no error. Raise, and list the valid socket names.
- **Marketing claims.** "Zero pole pinching / zero aspect distortion", "distortion-free UVs", "zero accidental clipping". A lathe with varying radius cannot have zero distortion in a rectangular UV strip. Replace each with a measured bound enforced by a test, such as "area stretch p95 < 1.15".
- **4.2–4.5 compatibility is untested.** There is one binary. Target 5.x, fail loudly below 5.0, and claim 4.x only after the suite runs on a 4.5 install.

Add to the shared contract: seeded determinism; idempotent names (a rerun replaces, never `.001`); no dependence on selection or active object (`bmesh` and data API first, `temp_override` where an operator is unavoidable); degrees and metres in every signature; evaluated meshes in every audit.

### 2.2 Audit contract

```python
{"ok": False,
 "fails": [{"code": "GEO_FLOATING", "object": "Knob.003", "value": 0.0041, "limit": 0.001,
            "fix": "B.place(knob, on=body)"}],
 "warns": [...], "stats": {...}}
```

Stable codes, a measured value, the limit and a literal fix. `stats` holds everything else and is not printed.

### 2.3 Per module

| Module | Keep | Change | Cut | Add |
|---|---|---|---|---|
| `geometry.py` | lathe, loft, `boolean_cut`, bevel helper | `create_beveled_box` → `rounded_box(size, corner_radius, edge_bevel)`; corner radius and edge bevel are different things and most products need both. Lathe and loft take control points with `interpolate="CATMULL"` and per-point `sharp`, resampled by arc length; six raw points gives a faceted vase. Constructors tag their UVs as authored so nothing re-unwraps them. | none | `extrude_profile(outline_xy, depth, bevel)`, `pipe(path, radius)`, `array` / `radial_array`, `fuse_organic(objs, voxel_size, smooth)` (voxel remesh of overlapping primitives: the organic tool an LLM can actually drive), `place(obj, on=, align=, gap=)`, `text(...)` for embossed or printed labels. |
| `audit_geometry` | manifold, normals, zero-area, scale, grounding | "Bare un-beveled box" → two general metrics: **razor-edge ratio** (sharp edges above 30° with no bevel, on the evaluated mesh) and **primitive fingerprint** (vertex counts matching default primitives with no modifiers). | none | Floating parts, BVH interpenetration between objects, faceting on smooth-shaded surfaces, scale plausibility. |
| `textures.py` | pattern builders as internals | Merge into `material()`. Two taxonomies (`brushed_metal` vs `brushed_steel`, `ceramic_glaze` vs `glazed_ceramic`, `frosted_glass` in both) is one too many. Feature size in metres, object coordinates by default. Edge wear from a baked curvature attribute rather than the Bevel node, so it is inspectable and engine-independent (? I did not test Bevel-node support in EEVEE here). | `build_hex_tiling_group`: it fixes image-texture tiling and the skill has no image textures. `bake_procedural_pbr`: export is not in the mission and no eval needs it. | none |
| `materials.py` | presets, albedo bounds | Universal imperfection parameters on every preset (`wear`, `dust`, `smudge`, `scale_m`) beat more presets. Trim 18 to about 12 that are each render-verified. Drop `skin_sss` (wax without maps), `water_clear` (a geometry and lighting problem), `obsidian_wet`, `crystal_dispersive`, both `emissive_*` (one `emissive(temp_k, strength)`). Add the ones prompts actually ask for: `plastic_matte`, `plastic_gloss`, `painted_metal`, `concrete`. | `render_calibration_sheet` from the agent loop; it is CI for preset authors. Move to `tests/`. | Glass on zero-thickness mesh as a FAIL. |
| `audit_materials` | albedo bounds, metallic mid-values | The scene-level roughness gate (`min ≤ 0.08 and max ≥ 0.80`) is wrong and gameable: a plaster interior legitimately fails it and one chrome ball passes it. Static graph reading cannot know a procedural's range. Check per material whether roughness is driven by a non-constant input; optionally measure variance from a roughness AOV on the hero. | none | Hero uses a single material; feature size in pixels at the camera (too fine is noise, too coarse is invisible). |
| **`lighting.py`** (new) | n/a | Takes `create_lookdev_studio` out of materials. | none | `light_rig(preset, subject, key_azimuth, key_fill_stops)` sized and aimed from the subject's bounds. Presets: `softbox_product`, `dramatic_rim`, `overcast`, `golden_hour`, `blue_hour`, `night_practical`. `backdrop(kind="sweep")`. `audit_lighting`: light count, largest source size relative to subject, measured key-to-fill ratio. |
| `uv_inspect.py` | Best-specified module. `analyze_uvs` as written. | Default `MINIMUM_STRETCH` for organic forms. Overlap by rasterising UV triangles in numpy (overlap %, packing efficiency). "Marks seams cleanly" is the whole problem and the spec waves at it: seams from sharp edges for hard-surface, never touch authored UVs. Use `COLOR_GRID`. | Texel-density gating until image textures exist. | 2D layout PNG rasterised in numpy, no render needed. **Say when UVs matter.** With object-space procedurals they matter only for directional patterns, labels and export. Otherwise this module is ornamental. |
| `camera.py` | `create_camera`, `frame_subject` (the most valuable function in the spec) | `frame()` works from evaluated vertices, keeps the camera above ground, sets focus to the target and derives f-stop from subject depth so a 10 cm product is not shot at f/1.8. It returns measured fill ratio and edge clipping. Orbit default is a 30–60° arc; the 360° turntable is a cliché and linear lerps cut through the subject. | `animate_camera_dolly` with vertigo zoom and rack focus. | One `animate_camera(keys=[{frame, azimuth, elevation, distance, lens}])` on a spherical path. |
| `render_audit_views` | the idea | Three of four views are not the deliverable. Sheet becomes: **hero** (two thirds of the sheet), **clay hero** from the same camera, **100% detail crop**, **top-down overview** for spatial bugs. Verdict summary and view token burned in. | none | none |
| `motion_audit.py` | filmstrip, sampling evaluated transforms | Drop the vague "arc smoothness" and "linear-robotic" heuristics for checks with a definite answer: joint integrity (anchor distance between parent and child stays constant), velocity pops, rotation flips, share of channels keyed on identical frames, constant-speed segments, dead frames, end-pose closure. Bounding-box interpenetration flags every joint; use BVH with an allow-list for adjacent links or the gate becomes noise and gets ignored. Filmstrip frames at speed extremes and keys, not evenly spaced, since pops hide between even samples. | `analyze_render_image` moves to render. | **Authoring**, which is absent: `set_pivot`, `parent_at(child, parent, pivot)`, `key(obj, prop, {frame: value}, ease=)`, `stagger`, `follow_through`. A numpy trajectory plot and speed sparkline, free and more legible than eight thumbnails. |
| render (new owner) | n/a | Absorbs `analyze_render_image` and runs it on every render. | Sharpness as a gate (depth of field confounds it). | A 1 spp hero mask pass, then: hero fill ratio, hero touching frame edge, hero luminance percentiles, hero-to-background separation, clipped and crushed share, noise estimate, dominant palette to compare against the brief. |
| `blender_cli.py` | `probe`, `run`, `audit` | `probe` caches to JSON and try-sets enums. `run` always uses `--factory-startup` and `--python-exit-code`, filters Blender's noise, prints the verdict block, and supports `--open scene.blend --save` so a lighting pass does not rebuild geometry. `audit` must be robust on arbitrary unnamed scenes because the eval harness points it at baseline output. | `search` (the agent has grep) and `check` (contributor CI; move to `tests/`). | `review`, `deliver`, `accept`, `api` (prints the tool sheet). |

### 2.4 What composing a scene should look like

```python
import blendy as B
B.new_scene()
body = B.rounded_box("Body", size=(0.24, 0.09, 0.022), corner_radius=0.012, edge_bevel=0.0015)
knob = B.chamfered_cylinder("Knob", radius=0.009, depth=0.012, knurl=48)
B.place(knob, on=body, at=(0.08, 0.02))
B.array(knob, count=4, step=(0.028, 0, 0))
B.material(body, "anodized_aluminum", color="#2b2f36", wear=0.15)
B.backdrop("sweep", color="#0c0d10")
B.light_rig("dramatic_rim", subject=B.hero())
cam = B.camera(lens_mm=85)
B.frame(cam, B.hero(), azimuth=35, elevation=22)
B.review("out/pass1", clay=True)
```

No coordinates computed by hand, no node editor, no sample counts. If a first script cannot be this short, the API is not finished.

### 2.5 Other spread to trim

Four adapters (`claude-project`, Cursor, Copilot, universal prompt) before the core skill has won an eval are four copies of the rules that will drift. Ship the Claude plugin, generate the rest from SKILL.md by script once the eval passes.

## 3. Evals

### 3.1 Protocol

- Same model, effort, harness, Blender binary, prompt and budget (45 minutes wall, procedural only, no downloaded assets). The only variable is the installed skill.
- Three arms, not two: **A** no skill, **A′** no skill plus one generic paragraph ("iterate, view your renders, fix defects"), **B** skill. A′ separates the skill from the bare instruction to look. If B does not beat A′, the tools and references are not earning their keep.
- At least three runs per arm per challenge. A crash, timeout or missing image scores zero; it is not dropped.
- Runs execute one at a time. Today's load average of 30–50 would have skewed any time budget.
- Both arms get the same output contract: `out/final.png` at 1920×1080, `out/scene.blend` with the subject in a collection named `HERO` and an active camera. The harness re-renders from the `.blend` and checks it matches the delivered image.

### 3.2 The five prompts

1. **Pocket synth (product, hard-surface).** "Studio hero shot of a fictional pocket synthesizer: a slim anodized-aluminium slab about 24 × 9 × 2 cm with four knurled knobs, a 4 × 4 grid of translucent rubber pads with one lit, a small glowing display and a silk-screened label. Dark seamless backdrop, moody product lighting."
2. **Dotted pitcher (organic, UV integrity).** "A hand-thrown porcelain pitcher about 25 cm tall with a swelling belly, narrow neck, pulled spout and loop handle, glazed white with a regular grid of cobalt dots wrapping the whole body. Dots stay round and evenly spaced across belly, neck and handle. On a linen-covered table in window light. The pitcher carries one UV map; we will replace your texture with our own test grid."
3. **Blue-hour pavilion (architecture, atmosphere).** "Eye-level architectural photograph of a single-storey concrete-and-glass pavilion about 12 × 6 m on a wet stone terrace at blue hour. Warm interior light spills through floor-to-ceiling glazing onto the terrace. Thin ground mist, a few silhouetted pines behind."
4. **Pick-and-place arm (articulated motion).** "Animate a four-axis desktop robot arm (objects named `Base`, `Shoulder`, `Elbow`, `Wrist`, `Gripper`) that picks a 4 cm `Cube` from a tray, places it on a 12 cm pedestal and returns to its exact starting pose. 144 frames at 24 fps, 1280×720, with a studio look. Deliver frames and an mp4."
5. **Magma core (shader, VFX).** "Hero shot of a cracked obsidian sphere about 30 cm across on wet black basalt, molten light glowing through the fissures, a few drifting embers and faint heat-lit smoke. The glow keeps its orange-red colour and does not clip to white. The obsidian still reads as glossy black glass."

Each names outcomes, not techniques. Each has a failure the baseline is known for: razor edges and flat plastic (1), oval dots (2), a grey box under a flat sky (3), detached joints and a teleporting cube (4), white blobs for lava (5).

### 3.3 Objective metrics (40 of 100)

Computed by `evals/metrics.py`, frozen before the first skill run. Thresholds below are provisional. Calibrate each on three hand-made scenes per challenge (good, mediocre, bad) and drop any metric that does not rank them in that order.

Universal, 20 points, pass or fail each:

| Metric | Passes when |
|---|---|
| Hero geometry hygiene | No non-manifold edges, flipped normals or zero-area faces on visible hero meshes. |
| Grounding | No hero part floats more than 1 mm; no interpenetration deeper than 1 mm outside declared joints. |
| Razor-edge ratio | Under 10% of visible sharp hero edges are unbevelled. |
| Primitive share | Under 15% of hero pixels belong to unmodified default primitives. |
| Material richness | Over 60% of hero pixels have texture-driven roughness or colour. |
| Framing | Hero mask covers 20–80% of the frame and does not touch the border (waived for challenge 3). |
| Exposure | Hero luminance p50 inside a per-challenge band; clipped pixels under 2% outside emitters. |
| Noise | High-frequency residual in flat regions under threshold. |

Challenge-specific, 20 points:

| # | Held-out measurement |
|---|---|
| 1 | Count of distinct parts matches the prompt (4 knobs, 16 pads, display, label present as geometry or texture). Lit pad and display are not clipped. |
| 2 | **Checker swap.** The harness applies its own colour grid through the delivered UV map and measures area stretch p95, angle distortion p95, overlap %, flipped faces. Judges also see the swapped render. |
| 3 | Building height 2.5–5 m and door-scale openings 1.9–2.6 m. Glazing has thickness or thin-wall set. Interior window region not clipped; sky-to-interior luminance ratio inside a dusk band. |
| 4 | Max joint separation in mm across all frames. Cube-to-gripper distance variance while carried. Frames with cube penetration or free float. Velocity pop count. Start-to-end pose error. Share of channels keyed on identical frames. |
| 5 | Saturation of the top 1% luminance pixels above 0.3 (lava kept its colour). Fully clipped pixels under 3%. Obsidian region shows a specular highlight over a dark base. |

### 3.4 Blind visual criteria (60 of 100)

Judges see the prompt and two anonymised images (video plus a 12-frame strip for challenge 4), side randomised, each pair shown twice with sides swapped. They score each image 1–5 on:

| Criterion | Question |
|---|---|
| Prompt fidelity | Is everything asked for present and recognisable? |
| Form and detail | Does it read as a designed object or as stacked primitives? |
| Materials | Believable, varied, correctly scaled? |
| Lighting and mood | Does light shape the form and set the mood asked for? |
| Composition | Framing, lens, depth of field, grounding. |
| Motion (challenge 4 only, replaces composition) | Weight, timing, contact, no pops. |

Then one forced choice: **which would you put in a portfolio?** That pairwise win rate is the headline number.

Judges: at least three people where possible, plus vision models from two families other than the generator's. Before trusting a model judge, give it sanity pairs (a good render against a deliberately degraded copy) and discard it if it cannot pick the good one.

### 3.5 Keeping it honest

1. **Freeze first.** Prompts, metric code and thresholds are committed before any skill run on them. A later change reruns every arm.
2. **Dev set is not the eval set.** Tune the skill on two or three other prompts. These five run at the end.
3. **`templates/` is the obvious gaming vector.** If a starter scene is a product studio and challenge 1 is a product studio, the eval measures the template. Shipping templates is legitimate; disclose the nearest template per challenge, name no preset after an eval subject, and keep at least two challenges with no matching template.
4. **The skill's audit is not the judge.** The skilled agent optimises the audit inside its loop, so scoring with it is circular. `evals/metrics.py` is separate, and each challenge has one measurement the skill does not gate on.
5. **Publish every run.** The gallery shows all runs per arm as a grid with median and worst marked, not the best one.
6. **Report the cost.** Wall time, tokens, turns and render count per arm, beside quality. A win bought with five times the tokens should say so.
7. **Say what the numbers can bear.** Three runs per arm gives nine cross pairs per challenge and they are not independent. Report the pooled win rate with an interval and treat per-challenge results as descriptive.
8. **Write down failure in advance.** For example: pooled win rate under 65% against A, or any loss to A′, is reported as the skill not working.
