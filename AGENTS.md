# AGENTS.md

Guidance for coding agents and contributors developing the `blenduh` repository. To **use** the skill rather than modify it, read [skills/blender-production/SKILL.md](skills/blender-production/SKILL.md).

## Commands

```bash
# Probe local Blender 5.x runtime & GPU
python3 skills/blender-production/tools/blender_cli.py probe --refresh

# Verify SKILL.md, references, live verbs, and generated adapters stay 100% in sync
python3 scripts/generate_adapters.py --check

# Regenerate adapters after editing SKILL.md
python3 scripts/generate_adapters.py

# Validate Claude Code plugin manifest & Stop hook
claude plugin validate .

# Run all 14 live Blender 5.3.1 test suites (2,090 checks, 0 warnings)
BLENDER=/Applications/Blender.app/Contents/MacOS/blender
for t in verify_compat_live test_geometry test_textures test_materials test_uv_inspect test_camera test_motion test_graphics test_environment test_ingest test_metrics_v3; do
  "$BLENDER" --background --factory-startup --python-exit-code 3 --python "tests/${t}.py"
done
python3 tests/test_mcp_bridge.py
python3 tests/test_mcp_server.py
python3 tests/test_integration.py

# Print the opt-in MCP client config + live Blender launch one-liner (never needed headless)
python3 skills/blender-production/tools/blender_cli.py mcp --print-config

# Score an evaluation run independently (never imports blenduh)
"$BLENDER" --background --factory-startup --python-exit-code 3 \
  --python evals/metrics.py -- --challenge c1_pocket_synth --dir <run_dir> --out <score_json>
```

## Engineering Rules

1. **Blender 5.x native, zero deprecation warnings:** Every test runs with `DeprecationWarning` treated as an error. Never introduce `Material.use_nodes`, `scene.node_tree`, `CompositorNodeComposite`, `action.fcurves`, `ShaderNodeTexMusgrave`, `ShaderNodeMixRGB`, `sky_type='NISHITA'`, `mesh.use_auto_smooth`, `BLENDER_EEVEE_NEXT`, `mod["Socket_2"]`, or `bpy.ops.uv.cube_project`.
2. **Never invoke Blender without `--python-exit-code 3`:** Plain `blender --background --python` exits `0` on uncaught Python exceptions. Always route through `blender_cli.py run` or pass `--python-exit-code 3`.
3. **Zero external pip dependencies:** Everything in `skills/blender-production/tools/` uses Python stdlib + Blender's bundled `bpy`, `bmesh`, `mathutils`, `bpy_extras`, and `numpy`.
4. **No double-AgX on contact sheets:** Never call `bpy.data.images.save_render()` on already-sRGB tiles. Use `_compat.save_rgba_u8_png()`.
5. **Keep `SKILL.md` lean (`<= 185` lines, aim for `<= 178`):** `scripts/generate_adapters.py --check` enforces line budget, live verb/default sync, required v2.0 + v3.0 verbs, preset and light-rig list sync, reference path existence, and live keyword names on every `B.verb(...)` call in `references/`.
6. **Keep `evals/` independent:** `evals/metrics.py` must NEVER import `blenduh`. Do not modify frozen prompts or thresholds in `evals/challenges.json` / `evals/metrics.py` without re-scoring all arms.
7. **Look at actual renders:** Whenever changing shaders, lighting rigs, framing, or geometry UV math, re-render the affected gallery sheets and inspect the PNG pixels directly before committing.
