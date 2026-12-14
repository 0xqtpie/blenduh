# Blendy — Production Blender 5.x Agent Skill

A production-grade agent skill and Python toolkit for driving **Blender 5.x** headlessly from AI coding agents (Claude Code, Cursor, Codex, Gemini, and others) — turning rough box-primitive, flat-plastic Blender outputs into look-dev-verified studio deliverables.

Built through **14 empirically verified Blender 5.3.1 research tracks**, **6 custom Blender Python tools** behind one ergonomic `import blendy as B` API, **1,172 live headless Blender 5.3.1 checks** (zero deprecation warnings), and an independent **5-challenge blind A/B benchmark**.

---

## Why This Exists

AI agents writing raw `bpy` scripts fail in predictable ways:
1. **Nobody looks at the render** — scripts render once and ship floating parts, flat lighting, or clipped highlights.
2. **Blender 5.x broke legacy training data** — `action.fcurves`, `scene.node_tree`, `CompositorNodeComposite`, `ShaderNodeTexMusgrave`, `sky_type='NISHITA'`, `mesh.use_auto_smooth`, `BLENDER_EEVEE_NEXT`, and `mod["Socket_2"]` are all removed or crash in Blender 5.3.1.
3. **Raw primitives + uniform roughness** — razor-sharp unbeveled boxes and constant `0.5` roughness look like cheap CG plastic.

**Blendy** enforces a **clay-first visual review loop** with:
- A flat `import blendy as B` toolkit covering smooth geometry, metre-scaled procedural PBR textures, calibrated OpenPBR materials & lighting rigs, Jacobian UV stretch diagnostics, aspect-exact framing/rendering, and slotted-action rigging/motion QA.
- A **4-panel look-dev contact sheet** (`HERO`, `CLAY`, `DETAIL 100%`, `OVERVIEW`) with a **random 3-character visual proof token** burned into the corner (`blender_cli.py accept <dir> <TOKEN> --defects "..."`) — proving the agent actually opened and inspected the pixels.
- A **≤ 15-line stdout verdict block** (`FAIL CODE measured -> literal fix`) and non-zero exit codes (`--python-exit-code 3`, exit `2` on failed delivery).
- A **Claude Code Plugin + Stop Hook** (`.claude-plugin/`) that blocks finishing a turn with unaccepted or failing renders.

---

## Verification Gallery (Live Blender 5.3.1 · Cycles Metal)

| 4-Panel Review Sheet (with burned-in view token) | Pitcher UV Diagnostic (`COLOR_GRID` + Stretch Heatmap + Layout) |
|---|---|
| ![4-Panel Review Sheet](gallery/verify_review_sheet.png) | ![Pitcher UV Diagnostic](gallery/verify_uv_pitcher.png) |

**21 Calibrated OpenPBR Material Presets** (live Blender 5.3.1 calibration grid):
![Material Calibration Sheet](gallery/verify_material_calibration.png)

---

## 5-Challenge Comparative A/B Benchmark (Baseline vs Blendy Skill)

Evaluated head-to-head on **Opus 5.5 (`effort: "high"`)** + **Blender 5.3.1 (Apple M4 Pro Metal GPU)** with an independent scorer (`evals/metrics.py`, `blendy_imported: false`) and blind side-swapped visual judging by **Claude Fable 5.2**. See full methodology, v1 failure forensics, and all comparisons in [evals/RESULTS.md](evals/RESULTS.md).

| Challenge | Objective Base (/40) | Objective Skill v1.1 (/40) | Blind Visual Base (/60) | Blind Visual Skill v1.1 (/60) | Combined Base (/100) | Combined Skill v1.1 (/100) | Blind Visual Winner |
|---|---:|---:|---:|---:|---:|---:|---|
| **C1 Pocket Synth** | 39.38 | **39.83** | **50.4** | 48.0 | **89.78** | 87.83 | Baseline *(−2.4 visual)* |
| **C2 Dotted Pitcher** *(UV swap)* | 36.84 | **40.00** | 45.6 | **48.0** | 82.44 | **88.00** | **With Skill v1.1** |
| **C3 Blue-Hour Pavilion** | 30.91 | **39.89** | 43.2 | **52.8** | 74.11 | **92.69** | **With Skill v1.1** |
| **C4 Pick-and-Place Arm** *(144f)* | 38.50 | **39.99** | 45.6 | **48.0** | 84.10 | **87.99** | **With Skill** |
| **C5 Magma Core** *(VFX/smoke)* | 29.00 | **33.64** | **52.8** | 38.4 | **81.80** | 72.04 | Baseline |
| **TOTAL (/500)** | **174.63** | **193.34 (+18.72)** | **237.6** | **235.2** | **412.23** | **428.55 (+16.32)** | **3/5 visual · 5/5 objective** |

*v1 originally scored `1/5` blind visual (`392.59/500`) despite `5/5` objective wins — blind visual judging caught 5 real tool bugs (clay override hiding volumes, over-bright `dramatic_rim`/`blue_hour`, coarse `anodized_grain`, un-warped `obsidian_magma`, object-space UV FAIL friction). Fixing them in v1.1 drove a **+35.96-point leap** to `428.55/500`.*

| Dotted Pitcher (+ Held-Out UV Grid Swap) | Blue-Hour Pavilion | Pick-and-Place Arm (144f) |
|---|---|---|
| ![C2](gallery/eval_c2_dotted_pitcher.png) | ![C3](gallery/eval_c3_blue_hour_pavilion.png) | ![C4](gallery/eval_c4_robot_arm.png) |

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
import blendy as B

B.new_scene()
body = B.rounded_box("Body", size=(0.24, 0.09, 0.022), corner_radius=0.012, edge_bevel=0.0015)
knob = B.chamfered_cylinder("Knob", radius=0.009, depth=0.012, knurl=40)
B.place(knob, on=body, at=(-0.05, 0.015))
B.array(knob, count=4, step=(0.028, 0, 0))
B.material(body, "anodized_aluminum", color="#2b2f36", wear=0.12)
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
- **Claude Code Plugin:** Point Claude Code at this repo (`.claude-plugin/plugin.json` ships the `blender-production` skill + automatic Stop hook; verified via `claude plugin validate .`).
- **Cursor:** Copy [adapters/cursor/blender-production.mdc](adapters/cursor/blender-production.mdc) into `.cursor/rules/`.
- **Other Agents:** Copy [adapters/universal-system-prompt.md](adapters/universal-system-prompt.md) or load [skills/blender-production/SKILL.md](skills/blender-production/SKILL.md).

---

## The 6 Custom Blender Tools (`skills/blender-production/tools/blendy/`)

1. **[geometry.py](skills/blender-production/tools/blendy/geometry.py)** — Smooth beveled/rounded boxes, knurled cylinders, Catmull-Rom arc-length lathes & lofts (uniform-scale banded UVs), Bishop-frame pipes, organic voxel fusion, manifold-safe booleans, relational `place()`, arrays, embossed text, and evaluated-mesh `audit_geometry()`.
2. **[textures.py](skills/blender-production/tools/blendy/textures.py)** — 11 metre-scaled multi-scale procedural PBR patterns (`brushed_metal`, `anodized_grain`, `ceramic_glaze`, `weathered_stone`, `concrete`, `wood_grain`, `woven_fabric`, `wet_surface`, `frosted_glass`, domain-warped `obsidian_magma`, `uv_dot_grid`), Cycles+EEVEE `max(Bevel, AO_inside)` edge wear, and universal `wear`/`smudge`/`dust` layers.
3. **[materials.py](skills/blender-production/tools/blendy/materials.py)** — 21 calibrated OpenPBR presets (Rec.709 `F0`/`F82`), 7 subject-bounds-scaled lighting rigs (`softbox_product`, `dramatic_rim`, `window_light`, `daylight_arch`, `golden_hour`, `blue_hour`, `night_practical`), backdrops/sweeps, zero-warning Blender 5.3 `compositor_effects` post stack, calibration sheet, and `audit_materials()` / `audit_lighting()`.
4. **[uv_inspect.py](skills/blender-production/tools/blendy/uv_inspect.py)** — Vectorized 3×2 Jacobian area-weighted conformal/area stretch metrics, flipped/zero-area detection, numpy-rasterized overlap & packing efficiency, SLIM `MINIMUM_STRETCH` unwrap, pure-numpy 2D layout PNG, and side-by-side `COLOR_GRID` + stretch heatmap renders.
5. **[camera.py](skills/blender-production/tools/blendy/camera.py)** — Aspect-exact `view_frame()` framing solver with 2-point vertical tilt-shift, safe thin-lens DOF, spherical camera arcs, unified `render()` / `review()` / `deliver()` pipeline, hero-mask image QA, and volume-aware clay renders.
6. **[motion.py](skills/blender-production/tools/blendy/motion.py)** — Pivots & matrix-preserving parenting, Blender 5.3 slotted-action keyframing (`key`, `key_with_overshoot`, `stagger_keys`), zero-pop pre-bent IK armature chains (`arm.collections`), MAD-robust motion pop/linearity QA, joint-integrity checks, world-space BVH ground/clipping checks, sparkline filmstrips, and H.264 MP4 export.

---

## Repository Structure

```text
blendy/
├── skills/blender-production/
│   ├── SKILL.md                     # Crisp 169-line entry point, clay-first loop, 10 rules, 5.x traps
│   ├── references/                  # 7 focused TL;DR-first guides compiled from 14 research tracks
│   ├── tools/
│   │   ├── blender_cli.py           # Stdlib CLI: probe, run, review, deliver, accept, audit, api
│   │   └── blendy/                  # _compat.py + 6 custom Blender tools
│   └── templates/                   # Generic starters: studio_hero.py, exterior_arch.py
├── .claude-plugin/                  # Claude Code plugin manifest + review-enforcement Stop hook
├── adapters/                        # Auto-generated Cursor & universal adapters
├── scripts/generate_adapters.py     # Syncs adapters & checks SKILL.md against live toolkit
├── research/                        # 14 empirically verified Blender 5.3.1 research reports + design blueprint
├── tests/                           # 8 live Blender 5.3.1 test suites (1,172 checks, 0 warnings)
├── evals/                           # Frozen 5-challenge A/B harness, independent metrics & RESULTS.md
└── gallery/                         # Verified tool outputs & side-by-side eval comparisons
```

## License

MIT — see [CREDITS.md](CREDITS.md) for paper, dataset, and reference attributions.
