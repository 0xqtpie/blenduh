# evals/ — frozen, independent A/B harness

Protocol: `research/00-fable-architecture-taste.md` §3. Frozen 2026-12-14, before any skill run on these prompts. Any change to these files means re-running every arm. Each score JSON records the sha256 of `metrics.py`, `imgio.py` and `challenges.json`.

| File | Role |
|---|---|
| `challenges.json` | The 5 frozen prompts, output contracts, arms (A / A′ / B), exposure bands and declared template overlap (`c1`, `c5` → `studio_hero.py`; `c3` → `exterior_arch.py`; `c2`, `c4` → none). |
| `metrics.py` | 40-point objective scorer, run inside headless Blender 5.3.1. **Never imports `blenduh`.** |
| `imgio.py` | PNG read/write, area resize and a 5×7 bitmap font. stdlib + numpy. |
| `compare_sheet.py` | Labelled side-by-side sheets plus anonymised LEFT/RIGHT blind pairs with a hidden key. |

## Score one run

```bash
/Applications/Blender.app/Contents/MacOS/blender --background --factory-startup --python-exit-code 3 \
  --python evals/metrics.py -- --challenge c1_pocket_synth --dir runs/c1/B/r1 --out runs/c1/B/r1/score.json
```

A run directory holds `final.png` (exact contract resolution), `scene.blend` (hero in collection `HERO`, active camera), and for c4 also `animation.mp4` (> 10 KB). If any of these is missing, unreadable or wrong, the run scores **0/40** and the reasons are listed in the JSON. Before opening the blend, the scorer writes a 0/40 placeholder JSON, so a crash still leaves a zero on disk. The blend is opened with scripts disabled and is never saved.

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

Every threshold lives in `FROZEN` in `metrics.py` and is echoed into each score JSON.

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
