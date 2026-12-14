# Blenduh — Production Blender 5.x Agent Skill

A production-grade agent skill and Python toolkit for driving **Blender 5.x** headlessly (or live over localhost) from AI coding agents (Claude Code, Cursor, Codex, Gemini, and others) — turning rough box-primitive, flat-plastic Blender outputs into look-dev-verified studio deliverables.

Built through **14 empirically verified Blender 5.3.1 research tracks**, **9 custom Blender Python tools** behind one ergonomic `import blenduh as B` API, **2,090 live headless Blender 5.3.1 checks** (zero deprecation warnings), and a multi-arm **blind A/B + iteration-ablation + cross-model benchmark**.

---

## Why This Exists

AI agents writing raw `bpy` scripts fail in predictable ways:
1. **Nobody looks at the render** — scripts render once and ship floating parts, flat lighting, or clipped highlights.
2. **Blender 5.x broke legacy training data** — `action.fcurves`, `scene.node_tree`, `CompositorNodeComposite`, `ShaderNodeTexMusgrave`, `sky_type='NISHITA'`, `mesh.use_auto_smooth`, `BLENDER_EEVEE_NEXT`, and `mod["Socket_2"]` are all removed or crash in Blender 5.3.1.
3. **Raw primitives + uniform roughness + broken UVs** — razor-sharp unbeveled boxes, constant `0.5` roughness, non-manifold handle junctions, and stretched UVs give away amateur CG immediately.

**Blenduh v2.0** enforces a **clay-first visual review loop** with:
- A flat `import blenduh as B` toolkit covering smooth geometry, metre-scaled procedural PBR textures, calibrated OpenPBR materials & lighting rigs, Jacobian UV stretch diagnostics, aspect-exact framing/rendering, slotted-action rigging/motion QA, **procedural 2D decals/OLED displays/labels (`graphics.py`)**, and **organic evergreens/terrain/GeoNodes scatter/mist (`environment.py`)**.
- **Two-stage fast look-dev** (`--stage geo` → `base.blend` → `--stage lookdev` via `blender_cli.py run --open`), avoiding geometry rebuilds while iterating shaders and lighting.
- A **4-panel look-dev contact sheet** (`HERO`, `CLAY`, `DETAIL 100%`, `OVERVIEW`) with an **unambiguous random 3-character visual proof token** burned into the corner (`blender_cli.py accept <dir> <TOKEN> --defects "..."`) — proving the agent actually opened and inspected the pixels.
- A **≤ 15-line stdout verdict block** (`FAIL CODE measured -> literal fix`), non-zero exit codes (`--python-exit-code 3`, exit `2` on failed delivery), and an optional **localhost live Blender bridge** (`blenduh_mcp_bridge.py`).
- A **Claude Code Plugin + Stop Hook** (`.claude-plugin/`) that blocks finishing a turn with unaccepted or failing renders (`claude plugin validate .` → 0 warnings).

---

## Verification Gallery (Live Blender 5.3.1 · Cycles Metal)

| 4-Panel Review Sheet (burned-in view token) | Pitcher UV Diagnostic (`COLOR_GRID` + Heatmap) |
|---|---|
| ![4-Panel Review Sheet](gallery/verify_review_sheet.png) | ![Pitcher UV Diagnostic](gallery/verify_uv_pitcher.png) |

| Procedural 2D Decals & OLED Screens (`graphics.py`) | Organic Evergreens, Terrain & Mist (`environment.py`) |
|---|---|
| ![Graphics Verification](gallery/verify_graphics.png) | ![Environment Verification](gallery/verify_environment.png) |

**21 Calibrated OpenPBR Material Presets** (live Blender 5.3.1 calibration grid):
![Material Calibration Sheet](gallery/verify_material_calibration.png)

---

## Comparative Benchmark Results (v2.0)

Evaluated on **Blender 5.3.1 (Apple M4 Pro Metal GPU)** using an independent scorer ([evals/metrics.py](evals/metrics.py) `v1.1.0`, `blenduh_imported: false`) and strictly blind side-swapped visual judging by fresh **Claude Fable 5.2 (`effort: "high"`)** instances (100% orientation-swap consistency across every pair). Full methodology, `v1 → v1.1 → v2.0` progression, render-time cost tables, and honest caveats are in [evals/RESULTS.md](evals/RESULTS.md).

### 1. Opus 5.5: Baseline vs Blenduh Skill v2.0 (All 5 Challenges)

| Challenge | Obj Base (/40) | Obj Skill v2.0 (/40) | Blind Vis Base (/60) | Blind Vis Skill v2.0 (/60) | Total Base (/100) | Total Skill v2.0 (/100) | Blind Winner |
|---|---:|---:|---:|---:|---:|---:|---|
| **C1 Pocket Synth** *(product, decals)* | 39.38 | **40.00** | 46.8 | **48.0** | 86.18 | **88.00** | **Skill v2.0** |
| **C2 Dotted Pitcher** *(UV test-grid swap)* | 36.84 | **40.00** | 45.6 | **48.0** | 82.44 | **88.00** | **Skill v1.1** |
| **C3 Blue-Hour Pavilion** *(arch, pines, mist)* | 30.91 | **39.92** | 37.2 | **51.6** | 68.11 | **91.52** | **Skill v2.0** |
| **C4 Pick-and-Place Arm** *(144f MP4)* | 38.50 | **39.99** | 45.6 | **48.0** | 84.10 | **87.99** | **Skill** |
| **C5 Magma Core** *(shader, VFX, smoke)* | 35.00 | **38.88** | **49.2** | 38.4 | **84.20** | 77.28 | Baseline |
| **TOTAL (/500)** | **180.63** | **198.78 (+18.16)** | **224.4** | **234.0 (+9.6)** | **405.03** | **432.78 (+27.75)** | **4/5 (80%) visual · 5/5 obj** |

### 2. Iteration Ablation (`Arm A′`) & Cross-Model Transfer (`Sonnet 5.5`) (`C1–C3`)

| Matchup (`C1–C3`, `/300` max) | Objective (`/120`) | Blind Visual (`/180`) | Combined (`/300`) | Blind Wins |
|---|---:|---:|---:|---|
| **Opus 5.5: Arm A′ (Generic Loop) vs Skill v2.0** | 103.04 vs **119.92 (+16.88)** | 133.2 vs **153.6 (+20.4)** | 236.24 vs **273.52 (+37.28)** | **3/3 (100% Sweep)** |
| **Sonnet 5.5: Baseline vs Skill v2.0**\* | 103.72 vs **118.90 (+15.19)** | **157.2** vs 152.4 (−4.8) | 260.92 vs **271.30 (+10.39)** | 1/3 visual · **3/3 obj · 2/3 total** |

*\*Wave-3 `sonnet_baseline` and `arm_a_prime` had root `AGENTS.md` auto-loaded by the harness (Blender 5.x API rules, no skill/tools); see [evals/RESULTS.md](evals/RESULTS.md) for full breakdown.*

| Pocket Synth (Baseline vs Skill v2.0) | Dotted Pitcher + UV Swap (Arm A′ vs Skill) | Blue-Hour Pavilion (Baseline vs Skill v2.0) |
|---|---|---|
| ![C1](gallery/eval_c1_pocket_synth.png) | ![C2 Arm A'](gallery/eval_aprime_c2_dotted_pitcher.png) | ![C3](gallery/eval_c3_blue_hour_pavilion.png) |

---

## Quickstart

### Requirements
- **Blender 5.0+** (verified on **Blender 5.3.1** macOS Apple Silicon Metal & CPU; auto-discovers `/Applications/Blender.app/Contents/MacOS/blender`, `blender` on `PATH`, or `$BLENDER_BIN`).
- **Python 3.10+** (pure stdlib outside Blender; zero pip dependencies).

### Probe Your Blender Environment
```bash
python3 skills/blender-production/tools/blender_cli.py probe
python3 skills/blender-production/tools/blender_cli.py api
```

### Run a Scene Script Headlessly
```python
import blenduh as B

B.new_scene()
body = B.rounded_box("Body", size=(0.24, 0.09, 0.020), corner_radius=0.012, edge_bevel=0.0015)
knob = B.chamfered_cylinder("Knob", radius=0.009, depth=0.012, knurl=40)
B.place(knob, on=body, at=(-0.05, 0.015))
B.array(knob, count=4, step=(0.028, 0, 0))
B.material(body, "anodized_aluminum", color="#2b2f36", wear=0.10)

canvas = B.decal_canvas(1024, 384, bg=(0.0, 0.0, 0.0, 0.0))
canvas.text(40, 40, "MOTH-16", scale=4, color="#e8eaee")
canvas.waveform(40, 140, 420, 120, kind="saw", color="#ff7a22")
B.apply_decal(body, canvas, face="+Z", region=(-0.09, -0.02, 0.09, 0.03), emission_strength=2.2)

B.backdrop("sweep", color="#0c0d10")
B.light_rig("softbox_product", subject=B.hero())
cam = B.camera(lens_mm=90)
B.frame(cam, B.hero(), azimuth_deg=35, elevation_deg=22)
B.review("out/pass1", quality="draft")
```

```bash
python3 skills/blender-production/tools/blender_cli.py run my_scene.py
# Inspect out/pass1/sheet.png, read the 3-char token in the bottom-right corner:
python3 skills/blender-production/tools/blender_cli.py accept out/pass1 <TOKEN> --defects "1. ...; 2. ...; 3. ..."
```

### Install as an Agent Skill
- **Claude Code Plugin:** Install in one step (replace `<owner>/<repo>` with your clone/fork hosting the marketplace, or point Claude Code directly at this repo's `.claude-plugin/plugin.json`, which ships the `blender-production` skill, 512 px icon, and automatic Stop hook; verified via `claude plugin validate .`):

```bash
/plugin install blenduh --marketplace <owner>/<repo>
```

- **Cursor:** Copy [adapters/cursor/blender-production.mdc](adapters/cursor/blender-production.mdc) into `.cursor/rules/`.
- **Other Agents:** Copy [adapters/universal-system-prompt.md](adapters/universal-system-prompt.md) or load [skills/blender-production/SKILL.md](skills/blender-production/SKILL.md).
- **Optional Live Blender GUI Bridge + MCP server:** Start `skills/blender-production/tools/blenduh_mcp_bridge.py` inside a live Blender session to send `exec` / `scene_info` / `viewport_render` requests over `127.0.0.1` TCP without restarting Blender. `python3 skills/blender-production/tools/blender_cli.py mcp --print-config` prints a copy-pasteable config for the zero-dependency stdio MCP server (`blenduh_mcp_server.py`) plus the Blender launch one-liner; `mcp --serve` runs it. Headless work never touches it.

---

## The 9 Custom Blender Tools (`skills/blender-production/tools/blenduh/`)

1. **[geometry.py](skills/blender-production/tools/blenduh/geometry.py)** — Smooth beveled/rounded boxes, knurled cylinders, Catmull-Rom arc-length lathes & lofts (uniform-scale banded UVs), Bishop-frame pipes, organic voxel fusion, manifold-safe booleans, relational `place(on=, at=, world=)`, arrays, embossed text, and evaluated-mesh `audit_geometry()`.
2. **[textures.py](skills/blender-production/tools/blenduh/textures.py)** — 11 metre-scaled multi-scale procedural PBR patterns (`brushed_metal`, `anodized_grain`, `ceramic_glaze`, `weathered_stone`, `concrete`, `wood_grain`, `woven_fabric`, `wet_surface`, `frosted_glass`, domain-warped `obsidian_magma`, `uv_dot_grid`), Cycles+EEVEE edge wear, and clean metallic `wear`/`smudge`/`dust` layers.
3. **[materials.py](skills/blender-production/tools/blenduh/materials.py)** — 21 calibrated OpenPBR presets (Rec.709 `F0`/`F82`, `clear_glass` Transmission `1.0`), 8 subject-bounds-scaled lighting rigs (incl. graded `blue_hour` and image-based `hdri` with a packed procedural studio fallback) with soft-gradient specular cards & `preserve_exposure`, backdrops/sweeps, zero-warning Blender 5.3 `compositor_effects` post stack, calibration sheet, and `audit_materials()` / `audit_lighting()`.
4. **[uv_inspect.py](skills/blender-production/tools/blenduh/uv_inspect.py)** — Vectorized 3×2 Jacobian area-weighted conformal/area stretch metrics, flipped/zero-area detection, numpy-rasterized overlap & packing efficiency, SLIM `MINIMUM_STRETCH` unwrap, pure-numpy 2D layout PNG, and side-by-side `COLOR_GRID` + stretch heatmap renders.
5. **[camera.py](skills/blender-production/tools/blenduh/camera.py)** — Aspect-exact `view_frame()` framing solver with 2-point vertical tilt-shift, safe thin-lens DOF, spherical camera arcs, unified `render()` / `review()` / `deliver(samples=)` pipeline with a decal-aware DETAIL 100% crop (`detail_target=`), hero-mask image QA (`IMG_HERO_SMALL`), and volume-aware clay renders.
6. **[motion.py](skills/blender-production/tools/blenduh/motion.py)** — Pivots & matrix-preserving parenting, Blender 5.3 slotted-action keyframing (`key`, `key_with_overshoot`, `stagger_keys`), zero-pop pre-bent IK armature chains (`arm.collections`), MAD-robust motion pop/linearity QA, joint-integrity checks, world-space BVH ground/clipping checks, sparkline filmstrips, and Cycles-default H.264 MP4 export (`render_mp4(engine="AUTO", samples=)`).
7. **[graphics.py](skills/blender-production/tools/blenduh/graphics.py)** — Zero-dependency pure-numpy anti-aliased 2D canvas (`decal_canvas`: text, rounded rects, dial tick rings, OLED waveforms, speaker/LED grids, lines) + object-space face-masked `apply_decal()` that works cleanly without unwrapping, and prints external logos (`image_path=`, `region=`, aspect-kept `fit`).
8. **[environment.py](skills/blender-production/tools/blenduh/environment.py)** — Lacy photographic conifers with sky gaps (`pine_tree(openness=, bare_trunk=)`), seeded silhouette tree lines (`tree_line`), multi-octave displaced ground/basalt slabs (`terrain_patch`), Geometry Nodes Poisson instancing (`scatter`), and auto-tagged height-falloff ground haze with ellipsoidal soft edges (`mist_volume(edge_softness=)`).
9. **[ingest.py](skills/blender-production/tools/blenduh/ingest.py)** — Real-world asset staging (`import_asset`: `.glb`/`.gltf`/`.obj`/`.fbx`/`.usd*`/`.stl`/`.ply`/`.blend` → `HERO`, hierarchy-preserving, scaled to `target_size`, grounded, audited) and `inspect_asset()` summaries.

---

## Repository Structure

```text
blenduh/
├── skills/blender-production/
│   ├── SKILL.md                     # Crisp 178-line entry point, clay-first loop, 10 rules, 5.x traps
│   ├── references/                  # 7 focused TL;DR-first guides compiled from 14 research tracks
│   ├── tools/
│   │   ├── blender_cli.py           # Stdlib CLI: probe, run (--open), review, deliver, accept, audit, api, mcp
│   │   ├── blenduh_mcp_bridge.py    # Optional localhost TCP bridge for live interactive Blender sessions
│   │   ├── blenduh_mcp_server.py    # Opt-in zero-dependency stdio MCP server in front of the bridge
│   │   └── blenduh/                 # _compat.py + 9 custom Blender tools
│   └── templates/                   # Generic starters: studio_hero.py (--stage geo|lookdev), exterior_arch.py
├── .claude-plugin/                  # Claude Code plugin manifest, 512px icon + review Stop hook
├── adapters/                        # Auto-generated Cursor & universal adapters
├── scripts/generate_adapters.py     # Syncs adapters & checks SKILL.md against live toolkit
├── research/                        # 14 empirically verified Blender 5.3.1 research reports + design blueprint
├── tests/                           # 14 live Blender 5.3.1 test suites (2,090 checks, 0 warnings)
├── evals/                           # Frozen 5-challenge harness, independent metrics v1.1.0 & RESULTS.md
└── gallery/                         # Verified tool outputs & side-by-side v2.0 eval comparisons
```

## License

MIT — see [CREDITS.md](CREDITS.md) for paper, dataset, and reference attributions.
