"""Cross-tool integration proof for blenduh + blender_cli.py (Blender 5.3.1, live).

ONE command runs everything from plain Python 3:

  python3 tests/test_integration.py [out_dir]

Plain-python phase (stdlib only) drives ``skills/blender-production/tools/blender_cli.py``:
``api``, ``probe``, ``run`` (this very file inside Blender, then a crash / ``sys.exit`` /
``--save`` / ``--open`` script), ``audit`` (the integration scene AND a factory baseline with
no HERO collection), ``review``, ``deliver`` (clean scene -> 0, floating hero -> 2,
``--samples N`` forwarded and recorded) and ``accept`` (bad token / placeholder defects
rejected, real token accepted).

Blender phase (this file under ``blender_cli.py run``) exercises all nine tools. The first six
share one scene:
``_compat.new_scene`` world / compositor reset, the flat ``import blenduh as B`` surface and
``api_sheet``, ``uv_inspect.analyze_uvs`` on EVERY ``geometry`` builder, real
``materials`` x ``textures`` calibration hand-off, and a ceramic pitcher (``lathe`` + ``pipe``
handle parented with ``motion.parent_at`` + ``uv_dot_grid`` cobalt dots) on a travertine
plinth beside a knurled anodized dial and brushed-brass cap, lit by
``light_rig("softbox_product")`` + ``backdrop("sweep")`` + ``compositor_post()`` and framed by
``camera.frame``. ``graphics`` (``B.decal_canvas`` + ``B.apply_decal``: silk-screened synth
faceplate, emissive OLED and a UV dot-grid cup) and ``environment`` (``B.terrain_patch`` +
``B.tree_line`` / ``B.pine_tree`` + ``B.scatter`` + ``B.mist_volume`` at dusk) each get their own
scene, reached only through the flat ``import blenduh as B`` surface. v3.0 adds ``ingest``
(``B.import_asset`` / ``B.inspect_asset`` on freshly exported .glb / .obj assets), the ``hdri``
light rig, external-logo decals (``B.apply_decal(obj, image_path=...)``) and a decal-aware review
DETAIL panel; the CLI phase also checks ``blender_cli.py mcp``. It writes five verification
sheets into ``gallery/``:

  gallery/verify_review_sheet.png          B.review(...)  4-panel sheet + burned-in token; DETAIL
                                           100% crops onto the plinth's external logo decal
  gallery/verify_uv_pitcher.png            B.render_uv_diagnostic(pitcher, mode="BOTH")
  gallery/verify_material_calibration.png  B.render_calibration_sheet() (all 21 presets, v2.0
                                           clear_glass / v3.0 obsidian_magma / anodized_aluminum)
  gallery/verify_graphics.png              decal faceplate + external logo badge render + canvas
  gallery/verify_environment.png           dusk lacy tree line + terrain + scatter + soft-edge mist

UV stretch fixes this suite locks in (area-weighted p95, before -> after):
  lathe open vase      angle 1.836 -> 1.275, area 1.837 -> 1.247 (radius bands)
  lathe pitcher        angle 1.419 -> 1.293, area 1.422 -> 1.285 (radius bands)
  loft (coarse rings)  angle 1.640 -> 1.265, area 1.702 -> 1.280 (radius bands)
  rounded_box / extrude_profile: count-based p95 2.68 / 2.11 was sub-millimetre ball-corner
  slivers (0.4 % of the area); area-weighted p95 = 1.000 (uv_inspect now weights by area).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import warnings

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TOOLS = os.path.join(ROOT, "skills", "blender-production", "tools")
CLI = os.path.join(TOOLS, "blender_cli.py")
GALLERY = os.path.join(ROOT, "gallery")

try:
    import bpy  # noqa: F401
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False

RESULTS = []
T0 = time.time()


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    detail = str(detail)
    shown = detail if (not cond or (len(detail) <= 160 and "\n" not in detail)) else ""
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  [{shown}]" if shown else ""), flush=True)
    if not cond:
        raise AssertionError(f"{name} {detail}")


REQUIRED_VERBS = (
    "hero", "hero_objects", "new_scene", "light_rig", "backdrop", "compositor_post", "material",
    "rounded_box", "chamfered_cylinder", "lathe", "loft", "extrude_profile", "pipe", "fuse_organic",
    "array", "boolean_cut", "place", "emboss_text", "camera", "frame", "animate_camera", "render",
    "review", "deliver", "set_pivot", "parent_at", "key", "key_with_overshoot", "stagger_keys",
    "make_armature_chain", "analyze_uvs", "smart_unwrap_and_pack", "render_uv_diagnostic",
    "rasterize_uv_layout", "analyze_motion", "check_joint_integrity",
    "check_ground_contact_and_clipping", "render_motion_filmstrip", "render_mp4", "audit_geometry",
    "audit_materials", "audit_lighting", "build_pbr_pattern", "add_imperfections",
    "add_edge_wear_mask", "render_calibration_sheet", "api_sheet",
    # v2.0 tools 7 (graphics) and 8 (environment)
    "decal_canvas", "DecalCanvas", "apply_decal", "pine_tree", "tree_line", "terrain_patch",
    "scatter", "mist_volume", "PINE_DETAIL_LEVELS",
    # v3.0 tool 9 (ingest)
    "import_asset", "inspect_asset", "SUPPORTED_FORMATS",
)

# ===========================================================================
# Blender phase
# ===========================================================================


def blender_phase(out):
    import math

    import bpy
    import numpy as np

    os.makedirs(out, exist_ok=True)
    os.makedirs(GALLERY, exist_ok=True)
    summary = {}

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        warnings.simplefilter("error", DeprecationWarning)
        sys.path.insert(0, TOOLS)
        import blenduh as B
        from blenduh import _api
        from blenduh import materials as M

        # ------------------------------------------------------------------ 0
        print("== 0. flat API surface + api_sheet")
        missing = [v for v in REQUIRED_VERBS if not hasattr(B, v)]
        check("every required verb exported flat on B", not missing, str(missing))
        check("all required verbs in B.__all__", set(REQUIRED_VERBS) <= set(B.__all__))
        check("B.hero is B.hero_objects", B.hero is B.hero_objects)
        check("B.camera is the camera() verb; module at B.tools.camera",
              callable(B.camera) and B.camera is B.tools.camera.camera and B.frame is B.tools.camera.frame)
        for mod in B.TOOL_MODULES:
            exp = getattr(getattr(B.tools, mod), "__all__")
            bad = [v for v in exp if getattr(B, v) is not getattr(getattr(B.tools, mod), v)]
            check(f"B re-exports every {mod}.__all__ verb (identity)", not bad, str(bad))
        sheet = B.api_sheet()
        lines = sheet.splitlines()
        verbs_in_sheet = {m.group(1) for m in (re.match(r"B\.(\w+)", l) for l in lines) if m}
        const_line = " ".join(l for l in lines if l.startswith("constants:"))
        not_listed = [v for v in B.__all__ if v not in verbs_in_sheet
                      and f"B.{v}:" not in const_line]
        check("api_sheet lists every exported name", not not_listed, str(not_listed))
        check("api_sheet == source-only sheet (CLI path cannot drift)", sheet == _api.api_sheet())
        check("api_sheet: one line per verb, full signatures",
              any(l.startswith("B.lathe(name, profile_rz, segments=64") for l in lines)
              and "B.hero = hero_objects" in lines, lines[0])
        check("TOOL_MODULES / MODULE_ORDER include graphics + environment + ingest (same order)",
              B.TOOL_MODULES[-3:] == ("graphics", "environment", "ingest")
              and [m for m, _t in _api.MODULE_ORDER[1:]] == list(B.TOOL_MODULES), str(B.TOOL_MODULES))
        check("B.<v2 verb> is the tool module's own object",
              B.decal_canvas is B.tools.graphics.decal_canvas and B.DecalCanvas is B.tools.graphics.DecalCanvas
              and B.apply_decal is B.tools.graphics.apply_decal and B.pine_tree is B.tools.environment.pine_tree
              and B.mist_volume is B.tools.environment.mist_volume and B.scatter is B.tools.environment.scatter)
        check("api_sheet has graphics + environment sections with full signatures",
              any(l.startswith("## graphics") for l in lines) and any(l.startswith("## environment") for l in lines)
              and any(l.startswith("B.apply_decal(obj, canvas_or_path=None, plane='XY'") for l in lines)
              and any(l.startswith("B.mist_volume(name, size=") for l in lines)
              and any(l.startswith("B.DecalCanvas") for l in lines))
        check("v3.0: api_sheet has the ingest section + B.import_asset / B.inspect_asset signatures",
              any(l.startswith("## ingest") for l in lines)
              and any(l.startswith("B.import_asset(path, *, name=None, target_size=None") for l in lines)
              and any(l.startswith("B.inspect_asset(target=None, audit=True)") for l in lines)
              and B.import_asset is B.tools.ingest.import_asset and B.inspect_asset is B.tools.ingest.inspect_asset
              and B.SUPPORTED_FORMATS is B.tools.ingest.SUPPORTED_FORMATS)
        summary["api_lines"] = len(lines)

        # ------------------------------------------------------------------ 1
        print("== 1. _compat: new_scene world / compositor reset + numpy warning filter")
        B.new_scene(engine="CYCLES", quality="draft")
        sub = B.rounded_box("Probe", size=(0.2, 0.2, 0.2))
        B.light_rig("daylight_arch", subject=sub)
        B.compositor_post(bloom=0.2)
        sc = bpy.context.scene
        check("setup: sky rig world + compositor effect exist",
              sc.world is not None and len(sc.compositor_effects) == 1
              and any(n.bl_idname == "ShaderNodeTexSky" for n in sc.world.node_tree.nodes))
        old_world = sc.world.name
        info = B.new_scene(engine="CYCLES", quality="draft")
        sc = bpy.context.scene
        nodes = sorted(n.bl_idname for n in sc.world.node_tree.nodes)
        bg = next(n for n in sc.world.node_tree.nodes if n.bl_idname == "ShaderNodeBackground")
        check("new_scene: exactly one fresh world", len(bpy.data.worlds) == 1 and sc.world is info["world"]
              and sc.world.name == "World", f"{[w.name for w in bpy.data.worlds]} (was {old_world})")
        check("new_scene: world = Background -> Output only (sky dome gone)",
              nodes == ["ShaderNodeBackground", "ShaderNodeOutputWorld"], str(nodes))
        check("new_scene: dark neutral 0.05 background, strength 1",
              abs(bg.inputs["Color"].default_value[0] - 0.05) < 1e-6 and bg.inputs["Strength"].default_value == 1.0)
        check("new_scene: compositor_effects cleared", len(sc.compositor_effects) == 0)
        check("new_scene: no stale lights / node groups / objects",
              len(bpy.data.lights) == 0 and len(bpy.data.objects) == 0
              and "BlenduhPost" not in bpy.data.node_groups)
        check("new_scene: exposure back to 0", sc.view_settings.exposure == 0.0)
        with warnings.catch_warnings(record=True) as w2:
            warnings.simplefilter("default")
            from blenduh import _compat
            warnings.filterwarnings("ignore", message=_compat._SUBNORMAL_WARNING, category=UserWarning)
            warnings.warn("The value of the smallest subnormal for <class 'numpy.float64'> type is zero.",
                          UserWarning)
            warnings.warn("some other user warning", UserWarning)
        msgs = [str(x.message) for x in w2]
        check("numpy subnormal UserWarning silenced, other warnings kept", msgs == ["some other user warning"], str(msgs))
        np.finfo(np.float64).smallest_subnormal  # noqa: B018 - must not warn inside Blender

        # ------------------------------------------------------------------ 2
        print("== 2. geometry x uv_inspect: analyze_uvs on EVERY smooth builder")
        B.new_scene(engine="CYCLES", quality="draft")
        builders = {}
        builders["rounded_box"] = B.rounded_box("UV_Box", size=(0.4, 0.3, 0.2), corner_radius=0.04, edge_bevel=0.01)
        builders["rounded_box(sharp)"] = B.rounded_box("UV_BoxSharp", size=(0.4, 0.3, 0.2))
        builders["chamfered_cylinder"] = B.chamfered_cylinder("UV_Cyl", radius=0.1, depth=0.2, bevel_width=0.008)
        builders["chamfered_cylinder(knurl=48)"] = B.chamfered_cylinder(
            "UV_Knurl", radius=0.05, depth=0.04, bevel_width=0.003, knurl=48, knurl_depth=0.0008)
        pitcher_prof = [(0.0, 0.0), (0.055, 0.0), (0.075, 0.03), (0.09, 0.09), (0.085, 0.15),
                        (0.06, 0.21), (0.055, 0.245), (0.065, 0.27)]
        builders["lathe pitcher (thickness)"] = B.lathe("UV_Pitcher", pitcher_prof, segments=64, thickness=0.005)
        builders["lathe open vase"] = B.lathe("UV_Vase", [(0.0, 0.0), (0.05, 0.0), (0.08, 0.1), (0.03, 0.2),
                                                          (0.04, 0.25)], segments=48)
        rings = []
        for k in range(6):
            r = 0.05 + 0.02 * math.sin(k)
            rings.append([(r * math.cos(t), 1.4 * r * math.sin(t), 0.06 * k)
                          for t in np.linspace(0, 2 * math.pi, 32, endpoint=False)])
        builders["loft"] = B.loft("UV_Loft", rings, cap_ends=True)
        builders["pipe handle"] = B.pipe("UV_Handle", [(0.11, 0, 0.18), (0.17, 0, 0.17), (0.19, 0, 0.11),
                                                       (0.16, 0, 0.06), (0.10, 0, 0.05)], radius=0.01)
        builders["extrude_profile"] = B.extrude_profile(
            "UV_Extr", [(0, 0), (0.2, 0), (0.2, 0.05), (0.12, 0.05), (0.1, 0.12), (0, 0.12)], depth=0.03)
        uv_table = {}
        for label, ob in builders.items():
            v = B.analyze_uvs(ob)
            st = v["stats"]
            k95, a95 = st["angle_stretch"]["p95"], st["area_stretch"]["p95"]
            uv_table[label] = {"angle_p95": round(k95, 4), "area_p95": round(a95, 4),
                               "fails": [f["code"] for f in v["fails"]], "warns": [w["code"] for w in v["warns"]],
                               "bands": (ob.get("blenduh_params") or {}).get("uv_bands")}
            check(f"{label:30s} UV ok: angle p95 {k95:.3f} area p95 {a95:.3f} <= 1.45, 0 flipped, 0 overlap",
                  v["ok"] and k95 <= 1.45 and a95 <= 1.45 and st["flipped_tris"] == 0
                  and st["overlap_pct"] == 0.0, str(uv_table[label]))
        check("radius-varying lathes split into UV bands (stretch <= 1.3)",
              builders["lathe open vase"]["blenduh_params"]["uv_bands"] >= 2
              and uv_table["lathe open vase"]["angle_p95"] <= 1.3 and uv_table["lathe pitcher (thickness)"]["angle_p95"] <= 1.3)
        check("constant-radius cylinder stays ONE seamless strip",
              builders["chamfered_cylinder"].data.uv_layers.active is not None
              and uv_table["chamfered_cylinder"]["angle_p95"] < 1.1)
        check("STRIP layouts tile on purpose: out-of-[0,1] is a warning, not a fail",
              "UV_OUT_OF_BOUNDS" in uv_table["pipe handle"]["warns"]
              and builders["pipe handle"]["blenduh_uv_layout"] == "STRIP")
        summary["uv"] = uv_table

        # ------------------------------------------------------------------ 3
        print("== 3. materials x textures: calibrated hand-off")
        B.new_scene(engine="CYCLES", quality="draft")
        for preset, spec in B.MATERIAL_PRESETS.items():
            if not spec.get("pattern"):
                continue
            mat = B.create_material(f"X_{preset}", preset)
            bsdf = M._principled_of(mat)
            ok = mat["blenduh_texture_source"] == "textures" and bsdf.inputs["Roughness"].is_linked
            for sock, val in spec["inputs"].items():
                if sock in ("Base Color", "Roughness"):
                    continue
                s_ = M._find_socket(bsdf, sock)
                if s_ is None or s_.is_linked:
                    continue
                cur = s_.default_value
                cur = tuple(cur)[:len(val)] if hasattr(cur, "__len__") else cur
                same = (all(abs(a - b) < 1e-4 for a, b in zip(cur, val)) if isinstance(val, tuple)
                        else abs(float(cur) - float(val)) < 1e-4)
                ok = ok and same
                if not same:
                    print(f"     {preset}: {sock} = {cur} != {val}")
            if "subsurface_method" in spec["props"]:
                ok = ok and bsdf.subsurface_method == spec["props"]["subsurface_method"]
            check(f"{preset:18s} textures network keeps every calibrated socket", ok)
        al = B.create_material("X_al", "anodized_aluminum")
        check("anodized: Specular Tint survives the textures rebuild (< 1)",
              M._principled_of(al).inputs["Specular Tint"].default_value[0] < 1.0)
        wd = B.create_material("X_wood", "walnut_wood")
        check("walnut: preset coat 0.75 (pattern default 0.0 no longer wins)",
              abs(M._principled_of(wd).inputs["Coat Weight"].default_value - 0.75) < 1e-6)
        ov = B.create_material("X_al_ov", "anodized_aluminum", coat_weight=0.5)
        check("user override (coat_weight=0.5) survives the textures rebuild",
              abs(M._principled_of(ov).inputs["Coat Weight"].default_value - 0.5) < 1e-6)
        params = M._texture_params(B.tools.textures, "anodized_grain", "metal", (0.36, 0.39, 0.43, 1.0),
                                   0.22, 0.36, None, {}, M._principled_of(al))
        check("pattern driven by preset albedo/roughness, micro scale left to textures",
              params.get("base_color") == (0.36, 0.39, 0.43) and abs(params.get("roughness") - 0.29) < 1e-9
              and "scale_m" not in params, str(params))
        params = M._texture_params(B.tools.textures, "brushed_metal", "metal", (0.5, 0.5, 0.5, 1.0),
                                   0.2, 0.3, 0.002, {}, M._principled_of(al))
        check("explicit scale_m is forwarded", params.get("scale_m") == 0.002, str(params))

        # ------------------------------------------------------------------ 4
        print("== 4. ONE cohesive scene: all six tools")
        B.new_scene(engine="CYCLES", quality="review")
        plinth = B.rounded_box("Plinth", size=(0.46, 0.30, 0.07), corner_radius=0.012, edge_bevel=0.006)
        B.material(plinth, "weathered_stone", color="#cdbfa6")
        pitcher = B.lathe("Pitcher", pitcher_prof, segments=64, thickness=0.005, corner_bevel=0.0)
        pres = B.place(pitcher, on=plinth, at=(-0.07, 0.0))
        p_loc = pitcher.location.copy()
        handle_pts = [(0.058, 0.0, 0.212), (0.105, 0.0, 0.228), (0.135, 0.0, 0.19), (0.132, 0.0, 0.12),
                      (0.084, 0.0, 0.072)]
        handle = B.pipe("PitcherHandle", [(p_loc.x + x, p_loc.y + y, p_loc.z + z) for x, y, z in handle_pts],
                        radius=0.0085)
        B.parent_at(handle, pitcher)
        glaze = B.material([pitcher, handle], "glazed_ceramic", name="CobaltDotGlaze", pattern="uv_dot_grid")
        dial = B.chamfered_cylinder("Dial", radius=0.045, depth=0.035, bevel_width=0.003, knurl=48,
                                    knurl_depth=0.0008)
        B.place(dial, on=plinth, at=(0.13, 0.03))
        B.material(dial, "anodized_aluminum")
        cap = B.chamfered_cylinder("BrassCap", radius=0.03, depth=0.008, bevel_width=0.0015)
        B.place(cap, on=dial)
        B.material(cap, "aged_brass", pattern="brushed_metal")
        logo_png = os.path.join(out, "studio_logo.png")  # an "external" client logo file on disk
        (B.decal_canvas(1200, 240, bg=None)
         .circle(0.08, 0.5, 0.34, stroke="#2b2620", stroke_width=12)
         .circle(0.08, 0.5, 0.15, fill="#2b2620")
         .text(0.16, 0.5, "TERRA CERAMICS", scale=9, valign="middle", color="#2b2620")
         .save(logo_png))
        lmat = B.apply_decal(plinth, image_path=logo_png, plane="XZ", region=(-0.15, 0.15, 0.016, 0.054),
                             roughness=0.6, name="Plinth_Logo")
        regions = json.loads(plinth["blenduh_decal_regions"])
        check("v3.0 B.apply_decal(image_path=...): packed -Y logo, aspect kept, review tag written",
              plinth.data.materials[0] is lmat and lmat["blenduh_decal_side"] == "-Y"
              and bpy.data.images[lmat["blenduh_decal_image"]].packed_file is not None
              and plinth.get("blenduh_has_decal") is True and len(regions) == 1, str(regions)[:200])
        try:
            B.apply_decal(plinth, logo_png, image_path=logo_png)
            both = False
        except TypeError:
            both = True
        check("v3.0 B.apply_decal: canvas_or_path AND image_path= -> TypeError", both)
        heroes = B.hero()
        check("scene heroes = plinth, pitcher, handle, dial, cap",
              sorted(o.name for o in heroes) == ["BrassCap", "Dial", "Pitcher", "PitcherHandle", "Plinth"],
              str([o.name for o in heroes]))
        check("pitcher rests exactly on the plinth (place)", abs(pres["min"][2] - 0.07) < 1e-5, str(pres["min"]))
        check("glaze: textures uv_dot_grid with calibrated ceramic albedo",
              glaze["blenduh_texture_source"] == "textures" and glaze["blenduh_pattern"] == "uv_dot_grid"
              and pitcher.material_slots[0].material is glaze and handle.material_slots[0].material is glaze)
        rig = B.light_rig("softbox_product", subject=heroes)
        sweep = B.backdrop("sweep", subject=heroes)
        post = B.compositor_post()
        cam = B.camera("HeroCamera", lens_mm=85.0)
        fr = B.frame(cam, heroes, azimuth_deg=28.0, elevation_deg=16.0, fill_ratio=0.74)
        check("light rig + sweep + post + framed camera",
              len(rig.get("lights", [])) >= 3 and sweep["blenduh_role"] == "backdrop"
              and "vignette" in post["chain"] and bpy.context.scene.camera is cam, str(fr)[:120])
        gv = B.audit_geometry()
        mv = B.audit_materials()
        lv = B.audit_lighting()
        uvv = {o.name: B.analyze_uvs(o) for o in heroes}
        print("    geometry", [f["code"] + ":" + str(f.get("object")) for f in gv["fails"]],
              [w["code"] for w in gv["warns"]])
        print("    materials", [f["code"] for f in mv["fails"]], [w["code"] for w in mv["warns"]])
        print("    lighting", [f["code"] for f in lv["fails"]], [w["code"] for w in lv["warns"]])
        check("audit_geometry: 0 FAIL (handle parented -> no interpenetration)", gv["ok"], str(gv["fails"])[:300])
        check("audit_materials: 0 FAIL", mv["ok"], str(mv["fails"])[:300])
        check("audit_lighting: 0 FAIL", lv["ok"], str(lv["fails"])[:300])
        uv_bad = {n: [f["code"] for f in v["fails"]] for n, v in uvv.items() if not v["ok"]}
        check("analyze_uvs: every hero 0 FAIL", not uv_bad, str(uv_bad))
        blend = os.path.join(out, "integration_scene.blend")
        bpy.ops.wm.save_as_mainfile(filepath=blend, check_existing=False, copy=True)
        check("scene saved for the CLI phase", os.path.exists(blend))

        # ------------------------------------------------------------------ 5
        print("== 5. gallery verification renders")
        rev_dir = os.path.join(out, "review")
        rep = B.review(rev_dir, quality="review", include_uv=True)
        with open(os.path.join(rev_dir, "report.json")) as fh:
            raw = json.load(fh)
        token = raw["token"]
        check("review: 4-panel sheet + report.json with 3-char token (masked in return)",
              os.path.exists(rep["sheet_path"]) and len(token) == 3
              and all(c in B.TOKEN_ALPHABET for c in token) and rep["token"] != token
              and raw["accepted"] is False and set(raw["audits"]["ran"]) >= {"geometry", "materials", "lighting"},
              str(raw["audits"]))
        print("    review verdict:", rep["ok"], [f["code"] for f in raw["verdict"]["fails"]],
              [w["code"] for w in raw["verdict"]["warns"]])
        dt = raw.get("detail_target") or {}
        check("v3.0 review: DETAIL 100% auto-targets the on-camera plinth logo decal (HERO-camera crop)",
              dt.get("kind") == "decal" and dt.get("object") == "Plinth" and dt.get("decal") == "Plinth_Logo",
              str({k: dt.get(k) for k in ("kind", "object", "decal", "face")}))
        img = B.load_image_rgba_u8(rep["sheet_path"])
        check("review sheet is a real composite (>= 1200 px wide, not blank)",
              img.shape[1] >= 1200 and float(img[..., :3].std()) > 10.0, str(img.shape))
        g_review = os.path.join(GALLERY, "verify_review_sheet.png")
        shutil.copyfile(rep["sheet_path"], g_review)

        g_uv = os.path.join(GALLERY, "verify_uv_pitcher.png")
        d = B.render_uv_diagnostic(pitcher, g_uv, mode="BOTH", quality="review",
                                   layout_2d_path=os.path.join(out, "pitcher_uv_layout.png"))
        check("UV diagnostic: COLOR_GRID + stretch heatmap + 2D layout",
              os.path.exists(g_uv) and len(d["panels"]) == 3 and d["angle_p95"] <= 1.45, str(d["panels"]))
        check("UV diagnostic restored the scene (materials, camera)",
              pitcher.material_slots[0].material is glaze and bpy.context.scene.camera is cam)

        g_cal = os.path.join(GALLERY, "verify_material_calibration.png")
        tmp_cal = os.path.join(out, "calibration", "calibration_sheet.png")
        cal = B.render_calibration_sheet(output_path=tmp_cal, quality="draft")
        shutil.copyfile(cal["path"], g_cal)
        check("calibration sheet: all 21 presets, user scene untouched",
              len(cal["presets"]) == 21 and os.path.exists(g_cal) and bpy.context.scene.name == "Scene"
              and "BlenduhCalib" not in bpy.data.scenes, str(len(cal["presets"])))
        cg = M._principled_of(B.create_material("X_clear_glass", "clear_glass"))
        check("v2.0 clear_glass: Transmission Weight 1.0 (no milky haze), thin wall",
              cg.inputs["Transmission Weight"].default_value == 1.0 and cg.inputs["Thin Wall"].default_value,
              str(cg.inputs["Transmission Weight"].default_value))
        om_spec = B.MATERIAL_PRESETS["obsidian_magma"]
        om = M._principled_of(B.create_material("X_obsidian", "obsidian_magma"))
        check("v3.0 obsidian_magma: 0.18 m plates, coat 0.9 @ 0.02, base #050507, emissive cracks",
              om_spec["scale_m"] == 0.18 and abs(om.inputs["Coat Weight"].default_value - 0.9) < 1e-6
              and abs(om.inputs["Coat Roughness"].default_value - 0.02) < 1e-6
              and om_spec["inputs"]["Base Color"] == (0.0015, 0.0015, 0.0021)
              and om_spec["emission"].get("cracks") is True
              and (om.inputs["Emission Strength"].is_linked or om.inputs["Emission Color"].is_linked))
        tiles = cal.get("tiles", {})
        check("calibration sheet renders clear_glass, obsidian_magma, anodized_aluminum tiles",
              {"clear_glass", "obsidian_magma", "anodized_aluminum"} <= set(cal["presets"])
              and all(k in tiles for k in ("clear_glass", "obsidian_magma", "anodized_aluminum")),
              str({k: tiles.get(k) for k in ("clear_glass", "obsidian_magma", "anodized_aluminum")}))
        cal_img = B.load_image_rgba_u8(g_cal)
        check("calibration sheet is a real composite (>= 1000 px wide, not blank)",
              cal_img.shape[1] >= 1000 and float(cal_img[..., :3].std()) > 10.0, str(cal_img.shape))

        # ------------------------------------------------------------------ 6
        print("== 6. graphics via flat B: decal faceplate + OLED + UV dot cup")
        B.new_scene(engine="CYCLES", quality="review")
        FW, FD, FT = 0.24, 0.09, 0.012
        plate = B.rounded_box("Faceplate", size=(FW, FD, FT), corner_radius=0.006, edge_bevel=0.0015)
        B.material(plate, "anodized_aluminum", color="#30343c")
        cv = B.decal_canvas(1280, 480, bg=None)
        check("B.decal_canvas -> B.DecalCanvas", isinstance(cv, B.DecalCanvas) and cv.to_u8().shape == (480, 1280, 4))
        cv.rounded_rect(0.02, 0.05, 0.96, 0.9, radius=0.03, stroke="#e6e8ec", stroke_width=3)
        for i, (x, lab) in enumerate(((0.12, "CUTOFF"), (0.30, "RES"), (0.48, "DRIVE"))):
            cv.tick_ring(x, 0.42, 0.15, count=11, tick_len=0.04, width=3, major_every=5,
                         accent_index=7 if i == 0 else None)
            cv.text(x, 0.80, lab, scale=4, align="center", valign="middle", color="#f2f3f5")
        cv.grid(0.62, 0.74, 0.33, 0.09, cols=8, rows=1, color="#e6e8ec", width=2, active_cells=[0, 3, 6])
        cv.text(0.035, 0.09, "BLENDUH SYNTH-1", scale=3, color="#ff6a1a")
        dmat = B.apply_decal(plate, cv)
        check("B.apply_decal: packed +Z decal material on slot 0, base kept",
              plate.data.materials[0] is dmat and dmat["blenduh_decal_side"] == "+Z"
              and bpy.data.images[dmat["blenduh_decal_image"]].packed_file is not None
              and dmat["blenduh_decal_base"] in bpy.data.materials)
        screen = B.rounded_box("Screen", size=(0.072, 0.044, 0.002), corner_radius=0.002, edge_bevel=0.0004)
        B.place(screen, on=plate, at=(FW * 0.285, FD * 0.08))
        oled = (B.decal_canvas(720, 440, bg="#04060a")
                .waveform(0.04, 0.16, 0.92, 0.62, kind="saw", cycles=2.0, grid_color="#152030", width=5)
                .text(0.05, 0.05, "OSC 1", scale=4, style="pixel", color="#ff9d2e"))
        omat = B.apply_decal(screen, oled, emissive_strength=3.0)
        check("B.apply_decal emissive display mode", omat["blenduh_decal_mode"] == "display")
        knobs = []
        for k, (x, col) in enumerate(((0.12, "#d8dadf"), (0.30, "#d8dadf"), (0.48, "#ff6a1a"))):
            kn = B.chamfered_cylinder(f"Knob{k}", radius=0.0105, depth=0.012, bevel_width=0.0012, knurl=36)
            B.place(kn, on=plate, at=(FW * (x - 0.5), FD * (0.5 - 0.42)))
            B.material(kn, "plastic_matte", color=col)
            knobs.append(kn)
        cup = B.lathe("Cup", [(0.0, 0.0), (0.03, 0.0), (0.034, 0.004), (0.036, 0.05), (0.04, 0.09)],
                      thickness=0.003, cap_bottom=True)
        cup.location = (0.19, 0.02, 0.0)
        B.material(cup, "glazed_ceramic", color="#f1ede4")
        dots = B.decal_canvas(1024, 1024, bg=None).dot_grid(cols=22, rows=22, radius_frac=0.26,
                                                            color="#193b8a", stagger=True)
        cmat = B.apply_decal(cup, dots, use_uv=True, roughness=0.12, name="Cup_Dots")
        check("B.apply_decal(use_uv=True) on a lathe cup", cmat["blenduh_decal_mapping"] == "UV")
        badge_png = os.path.join(out, "graphics", "brand_logo.png")
        os.makedirs(os.path.dirname(badge_png), exist_ok=True)
        (B.decal_canvas(900, 300, bg=None)
         .rounded_rect(0.03, 0.12, 0.26, 0.76, radius=0.12, fill="#ff6a1a")
         .text(0.16, 0.5, "B", scale=9, align="center", valign="middle", color="#14161a")
         .text(0.33, 0.5, "BLENDUH", scale=8, valign="middle", color="#eef0f3")
         .save(badge_png))
        badge = B.rounded_box("BrandBadge", size=(0.09, 0.03, 0.004), corner_radius=0.004, edge_bevel=0.0008)
        B.place(badge, on="ground", world=(-0.02, -0.075))
        B.material(badge, "anodized_aluminum", color="#22252b")
        bmat = B.apply_decal(badge, image_path=badge_png, region=(-0.04, 0.04, -0.012, 0.012), name="Badge_Logo")
        check("v3.0 B.apply_decal(image_path=...) brand badge: packed +Z logo, contain fit",
              badge.data.materials[0] is bmat and bmat["blenduh_decal_side"] == "+Z"
              and bpy.data.images[bmat["blenduh_decal_image"]].packed_file is not None)
        gfx = [plate, screen, cup, badge, *knobs]
        B.backdrop("sweep", color="#1a1c20", subject=gfx)
        B.light_rig("softbox_product", subject=gfx)
        gcam = B.camera("GraphicsCamera", lens_mm=70.0)
        B.frame(gcam, gfx, azimuth_deg=20.0, elevation_deg=48.0, fill_ratio=0.82)
        g_render = B.render(os.path.join(out, "graphics", "graphics_render.png"), quality="review",
                            samples=64, analyze=False)
        gimg = B.load_image_rgba_u8(g_render["path"]).astype(np.float64) / 255.0
        glum = gimg[..., :3].mean(axis=2)
        orange = (gimg[..., 0] > 0.55) & (gimg[..., 1] > 0.25) & (gimg[..., 1] < 0.75) & (gimg[..., 2] < 0.35)
        check("graphics render: crisp contrast, bright legends, glowing orange OLED",
              np.percentile(glum, 95) - np.percentile(glum, 5) > 0.25 and (glum > 0.7).sum() > 300
              and orange.sum() > 150, f"orange {int(orange.sum())} px, white {int((glum > 0.7).sum())} px")
        flat = cv.to_u8().astype(np.float64)
        a = flat[..., 3:4] / 255.0
        canvas_tile = (flat[..., :3] * a + np.array([48, 52, 60]) * (1.0 - a)).astype(np.uint8)
        canvas_tile = np.concatenate([canvas_tile, np.full(canvas_tile.shape[:2] + (1,), 255, np.uint8)], axis=2)
        rtile = B.load_image_rgba_u8(g_render["path"])
        gsheet = B.compose_grid([rtile, canvas_tile], cols=2, tile_size=(rtile.shape[1], rtile.shape[0]),
                                labels=["CYCLES: DECAL FACEPLATE + OLED + UV DOT CUP + LOGO BADGE",
                                        "DECAL_CANVAS SOURCE (1280x480)"],
                                token=B.generate_view_token(), header="BLENDUH GRAPHICS 5.3.1")
        g_gfx = B.save_rgba_u8_png(gsheet, os.path.join(GALLERY, "verify_graphics.png"))
        check("gallery/verify_graphics.png written", os.path.getsize(g_gfx) > 50000, g_gfx)

        # ------------------------------------------------------------------ 7
        print("== 7. environment via flat B: terrain + tree line + scatter + mist at dusk")
        B.new_scene(engine="CYCLES", quality="review", seed=3)
        sc = bpy.context.scene
        check("B.PINE_DETAIL_LEVELS exposes low / medium / high",
              {"low", "medium", "high"} <= set(B.PINE_DETAIL_LEVELS), str(sorted(B.PINE_DETAIL_LEVELS)))
        terrain = B.terrain_patch("Terrain", size=(70.0, 70.0), relief=2.5, flat_radius=9.0, subdivisions=96, seed=4)
        pav = B.rounded_box("Pavilion", size=(12.0, 9.0, 3.2), corner_radius=0.05, edge_bevel=0.02)
        B.material(pav, "concrete")
        hero_pine = B.pine_tree("HeroPine", height=8.5, seed=11)
        hero_pine.location = (-9.5, 4.0, 0.0)
        wood = B.tree_line("Pines", count=14, arc_radius=24.0, arc_span_deg=130.0, height_range=(6.0, 11.5),
                           depth_jitter=6.0, seed=42, ground=terrain)
        check("B.pine_tree + B.tree_line: grounded pines with bark + needle materials",
              len(wood) == 14 and hero_pine.type == "MESH" and len(hero_pine.data.materials) >= 2
              and all(o.location.z > -0.1 for o in wood))
        import bmesh
        rocks = []
        for i in range(3):  # low-poly jittered icosphere boulders, origin at the base (SET, not HERO)
            rm = bpy.data.meshes.new(f"Boulder{i}")
            bm = bmesh.new()
            bmesh.ops.create_icosphere(bm, subdivisions=2, radius=0.25)
            rng = np.random.default_rng(10 + i)
            sx, sz = 1.0 + 0.4 * i, 0.7
            for v in bm.verts:
                v.co *= rng.uniform(0.85, 1.15)
                v.co.x *= sx
                v.co.z = max(v.co.z * sz + 0.25 * sz * 0.7, 0.0)
            bm.to_mesh(rm)
            bm.free()
            ob = bpy.data.objects.new(f"Boulder{i}", rm)
            B.link_to_collection(ob, "SET")
            rocks.append(ob)
        B.material(rocks, "weathered_stone", color="#7a746a")
        sc_obj = B.scatter("Boulders", terrain, rocks, density=0.25, min_distance=2.2, max_slope_deg=25.0,
                           avoid=pav, avoid_radius=2.5, scale_range=(0.6, 1.6), align_to_normal=0.6, seed=7)
        check("B.scatter: Geometry Nodes scatter object on the terrain", sc_obj is not None
              and any(m.type == "NODES" for m in sc_obj.modifiers))
        lo, hi = B.evaluated_world_bounds(pav)
        mist = B.mist_volume("GroundMist", size=(64.0, 64.0, 3.0), density=0.045, height_falloff=1.1,
                             noise_scale=5.0, exclude_box=((lo.x, hi.x), (lo.y, hi.y), (lo.z, hi.z)))
        check("B.mist_volume: bounded volume tagged blenduh_volume", bool(mist.get("blenduh_volume")))
        B.light_rig("golden_hour", subject=pav, sun_rotation_deg=12.0, sun_elevation_deg=2.5)
        ecam = B.camera("EnvCamera", lens_mm=26.0)
        ecam.location = (3.0, -19.0, 1.9)
        from mathutils import Vector
        ecam.rotation_euler = (Vector((-1.0, 20.0, 5.6)) - ecam.location).to_track_quat("-Z", "Y").to_euler()
        e_render = B.render(os.path.join(out, "environment", "environment_render.png"), quality="review",
                            samples=96, analyze=False)
        eimg = B.load_image_rgba_u8(e_render["path"])[..., :3].astype(np.float64) / 255.0
        elum = eimg.mean(axis=2)
        Hh = elum.shape[0]
        best = (0, 0.0)
        for y in range(int(Hh * 0.28), int(Hh * 0.58), 4):
            row = elum[y]
            dark = row < 0.6 * np.percentile(row, 95)
            trans = int(np.sum(np.abs(np.diff(dark.astype(int)))))
            if trans > best[0]:
                best = (trans, float(dark.mean()))
        check("environment render: bright dusk sky, ragged tree line with sky gaps",
              np.isfinite(eimg).all() and elum[: int(Hh * 0.12)].mean() > 0.3 and best[0] >= 12
              and 0.10 < best[1] < 0.90, f"sky {elum[: int(Hh * 0.12)].mean():.3f} transitions {best[0]} "
              f"dark {best[1]:.2f}")
        etile = B.load_image_rgba_u8(e_render["path"])
        esheet = B.compose_grid([etile], cols=1, labels=["DUSK: LACY TREE_LINE + PINE_TREE + TERRAIN + SCATTER + SOFT-EDGE MIST"],
                                token=B.generate_view_token(), header="BLENDUH ENVIRONMENT 5.3.1")
        g_env = B.save_rgba_u8_png(esheet, os.path.join(GALLERY, "verify_environment.png"))
        check("gallery/verify_environment.png written", os.path.getsize(g_env) > 50000, g_env)
        summary["gallery"] = [g_review, g_uv, g_cal, g_gfx, g_env]

        # ------------------------------------------------------------------ 8
        print("== 8. v3.0 via flat B: import_asset / inspect_asset + light_rig('hdri')")
        src_dir = os.path.join(out, "ingest_src")
        os.makedirs(src_dir, exist_ok=True)
        B.new_scene(engine="CYCLES", quality="draft")
        body = B.rounded_box("SpkBody", size=(0.24, 0.12, 0.06), corner_radius=0.015, edge_bevel=0.004)
        knob = B.chamfered_cylinder("SpkKnob", radius=0.02, depth=0.03, bevel_width=0.003)
        knob.location = (0.06, 0.0, 0.06)
        knob.parent = body
        foot = B.rounded_box("SpkFoot", size=(0.2, 0.1, 0.01), corner_radius=0.004, edge_bevel=0.002)
        foot.location = (0.0, 0.0, -0.01)
        B.material([body, knob, foot], "painted_metal", color="#3a6b8c")
        body.location = (1.5, -0.7, 0.25)  # off-origin and floating: import must re-centre and ground
        foot.location = (1.5, -0.7, 0.24)
        bpy.context.view_layer.update()
        glb = os.path.join(src_dir, "speaker.glb")
        obj_path = os.path.join(src_dir, "speaker.obj")
        bpy.ops.export_scene.gltf(filepath=glb, export_format="GLB")
        bpy.ops.wm.obj_export(filepath=obj_path)
        check("v3.0 source assets exported (.glb, .obj)", os.path.getsize(glb) > 0 and os.path.getsize(obj_path) > 0)

        B.new_scene(engine="CYCLES", quality="draft")
        table = B.rounded_box("Table", size=(1.2, 0.7, 0.04), corner_radius=0.005, edge_bevel=0.002)
        B.material(table, "walnut_wood")
        table_top = float(B.evaluated_world_bounds(table)[1].z)
        r = B.import_asset(glb, name="Speaker", target_size=0.3)
        lo, hi = r["bounds"]
        check("B.import_asset(.glb, target_size=0.3): wrapped roots, largest axis 0.3 m, grounded, XY-centred, HERO",
              r["format"] == ".glb" and r["collection"] == "HERO" and abs(max(r["size"]) - 0.3) < 1e-4
              and abs(lo[2]) < 1e-5 and abs((lo[0] + hi[0]) / 2) < 1e-5 and abs((lo[1] + hi[1]) / 2) < 1e-5
              and r["root"].name == "Speaker" and r["triangles"] > 0 and r["audit"] is not None,
              str({k: r[k] for k in ("size", "triangles", "materials", "wrapped")}))
        root = r["root"]
        root.location.z += table_top  # documented recipe for a multi-root (Empty) asset on a support
        bpy.context.view_layer.update()
        lo2, _hi2 = B.evaluated_world_bounds(r["meshes"])
        check("multi-root asset: lifting the root by the support top lands it exactly on the table",
              root.type == "EMPTY" and abs(lo2.z - table_top) < 1e-5, f"{lo2.z:.6f} vs {table_top:.6f}")
        info = B.inspect_asset("Speaker")
        check("B.inspect_asset(name): object tree, size, triangles, materials, UVs, audit",
              info["mesh_count"] == 3 and abs(max(info["size"]) - 0.3) < 1e-4
              and info["triangles"] == r["triangles"] and info["materials"] and info["audit"] is not None
              and info["uv_layers"], str({k: info[k] for k in ("object_count", "mesh_count", "triangles")}))
        r2 = B.import_asset(obj_path, target_size=0.25)
        single = [m for m in r2["meshes"] if m.name.startswith("SpkBody")]
        check("B.import_asset(.obj): every part lands in HERO, grounded, size 0.25 m",
              r2["format"] == ".obj" and abs(max(r2["size"]) - 0.25) < 1e-4 and abs(r2["bounds"][0][2]) < 1e-5
              and all(m.name in bpy.data.collections["HERO"].all_objects for m in r2["meshes"]) and single)
        pres2 = B.place(single[0], on=table, world=(0.35, 0.0))
        check("single-mesh imported part + B.place(on=table): rests exactly on the top",
              abs(pres2["min"][2] - table_top) < 1e-5, str(pres2["min"]))
        try:
            B.import_asset(os.path.join(src_dir, "speaker.xyz"))
            bad_fmt = ""
        except ValueError as exc:
            bad_fmt = str(exc)
        check("B.import_asset: unsupported format -> ValueError listing B.SUPPORTED_FORMATS",
              ".glb" in bad_fmt and ".blend" in bad_fmt and set(B.SUPPORTED_FORMATS) >= {
                  ".glb", ".gltf", ".obj", ".fbx", ".usd", ".usdz", ".stl", ".ply", ".blend"}, bad_fmt[:160])

        rig = B.light_rig("hdri", subject=r["meshes"])
        sc = bpy.context.scene
        check("B.light_rig('hdri'): packed procedural studio IBL, world kind hdri, 0 EV",
              rig["world_kind"] == "hdri" and rig["hdri"]["source"] == "procedural:studio_soft"
              and rig["hdri"]["packed"] and abs(sc.view_settings.exposure) < 1e-6
              and M._world_info(sc)["kind"] == "hdri", str(rig["hdri"])[:200])
        hdr_path = os.path.join(src_dir, "tiny_ibl.hdr")
        hdr_img = bpy.data.images.new("TinyIBL", 64, 32, float_buffer=True)
        px = np.ones((32, 64, 4), np.float32)
        px[16:, :, :3] = (2.4, 2.1, 1.8)  # bright warm upper hemisphere (rows run bottom-to-top)
        px[:16, :, :3] = 0.05
        hdr_img.pixels.foreach_set(px.ravel())
        hdr_img.filepath_raw = hdr_path
        hdr_img.file_format = "HDR"
        hdr_img.save()
        bpy.data.images.remove(hdr_img)
        rig2 = B.light_rig("hdri", subject=r["meshes"], path=hdr_path, strength=1.2, rotation_deg=90.0)
        check("B.light_rig('hdri', path=.hdr, strength, rotation_deg): file loaded, no fallback",
              rig2["hdri"]["error"] is None and os.path.basename(hdr_path) in str(rig2["hdri"]["source"])
              and abs(rig2["hdri"]["rotation_deg"] - 90.0) < 1e-6, str(rig2["hdri"])[:200])
        try:
            B.light_rig("hdri", subject=r["meshes"], bogus=1)
            bad_opt = False
        except TypeError:
            bad_opt = True
        check("B.light_rig('hdri', bogus=1) -> TypeError (options are validated)", bad_opt)
        lv = B.audit_lighting(subject=r["meshes"])
        check("audit_lighting on the hdri rig: ok (documented LIGHT_WORLD_ONLY warn at most)",
              lv["ok"] and {w["code"] for w in lv["warns"]} <= {"LIGHT_WORLD_ONLY"},
              str([w["code"] for w in lv["warns"]]))
        hcam = B.camera("IngestCam", lens_mm=85.0)
        B.frame(hcam, r["meshes"] + [single[0]], azimuth_deg=30.0, elevation_deg=18.0, fill=0.7)
        B.light_rig("hdri", subject=r["meshes"])
        hr = B.render(os.path.join(out, "ingest", "hdri_render.png"), quality="draft", samples=16, analyze=False)
        himg = B.load_image_rgba_u8(hr["path"])[..., :3].astype(np.float64) / 255.0
        check("hdri-lit imported assets render (not blank, not clipped)",
              0.05 < float(himg.mean()) < 0.85 and float(himg.std()) > 0.03,
              f"mean {himg.mean():.3f} std {himg.std():.3f}")

        print("== warnings")
        bad = [f"{w.category.__name__}: {w.message}" for w in caught]
        check("zero Python warnings of any kind (incl. DeprecationWarning)", not bad, str(bad[:3]))

    summary.update(checks=len(RESULTS), seconds=round(time.time() - T0, 1), out=out)
    with open(os.path.join(out, "integration_summary.json"), "w") as fh:
        json.dump(summary, fh, indent=2)
    print(f"\nBLENDUH INTEGRATION (Blender phase): ALL {len(RESULTS)} CHECKS PASSED in {time.time() - T0:.1f}s")


# ===========================================================================
# Plain-python CLI phase
# ===========================================================================


def cli(*args, timeout=900):
    t = time.time()
    p = subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout + p.stderr, time.time() - t


def cli_phase(out):
    os.makedirs(out, exist_ok=True)
    scratch = os.path.join(out, "cli_scripts")
    os.makedirs(scratch, exist_ok=True)

    def script(name, body):
        path = os.path.join(scratch, name)
        with open(path, "w") as fh:
            fh.write(body)
        return path

    print("== A. api (plain python3, no Blender)")
    rc, txt, dt = cli("api")
    missing = [v for v in REQUIRED_VERBS if not re.search(rf"(^|[ ,])B\.{v}(\(|  #| =|:|$)", txt, re.M)]
    check("api: rc 0, every required verb has a line", rc == 0 and not missing, f"{missing} {dt:.2f}s")
    check("api: no Blender spawned (fast)", dt < 5.0, f"{dt:.2f}s")

    print("== A2. mcp: opt-in config / stdio server (plain python3, no Blender)")
    p = subprocess.run([sys.executable, CLI, "mcp", "--print-config"], capture_output=True, text=True, timeout=60)
    cfg = json.loads(p.stdout)
    srv = cfg["mcpServers"]["blenduh"]
    check("mcp --print-config: rc 0, copy-pasteable mcpServers JSON on stdout",
          p.returncode == 0 and srv["args"][0].endswith("blenduh_mcp_server.py") and os.path.isfile(srv["args"][0])
          and srv["env"]["BLENDUH_BRIDGE_PORT"] == "9876", p.stdout[:300])
    check("mcp --print-config: Blender launch one-liner + `claude mcp add` on stderr",
          "blenduh_mcp_bridge.py" in p.stderr and "-- serve --port 9876" in p.stderr and "claude mcp add" in p.stderr,
          p.stderr[-300:])
    p = subprocess.run([sys.executable, CLI, "mcp", "--port", "9911"], capture_output=True, text=True, timeout=60)
    check("mcp (default = --print-config) --port 9911 forwarded",
          p.returncode == 0 and json.loads(p.stdout)["mcpServers"]["blenduh"]["env"]["BLENDUH_BRIDGE_PORT"] == "9911")
    init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "it", "version": "0"}}})
    tools_req = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    p = subprocess.run([sys.executable, CLI, "mcp", "--serve", "--port", "9"], input=init + "\n" + tools_req + "\n",
                       capture_output=True, text=True, timeout=60)
    msgs = [json.loads(l) for l in p.stdout.splitlines() if l.strip()]
    names = {t["name"] for t in msgs[1]["result"]["tools"]} if len(msgs) > 1 else set()
    check("mcp --serve: execs the stdio server (initialize + tools/list over stdin/stdout)",
          p.returncode == 0 and msgs and msgs[0]["result"]["serverInfo"]["name"] == "blenduh"
          and {"blenduh_ping", "blenduh_exec", "blenduh_review"} <= names, p.stdout[:300] + p.stderr[-200:])
    rc, txt, _ = cli("mcp", "--print-config", "--serve")
    check("mcp: --print-config and --serve are mutually exclusive (rc 2)", rc == 2 and "not allowed" in txt)
    rc, txt, _ = cli("--help")
    check("cli --help lists the opt-in mcp subcommand next to the headless ones",
          rc == 0 and re.search(r"\{[\w,]*\bmcp\b[\w,]*\}", txt) is not None, txt[:200])

    print("== B. probe")
    rc, txt, _ = cli("probe", "--refresh")
    check("probe --refresh: Blender 5.3 + engines + compositor_effects + slotted actions",
          rc == 0 and "Blender 5.3" in txt and "CYCLES" in txt and "compositor_fx    yes" in txt
          and "slotted actions  yes" in txt and "AgX looks" in txt, txt[-400:])
    check("probe: Metal GPU found", "METAL" in txt, txt[-300:])
    rc, txt2, _ = cli("probe")
    check("probe: second call served from cache", rc == 0 and "(cached:" in txt2)
    rc, js, _ = cli("probe", "--json")
    data = json.loads(js)
    check("probe --json: cached JSON with view transforms", "AgX" in data["view_transforms"]
          and data["blender_version"][:2] == [5, 3])

    print("== C. run: this file inside Blender (cross-tool + gallery)")
    blender_out = os.path.join(out, "blender_phase")
    rc, txt, dt = cli("run", os.path.abspath(__file__), "--", blender_out, timeout=1800)
    tail = "\n".join(txt.splitlines()[-12:])
    print("\n".join("    | " + l for l in txt.splitlines() if l.startswith(("== ", "  FAIL", "BLENDUH", "    review"))))
    check("run: Blender phase passes, exit 0", rc == 0 and "BLENDUH INTEGRATION (Blender phase): ALL" in txt,
          f"rc={rc}\n{tail}")
    check("run: startup / render spam filtered", "Blender quit" not in txt and "| Saved:" not in txt
          and not re.search(r"^Blender \d+\.\d+\.\d+ \(hash", txt, re.M))
    check("run: BLENDUH verdict block + PASS lines preserved", "BLENDUH REVIEW" in txt and "  PASS  " in txt)
    with open(os.path.join(blender_out, "integration_summary.json")) as fh:
        summary = json.load(fh)
    blend = os.path.join(blender_out, "integration_scene.blend")

    print("== D. run: crash / sys.exit / --save / --open / script args")
    crash = script("crash.py", "print('before the crash')\nimport warnings\n"
                               "warnings.warn('user-visible warning')\n1 / 0\n")
    rc, txt, _ = cli("run", crash)
    check("crashing script -> exit 3 with full traceback, print + warning kept",
          rc == 3 and "Traceback (most recent call last)" in txt and "ZeroDivisionError" in txt
          and "before the crash" in txt and "user-visible warning" in txt
          and txt.index("before the crash") < txt.index("Traceback"), f"rc={rc}")
    ex = script("exit7.py", "import sys\nprint('exiting 7')\nsys.exit(7)\n")
    rc, txt, _ = cli("run", ex)
    check("sys.exit(7) -> exact exit code 7", rc == 7 and "exiting 7" in txt, f"rc={rc}")
    mk = script("make.py", "import sys, bpy\nargs = sys.argv[sys.argv.index('--') + 1:]\n"
                           "print('ARGS', args)\nimport blenduh as B\nB.new_scene(quality='draft')\n"
                           "b = B.rounded_box('Saved', size=(0.1, 0.1, 0.1))\n")
    saved = os.path.join(out, "cli_saved.blend")
    rc, txt, _ = cli("run", mk, "--save", saved, "--", "alpha", "--beta")
    check("run --save + '-- args' (blenduh importable via injected path)",
          rc == 0 and os.path.exists(saved) and "ARGS ['alpha', '--beta']" in txt and "BLENDUH saved" in txt, txt[-300:])
    rd = script("read.py", "import bpy\nprint('OBJS', sorted(o.name for o in bpy.data.objects))\n")
    rc, txt, _ = cli("run", rd, "--open", saved)
    check("run --open reopens the saved scene", rc == 0 and "OBJS ['Saved']" in txt, txt[-200:])
    rc, txt, _ = cli("run", crash, "--save", os.path.join(out, "never.blend"))
    check("failed script never saves", rc == 3 and not os.path.exists(os.path.join(out, "never.blend")))
    rc, txt, _ = cli("run", os.path.join(out, "missing.py"))
    check("missing script -> rc 2", rc == 2)

    print("== E. audit: integration scene + factory baseline (no HERO collection)")
    rc, txt, _ = cli("audit", blend, "--out", os.path.join(out, "audit_scene"))
    with open(os.path.join(out, "audit_scene", "audit.json")) as fh:
        au = json.load(fh)
    check("audit integration scene: rc 0, all sections, no audit errors",
          rc == 0 and set(au["verdict"]["stats"]) >= {"geometry", "materials", "lighting", "uv"}
          and not au["errors"] and "Pitcher" in au["heroes"] and au["review_sheet"], txt[-400:])
    base = os.path.join(out, "factory_baseline.blend")
    rc, _, _ = cli("run", script("noop.py", "pass\n"), "--save", base)
    rc, txt, _ = cli("audit", base, "--out", os.path.join(out, "audit_baseline"))
    with open(os.path.join(out, "audit_baseline", "audit.json")) as fh:
        ab = json.load(fh)
    check("audit factory baseline (cube, no HERO): rc 0, fallback heroes, no crash",
          rc == 0 and ab["has_hero_collection"] is False and ab["heroes"] == ["Cube"] and not ab["errors"]
          and os.path.exists(os.path.join(out, "audit_baseline", "sheet.png")), txt[-400:])
    check("baseline audit catches the primitive cube", "GEO_PRIMITIVE_CUBE" in json.dumps(ab["verdict"]))

    print("== F. review + accept")
    rdir = os.path.join(out, "cli_review")
    rc, txt, _ = cli("review", blend, "--out", rdir, "--quality", "draft", "--include-uv")
    with open(os.path.join(rdir, "report.json")) as fh:
        report = json.load(fh)
    token = report["token"]
    check("review via CLI: rc 0, verdict block, NEXT accept hint, token NOT printed",
          rc == 0 and "BLENDUH REVIEW" in txt and "blender_cli.py accept" in txt
          and not re.search(rf"\b{token}\b", txt.replace(rdir, "")), txt[-300:])
    wrong = next(t for t in ("AAA", "BBB", "CCC") if t != token)
    good_defects = "1. spout lip reads too thick in the detail crop; 2. plinth edge bevel catches no highlight; " \
                   "3. dial knurl aliases at review resolution"
    rc, txt, _ = cli("accept", rdir, wrong, "--defects", good_defects)
    with open(os.path.join(rdir, "report.json")) as fh:
        after_bad = json.load(fh)
    check("accept: wrong token -> rc 1, report untouched", rc == 1 and "TOKEN MISMATCH" in txt
          and after_bad["accepted"] is False and token not in txt)
    rc, txt, _ = cli("accept", rdir, token, "--defects", "1. ...; 2. ...; 3. ...")
    check("accept: placeholder defects rejected (rc 2)", rc == 2)
    rc, txt, _ = cli("accept", rdir, token, "--defects", "1. handle too thin; 2. dial too dark")
    check("accept: fewer than 3 defects rejected (rc 2)", rc == 2)
    rc, txt, _ = cli("accept", rdir, token.lower(), "--defects", "1. spout lip too thick",
                     "--defects", "2. plinth bevel lacks highlight\n3. dial knurl aliases")
    with open(os.path.join(rdir, "report.json")) as fh:
        acc = json.load(fh)
    check("accept: real token (case-insensitive), repeated --defects -> accepted + timestamp",
          rc == 0 and acc["accepted"] is True and len(acc["defects"]) == 3 and acc.get("accepted_at")
          and acc["defects"][0] == "spout lip too thick" and acc["token"] == token, txt)
    rc, txt, _ = cli("accept", os.path.join(out, "nope"), token, "--defects", good_defects)
    check("accept: missing report.json -> rc 2", rc == 2)

    print("== G. deliver: clean scene vs floating hero")
    ddir = os.path.join(out, "deliver_ok")
    rc, txt, _ = cli("deliver", blend, "--out", ddir, "--quality", "draft")
    with open(os.path.join(ddir, "deliver_report.json")) as fh:
        dr = json.load(fh)
    check("deliver: exit code matches verdict (0 iff ok)", rc == (0 if dr["ok"] else 2)
          and os.path.exists(dr["final_path"]) and "BLENDUH DELIVER" in txt, f"rc={rc} ok={dr['ok']}")
    print("    deliver verdict:", dr["ok"], [f["code"] for f in dr["verdict"]["fails"]])
    sdir = os.path.join(out, "deliver_samples")
    rc, txt, _ = cli("deliver", blend, "--out", sdir, "--quality", "draft", "--samples", "8", "--no-save-blend")
    with open(os.path.join(sdir, "deliver_report.json")) as fh:
        ds = json.load(fh)
    check("deliver --samples 8: forwarded to B.deliver(samples=8), recorded in the report",
          rc == (0 if ds["ok"] else 2) and ds["render"]["samples"] == 8 and ds["requested"]["samples"] == 8
          and not os.path.exists(os.path.join(sdir, "scene.blend")), f"rc={rc} render={ds['render']}")
    rc, txt, _ = cli("deliver", blend, "--out", sdir, "--samples", "0")
    check("deliver --samples 0 rejected by argparse (rc 2, no Blender)", rc == 2 and "must be >= 1" in txt, txt[-200:])
    flo = script("floating.py", "import blenduh as B\nB.new_scene(quality='draft')\n"
                                "b = B.rounded_box('Floater', size=(0.2, 0.2, 0.2))\nb.location.z = 0.3\n"
                                "B.material(b, 'plastic_matte')\nB.light_rig('softbox_product')\n")
    fb = os.path.join(out, "floating.blend")
    cli("run", flo, "--save", fb)
    rc, txt, _ = cli("deliver", fb, "--out", os.path.join(out, "deliver_bad"), "--quality", "draft")
    check("deliver: floating hero -> GEO_FLOATING and exit 2", rc == 2 and "GEO_FLOATING" in txt, f"rc={rc}")

    return summary


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    if IN_BLENDER:
        out = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blenduh_integration_")
        blender_phase(out)
        return
    out = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blenduh_integration_cli_")
    summary = cli_phase(out)
    n_blender = summary["checks"]
    total = len(RESULTS) + n_blender
    print(f"\nBLENDUH INTEGRATION: ALL {total} CHECKS PASSED ({n_blender} in Blender + {len(RESULTS)} CLI) "
          f"in {time.time() - T0:.1f}s  out={out}")
    print("gallery:\n  " + "\n  ".join(summary["gallery"]))


if __name__ == "__main__":
    main()
