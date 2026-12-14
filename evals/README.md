# evals/ — frozen, independent A/B harness

Protocol: `research/00-fable-architecture-taste.md` §3. Frozen 2026-12-14, before any skill run on these prompts. Any change to these files means re-running every arm. Each score JSON records the sha256 of `metrics.py`, `imgio.py` and the challenge file that defines the scored challenge.

Two frozen sets, one scorer (harness **2.0.0**):
- `challenges.json` (`@1`): **c1–c5**, the original A/B set. Their scoring math is byte-for-byte the 1.1.0 code; 2.0.0 only adds paths c1–c5 never reach (re-verified: stored c1, c3, c4, c5 scores reproduce metric-for-metric).
- `challenges_v3.json` (`@3`): **c6–c10**, the unseen generalization set, frozen 2026-12-14 **before any blenduh v3.0 tool change**. No subject overlaps `studio_hero.py` or `exterior_arch.py`. Adds `baseline_isolation`: Baseline arms run from an empty `/tmp` working directory outside this repo so `AGENTS.md` and repo files cannot leak into Baseline context.

| File | Role |
|---|---|
| `challenges.json` | The 5 frozen prompts, output contracts, arms (A / A′ / B), exposure bands and declared template overlap (`c1`, `c5` → `studio_hero.py`; `c3` → `exterior_arch.py`; `c2`, `c4` → none). |
| `challenges_v3.json` | The 5 held-out generalization prompts c6–c10 (daylight interior, refractive glass, SSS sculpt, curved hard-surface, physics animation), same protocol plus `baseline_isolation`. Template overlap: none. |
| `metrics.py` | 40-point objective scorer, run inside headless Blender 5.3.1. **Never imports `blenduh`.** Searches both challenge files unless `--challenges` is given. |
| `imgio.py` | PNG read/write, area resize and a 5×7 bitmap font. stdlib + numpy. |
| `compare_sheet.py` | Labelled side-by-side sheets plus anonymised LEFT/RIGHT blind pairs with a hidden key. |

## Score one run

```bash
/Applications/Blender.app/Contents/MacOS/blender --background --factory-startup --python-exit-code 3 \
  --python evals/metrics.py -- --challenge c1_pocket_synth --dir runs/c1/B/r1 --out runs/c1/B/r1/score.json
```

A run directory holds `final.png` (exact contract resolution), `scene.blend` (hero in collection `HERO`, active camera), and for c4 and c10 also `animation.mp4` (> 10 KB). If any of these is missing, unreadable or wrong, the run scores **0/40** and the reasons are listed in the JSON. Before opening the blend, the scorer writes a 0/40 placeholder JSON, so a crash still leaves a zero on disk. The blend is opened with scripts disabled and is never saved.

**Universal (8 × 2.5 = 20):**
- `hero_hygiene`: non-manifold, inconsistent or inverted normals, zero-area faces.
- `grounding`: contact graph. Every hero assembly must reach the environment within 5 mm. Gross interpenetration is also checked.
- `bevel_discipline`: share of edges sharper than 35° that are unbevelled.
- `non_primitive_form`: pixel share of unmodified cubes, cylinders and spheres.
- `material_richness`: pixel share of materials whose colour or roughness is texture-driven, with a valid albedo.
- `framing`: 1-spp ID-mask render; coverage 12–85 % and no border touch (border waived for c3).
- `exposure_clipping`: hero luma p50 inside the challenge band; clipped pixels under 3.5 %.
- `render_reproducibility`: a real light, sky or emitter; AgX or Khronos PBR Neutral; a low-res re-render that matches `final.png`.

**Challenge-specific (20):**
- c1: part count, a 16-pad cluster, a 4-knob cluster, slab dimensions, dark backdrop, unclipped emissive accent.
- c2: **UV checker swap** (`eval_uv_swap.png`) plus Jacobian angle and area p95, flipped faces and UV overlap.
- c3: building scale, glazing with thickness or thin wall, warm-interior vs cool-dusk contrast.
- c4: required names, timing and mp4, per-frame joint separation, cube transport and rigid carry, pose closure, teleport pops, plus an **8-frame filmstrip** (`eval_filmstrip.png`).
- c5: sphere scale, lava colour (harness 1.1.0: the hottest 20 % of the **warm glow pixels inside the sphere** keep saturation ≥ 0.30 and an orange-red hue, with < 2 % white-clipped core), white clipping (only scored when glow is present), glossy-black obsidian.

**Held-out challenge-specific (20, harness 2.0.0, thresholds in `FROZEN_V3`):**
- c6 reading nook: `interior_scale` 4 (hero span 1.5–9 m, height 0.7–4.5 m), `light_shadow_contrast` 6 (frame luma p90 − p10 ≥ 0.25, p10 ≥ 0.02, clipped ≤ 8 %), `material_roughness_spread` 5 (roughness span across scene materials ≥ 0.35), `sheer_translucency` 5 (a window/curtain/glass material with transmission, Translucent/Transparent BSDF, alpha or subsurface; half credit if the translucent material is not on a window/curtain-named object).
- c7 espresso glass: `vessel_scale` 4 (0.06–0.22 m tall and wide), `transmissive_glass` 6 (Transmission ≥ 0.8 or Glass BSDF, IOR 1.28–1.60, roughness ≤ 0.18, Cycles transmission and transparent bounces ≥ 8, read before any harness render), `warm_amber_liquid` 5 (R > B + 0.05 pixels inside the non-coaster hero mask + background p50 ≤ 0.20), `layered_assembly` 5 (≥ 3 parts or materials, clipped ≤ 5 %).
- c8 jade sculpt: `figurine_scale` 4 (0.12–0.30 m), `subsurface_enabled` 6 (Subsurface Weight ≥ 0.12 with scale > 0, or a Subsurface Scattering node, on the main sculpt; half credit elsewhere in HERO), `organic_mesh_craft` 5 (≥ 75 % smooth faces, ≥ 400 evaluated faces, no non-manifold edges), `celadon_tone_and_gradient` 5 (G ≥ R and G > B, saturation 0.06–0.75, p90 − p25 ≥ 0.15, background p50 ≤ 0.22).
- c9 rangefinder: `camera_dimensions` 4 (longest side 0.10–0.20 m, length/width 1.3–3.0), `multi_material_craft` 6 (chrome Metallic ≥ 0.8 + dark rough dielectric + Transmission ≥ 0.7 lens glass), `detailed_assembly` 5 (≥ 10 objects or ≥ 5 materials, red accent material or pixels), `studio_finish` 5 (background p50 ≤ 0.20, clipped ≤ 4 %, hero p90 − p10 ≥ 0.22).
- c10 Newton's cradle: `spheres_and_scale` 4 (`Ball_1`..`Ball_5` in HERO, exact name preferred, diameters 12–60 mm and equal, cradle 0.10–0.45 m), `energy_transfer_motion` 6 (Ball_1 and Ball_5 each travel ≥ 0.5 diameters from rest; Ball_3 ≤ 0.35 × the outer travel), `no_interpenetration_or_pops` 5 (min centre distance ≥ 0.85 × diameter over every frame, no teleport pops), `smooth_camera_orbit_and_mp4` 5 (mp4 / 24 fps / ≥ 100 frames, camera azimuth sweep 5–45° around the hero at a steady radius with no jumps), plus the **8-frame filmstrip** (`eval_filmstrip.png`) that `compare_sheet.py` adds as a second row.

Every threshold lives in `FROZEN` (c1–c5) or `FROZEN_V3` (c6–c10) in `metrics.py` and is echoed into each score JSON (`frozen_thresholds`, plus `frozen_thresholds_v3` for c6–c10).

Verification: `tests/test_metrics_v3.py` builds a procedural GOOD scene and deliberate defects for each of c6–c10 (flat roughness + opaque curtain, opaque black glass, no SSS, plastic chrome + opaque lens, frozen and colliding spheres), scores them through the CLI with DeprecationWarning as an error, and with `--regress` re-scores stored c1 and c5 runs against their score.json.

## Compare arms (plain python3)

```bash
python3 evals/compare_sheet.py --challenge c1_pocket_synth \
  --arm baseline=runs/c1/A/r1 --arm with_skill=runs/c1/B/r1 --arm baseline_generic=runs/c1/Ap/r1 --out runs/c1/compare
```

This writes:
- `compare_<id>.png`: the labelled sheet. Show it to people only after judging.
- `blind_<id>_<token>.png`: for each pair of arms, two images with random sides, the second swapped.
- `.blind_key_<id>.json`: the hidden key. It is never printed.

## Known limits (calibrate before trusting; see §3.3)

- Hero fallback without a `HERO` collection uses name and size heuristics.
- c1 pads and knobs are detected as geometry clusters only; pads that exist only as a texture are not found.
- c3 scale reads the union bbox of the hero set.
- c5 lava colour (harness 1.1.0) reads only warm glow pixels inside the sphere mask (R ≥ 0.25, R − B ≥ 0.08, luma ≥ 0.20), so neutral white studio speculars on glossy obsidian no longer count against it (v1.0 used the frame's top-1 % pixels, which were mostly those speculars). Lava that exists only outside the sphere is not scored; without a sphere mask a centre crop earns half credit at most.
- c4 joints are measured between consecutive named objects.
- c6–c10 material checks read the shader graph: constant inputs, or the output range of the nearest Map Range / Color Ramp / Value node. A raw texture wired straight into Roughness or Transmission counts as unknown.
- c7 / c8 "main object" is the hero part with the most mask pixels whose name is not a support (coaster, plinth, base ...).
- c10 sphere centres are evaluated mesh bbox centres per frame, so balls parented to pivots work; "rest" is each ball's lowest frame.
