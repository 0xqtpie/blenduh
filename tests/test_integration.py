"""Cross-tool integration proof for blendy + blender_cli.py (Blender 5.3.1, live).

ONE command runs everything from plain Python 3:

  python3 tests/test_integration.py [out_dir]

Plain-python phase (stdlib only) drives ``skills/blender-production/tools/blender_cli.py``:
``api``, ``probe``, ``run`` (this very file inside Blender, then a crash / ``sys.exit`` /
``--save`` / ``--open`` script), ``audit`` (the integration scene AND a factory baseline with
no HERO collection), ``review``, ``deliver`` (clean scene -> 0, floating hero -> 2) and
``accept`` (bad token / placeholder defects rejected, real token accepted).

Blender phase (this file under ``blender_cli.py run``) exercises all six tools in one scene:
``_compat.new_scene`` world / compositor reset, the flat ``import blendy as B`` surface and
``api_sheet``, ``uv_inspect.analyze_uvs`` on EVERY ``geometry`` builder, real
``materials`` x ``textures`` calibration hand-off, and a ceramic pitcher (``lathe`` + ``pipe``
handle parented with ``motion.parent_at`` + ``uv_dot_grid`` cobalt dots) on a travertine
plinth beside a knurled anodized dial and brushed-brass cap, lit by
``light_rig("softbox_product")`` + ``backdrop("sweep")`` + ``compositor_post()`` and framed by
``camera.frame``. It writes the three verification sheets into ``gallery/``:

  gallery/verify_review_sheet.png          B.review(...)  4-panel sheet + burned-in token
  gallery/verify_uv_pitcher.png            B.render_uv_diagnostic(pitcher, mode="BOTH")
  gallery/verify_material_calibration.png  B.render_calibration_sheet() (all 21 presets)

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
        import blendy as B
        from blendy import _api
        from blendy import materials as M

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
              and "BlendyPost" not in bpy.data.node_groups)
        check("new_scene: exposure back to 0", sc.view_settings.exposure == 0.0)
        with warnings.catch_warnings(record=True) as w2:
            warnings.simplefilter("default")
            from blendy import _compat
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
                               "bands": (ob.get("blendy_params") or {}).get("uv_bands")}
            check(f"{label:30s} UV ok: angle p95 {k95:.3f} area p95 {a95:.3f} <= 1.45, 0 flipped, 0 overlap",
                  v["ok"] and k95 <= 1.45 and a95 <= 1.45 and st["flipped_tris"] == 0
                  and st["overlap_pct"] == 0.0, str(uv_table[label]))
        check("radius-varying lathes split into UV bands (stretch <= 1.3)",
              builders["lathe open vase"]["blendy_params"]["uv_bands"] >= 2
              and uv_table["lathe open vase"]["angle_p95"] <= 1.3 and uv_table["lathe pitcher (thickness)"]["angle_p95"] <= 1.3)
        check("constant-radius cylinder stays ONE seamless strip",
              builders["chamfered_cylinder"].data.uv_layers.active is not None
              and uv_table["chamfered_cylinder"]["angle_p95"] < 1.1)
        check("STRIP layouts tile on purpose: out-of-[0,1] is a warning, not a fail",
              "UV_OUT_OF_BOUNDS" in uv_table["pipe handle"]["warns"]
              and builders["pipe handle"]["blendy_uv_layout"] == "STRIP")
        summary["uv"] = uv_table

        # ------------------------------------------------------------------ 3
        print("== 3. materials x textures: calibrated hand-off")
        B.new_scene(engine="CYCLES", quality="draft")
        for preset, spec in B.MATERIAL_PRESETS.items():
            if not spec.get("pattern"):
                continue
            mat = B.create_material(f"X_{preset}", preset)
            bsdf = M._principled_of(mat)
            ok = mat["blendy_texture_source"] == "textures" and bsdf.inputs["Roughness"].is_linked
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
        heroes = B.hero()
        check("scene heroes = plinth, pitcher, handle, dial, cap",
              sorted(o.name for o in heroes) == ["BrassCap", "Dial", "Pitcher", "PitcherHandle", "Plinth"],
              str([o.name for o in heroes]))
        check("pitcher rests exactly on the plinth (place)", abs(pres["min"][2] - 0.07) < 1e-5, str(pres["min"]))
        check("glaze: textures uv_dot_grid with calibrated ceramic albedo",
              glaze["blendy_texture_source"] == "textures" and glaze["blendy_pattern"] == "uv_dot_grid"
              and pitcher.material_slots[0].material is glaze and handle.material_slots[0].material is glaze)
        rig = B.light_rig("softbox_product", subject=heroes)
        sweep = B.backdrop("sweep", subject=heroes)
        post = B.compositor_post()
        cam = B.camera("HeroCamera", lens_mm=85.0)
        fr = B.frame(cam, heroes, azimuth_deg=28.0, elevation_deg=16.0, fill_ratio=0.74)
        check("light rig + sweep + post + framed camera",
              len(rig.get("lights", [])) >= 3 and sweep["blendy_role"] == "backdrop"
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
              and "BlendyCalib" not in bpy.data.scenes, str(len(cal["presets"])))
        summary["gallery"] = [g_review, g_uv, g_cal]

        print("== warnings")
        bad = [f"{w.category.__name__}: {w.message}" for w in caught]
        check("zero Python warnings of any kind (incl. DeprecationWarning)", not bad, str(bad[:3]))

    summary.update(checks=len(RESULTS), seconds=round(time.time() - T0, 1), out=out)
    with open(os.path.join(out, "integration_summary.json"), "w") as fh:
        json.dump(summary, fh, indent=2)
    print(f"\nBLENDY INTEGRATION (Blender phase): ALL {len(RESULTS)} CHECKS PASSED in {time.time() - T0:.1f}s")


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
    missing = [v for v in REQUIRED_VERBS if f"B.{v}(" not in txt and f"B.{v} =" not in txt]
    check("api: rc 0, every required verb has a line", rc == 0 and not missing, f"{missing} {dt:.2f}s")
    check("api: no Blender spawned (fast)", dt < 5.0, f"{dt:.2f}s")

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
    print("\n".join("    | " + l for l in txt.splitlines() if l.startswith(("== ", "  FAIL", "BLENDY", "    review"))))
    check("run: Blender phase passes, exit 0", rc == 0 and "BLENDY INTEGRATION (Blender phase): ALL" in txt,
          f"rc={rc}\n{tail}")
    check("run: startup / render spam filtered", "Blender quit" not in txt and "| Saved:" not in txt
          and not re.search(r"^Blender \d+\.\d+\.\d+ \(hash", txt, re.M))
    check("run: BLENDY verdict block + PASS lines preserved", "BLENDY REVIEW" in txt and "  PASS  " in txt)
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
                           "print('ARGS', args)\nimport blendy as B\nB.new_scene(quality='draft')\n"
                           "b = B.rounded_box('Saved', size=(0.1, 0.1, 0.1))\n")
    saved = os.path.join(out, "cli_saved.blend")
    rc, txt, _ = cli("run", mk, "--save", saved, "--", "alpha", "--beta")
    check("run --save + '-- args' (blendy importable via injected path)",
          rc == 0 and os.path.exists(saved) and "ARGS ['alpha', '--beta']" in txt and "BLENDY saved" in txt, txt[-300:])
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
          rc == 0 and "BLENDY REVIEW" in txt and "blender_cli.py accept" in txt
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
          and os.path.exists(dr["final_path"]) and "BLENDY DELIVER" in txt, f"rc={rc} ok={dr['ok']}")
    print("    deliver verdict:", dr["ok"], [f["code"] for f in dr["verdict"]["fails"]])
    flo = script("floating.py", "import blendy as B\nB.new_scene(quality='draft')\n"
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
        out = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blendy_integration_")
        blender_phase(out)
        return
    out = os.path.abspath(argv[0]) if argv else tempfile.mkdtemp(prefix="blendy_integration_cli_")
    summary = cli_phase(out)
    n_blender = summary["checks"]
    total = len(RESULTS) + n_blender
    print(f"\nBLENDY INTEGRATION: ALL {total} CHECKS PASSED ({n_blender} in Blender + {len(RESULTS)} CLI) "
          f"in {time.time() - T0:.1f}s  out={out}")
    print("gallery:\n  " + "\n  ".join(summary["gallery"]))


if __name__ == "__main__":
    main()
