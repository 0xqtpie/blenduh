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
  <a href="#how-you-use-it-just-prompt-your-agent">How you use it</a> ·
  <a href="#before-and-after">Before and after</a> ·
  <a href="#benchmarks">Benchmarks</a> ·
  <a href="#why-agents-fail-at-blender-and-how-blenduh-fixes-it">How it works</a>
</p>

![The Horologist's Observatory Workbench at Dusk, built by Claude with Blenduh](gallery/hero_orrery.png)

<p align="center"><sub>
<b>The Horologist's Observatory Workbench at Dusk.</b> A brass orrery with a glowing ribbed-glass sun, banded Jupiter, and Saturn silhouetted against a blue-hour window, under an emerald banker's lamp.<br>
Geometry, solid optical glass, OpenPBR materials, lighting and a 7-pass visual review by Claude + Blenduh in Blender 5.3.1. Seven bespoke image textures (dials, star chart, planets, walnut, book spines) generated with Codex imagegen.<br>
<b>Zero downloaded 3D assets. Zero manual clicks in Blender.</b> Read the script: <a href="examples/horologist_orrery/scene.py">examples/horologist_orrery/scene.py</a>.
</sub></p>

![Macro of the orrery gear train, zodiac ring, loupe and pocket chronometer](gallery/hero_orrery_macro.png)

<p align="center"><sub>
<b>Zoom in to 100%.</b> Meshing involute brass gears, an engraved zodiac ring, a refracting glass loupe over a Renaissance star-chart folio, and 3D blued Breguet hands on a moonphase pocket chronometer.<br>
Same scene, same lights, second camera.
</sub></p>

| 10 / 10 | 3 / 3 | +36.0 pts | 2.8× faster |
|:---:|:---:|:---:|:---:|
| technical audit wins over the same model without the skill | sweep against an agent told to *"iterate, render often, inspect every render, and fix defects"* | ahead across 10 blind-judged challenges | than that brute-force iterating agent on the pocket synth, with a better result |

**You describe the shot in plain English. Your agent writes the Blender Python, renders, inspects its own pixels and fixes what it sees.** Works with **Claude Code, Cursor, Codex, Gemini, OpenCode** and anything else that can run a shell command.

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

## How you use it: just prompt your agent

There is nothing to learn and nothing to code. Open Claude Code, Cursor or Codex and ask for the render you want:

```text
Build "The Horologist's Observatory Workbench at Dusk" in Blender: a grand brass
orrery with a glowing glass sun and real meshing gear trains on a walnut bench,
lit by an emerald banker's lamp against a blue-hour window. Use the dial,
star-chart and planet textures in ./textures. Deliver a 1920×1080 hero shot and
a macro of the gear train.
```

That is the whole interface. The skill triggers on any request to build, shade, light, render or animate in Blender, and the agent takes it from there. You never open Blender and never touch `bpy`.

### What happens next, without you

1. **It writes a brief, then builds in clay.** Six comment lines (subject, real-world size, light, palette, lens, what you notice first), then form, lighting and camera with no materials. It calls `B.review()`, opens the four-panel contact sheet, reads the 3-character proof token burned into the corner (`6PR` on this build), logs the defects it can see, and fixes the worst one.
2. **It keeps looking, pass after pass.** Look-dev, optics, camera, texture detail. Every pass ends in a fresh sheet, a fresh token and a fresh defect list, and the first defect on the list becomes the next pass.
3. **It delivers.** A 1920×1080 `final.png` and the `scene.blend` behind it, at **0 FAIL**. In Claude Code, the Stop hook blocks the turn from ending while the newest review is failing or its sheet was never accepted.

![Clay pass to final render of the orrery](gallery/hero_orrery_clay_to_final.png)

<p align="center"><sub>
<b>Clay pass → final render.</b> Same camera, same geometry. Everything between the two frames is the agent reviewing its own renders.
</sub></p>

### The real pass log from the render above

These are the defects the agent logged against its own renders on the orrery build, taken straight from its review reports.

| Pass | Token | Audit | What the agent caught on its own sheet |
|---|:---:|:---:|---|
| **1** Clay | `6PR` | 1 FAIL | Clay hero two stops hot: 14.7% of the frame clipped, bench and cloche blown to white. A shelf sconce burns a rectangle that competes with the sun globe. |
| **2** Look-dev | `GCQ` | 2 FAIL | Window light fogs the haze until the left half of the frame is white. The sun globe reads near-white instead of amber. The maker's plaque text runs under its own screws. |
| **3** Light | `YR7` | 2 FAIL | The back window is a white slab: a camera-facing area light is visible through the pane. The bench mirrors the window lights at a grazing angle. |
| **4** Exposure, optics | `33A` | **0 FAIL** | The lamp pool on the bench sits about five stops above everything else. Brass reads purple because it only mirrors the blue window. The loupe rim renders as a solid black ring. |
| **5** Macro | `WA3` | **0 FAIL** | In the macro draft, brass bleaches to cream at about 1.2 EV over target. The sun globe is too dim, lit only by its filament. |
| **6** Texture detail | `XVY` | **0 FAIL** | The chronometer dial renders blank: its artwork is mapped through the case's coordinates, not the dial's. |
| **7** Camera | `FV4` | **0 FAIL** | The dial is still hidden: the case lid sits 0.6 mm above the enamel. The macro frames too much plinth and not enough gear train. |
| **Deliver** | | **0 FAIL** | Hero and macro both ship clean at 1920×1080. |

Seven review sheets, 12 to 28 seconds each, about 20 minutes from first clay to last accepted pass. To move on from pass 1 the agent ran this, and the token exists nowhere but in the image:

```bash
blender_cli.py accept out/pass1 6PR --defects "1. IMG_SUBJECT_BRIGHT: clay HERO p50 0.83 and 14.7% clipped - LampKey/BrassCard/practicals are ~2 stops hot, bench and cloche blow to white; 2. ...; 3. ..."
```

Want to see what the agent actually wrote? Jump to [Under the hood](#under-the-hood-what-the-agent-writes).

---

## Before and after

Every pair below is the same prompt on the same model (Claude Opus 5.5), with and without the skill. Scores are out of 100: 40 from an independent technical audit, 60 from a blind visual judge.

### Blue-hour pavilion

![Blue-hour pavilion: no skill vs with Blenduh](gallery/showcase_pavilion.png)

Stacked-cone trees and block furniture become lacy evergreens, a furnished and lit interior, wet paving reflections and ground mist. **68.1 → 91.5 (+23.4).**

### Iced espresso glass

![Iced espresso glass](gallery/showcase_espresso.png)

Opaque white "sugar-cube" ice becomes clear ice inside double-walled borosilicate, with a warm amber backlight carrying through the rim and coaster. **78.7 → 89.2 (+10.5).**

### Newton's cradle, 120 frames

![Newton's cradle with 8-frame filmstrips](gallery/showcase_cradle.png)

Stretched, striped wood grain and doubled wires become satin brass, taut hair-thin V-wires, lacquered walnut, an engraved brass plaque and studio HDRI reflections, under a smooth 15° camera orbit. **83.2 → 90.8 (+7.6).**

### Dotted pitcher, plus a UV test the agent never sees

![Dotted pitcher and held-out UV grid swap](gallery/showcase_pitcher_uv.png)

For the bottom row, the scorer swaps a UV test grid onto the delivered mesh. Without the skill the labels come out mirrored and sheared, with a hard seam down the body. With Blenduh it is one continuous, unflipped SLIM unwrap. **40 / 40 technical, 82.4 → 88.0 (+5.6).**

### Pick-and-place robot arm, 144 frames

![Pick-and-place robot arm with 8-frame filmstrips](gallery/showcase_robot_arm.png)

A floor plane whose edge sits in frame becomes a seamless dark studio sweep, with a bolted base ring, capped pivots and slotted links. Joints hold at 0.0 mm separation across all 144 frames. **84.1 → 88.0 (+3.9).**

### It lifts smaller models too

![ORRERY P-16 pocket synthesizer, rendered by Claude Sonnet 5.5 with Blenduh](gallery/hero_synth_orrery.png)

<p align="center"><sub>
Built end to end by Claude Sonnet 5.5 with Blenduh: satin anodized aluminium, silk-screened legends, a glowing OLED waveform, translucent pads, knurled knobs, corner screws. <b>40 / 40</b> on the independent technical audit.
</sub></p>

![Blue-hour pavilion rendered by Claude Sonnet 5.5 with Blenduh](gallery/hero_pavilion_sonnet.png)

<p align="center"><sub>
Claude Sonnet 5.5 with Blenduh: lacy pine silhouettes, board-formed concrete with tie-rod holes, recessed soffit lights, wet slate reflections, layered dusk mist. <b>90.4 / 100 (+8.9).</b><br>
Across three challenges Sonnet 5.5 gains <b>+15.1 points</b> with the skill, wins every technical audit, and hits <b>94.0 / 100 (+7.3)</b> on the dotted pitcher.
</sub></p>

## Benchmarks

Same prompt, same model, with and without the skill. One arm gets Blenduh, the other gets nothing but Blender.

| Matchup | Wins | Score |
|---|---|---|
| **All 10 challenges** vs Claude Opus 5.5 alone | **10 / 10** technical audits (398.0 vs 371.6 of 400, **+26.4**) | **864.8 vs 828.8** of 1000 (**+36.0**) |
| **Core 5 challenges** vs Claude Opus 5.5 alone | **5 / 5** technical · **4 / 5** blind visual | **432.8 vs 405.0** of 500 (**+27.8**) |
| vs an agent told to *"iterate, render often, inspect every render, and fix defects"* (3 challenges, no skill) | **3 / 3** technical · **3 / 3** blind visual | **273.5 vs 236.2** of 300 (**+37.3**) |
| **Claude Sonnet 5.5** + Blenduh vs Sonnet 5.5 alone (3 challenges) | **3 / 3** technical | **274.8 vs 259.7** of 300 (**+15.1**) |

**Highlights, per challenge (score out of 100):**

| Challenge | Model | Without | With Blenduh | Gain |
|---|---|:---:|:---:|:---:|
| Blue-hour pavilion | Opus 5.5 | 68.1 | **91.5** | **+23.4** |
| Iced espresso glass | Opus 5.5 | 78.7 | **89.2** | **+10.5** |
| Blue-hour pavilion | Sonnet 5.5 | 81.5 | **90.4** | **+8.9** |
| Newton's cradle, 120 frames | Opus 5.5 | 83.2 | **90.8** | **+7.6** |
| Dotted pitcher + UV swap | Sonnet 5.5 | 86.7 | **94.0** | **+7.3** |
| Dotted pitcher + UV swap | Opus 5.5 | 82.4 | **88.0** | **+5.6** |
| Robot arm, 144 frames | Opus 5.5 | 84.1 | **88.0** | **+3.9** |

- **Technical audit (40 pts):** [evals/metrics.py](evals/metrics.py) opens each delivered `.blend` and checks manifold geometry, flipped UVs, real bevels, solid optics and multi-frame kinematics. It never imports `blenduh`.
- **Blind visual (60 pts):** fresh Claude Fable 5.2 judges score anonymized side-by-side pairs. Every pair is judged twice with the sides swapped, and the two orientations agreed on the winner every time.
- **The loop beats brute force, and it is cheaper.** Telling an agent to "iterate and inspect" is not the same as making it. On the pocket synth, that agent spent 24 renders and 12.0 minutes. Blenduh got a better result from 6 review sheets in 4.3 minutes: **2.8× faster**.

Full methodology and per-challenge tables for all ten challenges: [evals/RESULTS.md](evals/RESULTS.md).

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

In Claude Code, the plugin's Stop hook checks the newest review before a turn can end. If it has FAILs or was never accepted, the turn is blocked with instructions to open the sheet and fix the top defect. It releases after three blocks on an unchanged report, so it can't trap a session.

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

## The 9 custom tools the agent gets

One flat namespace (`import blenduh as B`) over nine modules in [skills/blender-production/tools/blenduh/](skills/blender-production/tools/blenduh/). Stdlib plus Blender's bundled `bpy`, `bmesh`, `mathutils` and `numpy`.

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

## Under the hood: what the agent writes

You prompt in English. Behind the scenes the agent writes plain Python scripts that start with `import blenduh as B`, runs them headless and reads the verdict. You never have to write or read any of it, but it is all there to inspect, diff and re-run.

The full script behind the hero render at the top of this page is [examples/horologist_orrery/scene.py](examples/horologist_orrery/scene.py), with its builders alongside it. A minimal scene looks like this:

<details>
<summary><b>A small scene script, the command that runs it, and the verdict that comes back</b></summary>

<br>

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

The agent runs it:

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

It opens the sheet, reads the token, accepts with three defects, then fixes the first one:

```bash
python3 skills/blender-production/tools/blender_cli.py accept out/pass1 <TOKEN> \
  --defects "1. body merges with the backdrop; 2. title crowds the knob row; 3. tick rings hide behind the knobs"
```

When a pass is clean and accepted, `B.review(...)` becomes `B.deliver("out/final")` for the 1920×1080 final and the saved `.blend`.

</details>

**Starting from a real asset?** Just say so in the prompt ("stage `scans/chair.glb` as the hero"). The agent stages it for the same loop in two lines:

```python
chair = B.import_asset("scans/chair.glb", target_size=0.9)                  # longest side 0.9 m, resting on z = 0, audited
B.import_asset("props/lamp.usdc", target_size=0.45, collection="SET")       # set dressing, outside the HERO collection
```

The starters the agent builds from, including the two-stage flow that builds heavy geometry once and iterates look-dev without rebuilding it: [templates/studio_hero.py](skills/blender-production/templates/studio_hero.py) and [templates/exterior_arch.py](skills/blender-production/templates/exterior_arch.py).

---

## Toolkit proof gallery

Written by [tests/test_integration.py](tests/test_integration.py) on Blender 5.3.1 (Cycles, Metal). Each sheet carries its own proof token.

**`graphics.py`:** a `decal_canvas` faceplate with Inter legends and tick rings, an emissive OLED waveform, a UV-wrapped dot pattern and a stamped logo badge, next to the source canvas.

![Graphics verification sheet](gallery/verify_graphics.png)

**`materials.py`:** all 21 calibrated OpenPBR presets under the `softbox_product` rig.

![Material calibration sheet](gallery/verify_material_calibration.png)

**`environment.py`:** a lacy tree line, displaced terrain, scattered rocks and soft-edged mist at dusk.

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
├── examples/horologist_orrery/   # the full script and textures behind the hero render
├── evals/                        # 10-challenge harness, independent scorer, RESULTS.md
├── tests/                        # 14 live Blender suites, 2,138 checks
├── research/                     # the Blender 5.3.1 research behind the references
├── scripts/generate_adapters.py  # keeps adapters and SKILL.md in sync with the live toolkit
└── gallery/                      # every image on this page
```

Contributing or hacking on the toolkit? [AGENTS.md](AGENTS.md) has the test commands and engineering rules.

## License

MIT. See [LICENSE](LICENSE), and [CREDITS.md](CREDITS.md) for the papers, datasets and projects this builds on.
