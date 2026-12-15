<h1 align="center">Blenduh</h1>

<p align="center">
  <b>The agent skill that gets AI coding agents to ship portfolio-grade Blender 5.x renders,<br>
  by making them look at every render before they call it done.</b>
</p>

<p align="center">
  <img alt="release v1.0.0" src="https://img.shields.io/badge/release-v1.0.0-ff7a22">
  <img alt="Blender 5.x native" src="https://img.shields.io/badge/Blender-5.x_native-e87d0d">
  <img alt="2,138 live checks passing" src="https://img.shields.io/badge/live_checks-2%2C138_passing-2ea44f">
  <img alt="0 pip dependencies" src="https://img.shields.io/badge/pip_dependencies-0-2ea44f">
  <img alt="MIT license" src="https://img.shields.io/badge/license-MIT-blue">
</p>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#before-and-after">Before and after</a> ·
  <a href="#benchmarks">Benchmarks</a> ·
  <a href="#why-agents-fail-at-blender-and-how-blenduh-fixes-it">How it works</a> ·
  <a href="#quickstart">Quickstart</a>
</p>

![Blue-hour pavilion: no skill vs with Blenduh](gallery/showcase_pavilion.png)

<p align="center"><sub>
Same prompt, same model (Claude Opus 5.5). <b>Left:</b> no skill. <b>Right:</b> with Blenduh.<br>
Stacked-cone trees and block furniture become lacy evergreens, a furnished and lit interior, wet paving reflections and ground mist. <b>68.1 → 91.5 / 100 (+23.4).</b>
</sub></p>

![ORRERY P-16 pocket synthesizer, rendered by Claude Sonnet 5.5 with Blenduh](gallery/hero_synth_orrery.png)

<p align="center"><sub>
Built end to end by Claude Sonnet 5.5 with Blenduh: satin anodized aluminium, silk-screened legends, a glowing OLED waveform, translucent pads, knurled knobs, corner screws. <b>40 / 40</b> on the independent technical audit.
</sub></p>

| 10 / 10 | 3 / 3 | +36.0 pts | 2,138 |
|:---:|:---:|:---:|:---:|
| technical wins over the same model without the skill | sweep against an agent told to *"iterate, render often, open every render, and fix defects"* | ahead across 10 challenges, blind-judged on side-swapped pairs | live headless Blender 5.3.1 checks, 0 deprecation warnings |

Works with **Claude Code, Cursor, Codex, Gemini, OpenCode** and anything else that can run a shell command. Scenes are plain Python scripts that start with `import blenduh as B`.

---

## Install

**Requirements:** Blender 5.0+ (verified on 5.3.1, macOS Apple Silicon) and Python 3.10+. No pip installs. Blender is found through `$BLENDER_BIN`, the macOS app bundle, or `blender` on `PATH`.

### Claude Code (plugin, with the Stop hook)

```bash
/plugin install blenduh --marketplace 0xqtpie/blenduh
```

That installs the `blender-production` skill and a Stop hook that blocks the turn from ending on a failing or unviewed render.

### Cursor

```bash
git clone https://github.com/0xqtpie/blenduh
mkdir -p .cursor/rules && cp blenduh/adapters/cursor/blender-production.mdc .cursor/rules/
```

### Codex, Gemini, OpenCode and any other agent

Clone the repo, then load [adapters/universal-system-prompt.md](adapters/universal-system-prompt.md) as a system prompt, or point the agent at [skills/blender-production/SKILL.md](skills/blender-production/SKILL.md). Both adapters call the toolkit at `skills/blender-production/tools/blender_cli.py`, so tell the agent where your clone lives.

### Check your setup

```bash
python3 skills/blender-production/tools/blender_cli.py probe
```

### Optional: drive a live Blender GUI over MCP

Headless work never needs this. If you want an agent to work inside a Blender window you already have open:

```bash
python3 skills/blender-production/tools/blender_cli.py mcp --print-config
```

It prints a ready-to-paste MCP server config and the Blender launch line for the localhost bridge. The server is stdlib-only, like everything else here.

---

## Before and after

Every pair below is the same prompt on the same model (Claude Opus 5.5), with and without the skill. Scores are out of 100: 40 from an independent technical audit, 60 from a blind visual judge.

### Dotted pitcher, plus a UV test the agent never sees

![Dotted pitcher and held-out UV grid swap](gallery/showcase_pitcher_uv.png)

For the bottom row, the scorer swaps a UV test grid onto the delivered mesh. Without the skill the labels come out mirrored and sheared, with a hard seam down the body. With Blenduh it is one continuous, unflipped SLIM unwrap. **40 / 40 technical.**

### Iced espresso glass

![Iced espresso glass](gallery/showcase_espresso.png)

Opaque white "sugar-cube" ice becomes clear ice inside double-walled borosilicate, with a warm amber backlight carrying through the rim and coaster. **78.7 → 89.2 (+10.5).**

### Newton's cradle, 120 frames

![Newton's cradle with 8-frame filmstrips](gallery/showcase_cradle.png)

Stretched, striped wood grain and doubled wires become satin brass, taut hair-thin V-wires, lacquered walnut, an engraved brass plaque and studio HDRI reflections, under a smooth 15° camera orbit. **83.2 → 90.8 (+7.6).**

### Pick-and-place robot arm, 144 frames

![Pick-and-place robot arm with 8-frame filmstrips](gallery/showcase_robot_arm.png)

A floor plane whose edge sits in frame becomes a seamless dark studio sweep, with a bolted base ring, capped pivots and slotted links. Joints hold at 0.0 mm separation across all 144 frames. **84.1 → 88.0 (+3.9).**

### It lifts smaller models too

![Blue-hour pavilion rendered by Claude Sonnet 5.5 with Blenduh](gallery/hero_pavilion_sonnet.png)

<p align="center"><sub>
Claude Sonnet 5.5 with Blenduh: lacy pine silhouettes, board-formed concrete with tie-rod holes, recessed soffit lights, wet slate reflections, layered dusk mist.<br>
Across three challenges Sonnet 5.5 gains <b>+15.1 points</b> with the skill and wins every technical audit.
</sub></p>

## Benchmarks

| Matchup | Technical audit | Blind visual | Combined |
|---|---|---|---|
| **All 10 challenges** vs Opus 5.5 alone | **10 / 10 wins** · 398.0 vs 371.6 of 400 | 6 / 10 wins · 466.8 vs 457.2 of 600 | **864.8 vs 828.8** of 1000 (**+36.0**) |
| Core 5 challenges vs Opus 5.5 alone | 5 / 5 wins | **4 / 5 wins** | 432.8 vs 405.0 of 500 (**+27.8**) |
| vs an agent told to iterate and inspect every render (3 challenges, no skill) | 3 / 3 wins | 3 / 3 wins | 273.5 vs 236.2 of 300 (**+37.3**) |
| Sonnet 5.5 + Blenduh vs Sonnet 5.5 alone (3 challenges) | 3 / 3 wins | tied, 156.0 vs 156.0 | 274.8 vs 259.7 of 300 (**+15.1**) |

- **Technical audit (40 pts):** [evals/metrics.py](evals/metrics.py) opens each delivered `.blend` and checks manifold geometry, flipped UVs, real bevels, solid optics and multi-frame kinematics. It never imports `blenduh`.
- **Blind visual (60 pts):** fresh Claude Fable 5.2 judges score anonymized side-by-side pairs. Every pair is judged twice with the sides swapped, and the two orientations agreed on the winner every time.
- **The loop is cheaper than brute force.** On the pocket synth, the "iterate and inspect" agent spent 24 renders and 12.0 minutes. Blenduh got a better result from 6 review sheets in 4.3 minutes, 2.8× faster.
- **Where it loses:** four of the ten on combined score, all on looks: magma core (−6.9), rangefinder (−6.4), jade owl (−3.2) and reading nook (−0.3). One run per arm per challenge.

Full methodology, per-challenge numbers and every loss: [evals/RESULTS.md](evals/RESULTS.md).

---

## Why agents fail at Blender, and how Blenduh fixes it

Agents writing raw `bpy` fail in three predictable ways:

1. **Nobody looks at the render.** The script runs once and ships floating parts, flat light and clipped highlights.
2. **Their training data is Blender 2.8–4.x.** Blender 5.x removed a long list of APIs. Scripts crash, or worse, silently do nothing.
3. **Primitives, flat roughness, broken UVs.** Unbevelled boxes, a constant `0.5` roughness and stretched textures read as amateur CG at a glance.

### A clay-first review loop

| Stage | What happens | Gate |
|---|---|---|
| **0 Brief** | Six comment lines: subject, real-world size, light, palette, lens, what the viewer notices first | Written before any code |
| **1 Clay** | Form, grounding, backdrop, light rig, camera. No materials | Silhouette reads; no geometry, image or lighting FAIL |
| **2 Look-dev** | Calibrated materials, then the hero detail no preset makes: screens, legends, fasteners, interiors | 0 FAIL |
| **3 Polish** | Fix the single worst visible defect. One category per pass | That defect is gone, nothing regressed |
| **4 Deliver** | Final-quality render of the accepted scene | 0 FAIL and the last review was accepted |

Every pass ends in `B.review()`, which runs numeric audits, prints a verdict of 15 lines or fewer where each FAIL ends in a literal fix (`-> B.place(knob, on=body)`), and renders a four-panel contact sheet in seconds.

### A proof token burned into the pixels

![Four-panel review sheet with burned-in token](gallery/verify_review_sheet.png)

`HERO` · `CLAY` · `DETAIL 100%` (auto-aimed at the largest decal, here a stamped PNG logo) · `OVERVIEW`. The three characters in the corner are the point. To move on, the agent has to run:

```bash
blender_cli.py accept out/pass2 FKY --defects "1. handle dots too small; 2. ...; 3. ..."
```

The token is never printed to stdout, so the way to get it is to open the image. A wrong token exits `1`. Three visible defects are required even when every audit passes, and the first one becomes the next pass.

### A Stop hook that holds the line

In Claude Code, the plugin's Stop hook checks the newest review before a turn can end. If it has FAILs or was never accepted, the turn is blocked with instructions to open the sheet and fix the top defect. It gives up after three blocks on an unchanged report, so it can't trap a session.

### Blender 5.x native, no 4.x traps

The skill ships the live replacement for every dead API it knows about, and the toolkit wraps them:

| Dead in 5.x | What Blenduh uses |
|---|---|
| `render.engine = 'BLENDER_EEVEE_NEXT'` | `'BLENDER_EEVEE'` via `B.new_scene(engine=...)` |
| `action.fcurves` | Slotted actions via `B.key(...)` |
| `scene.node_tree`, `CompositorNodeComposite` | `scene.compositor_effects` via `B.compositor_post()` |
| `ShaderNodeTexMusgrave`, `ShaderNodeMixRGB` | `ShaderNodeTexNoise`, `B.new_mix_node` |
| `mod["Socket_2"] = v` | `B.set_gn_input(mod, name, v)` |

Plain `blender --background --python` also exits `0` when your script throws. `blender_cli.py run` exits `3`, so a crash can't pass for a render.

---

## The 9 custom tools (`import blenduh as B`)

One flat namespace over nine modules in [skills/blender-production/tools/blenduh/](skills/blender-production/tools/blenduh/). Stdlib plus Blender's bundled `bpy`, `bmesh`, `mathutils` and `numpy`.

| Module | What the agent gets |
|---|---|
| [geometry.py](skills/blender-production/tools/blenduh/geometry.py) | Bevelled rounded boxes, knurled cylinders, lathes, lofts, twist-free pipes, organic voxel fusion, manifold-safe booleans, embossed text, arrays, and `place(on=, at=)` grounding instead of Z arithmetic |
| [textures.py](skills/blender-production/tools/blenduh/textures.py) | 11 procedural PBR patterns scaled in metres (brushed metal, concrete, wood grain, woven fabric, wet surface and more), plus `wear`, `smudge` and `dust` layers |
| [materials.py](skills/blender-production/tools/blenduh/materials.py) | 21 calibrated OpenPBR presets, 8 light rigs scaled to the subject (softbox, rim, window, daylight, golden hour, blue hour, night, HDRI), backdrops, compositor post |
| [uv_inspect.py](skills/blender-production/tools/blenduh/uv_inspect.py) | Stretch, flip and overlap metrics, SLIM minimum-stretch unwrap, colour-grid and stretch-heatmap diagnostic renders |
| [camera.py](skills/blender-production/tools/blenduh/camera.py) | Aspect-exact framing solver, architectural tilt-shift, safe depth of field, camera orbits, and the `review()` / `deliver()` pipeline with image QA |
| [motion.py](skills/blender-production/tools/blenduh/motion.py) | Pivots and parenting, slotted-action keyframes with overshoot and stagger, IK chains, motion-pop, joint and ground-contact checks, filmstrips, MP4 export |
| [graphics.py](skills/blender-production/tools/blenduh/graphics.py) | `decal_canvas`: anti-aliased vector type in Blender's bundled Inter, tick rings, waveforms, grids. `apply_decal` prints it, or any PNG logo, without unwrapping |
| [environment.py](skills/blender-production/tools/blenduh/environment.py) | Lacy conifers, seeded tree lines, displaced terrain, Geometry Nodes scatter, soft-edged ground mist |
| [ingest.py](skills/blender-production/tools/blenduh/ingest.py) | `import_asset` for `.glb` `.gltf` `.obj` `.fbx` `.usd*` `.stl` `.ply` `.blend`: scaled, grounded and audited on the way in |

`blender_cli.py api` prints every verb with its live signature.

## Quickstart

`my_scene.py`:

```python
import blenduh as B

B.new_scene(quality="draft")

# Form: metres, bevelled, grounded with place() instead of Z arithmetic
body = B.rounded_box("Body", size=(0.24, 0.09, 0.020), corner_radius=0.012, edge_bevel=0.0015)
knob = B.chamfered_cylinder("Knob", radius=0.009, depth=0.012, bevel_width=0.001, knurl=40)
B.place(knob, on=body, at=(-0.085, -0.012))
knobs = B.array(knob, count=4, step=(0.028, 0, 0))

# Look: calibrated OpenPBR presets, with wear and smudges
B.material(body, "anodized_aluminum", color="#2b2f36", wear=0.10)
B.material(knobs, "brushed_steel", smudge=0.15)

# Graphics: Inter silk-screen legends and tick rings, printed as a decal (no UV unwrap)
cv = B.decal_canvas(1024, 384)
cv.text(0.06, 0.10, "MOTH-16", size=0.13, color="#e8eaee")
for i, label in enumerate(("CUTOFF", "RES", "DECAY", "VOL")):
    x = 0.146 + i * 0.1167
    cv.tick_ring(x, 0.633, 0.15, count=11, color="#e8eaee")
    cv.text(x, 0.90, label, size=0.055, align="center", color="#e8eaee")
B.apply_decal(body, cv, plane="XY")

# Set, light, camera, then the review sheet
B.backdrop("sweep", color="#0c0d10", subject=B.hero())
B.light_rig("softbox_product", subject=B.hero())
cam = B.camera(lens_mm=90)
B.frame(cam, B.hero(), azimuth_deg=35, elevation_deg=24)
B.review("out/pass1", quality="draft")
```

Run it:

```bash
python3 skills/blender-production/tools/blender_cli.py run my_scene.py
```

```text
BLENDUH REVIEW out/pass1   0 FAIL  3 WARN   sheet: out/pass1/sheet.png
  WARN IMG_FLAT_SILHOUETTE hero p50 0.10 vs bg 0.11: subject merges with background -> darken/lighten backdrop, add r...
  WARN IMG_LOW_KEY        HERO low-key (p50 0.10, p95 0.67)            -> OK if intentionally dark/moody; otherwise l...
  WARN IMG_LOW_CONTRAST   p95-p05 = 0.20                               -> stronger key:fill ratio, darker backdrop
NEXT: open out/pass1/sheet.png, read the 3-char token in the corner, then run:
      blender_cli.py accept out/pass1 <TOKEN> --defects "1. ...; 2. ...; 3. ..."
```

Open the sheet, read the token, accept with three defects, then fix the first one:

```bash
python3 skills/blender-production/tools/blender_cli.py accept out/pass1 <TOKEN> \
  --defects "1. body merges with the backdrop; 2. title crowds the knob row; 3. tick rings hide behind the knobs"
```

When a pass is clean and accepted, swap `B.review(...)` for `B.deliver("out/final")` to get the 1920×1080 final and the saved `.blend`.

**Starting from a real asset instead?** Two lines stage it for the same loop:

```python
chair = B.import_asset("scans/chair.glb", target_size=0.9)                  # longest side 0.9 m, resting on z = 0, audited
B.import_asset("props/lamp.usdc", target_size=0.45, collection="SET")       # set dressing, outside the HERO collection
```

Fuller starters, including the two-stage flow that builds heavy geometry once and iterates look-dev without rebuilding it: [templates/studio_hero.py](skills/blender-production/templates/studio_hero.py) and [templates/exterior_arch.py](skills/blender-production/templates/exterior_arch.py).

---

## Toolkit proof gallery

Written by [tests/test_integration.py](tests/test_integration.py) on Blender 5.3.1 (Cycles, Metal). Each sheet carries its own proof token.

**`graphics.py`** — a `decal_canvas` faceplate with Inter legends and tick rings, an emissive OLED waveform, a UV-wrapped dot pattern and a stamped logo badge, next to the source canvas.

![Graphics verification sheet](gallery/verify_graphics.png)

**`materials.py`** — all 21 calibrated OpenPBR presets under the `softbox_product` rig.

![Material calibration sheet](gallery/verify_material_calibration.png)

**`environment.py`** — a lacy tree line, displaced terrain, scattered rocks and soft-edged mist at dusk.

![Environment verification sheet](gallery/verify_environment.png)

## Repository layout

```text
blenduh/
├── skills/blender-production/
│   ├── SKILL.md                  # the skill: clay-first loop, 10 rules, verbs, 5.x traps
│   ├── references/               # 7 focused guides; the agent reads at most one per task
│   ├── templates/                # studio_hero.py, exterior_arch.py
│   └── tools/
│       ├── blender_cli.py        # probe · run · review · deliver · accept · audit · api · mcp
│       ├── blenduh/              # the 9 tools behind `import blenduh as B`
│       ├── blenduh_mcp_bridge.py # optional localhost bridge for a live Blender session
│       └── blenduh_mcp_server.py # optional stdio MCP server in front of the bridge
├── .claude-plugin/               # plugin manifest, marketplace entry, Stop hook
├── adapters/                     # generated Cursor rule and universal system prompt
├── evals/                        # 10-challenge harness, independent scorer, RESULTS.md
├── tests/                        # 14 live Blender suites, 2,138 checks
├── research/                     # the Blender 5.3.1 research behind the references
├── scripts/generate_adapters.py  # keeps adapters and SKILL.md in sync with the live toolkit
└── gallery/                      # every image on this page
```

Contributing or hacking on the toolkit? [AGENTS.md](AGENTS.md) has the test commands and engineering rules.

## License

MIT. See [LICENSE](LICENSE), and [CREDITS.md](CREDITS.md) for the papers, datasets and projects this builds on.
